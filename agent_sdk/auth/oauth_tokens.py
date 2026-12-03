"""OAuth 2.1 token + client store (DESIGN.md §5.5, §6).

The front-door credential layer for the Claude.ai connector chain. Implements
the ``TokenVerifier`` protocol consumed by ``auth/middleware.py`` so OAuth
access tokens resolve through the same identity path as API keys.

Persistence split (DESIGN §6):

- **Client registrations** (RFC 7591 DCR) → ``NS_OAUTH_CLIENTS`` in the
  encrypted store — restarts never wipe Claude.ai connector registrations.
  Bounded at ``MAX_CLIENTS`` with LRU eviction. Two approval marks are kept
  apart on purpose: ``consented`` means an *admin* approved the client (the
  admin-key consent POST or ``provision-org-oauth-client``) — it is the only
  bit the one-time-consent shortcut trusts, and such a client is never
  evicted. ``user_consented_at`` records that a signed-in IdP user clicked
  Allow (GH-152) — it never grants the admin shortcut, and it shields the
  client from eviction only while the client holds a live refresh family.
- **Refresh tokens** → ``NS_OAUTH_REFRESH``, sha256-hashed row keys, SINGLE-USE
  rotation: every refresh mints a new access+refresh pair and tombstones the
  presented token (``rotated: true``). Presenting a rotated token again is
  treated as theft and revokes the whole token family (RFC 6749 §10.4), with
  one bounded exception (GH-282, ruling
  https://github.com/wailuen/a2a-sdk/issues/282#issuecomment-7232997319): a
  repeat by the same client_id within ``refresh_reuse_window_seconds``
  (default 30, 0 = always revoke) mints a fresh SIBLING pair in the same
  family, at most 3 pairs per refresh token, because Claude.ai refreshes in
  parallel at access-token expiry. The first pair is never replayed and no
  token is stored readable. Siblings are tied to their parent by a random
  group id (never a token hash); when one sibling is later rotated past the
  parent's window, the unused siblings are retired: their access tokens are
  dropped and each row becomes an unredeemable marker that expires after
  ``RETIRED_ROW_TTL_SECONDS`` (24h). Presenting a retired sibling, or
  redeeming a second sibling of one parent after the parent's window, revokes
  the family (addendum
  https://github.com/wailuen/a2a-sdk/issues/282#issuecomment-7233937232).
  After 24 hours an expired retired sibling is refused without a revoke;
  logged as retired_sibling_expired, or unknown if a bulk prune removed it
  first.
  The client_id check runs first: a different client presenting a rotated
  token is refused without revoking the family.
- **Auth codes and access tokens** → memory only (short-lived, single-process
  invariant per DESIGN §2). Codes are single-use with a ~5 min TTL; access
  tokens live ``AGENT_SDK_OAUTH_ACCESS_TTL_SECONDS`` (default 3600). Both maps are bounded LRU (no memory-exhaustion vector).

Audience (documented deviation from strict RFC 8707 single-URI matching): the
accepted audience set is EXACTLY ``{issuer origin, {issuer}/mcp}`` — Claude.ai
sends the bare origin as ``resource`` in some flows. Both values are
interchangeable on every surface: ``/mcp``, ``/v1/*`` and ``/ag-ui/*`` accept
either one. The per-surface PRM split (bare origin for A2A and AG-UI,
``{issuer}/mcp`` for MCP) is for discovery only and binds nothing. Anything
outside that two-value set is a hard reject, never log-and-allow. The real
privilege boundary is kind-based surface assertion (oauth-kind rejected on
/admin/*, /oauth/authorize, key management). Kept on purpose: ADR-003 D2
(workspace/adr/a003-oauth-idp-sign-in.md) and the GH-280 ruling
https://github.com/wailuen/a2a-sdk/issues/280#issuecomment-7232996065.

Secrets hygiene: tokens are opaque ``secrets.token_urlsafe`` values, hashed
(sha256) before any map/store access; hash equality where two digests are
compared directly uses ``hmac.compare_digest``. No token value ever reaches a
log or an error body.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import math
import secrets
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any

from ..common.redact import safe_error_text
from ..credentials.store import NS_OAUTH_CLIENTS, NS_OAUTH_REFRESH, CredentialStore
from ..models.errors import AgentError, ErrorCategory
from .identity import Identity, stored_claim_set

logger = logging.getLogger(__name__)

CODE_TTL_SECONDS = 5 * 60
ACCESS_TTL_SECONDS = 60 * 60
REFRESH_TTL_SECONDS = 90 * 24 * 60 * 60  # connector-friendly; rotation bounds exposure
MAX_CLIENTS = 200
DEFAULT_REFRESH_REUSE_WINDOW_SECONDS = 30
# Pairs one refresh token may ever yield: the first rotation plus grace-window
# repeats (GH-282). The tombstone's ``grace_count`` counts them.
MAX_PAIRS_PER_REFRESH = 3
# A retired sibling is detection-only: it is worth most right after retirement,
# when a copy held elsewhere is most likely to be presented. Capping its row
# lifetime keeps parallel refreshes from growing the store for the full family
# cap (up to 90 days).
RETIRED_ROW_TTL_SECONDS = 24 * 60 * 60

# GH-284: reason codes for refresh refusals. Every refusal logs exactly one line,
# ``oauth refresh refused reason=<code> revoked=yes|no client_id=<8>...``;
# ``revoked=yes`` only when the family was actually revoked. Logs carry the code
# and the sanitised 8-char client_id prefix only; the client always sees the
# same invalid_grant.
REFRESH_REFUSED_REASONS = frozenset(
    {"unknown", "expired", "family_cap", "client_mismatch", "retired_sibling_expired"}
)
REFRESH_REVOKED_REASONS = frozenset(
    {
        "reuse",
        "cap_exceeded",
        "retired_sibling_presented",
        "second_sibling_after_window",
        "no_user",
        "family_expired",
    }
)
REFRESH_REASON_CODES = REFRESH_REFUSED_REASONS | REFRESH_REVOKED_REASONS

_MAX_CODES = 1_000
_MAX_ACCESS_TOKENS = 10_000

# RFC 7636: code_verifier is 43-128 chars from the unreserved set; an S256
# code_challenge is exactly 43 unpadded base64url chars.
_VERIFIER_ALPHABET = frozenset(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-._~"
)


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _now() -> float:
    return time.time()


def _decode_refresh(raw: str) -> dict[str, Any] | None:
    """A stored refresh row as a dict, or None when it is not a JSON object."""
    try:
        record = json.loads(raw)
    except json.JSONDecodeError:
        return None
    return record if isinstance(record, dict) else None


def _as_time(value: Any) -> float | None:
    """A stored timestamp as a finite float, or None when it is not a number
    (a malformed row). Missing or null reads as 0.0, which is already past."""
    try:
        result = float(value or 0.0)
    except (TypeError, ValueError, OverflowError):
        return None
    return result if math.isfinite(result) else None


def _as_count(value: Any) -> int | None:
    """A stored ``grace_count`` as an int >= 1, or None when it is malformed.
    Missing or null reads as 1 (one pair minted at the first rotation)."""
    if value is None:
        return 1
    if isinstance(value, bool):
        return None
    if isinstance(value, float) and math.isfinite(value) and value.is_integer():
        value = int(value)
    if isinstance(value, int) and value >= 1:
        return value
    return None


@dataclass(slots=True)
class _AuthCode:
    client_id: str
    redirect_uri: str
    code_challenge: str
    scope: str
    audience: str
    expires_at: float
    user: str | None = None
    label: str | None = None
    roles: frozenset[str] | None = field(default=None, repr=False)
    groups: frozenset[str] | None = field(default=None, repr=False)


@dataclass(slots=True)
class _AccessToken:
    client_id: str
    scope: str
    audience: str
    family_id: str
    label: str | None
    expires_at: float
    user: str | None = None
    pair_id: str = ""
    roles: frozenset[str] | None = field(default=None, repr=False)
    groups: frozenset[str] | None = field(default=None, repr=False)
    issued_at: float = 0.0


def verify_pkce_s256(code_verifier: str, code_challenge: str) -> bool:
    """RFC 7636 S256 check — compute base64url(sha256(verifier)) independently,
    then constant-time compare against the separately-sourced challenge."""
    if not (43 <= len(code_verifier) <= 128):
        return False
    if any(ch not in _VERIFIER_ALPHABET for ch in code_verifier):
        return False
    expected = (
        base64.urlsafe_b64encode(hashlib.sha256(code_verifier.encode("ascii")).digest())
        .rstrip(b"=")
        .decode("ascii")
    )
    return hmac.compare_digest(expected, code_challenge)


class OAuthTokenStore:
    """Implements ``TokenVerifier`` (auth/middleware.py). Lives at
    ``app.state.oauth``; constructed by build_app() with the PUBLIC_URL-derived
    issuer (DESIGN §10.3 — advertised URLs never derive from Host headers)."""

    def __init__(
        self,
        credential_store: CredentialStore,
        *,
        issuer: str,
        canonical_resource: str,
        session_ttl_seconds: int | None = None,
        require_user: bool = False,
        refresh_reuse_window_seconds: int = DEFAULT_REFRESH_REUSE_WINDOW_SECONDS,
        access_ttl_seconds: int = ACCESS_TTL_SECONDS,
        static_clients: dict[str, dict[str, Any]] | None = None,
    ) -> None:
        if access_ttl_seconds < 1:
            raise ValueError("access_ttl_seconds must be at least 1")
        self._store = credential_store
        self._access_ttl = access_ttl_seconds
        self._refresh_reuse_window = max(int(refresh_reuse_window_seconds), 0)
        self._session_ttl = session_ttl_seconds
        self._require_user = require_user
        # Pre-registered public clients (GH-294): never persisted, never evicted.
        self._static_clients = dict(static_clients or {})
        self.issuer = issuer.rstrip("/")
        self.canonical_resource = canonical_resource.rstrip("/")
        # The exact two-value audience equivalence set (§5.5).
        self.accepted_audiences = frozenset({self.issuer, self.canonical_resource})
        # Memory-only maps; all methods are synchronous (no await points), so
        # read-decide-mutate sequences are atomic on the single event loop —
        # no locks needed (DESIGN §2 single-process invariant).
        self._codes: OrderedDict[str, _AuthCode] = OrderedDict()
        self._access: OrderedDict[str, _AccessToken] = OrderedDict()

    # ── audience ──

    def validate_audience(self, resource: str | None) -> str | None:
        """Normalize + validate an RFC 8707 resource. None/empty defaults to
        the canonical MCP URI; outside the two-value set → None (reject)."""
        if not resource:
            return self.canonical_resource
        candidate = resource.rstrip("/")
        if candidate in self.accepted_audiences:
            return candidate
        return None

    # ── client registrations (RFC 7591, persisted) ──

    def register_client(
        self,
        redirect_uris: list[str],
        *,
        client_name: str | None = None,
        token_endpoint_auth_method: str = "none",
        client_secret: str | None = None,
    ) -> dict[str, Any]:
        """Persist a client registration; returns the stored record.
        A confidential client (``client_secret_post`` / ``client_secret_basic``)
        stores only the sha256 of ``client_secret`` — the plaintext is never
        persisted or logged, and public records never gain the hash field
        (GH-222). Enforces the registration cap with LRU eviction (a flood of junk DCRs
        can never displace an admin-approved client or a live connector)."""
        self._evict_clients_if_needed()
        client_id = secrets.token_urlsafe(16)
        record: dict[str, Any] = {
            "client_id": client_id,
            "client_name": client_name,
            "redirect_uris": list(redirect_uris),
            "token_endpoint_auth_method": token_endpoint_auth_method,
            "consented": False,
            "created_at": _now(),
        }
        if token_endpoint_auth_method != "none":
            if not client_secret:
                raise ValueError("confidential client requires a secret")
            record["client_secret_hash"] = _hash(client_secret)
        self._store.set(NS_OAUTH_CLIENTS, client_id, json.dumps(record))
        logger.info("oauth client registered client_id=%s...", client_id[:8])
        return record

    def is_static_client(self, client_id: str) -> bool:
        return client_id in self._static_clients

    def get_client(self, client_id: str) -> dict[str, Any] | None:
        static = self._static_clients.get(client_id)
        if static is not None:
            return dict(static)
        raw = self._store.get(NS_OAUTH_CLIENTS, client_id)
        if raw is None:
            return None
        try:
            record = json.loads(raw)
        except json.JSONDecodeError:
            return None
        return record if isinstance(record, dict) else None

    def client_auth_method(self, client_id: str) -> str | None:
        """Registered auth method of a stored client; None if unknown or the
        record is malformed (callers fail closed on None)."""
        record = self.get_client(client_id)
        if record is None:
            return None
        if "token_endpoint_auth_method" not in record:
            return "none"  # pre-GH-222 records are public clients
        method = record.get("token_endpoint_auth_method")
        return method if method in ("none", "client_secret_post", "client_secret_basic") else None

    def verify_client_secret(self, client_id: str, secret: str) -> bool:
        """Constant-time check of ``secret`` against the stored hash."""
        record = self.get_client(client_id)
        stored = record.get("client_secret_hash") if record else None
        if not isinstance(stored, str):
            return False
        return hmac.compare_digest(_hash(secret), stored)

    def mark_consented(self, client_id: str) -> None:
        """ADMIN approval only (admin-key consent POST, provision-org CLI).

        Sets ``consented`` — the bit the one-time-consent shortcut trusts as
        "an admin approved this client". Never call this from a path a
        non-admin can drive; IdP user consent uses :meth:`mark_user_consented`.
        """
        if client_id in self._static_clients:
            return
        record = self.get_client(client_id)
        if record is not None and not record.get("consented"):
            record["consented"] = True
            self._store.set(NS_OAUTH_CLIENTS, client_id, json.dumps(record))

    def mark_user_consented(self, client_id: str) -> None:
        """A signed-in IdP user allowed this client (GH-152).

        Deliberately a separate field from ``consented``: any directory user
        can drive this, so it must never be promoted to admin approval if the
        operator later switches sign-in off with one-time consent on.
        """
        if client_id in self._static_clients:
            return
        record = self.get_client(client_id)
        if record is not None and not record.get("user_consented_at"):
            record["user_consented_at"] = _now()
            self._store.set(NS_OAUTH_CLIENTS, client_id, json.dumps(record))

    def _evict_clients_if_needed(self) -> None:
        """Make room for one more registration.

        Never evicted: admin-approved clients (``consented``) — a scarce,
        admin-only mark, so they cannot fill the table from outside; this is
        also every client approved before IdP sign-in existed, so an upgrade
        never creates victims. Protected while live: user-consented clients
        with an unexpired refresh family. Everything else (never-approved, or
        user-consented with no live family) is evictable, oldest first. The
        rule is the same whatever ``oauth_idp`` is set to, so a mode switch
        never changes which clients survive.
        """
        client_ids = self._store.list_fields(NS_OAUTH_CLIENTS)
        if len(client_ids) < MAX_CLIENTS:
            return
        evictable: list[tuple[float, str]] = []
        live: set[str] | None = None
        for cid in client_ids:
            record = self.get_client(cid)
            if record is None:
                # Corrupt row — unusable, treat as evictable immediately.
                evictable.append((0.0, cid))
                continue
            if record.get("consented"):
                continue
            if record.get("user_consented_at"):
                if live is None:
                    live = self._clients_with_live_refresh()
                if cid in live:
                    continue
            evictable.append((_as_time(record.get("created_at")) or 0.0, cid))
        if not evictable:
            # Every registered client is admin-approved or a live
            # user-consented connector — refuse rather than evict one.
            raise AgentError(
                ErrorCategory.RATE_LIMITED, "client registration capacity reached"
            )
        evictable.sort()
        overflow = len(client_ids) - MAX_CLIENTS + 1
        for _, cid in evictable[:overflow]:
            self._store.delete(NS_OAUTH_CLIENTS, cid)
            logger.info("oauth client evicted (unused) client_id=%s...", cid[:8])

    def _clients_with_live_refresh(self) -> set[str]:
        now = _now()
        live: set[str] = set()
        for token_hash in self._store.list_fields(NS_OAUTH_REFRESH):
            record = self._get_refresh(token_hash)
            if record is None:
                continue
            expiry = _as_time(record.get("expires_at"))
            if expiry is not None and expiry > now:
                live.add(str(record.get("client_id") or ""))
        return live

    # ── authorization codes (memory-only, single-use) ──

    def mint_code(
        self,
        *,
        client_id: str,
        redirect_uri: str,
        code_challenge: str,
        scope: str,
        audience: str,
        user: str | None = None,
        label: str | None = None,
        roles: frozenset[str] | None = None,
        groups: frozenset[str] | None = None,
    ) -> str:
        code = secrets.token_urlsafe(32)
        self._codes[_hash(code)] = _AuthCode(
            client_id=client_id,
            redirect_uri=redirect_uri,
            code_challenge=code_challenge,
            scope=scope,
            audience=audience,
            expires_at=_now() + CODE_TTL_SECONDS,
            user=user,
            label=label,
            roles=roles,
            groups=groups,
        )
        while len(self._codes) > _MAX_CODES:
            self._codes.popitem(last=False)
        return code

    def consume_code(
        self,
        code: str,
        *,
        client_id: str,
        redirect_uri: str,
        code_verifier: str,
    ) -> dict[str, Any] | None:
        """Single-use redemption: the code is popped FIRST, so any failure
        (binding mismatch, PKCE) burns it — replay after a failed attempt is
        impossible (OAuth 2.1 single-use guarantee). Returns the code's bound
        metadata on success, None on any failure (route maps to invalid_grant
        without disclosing why)."""
        record = self._codes.pop(_hash(code), None)
        if record is None:
            return None
        if record.expires_at <= _now():
            return None
        if record.client_id != client_id or record.redirect_uri != redirect_uri:
            return None
        if not verify_pkce_s256(code_verifier, record.code_challenge):
            return None
        return {
            "client_id": record.client_id,
            "scope": record.scope,
            "audience": record.audience,
            "user": record.user,
            "label": record.label,
            "roles": record.roles,
            "groups": record.groups,
        }

    # ── access tokens (memory-only) + refresh tokens (persisted) ──

    def mint_token_pair(
        self,
        *,
        client_id: str,
        scope: str,
        audience: str,
        label: str | None = None,
        family_id: str | None = None,
        user: str | None = None,
        family_expires_at: float | None = None,
        lineage: dict[str, Any] | None = None,
        now: float | None = None,
        roles: frozenset[str] | None = None,
        groups: frozenset[str] | None = None,
        refresh: bool = True,
    ) -> dict[str, Any]:
        """Mint an access+refresh pair sharing one rotation family. The
        audience travels from the code metadata into both tokens and survives
        every subsequent rotation (§5.5). ``refresh=False`` mints the access
        token only: no refresh record is written and the result has no
        ``refresh_token`` key (assertion grant, GH-294)."""
        family = family_id or secrets.token_urlsafe(16)
        if now is None:
            now = _now()
        # GH-288: bound the persisted row whatever the caller passes (fail closed).
        roles = None if roles is None else stored_claim_set(roles)
        groups = None if groups is None else stored_claim_set(groups)
        if family_expires_at is None and family_id is None and self._session_ttl is not None:
            family_expires_at = now + self._session_ttl
        access_ttl: float = self._access_ttl
        refresh_ttl: float = REFRESH_TTL_SECONDS
        if family_expires_at is not None:
            remaining = max(family_expires_at - now, 0.0)
            if remaining < 1.0:
                raise ValueError("token family has no usable lifetime left")
            access_ttl = min(access_ttl, remaining)
            refresh_ttl = min(refresh_ttl, remaining)

        pair_id = secrets.token_urlsafe(8)
        access = secrets.token_urlsafe(32)
        self._prune_access()
        self._access[_hash(access)] = _AccessToken(
            client_id=client_id,
            scope=scope,
            audience=audience,
            family_id=family,
            label=label,
            expires_at=now + access_ttl,
            user=user,
            pair_id=pair_id,
            roles=roles,
            groups=groups,
            issued_at=now,
        )
        while len(self._access) > _MAX_ACCESS_TOKENS:
            self._access.popitem(last=False)

        if not refresh:
            return {"access_token": access, "expires_in": int(access_ttl), "scope": scope}

        refresh_token = secrets.token_urlsafe(32)
        refresh_record: dict[str, Any] = {
            "client_id": client_id,
            "scope": scope,
            "audience": audience,
            "family_id": family,
            "label": label,
            "rotated": False,
            "created_at": now,
            "expires_at": now + refresh_ttl,
        }
        if lineage:
            refresh_record["pair_id"] = pair_id
            refresh_record.update(lineage)
        if user is not None:
            refresh_record["user"] = user
        if roles is not None:
            refresh_record["roles"] = sorted(roles)
        if groups is not None:
            refresh_record["groups"] = sorted(groups)
        if family_expires_at is not None:
            refresh_record["family_expires_at"] = family_expires_at
        self._store.set(NS_OAUTH_REFRESH, _hash(refresh_token), json.dumps(refresh_record))
        return {
            "access_token": access,
            "refresh_token": refresh_token,
            "expires_in": int(access_ttl),
            "scope": scope,
        }

    def _get_refresh(self, token_hash: str) -> dict[str, Any] | None:
        raw = self._store.get(NS_OAUTH_REFRESH, token_hash)
        if raw is None:
            return None
        return _decode_refresh(raw)

    def rotate_refresh(self, refresh_token: str, *, client_id: str) -> dict[str, Any] | None:
        """Single-use rotation with a short reuse grace window (GH-282, ruling
        https://github.com/wailuen/a2a-sdk/issues/282#issuecomment-7232997319).

        The presented token is tombstoned (``rotated: true``, retained until
        expiry for reuse detection); a new pair is minted in the same family.
        A repeat of a rotated token by the SAME client inside
        ``refresh_reuse_window_seconds`` (family unexpired, user requirement
        met, fewer than ``MAX_PAIRS_PER_REFRESH`` pairs minted from it) mints a
        FRESH sibling pair in the same family: the first pair is never replayed
        and no token is stored readable. A later repeat, a fourth pair, or
        window 0 revokes the whole family (RFC 6749 §10.4). Presenting a
        retired sibling, or redeeming a second sibling of one parent after the
        parent's window, revokes the family. After 24 hours an expired retired
        sibling is refused without a revoke; logged as retired_sibling_expired,
        or unknown if a bulk prune removed it first. The client_id
        check runs first, so another client presenting a rotated token is
        refused without revoking anything.
        Synchronous end-to-end, so concurrent redemptions cannot interleave."""
        token_hash = _hash(refresh_token)
        record = self._get_refresh(token_hash)
        if record is None:
            return self._refused("unknown", client_id)
        if record.get("client_id") != client_id:
            # Bound-client mismatch — a stolen token must not be redeemable
            # under a different client_id (pitchbook RT-OA-002, kept). Checked
            # before every other branch: refusing is all it does, so a
            # stranger cannot use a rotated token to revoke the real family.
            return self._refused("client_mismatch", client_id)
        now = _now()
        family_id = str(record.get("family_id") or "")
        raw_cap = record.get("family_expires_at")
        # An unreadable family cap cannot prove the family is live: treated as
        # expired (live row refused + family revoked, tombstone gets no grace).
        family_cap = None if raw_cap is None else _as_time(raw_cap)
        family_live = raw_cap is None or (family_cap is not None and family_cap - now >= 1.0)
        user_ok = not self._require_user or bool(record.get("user"))
        if record.get("rotated"):
            if record.get("stray"):
                expiry = _as_time(record.get("expires_at"))
                if expiry is None or expiry <= now:
                    # A retired sibling past its 24h marker lifetime is the
                    # same as a pruned row: unknown, refused, no revoke.
                    # Deciding here, not in the bulk prune, keeps the outcome
                    # the same whether or not another rotation pruned it first.
                    self._store.delete(NS_OAUTH_REFRESH, token_hash)
                    return self._refused("retired_sibling_expired", client_id)
            rotated_at = _as_time(record.get("rotated_at"))
            pairs = _as_count(record.get("grace_count"))
            group = record.get("group")
            # A tombstone without a group (rotated before v0.28, or an unused
            # sibling retired by the cleanup pass) never gets grace. Neither
            # does one whose rotation time or pair count cannot be read.
            reason = "reuse"
            if record.get("stray"):
                reason = "retired_sibling_presented"
            elif (
                isinstance(group, str)
                and rotated_at is not None
                and pairs is not None
                and self._refresh_reuse_window > 0
                and now - rotated_at <= self._refresh_reuse_window
            ):
                # A repeat inside the window is a benign race, so name why it
                # gets no pair. A family with under 1 s left is ending anyway:
                # revoked like the live-row branch below (RT-005).
                if not family_live:
                    reason = "family_expired"
                elif not user_ok:
                    reason = "no_user"
                elif pairs >= MAX_PAIRS_PER_REFRESH:
                    reason = "cap_exceeded"
                else:
                    label = self._label_for(record, client_id)
                    record["grace_count"] = pairs + 1
                    self._store.set(NS_OAUTH_REFRESH, token_hash, json.dumps(record))
                    logger.info(
                        "oauth refresh reuse in grace window client_id=%s...",
                        safe_error_text(client_id, max_len=8),
                    )
                    return self._mint_successor(
                        record, family_id, family_cap, label,
                        group=group, rotated_at=rotated_at, now=now,
                    )
            # Reuse outside the window or past the cap: someone holds a stale
            # copy. Kill the family so neither the thief nor the victim keeps
            # access.
            return self._revoked(reason, client_id, family_id)
        expiry = _as_time(record.get("expires_at"))
        if expiry is None or expiry <= now:
            self._store.delete(NS_OAUTH_REFRESH, token_hash)
            # A row clamped to family_expires_at that has passed is the family
            # ending, not the row aging out.
            clamped = expiry is not None and family_cap is not None and expiry >= family_cap
            return self._refused("family_cap" if clamped else "expired", client_id)
        if not family_live:
            self._store.delete(NS_OAUTH_REFRESH, token_hash)
            return self._revoked("family_expired", client_id, family_id)
        if not user_ok:
            self._store.delete(NS_OAUTH_REFRESH, token_hash)
            return self._revoked("no_user", client_id, family_id)

        rows = self._refresh_rows()
        # Malformed lineage on the presented row: the bulk pass above deleted
        # the stored copy, and the tombstone written below must survive the
        # next bulk pass to keep reuse detection, so drop the bad fields here.
        parent_group = record.get("parent_group")
        if "parent_group" in record and not isinstance(parent_group, str):
            record.pop("parent_group")
            record.pop("parent_rotated_at", None)
            parent_group = None
        if isinstance(parent_group, str):
            parent_rotated_at = _as_time(record.get("parent_rotated_at"))
            if parent_rotated_at is None:
                record.pop("parent_rotated_at", None)
            # An unreadable parent time gives no window, so the theft check
            # always runs (same as a tombstone with no grace).
            window_over = (
                parent_rotated_at is None
                or now > parent_rotated_at + self._refresh_reuse_window
            )
            if window_over and any(
                other_hash != token_hash
                and other.get("rotated")
                and not other.get("stray")
                and other.get("parent_group") == parent_group
                for other_hash, other in rows.items()
            ):
                # A second sibling of one parent redeemed after the parent's
                # window: a real client keeps one sibling, so two live chains
                # mean a copy exists somewhere else (RT-005).
                return self._revoked("second_sibling_after_window", client_id, family_id)

        # GH-277: label lookup happens before the tombstone write so a failing
        # lookup leaves the presented token usable.
        label = self._label_for(record, client_id)

        group = secrets.token_urlsafe(8)
        record["rotated"] = True
        record["rotated_at"] = now
        record["grace_count"] = 1
        record["group"] = group
        self._store.set(NS_OAUTH_REFRESH, token_hash, json.dumps(record))
        rows[token_hash] = record
        try:
            self._retire_unused_siblings(rows, now)
        except Exception as exc:
            # Cleanup is best-effort: the presented token is already
            # tombstoned, so failing here would burn it. The second-sibling
            # check above does not depend on this pass. Class name only, never
            # the message (it could carry row data).
            logger.warning("oauth refresh cleanup failed error=%s", type(exc).__name__)

        return self._mint_successor(
            record, family_id, family_cap, label, group=group, rotated_at=now, now=now
        )

    @staticmethod
    def _refused(reason: str, client_id: str) -> dict[str, Any] | None:
        OAuthTokenStore._log_refusal(reason, client_id, revoked=False)
        return None

    @staticmethod
    def _log_refusal(reason: str, client_id: str, *, revoked: bool) -> None:
        logger.warning(
            "oauth refresh refused reason=%s revoked=%s client_id=%s...",
            reason,
            "yes" if revoked else "no",
            safe_error_text(client_id, max_len=8),
        )

    def _revoked(self, reason: str, client_id: str, family_id: str) -> dict[str, Any] | None:
        if family_id:
            self.revoke_family(family_id)
        self._log_refusal(reason, client_id, revoked=bool(family_id))
        return None

    def _label_for(self, record: dict[str, Any], client_id: str) -> str | None:
        # GH-277: families minted before the fix carry the DCR client_name as
        # label; a client-chosen name is never a display label.
        client = self.get_client(client_id) or {}
        label = record.get("label")
        if label is not None and label == client.get("client_name"):
            return None
        return label if isinstance(label, str) else None

    def _mint_successor(
        self,
        tombstone: dict[str, Any],
        family_id: str,
        family_cap: float | None,
        label: str | None,
        *,
        group: str,
        rotated_at: float,
        now: float,
    ) -> dict[str, Any] | None:
        # No catch here (w072 RT-007): rotate_refresh's family check and the
        # mint's clamp share one `now` and the same >= 1 s test, so the mint
        # cannot raise "no usable lifetime left" on this path. Catching
        # ValueError broadly would turn an unrelated store error into a
        # family revoke (a sign-out); letting it surface keeps the GH-282
        # grace retry able to recover.
        return self._mint_successor_pair(
            tombstone, family_id, family_cap, label, group=group, rotated_at=rotated_at, now=now
        )

    def _mint_successor_pair(
        self,
        tombstone: dict[str, Any],
        family_id: str,
        family_cap: float | None,
        label: str | None,
        *,
        group: str,
        rotated_at: float,
        now: float,
    ) -> dict[str, Any]:
        return self.mint_token_pair(
            client_id=str(tombstone.get("client_id") or ""),
            scope=str(tombstone.get("scope") or ""),
            audience=str(tombstone.get("audience") or self.canonical_resource),
            label=label,
            family_id=family_id or None,
            user=tombstone.get("user"),
            roles=stored_claim_set(tombstone.get("roles")),
            groups=stored_claim_set(tombstone.get("groups")),
            family_expires_at=family_cap,
            lineage={"parent_group": group, "parent_rotated_at": rotated_at},
            now=now,
        )

    def _retire_unused_siblings(self, rows: dict[str, dict[str, Any]], now: float) -> None:
        """Retire never-redeemed siblings of any parent that already has a
        redeemed sibling, once that parent's grace window has passed (RT-002).
        Runs on every rotation over the rows the same pass already loaded, so
        it cannot be skipped and adds no scan. Inside the window siblings are
        kept: a parallel request of the same client may still redeem one.

        A retired row is not deleted: it becomes a group-less tombstone with
        no token-derived data, and its access tokens are dropped. Presenting
        it later revokes the family, which is how a copy held by someone else
        is caught (RT-005)."""
        used_groups = {
            r["parent_group"]
            for r in rows.values()
            if r.get("rotated")
            and not r.get("stray")
            and isinstance(r.get("parent_group"), str)
            and r["parent_group"]
        }
        if not used_groups:
            return
        for row_hash, row in rows.items():
            parent_group = row.get("parent_group")
            if (
                row.get("rotated")
                or not isinstance(parent_group, str)
                or parent_group not in used_groups
                or now - float(row.get("parent_rotated_at") or 0.0)
                <= self._refresh_reuse_window
            ):
                continue
            # Drop this sibling's access tokens BEFORE its row is saved, so a
            # store failure part-way through the pass can never leave a
            # retired row whose access token still verifies (RT-502).
            pair_id = row.get("pair_id")
            if pair_id:
                for access_hash in [
                    h for h, rec in self._access.items() if rec.pair_id == str(pair_id)
                ]:
                    self._access.pop(access_hash, None)
            row["rotated"] = True
            row["rotated_at"] = float(row.get("parent_rotated_at") or 0.0)
            row["stray"] = True
            row["expires_at"] = min(
                float(row.get("expires_at") or 0.0), now + RETIRED_ROW_TTL_SECONDS
            )
            row.pop("group", None)
            self._store.set(NS_OAUTH_REFRESH, row_hash, json.dumps(row))

    def revoke_family(self, family_id: str) -> None:
        """Drop every access + refresh token in a rotation family."""
        for token_hash, record in self._all_refresh_records():
            if record.get("family_id") == family_id:
                self._store.delete(NS_OAUTH_REFRESH, token_hash)
        for token_hash in [
            h for h, rec in self._access.items() if rec.family_id == family_id
        ]:
            self._access.pop(token_hash, None)

    # ── operator view / revocation by user (GH-163) ──

    def _user_records(self) -> list[tuple[str, dict[str, Any]]]:
        return [(h, r) for h, r in self._all_refresh_records() if r.get("user")]

    def _all_refresh_records(self) -> list[tuple[str, dict[str, Any]]]:
        out: list[tuple[str, dict[str, Any]]] = []
        for token_hash, raw in self._store.list_items(NS_OAUTH_REFRESH).items():
            record = _decode_refresh(raw)
            if record is not None:
                out.append((token_hash, record))
        return out

    def list_identities(self) -> list[dict[str, Any]]:
        """Per-user summaries of live refresh families, plus users holding only
        a live in-memory access token (assertion grant, GH-300). Carries no
        token values and no hashes.

        Stored times are read with ``_as_time`` (GH-302): a row whose own
        expiry or family cap is unreadable or past is not live and is skipped,
        and access tokens from a skipped row's family do not turn that user
        into an access-only row. A row with an unreadable ``created_at`` is
        still listed and does not set ``earliest_created``."""
        now = _now()
        users: dict[str, dict[str, Any]] = {}
        skipped_families: set[str] = set()
        for _, record in self._user_records():
            if record.get("rotated"):
                continue
            raw_cap = record.get("family_expires_at")
            expiry = _as_time(record.get("expires_at") if raw_cap is None else raw_cap)
            row_expiry = _as_time(record.get("expires_at"))
            if expiry is None or expiry <= now or row_expiry is None or row_expiry <= now:
                family_id = record.get("family_id")
                if family_id:
                    skipped_families.add(str(family_id))
                continue
            user = str(record["user"])
            row = users.setdefault(
                user,
                {
                    "user": user,
                    "client_ids": set(),
                    "families": set(),
                    "earliest_created": None,
                    "latest_expiry": 0.0,
                },
            )
            row["client_ids"].add(str(record.get("client_id") or ""))
            row["families"].add(str(record.get("family_id") or ""))
            created = _as_time(record.get("created_at"))
            if created is not None and (
                row["earliest_created"] is None or created < row["earliest_created"]
            ):
                row["earliest_created"] = created
            row["latest_expiry"] = max(row["latest_expiry"], expiry)
        refresh_users = set(users)
        access_users: dict[str, dict[str, Any]] = {}
        for rec in list(self._access.values()):
            if not rec.user or rec.user in refresh_users or rec.expires_at <= now:
                continue
            if rec.family_id and rec.family_id in skipped_families:
                continue
            arow = access_users.setdefault(
                rec.user,
                {
                    "user": rec.user,
                    "client_ids": set(),
                    "earliest_created": rec.issued_at,
                    "latest_expiry": 0.0,
                },
            )
            arow["client_ids"].add(rec.client_id)
            arow["earliest_created"] = min(arow["earliest_created"], rec.issued_at)
            arow["latest_expiry"] = max(arow["latest_expiry"], rec.expires_at)
        out: dict[str, dict[str, Any]] = {}
        for user, row in users.items():
            out[user] = {
                "user": user,
                "client_ids": sorted(row["client_ids"]),
                "families": len(row["families"]),
                "access_only": False,
                "earliest_created": row["earliest_created"],
                "latest_expiry": row["latest_expiry"],
            }
        for user, arow in access_users.items():
            out[user] = {
                "user": user,
                "client_ids": sorted(arow["client_ids"]),
                "families": 0,
                "access_only": True,
                "earliest_created": arow["earliest_created"],
                "latest_expiry": arow["latest_expiry"],
            }
        return [out[u] for u in sorted(out)]

    def revoke_user(self, user: str) -> int:
        """Revoke every refresh family for ``user``; returns the family count.
        See ``revoke_user_counts``."""
        return self.revoke_user_counts(user)[0]

    def revoke_user_counts(self, user: str) -> tuple[int, int]:
        """Revoke every refresh family for ``user`` and drop their access
        tokens and unredeemed auth codes held by this process. Returns
        ``(families revoked, access tokens dropped)``.
        Access tokens live in memory per process (GH-162): other workers keep
        honouring theirs until they expire."""
        families: set[str] = set()
        dropped = {h for h, rec in self._access.items() if rec.user == user}
        for token_hash, record in self._user_records():
            if record.get("user") != user:
                continue
            self._store.delete(NS_OAUTH_REFRESH, token_hash)
            families.add(str(record.get("family_id") or ""))
        for family_id in families:
            if family_id:
                self.revoke_family(family_id)
        for token_hash in dropped:
            self._access.pop(token_hash, None)
        # Unredeemed auth codes would otherwise mint a fresh family after the
        # revoke (w047 RT-001).
        for code_hash in [h for h, rec in self._codes.items() if rec.user == user]:
            self._codes.pop(code_hash, None)
        return len(families), len(dropped)

    # ── verification (TokenVerifier protocol) ──

    def verify(self, token: str) -> Identity | None:
        """Resolve an access token to an oauth-kind identity, or None.
        Expiry and audience are both enforced — an out-of-set audience is a
        hard reject even though the mint path validates it (defense in depth,
        never log-and-allow). The check is set membership only: either of the
        two audiences is valid on every surface, and no surface is passed in
        on purpose (ADR-003 D2; GH-280 ruling
        https://github.com/wailuen/a2a-sdk/issues/280#issuecomment-7232996065).

        A successful check marks the token most recently used, so the cap
        evicts the least recently used token (GH-303, ruling
        https://github.com/wailuen/a2a-sdk/issues/303#issuecomment-7370224138).
        Call on the event-loop thread: the access map is not locked."""
        token_hash = _hash(token)
        record = self._access.get(token_hash)
        if record is None:
            return None
        if record.expires_at <= _now():
            self._access.pop(token_hash, None)
            return None
        if record.audience not in self.accepted_audiences:
            logger.warning("oauth access token rejected: audience outside accepted set")
            return None
        try:
            self._access.move_to_end(token_hash)
        except KeyError:
            return None
        return Identity(
            kind="oauth",
            subject=record.client_id,
            admin=False,
            label=record.label or f"oauth:{record.client_id[:8]}",
            user=record.user,
            roles=stored_claim_set(record.roles),
            groups=stored_claim_set(record.groups),
        )

    # ── revocation (RFC 7009) ──

    def revoke_by_value(self, token: str, *, caller: Identity) -> None:
        """Revoke an access or refresh token by value. oauth-kind and service-key callers may
        revoke only tokens minted to their own client_id; other api_key
        identities may revoke any. Silent no-op otherwise — RFC 7009 §2.2: the caller
        never learns whether the token existed or who owned it."""

        def _owned(owner_client_id: str, owner_user: str | None) -> bool:
            if caller.kind == "api_key" and not caller.service:
                return True
            return owner_client_id == caller.subject and owner_user == caller.user

        token_hash = _hash(token)

        access = self._access.get(token_hash)
        if access is not None:
            if _owned(access.client_id, access.user):
                self._access.pop(token_hash, None)
                logger.info("oauth access token revoked")
            return

        refresh = self._get_refresh(token_hash)
        if refresh is not None and _owned(
            str(refresh.get("client_id") or ""), refresh.get("user")
        ):
            # Revoking a refresh token kills its family (RFC 7009 §2.1 SHOULD:
            # related access tokens go with it).
            family_id = str(refresh.get("family_id") or "")
            self._store.delete(NS_OAUTH_REFRESH, token_hash)
            if family_id:
                self.revoke_family(family_id)
            logger.info("oauth refresh token + family revoked")

    def revoke_by_client_id(self, token: str, *, client_id: str) -> None:
        """RFC 7009 public-client revocation: verifies token ownership via
        client_id binding (no Bearer auth). Silent no-op on mismatch."""
        token_hash = _hash(token)
        access = self._access.get(token_hash)
        if access is not None:
            if access.client_id == client_id:
                self._access.pop(token_hash, None)
                logger.info("oauth access token revoked (client_id auth)")
            return
        refresh = self._get_refresh(token_hash)
        if refresh is not None and str(refresh.get("client_id") or "") == client_id:
            family_id = str(refresh.get("family_id") or "")
            self._store.delete(NS_OAUTH_REFRESH, token_hash)
            if family_id:
                self.revoke_family(family_id)
            logger.info("oauth refresh token + family revoked (client_id auth)")

    # ── housekeeping ──

    def _prune_access(self) -> None:
        now = _now()
        for token_hash in [h for h, rec in self._access.items() if rec.expires_at <= now]:
            self._access.pop(token_hash, None)

    def _refresh_rows(self) -> dict[str, dict[str, Any]]:
        """One bulk read of the refresh namespace. Called on rotation, O(n) over
        a usage-bounded namespace, one store call.

        Deleted on the way: expired rows (including rotation tombstones whose
        reuse-detection value has lapsed), rows that are not a JSON object,
        rows whose ``expires_at`` or ``parent_rotated_at`` is not a finite
        number, and rows whose ``parent_group`` is present but not a string
        (the retire pass looks it up in a set), so one bad row cannot break
        rotation for every user. A row the
        store cannot decrypt is NOT handled here: ``list_items`` raises for
        the whole namespace (deferred, workspace/todos/deferred/
        w072-group-G1-medium-low.md)."""
        now = _now()
        rows: dict[str, dict[str, Any]] = {}
        for token_hash, raw in self._store.list_items(NS_OAUTH_REFRESH).items():
            record = _decode_refresh(raw)
            expiry = _as_time(record.get("expires_at")) if record is not None else None
            if (
                record is None
                or expiry is None
                or expiry <= now
                or (
                    "parent_rotated_at" in record
                    and _as_time(record["parent_rotated_at"]) is None
                )
                or ("parent_group" in record and not isinstance(record["parent_group"], str))
            ):
                self._store.delete(NS_OAUTH_REFRESH, token_hash)
                continue
            rows[token_hash] = record
        return rows
