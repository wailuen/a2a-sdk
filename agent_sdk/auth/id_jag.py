"""ID-JAG assertion verifier for the ``jwt-bearer`` grant (GH-294, ADR-003 addendum).

Claude.ai auto-connect (Enterprise Managed Auth) posts an ID-JAG assertion
(``typ`` ``oauth-id-jag+jwt``) to ``/oauth/token``. This module verifies it:
issuer pinned by exact string, keys from the discovered ``jwks_uri`` only,
ES256 / RS256 only, single-use ``jti``, email admission by exact domain.

Discovery and key fetches go through the shared hardened fetch in
``agent_sdk.auth.oidc`` (no parallel client here, SI-1). Every failure is an
``IdJagDenied`` carrying a failure class; no claim value, assertion or
upstream text reaches a message or log line (SI-2). ``jwt`` is imported lazily
through ``oidc._import_jwt`` so the ``[oauth-assertion]`` extra stays optional.

Rulings: the grant and verifier order,
https://github.com/wailuen/a2a-sdk/issues/294#issuecomment-7273986382;
email_verified for non-Claude issuers,
https://github.com/wailuen/a2a-sdk/issues/294#issuecomment-7294987897.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

import httpx

from agent_sdk.auth.oidc import (
    IdpDenied,
    IdpUnavailable,
    JwksCache,
    _Cached,
    _host_of,
    _import_jwt,
    _now,
    fetch_json,
    refresh_cached,
)
from agent_sdk.common.bounded_store import BoundedStore
from agent_sdk.common.redact import sanitize_text

__all__ = [
    "ASSERTION_TYP",
    "CLAUDE_ISSUER_PREFIX",
    "IdJagDenied",
    "IdJagIdentity",
    "IdJagVerifier",
    "JtiReplayStore",
    "email_domain_allowed",
    "is_claude_issuer",
]

ASSERTION_TYP = "oauth-id-jag+jwt"
CLAUDE_ISSUER_PREFIX = "https://identity.anthropic.com/"
_ANTHROPIC_SUFFIX = ".anthropic.com"
_ALGS = ("ES256", "RS256")
_LEEWAY_SECONDS = 60
_CACHE_TTL = 3600.0
_MAX_ASSERTION_LEN = 8 * 1024
_MAX_JTI_LEN = 256
_MAX_EMAIL_LEN = 254
_LABEL_MAX_LEN = 128
_MAX_JTI_ENTRIES = 10_000


class IdJagDenied(Exception):
    """The assertion was refused. ``reason`` is a failure class, never a value."""

    def __init__(self, reason: str) -> None:
        super().__init__("assertion refused")
        self.reason = reason


@dataclass(frozen=True)
class IdJagIdentity:
    user: str
    label: str | None


def is_claude_issuer(issuer: str) -> bool:
    return issuer.startswith(CLAUDE_ISSUER_PREFIX)


def email_domain_allowed(email: str, domains: Iterable[str]) -> bool:
    """Exact, case-insensitive membership of the part after the last ``@``.
    No suffix or subdomain match; an email with no ``@`` has no domain."""
    _, sep, domain = email.rpartition("@")
    if not sep or not domain:
        return False
    return domain.lower() in {d.lower() for d in domains}


def _has_control_char(value: str) -> bool:
    return any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in value)


def _anthropic_host(url: str) -> bool:
    """True for an https URL on ``<label>.anthropic.com`` (dot-boundary suffix on
    the parsed lowercase hostname; the bare apex, userinfo and ports are refused)."""
    try:
        parts = urlsplit(url)
        host = parts.hostname
        port = parts.port
    except ValueError:
        return False
    if parts.scheme != "https" or parts.username or parts.password or not host:
        return False
    if port not in (None, 443):
        return False
    return host.endswith(_ANTHROPIC_SUFFIX) and len(host) > len(_ANTHROPIC_SUFFIX) and not host.startswith(".")


class JtiReplayStore:
    """Single-use ``(issuer, jti)`` memory on ``BoundedStore`` with the
    ``refuse`` policy: when full it never evicts a live jti (C-148)."""

    def __init__(
        self, max_entries: int = _MAX_JTI_ENTRIES, clock: Callable[[], float] = time.time
    ) -> None:
        self._store = BoundedStore(max_entries, full_policy="refuse", clock=clock)

    @staticmethod
    def _key(issuer: str, jti: str) -> str:
        return f"{issuer}#{jti}"

    def seen(self, issuer: str, jti: str) -> bool:
        return self._store.contains(self._key(issuer, jti))

    def add(self, issuer: str, jti: str, ttl_seconds: float) -> bool:
        return self._store.add(self._key(issuer, jti), ttl_seconds)


@dataclass
class _IssuerState:
    issuer: str
    discovery: _Cached | None = None
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    keys: JwksCache | None = None


class IdJagVerifier:
    def __init__(
        self,
        issuers: Iterable[str],
        email_domains: Iterable[str],
        *,
        allow_all_email_domains: bool = False,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._transport = transport
        self._email_domains = frozenset(d.strip().lower() for d in email_domains if d.strip())
        self._allow_all = allow_all_email_domains
        self._jti = JtiReplayStore()
        self._issuers: dict[str, _IssuerState] = {}
        for iss in issuers:
            state = _IssuerState(iss)
            state.keys = JwksCache(
                self._uri_provider(state), lambda: self._transport
            )
            self._issuers[iss] = state

    def _uri_provider(self, state: _IssuerState) -> Callable[[], Awaitable[str]]:
        async def provide() -> str:
            return await self._jwks_uri(state)

        return provide

    def _key_host_ok(self, issuer: str, jwks_uri: str) -> bool:
        host = _host_of(jwks_uri)
        if host is not None and host == _host_of(issuer):
            return True
        return is_claude_issuer(issuer) and _anthropic_host(jwks_uri)

    async def _fetch_discovery(self, state: _IssuerState) -> str:
        iss = state.issuer
        doc = await fetch_json(
            f"{iss.rstrip('/')}/.well-known/openid-configuration", transport=self._transport
        )
        jwks_uri = doc.get("jwks_uri")
        if (
            doc.get("issuer") != iss
            or not isinstance(jwks_uri, str)
            or not self._key_host_ok(iss, jwks_uri)
        ):
            raise IdpUnavailable()
        return jwks_uri

    async def _jwks_uri(self, state: _IssuerState) -> str:
        async with state.lock:
            cached = state.discovery
            if cached is None or _now() - cached.fetched_at >= _CACHE_TTL:
                cached = state.discovery = await refresh_cached(
                    cached, lambda: self._fetch_discovery(state), "discovery"
                )
            return str(cached.value)

    async def verify(self, assertion: str, *, audience: str, client_id: str) -> IdJagIdentity:
        """Return the caller identity or raise ``IdJagDenied(reason)``."""
        jwt = _import_jwt()
        if not isinstance(assertion, str) or not assertion or len(assertion) > _MAX_ASSERTION_LEN:
            raise IdJagDenied("malformed")
        try:
            header = jwt.get_unverified_header(assertion)
            unverified = jwt.decode(
                assertion, options={"verify_signature": False}, algorithms=list(_ALGS)
            )
        except Exception:
            raise IdJagDenied("malformed") from None
        iss = unverified.get("iss")
        state = self._issuers.get(iss) if isinstance(iss, str) else None
        if state is None or state.keys is None:
            raise IdJagDenied("bad_iss")
        assert isinstance(iss, str)

        alg = header.get("alg")
        if alg not in _ALGS:
            raise IdJagDenied("bad_alg")
        if header.get("typ") != ASSERTION_TYP:
            raise IdJagDenied("bad_typ")
        kid = header.get("kid")
        if not isinstance(kid, str) or not kid:
            raise IdJagDenied("unknown_kid")

        try:
            key = await state.keys.key_for(kid)
        except IdpDenied as exc:
            raise IdJagDenied(exc.reason_code) from None
        except IdpUnavailable:
            raise IdJagDenied("key_fetch_failed") from None

        try:
            claims = jwt.decode(
                assertion,
                key,
                algorithms=[alg],
                issuer=iss,
                leeway=_LEEWAY_SECONDS,
                options={
                    "require": ["exp", "iat", "iss", "aud"],
                    "verify_aud": False,
                    "verify_sub": False,
                    "verify_jti": False,
                },
            )
        except jwt.ExpiredSignatureError:
            raise IdJagDenied("expired") from None
        except jwt.ImmatureSignatureError:
            raise IdJagDenied("not_yet_valid") from None
        except jwt.MissingRequiredClaimError:
            raise IdJagDenied("missing_claim") from None
        except jwt.InvalidSignatureError:
            raise IdJagDenied("bad_signature") from None
        except jwt.InvalidIssuerError:
            raise IdJagDenied("bad_iss") from None
        except (jwt.PyJWTError, TypeError, ValueError):
            raise IdJagDenied("invalid_token") from None

        now = time.time()
        iat, exp = claims.get("iat"), claims.get("exp")
        if isinstance(iat, bool) or not isinstance(iat, (int, float)):
            raise IdJagDenied("invalid_token")
        if iat > now + _LEEWAY_SECONDS:
            raise IdJagDenied("not_yet_valid")
        if isinstance(exp, bool) or not isinstance(exp, (int, float)):
            raise IdJagDenied("invalid_token")

        aud = claims.get("aud")
        if isinstance(aud, list) and len(aud) == 1:
            aud = aud[0]
        if not isinstance(aud, str) or aud != audience:
            raise IdJagDenied("bad_aud")

        claim_client = claims.get("client_id")
        if not isinstance(claim_client, str) or claim_client != client_id:
            raise IdJagDenied("bad_client")

        sub = claims.get("sub")
        if not isinstance(sub, str) or not sub:
            raise IdJagDenied("bad_sub")
        jti = claims.get("jti")
        if not isinstance(jti, str) or not jti or len(jti) > _MAX_JTI_LEN:
            raise IdJagDenied("bad_jti")

        identity = self._identity(iss, sub, claims)

        if self._jti.seen(iss, jti):
            raise IdJagDenied("replay")
        if not self._jti.add(iss, jti, max(exp + _LEEWAY_SECONDS - now, 1.0)):
            raise IdJagDenied("store_full")
        return identity

    def _identity(self, iss: str, sub: str, claims: dict[str, Any]) -> IdJagIdentity:
        claude = is_claude_issuer(iss)
        email = claims.get("email")
        valid_email: str | None = None
        needs_email = claude or not self._allow_all
        if email is None:
            if needs_email:
                raise IdJagDenied("email_missing")
        elif (
            not isinstance(email, str)
            or not email
            or len(email) > _MAX_EMAIL_LEN
            or _has_control_char(email)
        ):
            if needs_email:
                raise IdJagDenied("email_invalid")
        else:
            valid_email = email

        if not self._allow_all:
            assert valid_email is not None
            if not claude and claims.get("email_verified") is not True:
                raise IdJagDenied("email_unverified")
            if not email_domain_allowed(valid_email, self._email_domains):
                raise IdJagDenied("email_domain")

        label = sanitize_text(valid_email, max_len=_LABEL_MAX_LEN) if valid_email else None
        if claude:
            assert valid_email is not None
            return IdJagIdentity(f"claude:{valid_email.lower()}", label)
        return IdJagIdentity(f"{iss}#{sub}", label)
