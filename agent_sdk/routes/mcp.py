"""MCP 2025-06-18 Streamable HTTP routes (DESIGN.md §5.5, §5.6).

Three verbs at ``/mcp``:

- ``POST /mcp`` — JSON-RPC 2.0. Session id allocated on ``initialize`` and
  returned via ``Mcp-Session-Id``; a non-initialize POST bearing an
  unknown, foreign, tampered, denied or too-old session id → 404 (initialize itself is the recovery path).
  GH-293: the id is a sealed, HMAC-bound token (``_seal_session_id``), so an id
  the in-memory table no longer holds (restart, idle TTL, LRU) is revived for
  its owner only, for up to ``_SESSION_MAX_AGE_SECONDS`` (7 days); ids replaced
  at initialize or ended by DELETE are denied (bounded deny set, lost on
  restart). Every other unknown id is still 404. Rulings:
  https://github.com/wailuen/a2a-sdk/issues/293#issuecomment-7272368167
  (addendum https://github.com/wailuen/a2a-sdk/issues/293#issuecomment-7273524594)
  https://github.com/wailuen/a2a-sdk/issues/293#issuecomment-7279971155
  GH-201: sessions are per client, not per identity — initialize evicts only
  the caller-owned session it presents, an identity holds at most
  ``_max_sessions_per_identity()`` (LRU; default 200, configurable), and a session-less non-initialize POST
  is dispatched normally.
- ``GET /mcp`` — server→client SSE channel, held open with heartbeats.
  Returning 405 here breaks Claude.ai Desktop (pitchbook LRN-053) — never.
  Two outcomes per spec, three here: see the stream-admission deviation
  below.
- ``DELETE /mcp`` — session termination, idempotent, 204.

Legacy SSE pair (``GET /mcp/sse`` + ``POST /mcp/messages?session_id=``)
retained for older clients; same dispatch path. ``GET /mcp`` and
``GET /mcp/sse`` both hold an indefinite ``text/event-stream`` open and are
admitted against the SAME global + per-identity cap (RT-001/GH-143 —
``_get_streams()``), rejecting once at capacity rather than evicting, since
they consume the same single-process connection pool.

**Stream-admission deviation (RT-003, documented — DESIGN.md §5.5 and
docs/protocols.md carry the same ruling; the A2A/AG-UI half of the shared
rule lives in routes/a2a.py's ``_admit``).** ``harness/reference/
mcp-protocol.md`` §"GET (optional SSE)" specifies exactly TWO outcomes for
this verb — ``text/event-stream``, or **405** if no stream is offered. At
capacity we return a THIRD: ``429`` + ``Retry-After: 5``. Deliberate: the
server is single-process/single-worker by design (config.py,
template/Dockerfile ``--workers 1``), so an unbounded number of open
streams degrades the whole process for every tenant, and the spec offers no
in-band way to say "offered, but not right now". Scoped strictly to
load-shedding — never returned on a first connection under normal load.
``harness/reference/mcp-claude-platforms.md`` records a 429 on this path as
a known Claude.ai *"Couldn't connect"* failure mode (its P8 checklist), and
mcp_get is connection-critical per the LRN-053 note above, which is why the
per-identity default is sized in the low hundreds (an org-wide OAuth client
collapses an entire org onto one ``_identity_key()``) and is operator-
raisable via ``AGENT_SDK_MAX_MCP_STREAMS_PER_IDENTITY`` without a code
change. See ``_MAX_GET_STREAMS`` for the reject-over-evict rationale.

Methods: ``initialize`` (echo the client's protocolVersion when supported,
else our highest), ``ping``, ``tools/list`` (Tier 1 only — surface parity rule
§5.6; ``outputSchema`` only when the tool declares ``emits`` and the output-schema
setting is ``full``), ``tools/call``
(text block always + ``structuredContent`` only when the tool declares
``emits``; tool failures are ``isError: true`` results, NEVER JSON-RPC errors).
A Tier-1 tool that returns/yields no terminal value (``None``) is NOT a
failure — regardless of whether it declares ``emits``, it folds to
``isError: false`` with an empty text block and no ``structuredContent``,
matching agent/loop.py's ``fold_result_content(None)`` fold on the A2A/AG-UI
surfaces exactly (§5.6 parity rule extends to result verdicts, not just tool
visibility) (RT-001/RT-002).
``prompts/list`` and ``prompts/get`` exist only under ``Agent(mcp_skills="prompts")``
(one user message = the skill body; unknown or excluded name → -32602;
otherwise -32601). Under ``mcp_skills="tool"`` a read-only ``load_skill`` tool
is listed (annotations ``readOnlyHint`` true, ``openWorldHint`` false; catalog cut at whole entries
within 2048 chars, ending ``…and N more``) and served only while the catalog is
non-empty; bad arguments get the registry's GH-196 argument-error shape.
``tools/list`` and ``prompts/list`` share one cursor path: an undecodable or
negative cursor → -32602 ``invalid cursor`` (GH-236). With
``AGENT_SDK_MCP_SCHEMA_MODE=strict`` ``tools/list`` schemas are flattened
(``common/schema.py``).
``resources/list``, ``resources/read`` and ``resources/templates/list`` exist
only when a Tier 1 tool declares an MCP Apps page (``ui=UiResource(...)``,
GH-285); otherwise -32601. ``initialize`` then advertises
``resources: {listChanged: false}`` (no ``subscribe``), and ``tools/list``
entries for those tools carry ``_meta`` with the page URI. ``resources/list``
shares the cursor path above; ``resources/read`` is an exact-string lookup
(miss → -32002 ``resource not found``, never echoing the URI).
``notifications/*`` → 202 empty, never answered (``notifications/cancelled``
additionally ends a waiting SSE-mode ``tools/call``, GH-224). Per spec §10 the client
MUST send ``MCP-Protocol-Version`` on every non-``initialize`` request, and
the server MUST 400 a present-but-unrecognized version — both hold on every
path below. Only the ABSENT-header case is a spec SHOULD (assume
2025-03-26 for pre-header clients), and handling of that case is where the
paths diverge: Streamable HTTP (``POST /mcp``) follows the SHOULD (GH-200,
reversing GH-77's absent→400): absent → dispatched; the response header
carries the version the session negotiated at initialize, else 2025-03-26
(``_dispatch`` itself is version-agnostic); present-but-unrecognized →
400 (§10 MUST);
``GET``/``DELETE /mcp`` — absent → allowed (no negotiation context to
validate against), present-but-unrecognized → 400 (GH-111, mirrors the POST
check); Legacy SSE (``POST /mcp/messages``) — absent → allowed, assume
2025-03-26 per the §10 SHOULD-assume carve-out for pre-header clients — but
that "assume" is a rationale only: ``_dispatch()`` is version-agnostic, so no
version value is threaded or materialized (admission ≡ treat-as-pre-header),
present-but-unrecognized → 400 (§10 MUST).

Auth: ``Depends(require_identity)`` — api_key and oauth kinds both accepted;
401s carry the PRM-pointing ``WWW-Authenticate`` via auth/middleware. OAuth
audience enforcement lives inside ``OAuthTokenStore.verify`` (two-value set,
hard reject), so the resolved identity here is already audience-checked.

POST responses use JSON mode (``application/json``) — permitted by the
Streamable HTTP spec for single responses even when the client's Accept
prefers ``text/event-stream`` — with ONE exception, GH-224 (ruling
https://github.com/wailuen/a2a-sdk/issues/224#issuecomment-6556270463): SSE
answer mode. A ``tools/call`` is answered as a ``text/event-stream`` only when
the session's ``initialize`` declared ``capabilities.elicitation``, the
negotiated version is 2025-06-18 or newer, and ``Accept`` includes
``text/event-stream``; the stream carries at most one ``elicitation/create``
request, then exactly one response for the call id (``_open_answer_stream``).
Legacy SSE (``/mcp/sse`` + ``/mcp/messages``) is unchanged and keeps uuid ids. These streams are
admitted against their own budget (``_answer_streams()``), not the GET budget
above, and a full budget answers in JSON mode, never 429. A POSTed JSON-RPC
response whose id, session and identity match a pending ``elicitation/create``
resolves it; ``notifications/cancelled`` for a waiting call's id ends that call.
"""

from __future__ import annotations

import asyncio
import base64
import functools
import hashlib
import hmac
import json
import logging
import re
import secrets
import time
import uuid
from collections import OrderedDict
from dataclasses import dataclass
from typing import Any, AsyncIterator, Iterator

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, ValidationError
from pydantic_core import to_jsonable_python
from starlette.background import BackgroundTask

from ..auth.context import bind_identity, current_identity, unbind_identity
from ..auth.identity import Identity
from ..agent.ui_resource import UI_MIME_TYPE, ui_meta
from ..auth.middleware import require_identity
from ..common.body import BodyTooLarge, is_json_content_type, read_capped_body
from ..common.bounded_store import BoundedStore
from ..common.admission import (
    SlotTable,
    StreamSlot,
    count_for_owner,
    identity_key,
    prune_finished,
    resolve_per_identity_limit,
    slot_table,
)
from ..common.json_strict import (
    NESTING_TOO_DEEP_MESSAGE,
    NestingTooDeep,
    dumps_strict,
    loads_strict,
)
from ..common.origin import guard_origin
from ..common.schema import flatten_schema, strip_schema_titles
from ..agent.reuse import Reusable, peel_tool_result
from ..common.redact import (
    TITLE_TEXT_MAX_LEN,
    find_secret_field,
    frame_locations,
    safe_line_text,
    sanitize_text,
)
from ..common import sse as sse_mod
from ..common.sse import HEARTBEAT, SSE_HEADERS, sse_data
from ..common.text import cap_whole_entries
from ..agent.loop import LOAD_SKILL_TOOL, ToolInterrupt, resolve_tool_timeout, safe_validation_message
from ..agent.registry import (
    TOOL_ACCESS_REFUSAL,
    ToolAccessDenied,
    ToolInputValidationError,
    _unknown_argument_error,
    enforce_tool_access,
    match_emits_type,
)
from ..credentials import forwarding
from ..models.content_types import ContentModel, MarketBriefing
from ..models.errors import AgentError
from .mcp_elicitation import (
    CallState,
    ElicitationCancelled,
    ElicitationDisconnected,
    PendingTable,
    convert_schema,
    validate_content,
)

MCP_INTERRUPT_SUFFIX = "This action needs user input that this connection cannot collect."
_MCP_INTERRUPT_FALLBACK = "tool requires interactive confirmation, unsupported over MCP."
# GH-224: one fixed isError text per elicitation outcome; user input is never echoed.
MCP_ELICIT_DECLINED = "The user declined the request."
MCP_ELICIT_CANCELLED = "The request was cancelled before the user answered."
MCP_ELICIT_NO_ANSWER = "No answer was received from the user in time."
MCP_ELICIT_INVALID = "The user's answer did not match the requested form."
MCP_ELICIT_ERROR = "The client could not collect the user's answer."
# No resume_handler on an `emits` tool: the tool declares emits, so its result
# must carry typed structuredContent in both output-schema modes; a success
# without it would break MCP structured output, and user-typed content must
# never become typed output.
MCP_ELICIT_NO_HANDLER_EMITS = "The user's answer cannot be returned for this tool."
MCP_ELICIT_TOO_LARGE = "The user's answer was too large to return."
_ELICITATION_MIN_VERSION = "2025-06-18"
_ELICITATION_FORM_MODE_VERSION = "2025-11-25"
_ELICIT_CONTENT_MAX_CHARS = 8192

# GH-291: ``ToolResult.page_data`` rides the tools/call result as this ``_meta``
# key. The limit counts the serialized ``content`` + ``structuredContent`` +
# ``_meta`` of a result that carries page data. The texts are fixed (SI-2).
PAGE_DATA_META_KEY = "io.a2a-sdk/page"
PAGE_DATA_MAX_CHARS = 150_000
_PAGE_DATA_TOO_LARGE = "tool output too large"
_PAGE_DATA_REFUSED = "tool output refused"
_PAGE_DATA_UNAVAILABLE = "tool output unavailable"
_NOT_SERIALIZABLE = "tool output not serializable"

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/mcp", tags=["mcp"])

# Newest first; initialize echoes the client's version when it appears here.
SUPPORTED_PROTOCOL_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26")
# RTGA-004: guard the ordering invariant — the index comparison for
# _TITLE_MIN_VERSION gating only works when the tuple is newest-first.
assert SUPPORTED_PROTOCOL_VERSIONS == tuple(
    sorted(SUPPORTED_PROTOCOL_VERSIONS, reverse=True)
), "SUPPORTED_PROTOCOL_VERSIONS must be newest-first (newest at index 0)"

# Spec introduced serverInfo.title in 2025-06-18 (mcp-protocol.md §2), but
# GH-43 observed Claude.ai rejecting the handshake when title was present
# under a 2025-06-18-negotiated session. We conservatively gate at 2025-11-25
# until that can be re-tested live. Omitting an optional field is spec-valid.
# REVIEWS.md Round 4 documents this as a deferred spec-annotation finding.
_TITLE_MIN_VERSION = "2025-11-25"
_PROTOCOL_VERSION_HEADER = "MCP-Protocol-Version"
# Sentinel returned by _negotiated_version when the MCP-Protocol-Version header
# is absent.  Distinct from None (unrecognized version).  GH-200: on Streamable
# HTTP an absent header is NOT an error — mcp_post uses the session's version
# negotiated at initialize, else 2025-03-26 (reverses GH-77's absent→400).
_HEADER_ABSENT = object()
_SESSION_ID_HEADER = "Mcp-Session-Id"

SESSION_TTL_SECONDS = 30 * 60  # idle TTL
_MAX_SESSIONS = 1_000
# GH-293: a sealed session id outlives the in-memory table (restart, idle TTL,
# LRU) for this long after it was issued; the signed issued_at enforces it.
_SESSION_MAX_AGE_SECONDS = 7 * 24 * 3600
_SESSION_FUTURE_SKEW_SECONDS = 60
# GH-201: per-identity session cap. A shared API key or org-wide OAuth client
# puts many clients on one identity key, so initialize must not evict siblings;
# beyond this many live sessions the identity's least-recently-used one is
# evicted. Sized like _MAX_GET_STREAMS_PER_IDENTITY (a per-ORG cap under those
# modes, see below); operators can change it via
# AGENT_SDK_MAX_MCP_SESSIONS_PER_IDENTITY. See _max_sessions_per_identity().
_MAX_SESSIONS_PER_IDENTITY = 200
_MAX_BODY_BYTES = 2 * 1024 * 1024
_HEARTBEAT_SECONDS = 15.0
# GH-143 (+ RT-001 follow-up): bound concurrent open indefinite
# text/event-stream connections — global first, then per-identity — before a
# StreamingResponse (and its indefinite heartbeat loop) is ever created. The
# server is single-process/single-worker by design (config.py,
# template/Dockerfile --workers 1), so an unbounded number of open streams
# degrades the whole process for every tenant.
#
# This budget is shared by BOTH transports that hold such a stream open —
# Streamable HTTP's GET /mcp (mcp_get) and the legacy GET /mcp/sse (mcp_sse)
# — via the same _get_streams()/_prune_get_streams() tracking structure.
# They consume the same single-process connection pool, so a cap on only one
# of them is trivially bypassed by calling the other.
#
# Strategy: 429-reject, NOT evict-oldest, on both routes. Evicting a stream's
# bookkeeping entry would not stop its live loop or free its connection: the
# generator keeps running, untracked, until the client itself goes away —
# and for mcp_sse specifically, evict-oldest also let one caller silently
# make another tenant's still-open session unroutable (POST /mcp/messages
# -> 404 "session not found") purely by opening enough streams of their own,
# regardless of who owned the evicted entry. Only refusing new streams once
# at capacity keeps the number of live streams actually bounded, for every
# tenant.
_MAX_GET_STREAMS = 500
# RT-001 (round 2, GH-143 follow-up): Identity.subject is an OAuth client_id
# (auth/oauth_tokens.py) or API-key id (auth/api_keys.py) — a *registration*,
# never an end user. Org-wide OAuth client provisioning
# (`python -m agent_sdk provision-org-oauth-client`, config.py) and a shared
# API key both deliberately collapse every caller in the org onto ONE
# _identity_key() value, so a per-identity cap here is really a per-ORG cap
# under that (documented, supported) deployment mode. 8 was sized for "one
# caller can't consume every other tenant's share" without accounting for
# that collapse — it silently capped an entire org at 8 concurrent
# connectors. Default raised to the low hundreds; operators with a larger
# org can raise it further via AGENT_SDK_MAX_MCP_STREAMS_PER_IDENTITY
# (config.py) without a code change. See _max_streams_per_identity().
_MAX_GET_STREAMS_PER_IDENTITY = 200
# GH-224: global cap on POST /mcp SSE answer-mode streams, separate from the
# GET budget above (see _answer_streams()).
_MAX_ANSWER_STREAMS = _MAX_GET_STREAMS // 2
# RT-001: a slot is registered in _get_streams() before the StreamingResponse
# is ever constructed, so nothing guarantees the generator body — and thus
# heartbeats()'s `finally` — ever runs (Starlette's spec_version<2.4 path can
# cancel stream_response() at the send(http.response.start) checkpoint before
# the async-for pulls the first chunk). A wall-clock TTL backstop is NOT safe
# here: a live stream whose send() is backpressured, or whose heartbeat sleep
# overshoots under event-loop congestion (exactly the load this cap exists to
# bound), would age out and be reclaimed while still open, defeating the cap.
# _prune_get_streams therefore reclaims a slot only on a liveness fact — the
# owning ASGI request task has actually finished (task.done()) — never on
# elapsed time.
#
# RT-001 (round 4): _MAX_SSE_SESSIONS — the old hard bound on _sse_queues() —
# is deliberately NOT reinstated, because the slot record now carries its own
# release callable and _prune_get_streams invokes it (see _get_streams()).
# mcp_sse registers its _get_streams() slot and its _sse_queues() record
# together and releases them together, on every one of the three layers, so
#     set(_sse_queues()) ⊆ set(_get_streams())
# is an invariant and _sse_queues() is bounded by _MAX_GET_STREAMS by
# construction. A second, independent bound would be dead code that hides a
# broken invariant rather than enforcing one.

# JSON-RPC 2.0 standard error codes.
_PARSE_ERROR = -32700
_INVALID_REQUEST = -32600
_METHOD_NOT_FOUND = -32601
_INVALID_PARAMS = -32602
_INTERNAL_ERROR = -32603
# MCP resources spec: resource not found (distinct from the -32602 sentinel).
_RESOURCE_NOT_FOUND = -32002
_RESOURCE_NOT_FOUND_TEXT = "resource not found"


# ---------------------------------------------------------------------------
# Session stores (per-app, in-memory — single-process invariant, DESIGN §2)
# ---------------------------------------------------------------------------


# RT-002 (round 5): `_identity_key` is now `common.admission.identity_key`
# (C-024), shared with routes/a2a.py which held a byte-identical copy. Aliased
# rather than renamed at ~8 call sites, several of which key `_sse_queues()`
# session ownership rather than stream admission.
_identity_key = identity_key


def _max_streams_per_identity(app: Any) -> int:
    """Effective per-identity GET-stream cap (RT-001, GH-143 follow-up), via
    the shared resolver (C-024).

    ``AGENT_SDK_MAX_MCP_STREAMS_PER_IDENTITY`` overrides the SDK default for an
    org larger than it accommodates; the shared helper clamps to
    ``_MAX_GET_STREAMS`` and documents why a ``0`` can never reach it."""
    return resolve_per_identity_limit(
        app,
        "max_mcp_streams_per_identity",
        _MAX_GET_STREAMS_PER_IDENTITY,
        _MAX_GET_STREAMS,
    )


class _SessionTable(OrderedDict[str, tuple[float, str, str]]):
    """The ``_sessions`` mapping plus its per-session siblings (GH-224): the
    elicitation capability map and the pending server-request table. The record
    stays today's 3-tuple; the siblings are only ever cleaned by
    ``_remove_session``."""

    def __init__(self) -> None:
        super().__init__()
        self.elicitation: dict[str, bool] = {}
        self.pending = PendingTable()


def _sessions(app: Any) -> _SessionTable:
    """Streamable HTTP sessions: id → (last-seen, owner identity key,
    protocol version negotiated at initialize — GH-200).
    Bounded LRU + idle TTL. The owner binding makes a stolen/guessed session
    id useless to any other caller (cross-identity session hijack defense)."""
    sessions = getattr(app.state, "mcp_sessions", None)
    if sessions is None:
        sessions = _SessionTable()
        app.state.mcp_sessions = sessions
    return sessions


def _session_elicitation(app: Any) -> dict[str, bool]:
    """Session id → whether ``initialize`` declared form-mode elicitation
    (GH-224). Written only at the initialize insert; read with ``.get(sid,
    False)`` after ``_session_alive`` accepted the session."""
    return _sessions(app).elicitation


def _pending_table(app: Any) -> PendingTable:
    """Server requests awaiting a client answer (GH-224)."""
    return _sessions(app).pending


def _remove_session(sessions: _SessionTable, session_id: str) -> None:
    """The one place a session disappears: DELETE, per-identity LRU, idle TTL,
    the global cap, the TTL pop in ``_session_alive`` and the initialize-replace
    pop all come here. Fails the session's pending server requests so a waiting
    call ends with the cancel isError instead of a timeout."""
    sessions.pop(session_id, None)
    sessions.elicitation.pop(session_id, None)
    sessions.pending.fail_session(session_id, ElicitationCancelled)


def _prune_sessions(sessions: _SessionTable) -> None:
    cutoff = time.time() - SESSION_TTL_SECONDS
    for sid in [s for s, rec in sessions.items() if rec[0] <= cutoff]:
        _remove_session(sessions, sid)
    while len(sessions) > _MAX_SESSIONS:
        _remove_session(sessions, next(iter(sessions)))


def _max_sessions_per_identity(app: Any) -> int:
    """Effective per-identity POST /mcp session cap (GH-201), via the shared
    resolver (C-024): ``AGENT_SDK_MAX_MCP_SESSIONS_PER_IDENTITY`` if set, else
    ``_MAX_SESSIONS_PER_IDENTITY``, clamped to ``_MAX_SESSIONS``."""
    return resolve_per_identity_limit(
        app,
        "max_mcp_sessions_per_identity",
        _MAX_SESSIONS_PER_IDENTITY,
        _MAX_SESSIONS,
    )


def _evict_identity_lru(sessions: _SessionTable, owner: str, cap: int) -> None:
    owned = [sid for sid, rec in sessions.items() if rec[1] == owner]
    for sid in owned[: max(0, len(owned) - (cap - 1))]:
        _remove_session(sessions, sid)


_SEAL_FORMAT = 1
_SEAL_LABEL = b"mcp-sid\x01"
_SEAL_HEADER_LEN = 22
_SEAL_TAG_LEN = 16
_SEAL_LEN = _SEAL_HEADER_LEN + _SEAL_TAG_LEN
_SEAL_CHARS = re.compile(r"[A-Za-z0-9_-]+")


@dataclass(frozen=True)
class _Unsealed:
    version: str
    elicitation: bool
    issued_at: int


def _seal_tag(key: bytes, header: bytes, owner: str) -> bytes:
    owner_bytes = owner.encode()[:0xFFFF]
    message = _SEAL_LABEL + header + len(owner_bytes).to_bytes(2, "big") + owner_bytes
    return hmac.new(key, message, hashlib.sha256).digest()[:_SEAL_TAG_LEN]


def _seal_session_id(
    key: bytes,
    owner: str,
    version: str,
    elicitation: bool,
    *,
    issued_at: int | None = None,
) -> str:
    """GH-293: the Mcp-Session-Id. ``0x01 | version u32 YYYYMMDD | issued_at u32 |
    nonce 12 | flags 1 | HMAC(owner-bound)[:16]``, base64url without padding.
    The owner is only an input to the tag, never part of the id."""
    stamp = int(time.time()) if issued_at is None else issued_at
    header = (
        bytes([_SEAL_FORMAT])
        + int(version.replace("-", "")).to_bytes(4, "big")
        + stamp.to_bytes(4, "big")
        + secrets.token_bytes(12)
        + bytes([1 if elicitation else 0])
    )
    raw = header + _seal_tag(key, header, owner)
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _unseal_session_id(
    key: bytes, session_id: str, owner: str, *, now: float | None = None
) -> _Unsealed | str:
    """The signed fields when *session_id* was issued to *owner* and is still
    inside its max age, else the failure reason for the log line (never shown
    to the client: every reason answers the same 404)."""
    if not _SEAL_CHARS.fullmatch(session_id):
        return "malformed"
    try:
        raw = base64.urlsafe_b64decode(session_id + "=" * (-len(session_id) % 4))
    except ValueError:
        return "malformed"
    if len(raw) != _SEAL_LEN or raw[0] != _SEAL_FORMAT:
        return "malformed"
    if base64.urlsafe_b64encode(raw).decode().rstrip("=") != session_id:
        return "malformed"
    header, tag = raw[:_SEAL_HEADER_LEN], raw[_SEAL_HEADER_LEN:]
    if not hmac.compare_digest(_seal_tag(key, header, owner), tag):
        return "invalid"
    issued_at = int.from_bytes(header[5:9], "big")
    current = time.time() if now is None else now
    if issued_at > current + _SESSION_FUTURE_SKEW_SECONDS:
        return "invalid"
    if current - issued_at > _SESSION_MAX_AGE_SECONDS:
        return "expired"
    digits = f"{int.from_bytes(header[1:5], 'big'):08d}"
    version = f"{digits[:4]}-{digits[4:6]}-{digits[6:]}"
    if version not in SUPPORTED_PROTOCOL_VERSIONS:
        return "unsupported_version"
    return _Unsealed(version, bool(header[21] & 1), issued_at)


def _session_key(app: Any) -> bytes:
    key: bytes = app.state.mcp_session_key
    return key


def _deny_set(app: Any) -> BoundedStore:
    """Sealed ids ended on purpose (replaced at initialize, DELETEd). Bounded,
    in-memory, lost on restart; when full the oldest denied id is dropped, so
    only that id's own owner could revive it (GH-293)."""
    store = getattr(app.state, "mcp_session_deny", None)
    if store is None:
        store = BoundedStore(_MAX_SESSIONS, full_policy="evict_oldest")
        app.state.mcp_session_deny = store
    return store


def _deny_session(app: Any, session_id: str, owner: str) -> None:
    """Deny *session_id* when it unseals for *owner*; a foreign or invalid id
    is never recorded."""
    sealed = _unseal_session_id(_session_key(app), session_id, owner)
    if isinstance(sealed, str):
        return
    store = _deny_set(app)
    if not store.contains(session_id) and store.is_full():
        logger.warning("mcp session deny set full")
    store.add(session_id, max(1.0, sealed.issued_at + _SESSION_MAX_AGE_SECONDS - time.time()))


def _revive_session(
    app: Any,
    sessions: _SessionTable,
    session_id: str,
    owner: str,
    *,
    peek: bool,
    quiet: bool = False,
) -> str | None:
    """Re-register a sealed id the table no longer holds, for its own owner only.
    ``peek`` returns the signed version without registering or logging a
    revival (GH-295: the route registers via ``_commit_revived_session`` after
    its admission checks); ``quiet`` also drops the not-revived line."""
    sealed = _unseal_session_id(_session_key(app), session_id, owner)
    reason = (
        sealed
        if isinstance(sealed, str)
        else "denied" if _deny_set(app).contains(session_id) else None
    )
    if reason is not None or isinstance(sealed, str):
        if not quiet:
            logger.info("mcp session not revived reason=%s", reason)
        return None
    if not peek:
        _evict_identity_lru(sessions, owner, _max_sessions_per_identity(app))
        sessions[session_id] = (time.time(), owner, sealed.version)
        sessions.elicitation[session_id] = sealed.elicitation
        _prune_sessions(sessions)
        logger.info("mcp session revived")
    return sealed.version


def _session_alive(
    sessions: _SessionTable,
    session_id: str,
    owner: str,
    *,
    touch: bool = True,
    app: Any = None,
    peek: bool = False,
    quiet: bool = False,
) -> str | None:
    """Presence + idle-TTL + ownership check. Returns the owned, live session's
    negotiated protocol version, else None. ``touch`` refreshes last-seen (LRU)
    when alive AND owned; ``touch=False`` never refreshes or reorders, so a
    request that is rejected early cannot keep a session alive. A mismatched
    owner is treated as not-found (no existence oracle; the client's recovery
    path is identical — re-initialize). Never evict on owner mismatch, only on
    TTL expiry, so one caller can't delete another's live session.

    GH-293: with ``app`` given, an id the table does not hold (restart, idle
    TTL, LRU) is unsealed and revived for its HMAC-bound owner. A table entry
    owned by someone else is never revived."""
    rec = sessions.get(session_id)
    if rec is not None:
        last_seen, sess_owner, sess_version = rec
        if last_seen > time.time() - SESSION_TTL_SECONDS:
            if sess_owner != owner:
                return None
            if touch:
                sessions[session_id] = (time.time(), owner, sess_version)
                sessions.move_to_end(session_id)
            return sess_version
        _remove_session(sessions, session_id)
    if app is None:
        return None
    return _revive_session(app, sessions, session_id, owner, peek=peek, quiet=quiet)


def _commit_revived_session(app: Any, session_id: str, owner: str) -> None:
    """Register a sealed id that ``_check_mcp_session(..., peek=True)`` accepted
    but the table does not hold (GH-295). Call only after every admission check
    (429, version 400) has passed, so a refused request never evicts a live
    sibling session or cancels its parked elicitation."""
    sessions = _sessions(app)
    if session_id not in sessions:
        _revive_session(app, sessions, session_id, owner, peek=False)


def _check_mcp_session(
    app: Any,
    session_id: str,
    owner: str,
    *,
    touch: bool = True,
    peek: bool = False,
    quiet: bool = False,
) -> str | None:
    """The one POST/GET session resolver (GH-293): live owned entry, else a
    sealed-id revival. The stream heartbeat uses ``_session_alive`` directly
    and never revives."""
    return _session_alive(
        _sessions(app), session_id, owner, touch=touch, app=app, peek=peek, quiet=quiet
    )


# RT-002 (round 5): the slot record is `common.admission.StreamSlot` (C-024),
# shared with routes/a2a.py. Its `release` field is the slot's COMPLETE
# teardown — every structure the admitting route registered under this key, not
# just this dict — which is what lets the layer-3 backstop reclaim the whole
# surface (RT-001). See that dataclass's docstring for the full contract.


def _get_streams(app: Any) -> SlotTable:
    """Shared admission budget for every indefinite text/event-stream this
    router holds open: stream id -> (owner identity key, owning ASGI request
    task, release callable). Both ``mcp_get`` (Streamable HTTP ``GET /mcp``)
    and ``mcp_sse`` (legacy ``GET /mcp/sse``) register their stream here
    before their
    ``StreamingResponse`` is created and count against the SAME
    ``_MAX_GET_STREAMS``/``_MAX_GET_STREAMS_PER_IDENTITY`` cap — they consume
    the same single-process connection pool, so a cap on only one transport
    is trivially bypassed by calling the other (RT-001).
    ``POST /mcp`` SSE answer mode (GH-224) is deliberately NOT in this table:
    it has its own ``_answer_streams()`` budget, so a burst of busy tool calls
    can never make ``GET /mcp`` return 429. Mirrors
    ``_sse_queues()``'s lazy-init accessor pattern; ``_sse_queues()`` itself
    remains a separate structure, purely for legacy session→queue routing.

    RELEASE IS LAYERED THREE WAYS (RT-001 — a bare generator ``finally`` is
    not a lifecycle hook and does not run when the generator body never
    starts):
    1. ``heartbeats()``'s ``finally`` — fast path, fires whenever the
       generator body actually started (normal disconnect/cancellation).
    2. The ``StreamingResponse``'s ``BackgroundTask`` — fires after the ASGI
       response cycle completes even when the generator body was never
       entered (e.g. Starlette's spec_version<2.4 path cancelling
       ``stream_response`` at the ``send(http.response.start)`` checkpoint).
    3. ``_prune_get_streams`` — reclaims any entry neither of the above
       released, keyed on the owning task's ``.done()`` (a liveness fact,
       never a wall-clock guess), so a missed release is bounded without
       ever discounting a slot that is still genuinely open. It reclaims by
       CALLING the record's own ``release``, so it always reclaims exactly
       what the fast paths reclaim — see ``_prune_get_streams``.

    RT-001 (round 4): the third element exists because layers 1 and 2 can
    BOTH be skipped — a hard cancellation of the owning ASGI request task
    (as opposed to a client disconnect, which Starlette absorbs in the
    StreamingResponse cancel scope so the BackgroundTask still runs) unwinds
    the response cycle before ``stream_response`` pulls the first chunk AND
    before ``await self.background()`` is reached. ``mcp_sse`` registers TWO
    structures under one key (this slot and its ``_sse_queues()`` session
    router record); a backstop that only popped this dict left the other half
    pinned for the process lifetime, each orphan holding an
    ``asyncio.Queue(maxsize=256)``, and — because the slot half self-healed —
    the admission cap never throttled the repetition."""
    return slot_table(app, "mcp_get_streams")


def _answer_streams(app: Any) -> SlotTable:
    """GH-224: the budget of ``POST /mcp`` SSE answer-mode streams, deliberately
    NOT ``_get_streams()``. Answer-mode calls are bounded by a global cap and a
    per-identity sub-cap (half the per-identity GET cap) counted only against
    each other, so a burst of busy tool calls can never fill the GET budget and
    turn ``GET /mcp`` into a 429, the Claude.ai "couldn't connect" failure mode.
    A full answer budget is never an error: the call is answered in JSON mode."""
    return slot_table(app, "mcp_answer_streams")


def _max_answer_streams_per_identity(app: Any) -> int:
    return max(1, _max_streams_per_identity(app) // 2)


# RT-002 (round 5): the layer-3 backstop is `common.admission.prune_finished`
# (C-024), shared with routes/a2a.py. Aliased to keep this module's ~6 call
# sites and their surrounding commentary readable.
_prune_get_streams = prune_finished


def _sse_queues(app: Any) -> dict[str, "tuple[asyncio.Queue[str], str]"]:
    """Legacy SSE transport sessions: id → (response queue, owner identity
    key); dropped when the SSE generator exits. Owner binding mirrors the
    Streamable HTTP path."""
    queues = getattr(app.state, "mcp_sse_queues", None)
    if queues is None:
        queues = {}
        app.state.mcp_sse_queues = queues
    return queues


# ---------------------------------------------------------------------------
# JSON-RPC helpers + dispatch
# ---------------------------------------------------------------------------


def _result(request_id: Any, payload: Any) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": request_id, "result": payload}


def _parse_failure_text(exc: Exception) -> str:
    """Fixed client text for a body ``loads_strict`` refused: valid-but-too-deep
    JSON is told apart from malformed JSON; the code stays -32700 (GH-250)."""
    return NESTING_TOO_DEEP_MESSAGE if isinstance(exc, NestingTooDeep) else "parse error"


def _error(request_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}


def _is_writable(payload: Any) -> bool:
    """True when ``payload`` survives the strict writers both transports use
    (Starlette ``JSONResponse`` and the legacy queue both refuse non-finite
    floats, GH-173, and both encode to UTF-8, so a lone surrogate must fail
    here, not mid-stream: ``dumps_strict`` checks both). Never raises."""
    try:
        dumps_strict(payload)
    except (ValueError, TypeError):
        return False
    return True


def _writable_response(response: dict[str, Any]) -> dict[str, Any]:
    """Writer backstop for both MCP transports (GH-173): a response the strict
    writer would refuse becomes a fixed -32603 error for the same id, so the
    client always gets exactly one reply and the route never raises a bare
    HTTP 500 (Streamable HTTP) or drops the reply (legacy SSE). tools/call
    output is caught earlier, as an isError result (§5.5); this covers any
    other path. SI-2: never log the payload."""
    if _is_writable(response):
        return response
    logger.error("mcp response not serializable has_result=%s", "result" in response)
    request_id = response.get("id")
    if not _is_writable(request_id):
        request_id = None
    return _error(request_id, _INTERNAL_ERROR, "internal error")


def _negotiated_version(request: Request) -> "str | object | None":
    """Validate ``MCP-Protocol-Version``.

    Returns:
    - ``_HEADER_ABSENT`` sentinel — header not present at all. Not an error
      (GH-200): ``mcp_post`` falls back to the session's negotiated version,
      else 2025-03-26 (spec: SHOULD assume 2025-03-26); only a present but
      invalid value is a 400 (MCP-Protocol-Version transport rules).
    - A version string — header present and recognized; use this version.
    - ``None`` — header present but unrecognized; caller must 400.
    """
    value = request.headers.get(_PROTOCOL_VERSION_HEADER)
    if value is None:
        return _HEADER_ABSENT
    if value in SUPPORTED_PROTOCOL_VERSIONS:
        return value
    return None


def _queue_full() -> JSONResponse:
    return JSONResponse(status_code=503, content={"error": "session queue full"})


def _valid_request_id(request_id: Any) -> bool:
    """A request id is a string or an integer (bool is not one)."""
    return isinstance(request_id, (str, int)) and not isinstance(request_id, bool)


def _page(entries: list[Any], cursor: Any) -> tuple[list[Any], str | None]:
    """One page of ``entries`` plus the next cursor (``None`` on the last page).
    Raises ``_InvalidCursor`` for a cursor that is not one of ours (GH-236)."""
    offset = _decode_cursor(cursor)
    page = entries[offset : offset + _PAGE_SIZE]
    next_offset = offset + _PAGE_SIZE
    return page, (_encode_cursor(next_offset) if next_offset < len(entries) else None)


async def _dispatch(
    app: Any, message: dict[str, Any], call: CallState | None = None
) -> dict[str, Any] | None:
    """Route one JSON-RPC message. Returns None for notifications (never
    answered — even when the client fabricates an id on one)."""
    request_id = message.get("id")
    method = message.get("method")
    params = message.get("params")
    if params is None:
        params = {}

    if not isinstance(method, str) or not method:
        # JSON-RPC 2.0 §5: echo the id only when it is a valid one.
        return _error(
            request_id if _valid_request_id(request_id) else None, _INVALID_REQUEST, "missing method"
        )
    if method.startswith("notifications/"):
        return None
    if not _valid_request_id(request_id):
        return _error(None, _INVALID_REQUEST, "invalid request id")
    if not isinstance(params, dict):
        # Defensive: reject non-dict params before any handler touches them.
        return _error(request_id, _INVALID_PARAMS, "params must be an object")

    try:
        if method == "initialize":
            return _result(request_id, _handle_initialize(app, params))
        if method == "ping":
            return _result(request_id, {})
        if method == "tools/list":
            listed = _handle_tools_list(app, params)
            if "__jrpc_error__" in listed:
                return _error(request_id, _INVALID_PARAMS, listed["__jrpc_error__"])
            return _result(request_id, listed)
        if method == "prompts/list" and _skills_mode(app) == "prompts":
            listed = _handle_prompts_list(app, params)
            if "__jrpc_error__" in listed:
                return _error(request_id, _INVALID_PARAMS, listed["__jrpc_error__"])
            return _result(request_id, listed)
        if method == "prompts/get" and _skills_mode(app) == "prompts":
            got = _handle_prompts_get(app, params)
            if "__jrpc_error__" in got:
                return _error(request_id, _INVALID_PARAMS, got["__jrpc_error__"])
            return _result(request_id, got)
        if method == "resources/list" and _ui_resources(app):
            listed = _handle_resources_list(app, params)
            if "__jrpc_error__" in listed:
                return _error(request_id, _INVALID_PARAMS, listed["__jrpc_error__"])
            return _result(request_id, listed)
        if method == "resources/read" and _ui_resources(app):
            read = _handle_resources_read(app, params)
            if "__jrpc_error__" in read:
                return _error(request_id, _INVALID_PARAMS, read["__jrpc_error__"])
            if "__jrpc_not_found__" in read:
                return _error(request_id, _RESOURCE_NOT_FOUND, read["__jrpc_not_found__"])
            return _result(request_id, read)
        if method == "resources/templates/list" and _ui_resources(app):
            return _result(request_id, {"resourceTemplates": []})
        if method == "tools/call":
            result = await _handle_tools_call(app, params, call)
            if isinstance(result, dict) and "__jrpc_error__" in result:
                return _error(request_id, _INVALID_PARAMS, result["__jrpc_error__"])
            if isinstance(result, dict) and "__jrpc_unknown_tool__" in result:
                return _error(request_id, _INVALID_PARAMS, result["__jrpc_unknown_tool__"])
            return _result(request_id, result)
        # SI-2: never reflect user-supplied method name in error text.
        return _error(request_id, _METHOD_NOT_FOUND, "method not found")
    except Exception as exc:
        # Defensive: a handler bug must never leak a stack trace to the wire.
        # SI-2: log class and frame locations only; an exception message can
        # embed a rejected tool-output value (pydantic `input_value=`).
        logger.error(
            "mcp dispatch internal error type=%s at=%s",
            type(exc).__name__,
            frame_locations(exc),
        )
        return _error(request_id, _INTERNAL_ERROR, "internal error")


def _handle_initialize(app: Any, params: dict[str, Any]) -> dict[str, Any]:
    """Echo the client's protocolVersion when we support it; otherwise return
    our highest and let the client decide whether to continue (§5.5).

    serverInfo deliberately carries name/version only (plus title when the
    negotiated version is 2025-11-25 or newer) — ``icons`` makes Claude.ai's
    schema validator reject the handshake (pitchbook LRN-087). ``title`` is
    spec-valid at 2025-06-18 per mcp-protocol.md §2, but we gate it at
    2025-11-25 conservatively (GH-43 observed a rejection; see REVIEWS.md
    Round 4). A future wave can re-test and lower the gate to 2025-06-18.
    """
    client_version = params.get("protocolVersion")
    version = (
        client_version
        if isinstance(client_version, str) and client_version in SUPPORTED_PROTOCOL_VERSIONS
        else SUPPORTED_PROTOCOL_VERSIONS[0]
    )
    settings = app.state.settings
    # display_name normalizes the placeholder/blank to a neutral sentinel so
    # DEV_MODE sessions with AGENT_NAME unset don't advertise "agent" verbatim.
    # In production build_app()'s ValueError prevents the placeholder from
    # reaching here, but DEV_MODE allows it — so normalize consistently.
    display_name = settings.display_name
    server_info: dict[str, Any] = {
        "name": display_name,
        "version": settings.agent_version,
    }
    # title is spec-valid at 2025-06-18 but gated here at 2025-11-25 (see the
    # docstring); this is the only version gate in the MCP layer (tools/list is
    # version-independent by choice, GH-246).  SUPPORTED_PROTOCOL_VERSIONS is
    # newest-first, so an index comparison is sufficient.
    if (
        SUPPORTED_PROTOCOL_VERSIONS.index(version)
        <= SUPPORTED_PROTOCOL_VERSIONS.index(_TITLE_MIN_VERSION)
    ):
        server_info["title"] = display_name
    capabilities: dict[str, Any] = {"tools": {"listChanged": False}}
    if _skills_mode(app) == "prompts":
        capabilities["prompts"] = {"listChanged": False}
    if _ui_resources(app):
        capabilities["resources"] = {"listChanged": False}
    result: dict[str, Any] = {
        "protocolVersion": version,
        "capabilities": capabilities,
        "serverInfo": server_info,
    }
    # Credential note by caller kind (GH-286, ruling
    # https://github.com/wailuen/a2a-sdk/issues/286#issuecomment-7248176960):
    # only api_key (service keys included) and bootstrap callers get the full
    # note (source and field names plus the X-Agent-Credentials header); every
    # other caller (oauth, Claude.ai connector users among them, an unbound
    # identity or any future kind) gets one fixed sentence with no header,
    # source or field name. Omitted entirely when no source
    # declares credentials, so the handshake stays minimal otherwise.
    from ..credentials.card import forwarding_instructions

    caller = current_identity()
    parts = [
        forwarding_instructions(
            getattr(app.state, "credential_fields", {}),
            restricted=not (
                caller is not None and caller.kind in {"api_key", "bootstrap"}
            ),
        ),
        getattr(app.state, "mcp_instructions", None),
    ]
    instructions = "\n\n".join(p for p in parts if p)
    if instructions:
        result["instructions"] = instructions
    return result


_PAGE_SIZE = 64


_INVALID_CURSOR = "invalid cursor"


class _InvalidCursor(ValueError):
    """GH-236: a cursor that is not one of ours. Fixed text, never the value (SI-2)."""


def _decode_cursor(cursor: Any) -> int:
    """Decode an opaque base64-encoded cursor to a non-negative int offset.
    Absent or empty cursor → 0; undecodable or negative → ``_InvalidCursor``
    (a negative offset would otherwise wrap list slicing to the tail)."""
    if cursor is None or cursor == "":
        return 0
    if not isinstance(cursor, str):
        raise _InvalidCursor(_INVALID_CURSOR)
    try:
        text = base64.b64decode(cursor.encode("ascii"), validate=True).decode("ascii")
    except Exception:
        raise _InvalidCursor(_INVALID_CURSOR) from None
    if not re.fullmatch(r"[0-9]{1,9}", text):
        raise _InvalidCursor(_INVALID_CURSOR)
    return int(text)


def _encode_cursor(offset: int) -> str:
    return base64.b64encode(str(offset).encode()).decode()


def _tool_schema(schema: dict[str, Any], strict: bool, *, is_input: bool = False) -> Any:
    return strip_schema_titles(flatten_schema(schema, keep_required=is_input) if strict else schema)


_LOAD_SKILL = LOAD_SKILL_TOOL
_SKILL_NOT_FOUND = "skill not found"
_MAX_SKILL_CATALOG_LEN = 2048


class _LoadSkillArgs(BaseModel):
    name: str


def _skills_mode(app: Any) -> str | None:
    return getattr(app.state, "mcp_skills", None)


def _mcp_skills(app: Any) -> list[Any]:
    """Catalog skills visible over MCP (GH-205): excluded skills never appear."""
    skills = getattr(app.state, "skills", None)
    if skills is None:
        return []
    return skills.listed(getattr(app.state, "exclude_from_catalog", ()))


def _skill_catalog(skills: list[Any]) -> str:
    """Whole entries within ``_MAX_SKILL_CATALOG_LEN`` chars; ``…and N more``
    ends the text when entries were left out."""
    entries = [f"{s.name}: {s.description}" for s in skills]
    return cap_whole_entries(entries, _MAX_SKILL_CATALOG_LEN)[0]


def _load_skill_tool(skills: list[Any]) -> dict[str, Any]:
    catalog = _skill_catalog(skills)
    return {
        "name": _LOAD_SKILL,
        "title": "Load skill",
        "description": f"Load the full instructions of a listed skill by name. Skills: {catalog}",
        "inputSchema": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "Name of the skill to load."}
            },
            "required": ["name"],
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": True, "openWorldHint": False},
    }


def _handle_prompts_list(app: Any, params: dict[str, Any]) -> dict[str, Any]:
    skills = _mcp_skills(app)
    try:
        page, next_cursor = _page(skills, params.get("cursor"))
    except _InvalidCursor:
        return {"__jrpc_error__": _INVALID_CURSOR}
    result: dict[str, Any] = {
        "prompts": [{"name": s.name, "description": s.description} for s in page]
    }
    if next_cursor is not None:
        result["nextCursor"] = next_cursor
    return result


def _handle_prompts_get(app: Any, params: dict[str, Any]) -> dict[str, Any]:
    name = params.get("name")
    if not isinstance(name, str) or not name:
        return {"__jrpc_error__": "prompts/get requires a 'name' string"}
    # SI-2: never reflect the caller-supplied skill name.
    for skill in _mcp_skills(app):
        if skill.name == name:
            return {
                "description": skill.description,
                "messages": [
                    {"role": "user", "content": {"type": "text", "text": skill.body}}
                ],
            }
    return {"__jrpc_error__": _SKILL_NOT_FOUND}


def _ui_resources(app: Any) -> dict[str, Any]:
    return getattr(app.state, "ui_resources", None) or {}


def _handle_resources_list(app: Any, params: dict[str, Any]) -> dict[str, Any]:
    entries = list(_ui_resources(app).values())
    try:
        page, next_cursor = _page(entries, params.get("cursor"))
    except _InvalidCursor:
        return {"__jrpc_error__": _INVALID_CURSOR}
    resources: list[dict[str, Any]] = []
    for res in page:
        item: dict[str, Any] = {"uri": res.uri, "name": res.tool_name}
        if res.title:
            item["title"] = res.title
        if res.description:
            item["description"] = res.description
        item["mimeType"] = UI_MIME_TYPE
        item["_meta"] = ui_meta(res)
        resources.append(item)
    result: dict[str, Any] = {"resources": resources}
    if next_cursor is not None:
        result["nextCursor"] = next_cursor
    return result


def _handle_resources_read(app: Any, params: dict[str, Any]) -> dict[str, Any]:
    uri = params.get("uri")
    if not isinstance(uri, str):
        return {"__jrpc_error__": "resources/read requires a 'uri' string"}
    # SI-2: exact-string lookup; the requested URI is never echoed.
    res = _ui_resources(app).get(uri)
    if res is None:
        return {"__jrpc_not_found__": _RESOURCE_NOT_FOUND_TEXT}
    return {
        "contents": [
            {
                "uri": res.uri,
                "mimeType": UI_MIME_TYPE,
                "text": res.html_text,
                "_meta": ui_meta(res),
            }
        ]
    }


def _handle_tools_list(app: Any, params: dict[str, Any] | None = None) -> dict[str, Any]:
    """Tier 1 only (§5.6). ``outputSchema`` appears ONLY when the tool
    declares ``emits`` and ``mcp_output_schema`` is ``full`` —
    structuredContent is never emitted without ``emits``.
    Supports cursor/nextCursor pagination (PAGE_SIZE=64); a bad cursor returns
    the ``__jrpc_error__`` sentinel (-32602). Under ``mcp_skills="tool"`` the
    ``load_skill`` tool is appended when the catalog is non-empty (prompts/list
    and prompts/get serve ``mcp_skills="prompts"``). In strict schema mode
    (``AGENT_SDK_MCP_SCHEMA_MODE=strict``) input and output schemas are
    flattened by ``flatten_schema``."""
    if params is None:
        params = {}
    apps_off = app.state.settings.mcp_apps == "off"
    all_entries: list[Any] = [
        e for e in app.state.registry.tier1() if not (apps_off and e.app_only)
    ]
    skill_tool: dict[str, Any] | None = None
    if _skills_mode(app) == "tool":
        listed = _mcp_skills(app)
        if listed:
            skill_tool = _load_skill_tool(listed)
            all_entries.append(skill_tool)
    # RT-001/GH-236: a negative base64 cursor would wrap Python list slicing to
    # the tail of the list, so an undecodable or negative cursor is -32602.
    try:
        page_entries, next_cursor = _page(all_entries, params.get("cursor"))
    except _InvalidCursor:
        return {"__jrpc_error__": _INVALID_CURSOR}

    strict = app.state.settings.mcp_schema_mode == "strict"
    list_output_schema = app.state.settings.mcp_output_schema == "full"
    page_uris = _ui_resources(app)
    tools: list[dict[str, Any]] = []
    for entry in page_entries:
        if entry is skill_tool:
            tools.append(skill_tool)
            continue
        tool: dict[str, Any] = {
            "name": entry.name,
            "description": entry.decl.mcp_description or entry.description,
            "inputSchema": _tool_schema(entry.input_schema(), strict, is_input=True),
        }
        if entry.title:
            tool["title"] = entry.title
        output_schema = entry.output_schema() if list_output_schema else None
        if output_schema is not None:
            tool["outputSchema"] = _tool_schema(output_schema, strict)
        if entry.annotations:
            tool["annotations"] = entry.annotations
        if entry.decl.ui is not None and entry.decl.ui.uri in page_uris:
            uri = entry.decl.ui.uri
            tool["_meta"] = {"ui": {"resourceUri": uri}, "ui/resourceUri": uri}
        if entry.visibility is not None and not apps_off:
            tool.setdefault("_meta", {}).setdefault("ui", {})["visibility"] = sorted(
                entry.visibility
            )
        tools.append(tool)

    result: dict[str, Any] = {"tools": tools}
    if next_cursor is not None:
        result["nextCursor"] = next_cursor
    return result


def _tool_text(artifact: Any) -> str:
    """Serialized text block — ALWAYS present in a tools/call result.

    RT-001: ``None`` folds to the empty string, mirroring agent/loop.py's
    ``fold_result_content(None) -> {"text": ""}`` — a void Tier-1 tool must
    report the same success/failure verdict on every surface (§5.6 parity
    rule), never the literal string ``"None"``.
    """
    if artifact is None:
        return ""
    if isinstance(artifact, ContentModel):
        return artifact.to_plain_text()
    if isinstance(artifact, BaseModel):
        return artifact.model_dump_json(by_alias=True, exclude_none=True)
    return str(artifact)


@functools.lru_cache(maxsize=512)
def _required_keys(cls: type[BaseModel]) -> frozenset[str]:
    return frozenset(cls.model_json_schema(mode="serialization").get("required", []))


def _restore_nested(value: Any, dump: Any) -> None:
    """Walk *value* and its JSON dump together through any dict, list or
    tuple, restoring required nulls in every model found."""
    if isinstance(value, BaseModel):
        _restore_required_nulls(value, dump)
    elif isinstance(value, dict) and isinstance(dump, dict):
        for k, v in value.items():
            if k in dump:
                _restore_nested(v, dump[k])
    elif isinstance(value, (list, tuple)) and isinstance(dump, list) and len(dump) == len(value):
        for item, item_dump in zip(value, dump):
            _restore_nested(item, item_dump)


def _restore_required_nulls(model: BaseModel, dump: Any) -> Any:
    """Put back the ``None`` keys ``exclude_none`` dropped for fields the
    model's own schema lists as ``required``, so structuredContent conforms to
    the advertised outputSchema (MCP 2025-06-18). Recurses into nested models
    held directly or in any dict/list/tuple; never overwrites a key a
    serializer wrote."""
    if not isinstance(dump, dict):
        return dump
    required = _required_keys(type(model))
    for name, info in type(model).model_fields.items():
        key = info.serialization_alias or info.alias or name
        value = getattr(model, name, None)
        if value is None:
            if key in required and key not in dump:
                dump[key] = None
        elif key in dump:
            _restore_nested(value, dump[key])
    return dump


def _tool_failure(
    exc: Exception, name: str, entry: Any, timeout: float, *, resumed: bool = False
) -> dict[str, Any]:
    """The isError result for an exception raised by a tool body or by a
    ``resume_handler`` (GH-224 shares one copy). Branch order matches the
    original ``except`` chain. ``resumed``: the exception came from a
    ``resume_handler``, which never goes through input-model coercion, so a
    ``ToolInputValidationError`` is not rendered against ``input_model`` (it
    takes the generic branch, as in agent/loop.py)."""
    if isinstance(exc, ToolAccessDenied):
        # GH-288: fixed text, never a role/group value; the reason class was
        # already logged where the check ran.
        return {
            "content": [{"type": "text", "text": TOOL_ACCESS_REFUSAL}],
            "isError": True,
        }
    if isinstance(exc, AgentError):
        # AgentError.public() is the consumer-safe shape (no inputs/secrets).
        public = exc.public()
        text = f"[{public['category']}] {public['message']}"
        logger.warning("mcp tool error tool=%s category=%s", name, public["category"])
        return {"content": [{"type": "text", "text": text}], "isError": True}
    if isinstance(exc, asyncio.TimeoutError):
        # RT-004: mirror agent/loop.py's timeout branch (lines 476-477/500-501)
        # so a timeout is diagnosable rather than folding into the generic
        # fallback below. `name` is a registry-resolved tool identifier, not
        # caller-controlled free text (SI-2).
        text = f"tool '{name}' timed out after {timeout:g}s"
        logger.warning("mcp tool timeout tool=%s timeout=%s", name, timeout)
        return {"content": [{"type": "text", "text": text}], "isError": True}
    if isinstance(exc, ToolInputValidationError) and not resumed:
        # RT-004/GH-135: mirror agent/loop.py's ToolInputValidationError branch
        # — safe_validation_message renders loc plus a type-derived phrase
        # (SI-2); e['msg'] is read only for an allow-listed, ctx-free,
        # brace-free, literal-template type, then cleaned by safe_line_text and
        # replaced by the generic phrase if over 200 chars; e['input'] is never read. So the model gets a
        # correctable diagnostic instead of the opaque generic fallback below. GH-135: this discriminator is raised
        # ONLY by the input-model coercion step, never by the tool body, so a
        # body-raised ValidationError falls through to that generic fallback
        # instead of being misreported as caller input here.
        text = safe_validation_message(
            name,
            exc.validation_error,
            entry.decl.input_model,
            input_error_types=entry.decl.input_error_types,
        )
        logger.warning("mcp tool input validation failed tool=%s", name)
        return {"content": [{"type": "text", "text": text}], "isError": True}
    # Message stays generic — nothing caller-supplied is echoed.
    # SI-2/RT-001: a body-raised ValidationError (GH-135's discriminator
    # only catches the input-model coercion step above) has a __str__
    # that embeds the raw rejected value (`input_value=...`) — same for
    # any other exception whose message interpolates caller/tool-derived
    # data. `logger.exception`/`exc_info=True` would format that message
    # straight into the log, so we never log exc's message or its
    # formatted traceback text. RT-010: dropping the traceback ENTIRELY
    # over-corrected — a genuine bug (AttributeError, KeyError, TypeError)
    # in a tool body became undiagnosable (bare class name, no file/line).
    # frame_locations() (common/redact.py) carries no interpolated values
    # (FrameSummary.filename/lineno only — never `.line`, which echoes
    # source text that could itself contain a caller-derived literal), so
    # logging it satisfies SI-2 (suppresses the message) without
    # sacrificing diagnosability. RT-004: the same helper backs
    # routes/admin.py's try-tool and every agent/loop.py dispatch site so
    # the cross-surface parity this comment claims is actually true.
    frames = frame_locations(exc)
    logger.error(
        "mcp tool unexpected error tool=%s error_type=%s frames=%s",
        name,
        type(exc).__name__,
        frames,
    )
    # SI-2: never reflect user-supplied / tool-derived names in error text;
    # the tool name is already recorded in the structured log above.
    return {
        "content": [{"type": "text", "text": "tool execution failed"}],
        "isError": True,
    }


def _interrupt_result(name: str, interrupt: ToolInterrupt) -> dict[str, Any]:
    """Today's isError for a ToolInterrupt MCP cannot resolve."""
    # RT-001: MCP has no HITL/resume channel, so surface a distinct,
    # diagnosable isError. GH-204: show the tool-authored message (already
    # on the wire over A2A/AG-UI) sanitized and capped, then the fixed
    # marker suffix so the cap never cuts it. Log the reason only (SI-2).
    logger.warning(
        "mcp tool interrupt tool=%s reason=%s", name, sanitize_text(interrupt.reason)
    )
    message = safe_line_text(str(interrupt.message), max_len=TITLE_TEXT_MAX_LEN)
    lead = message or _MCP_INTERRUPT_FALLBACK
    return {
        "content": [{"type": "text", "text": f"{lead} {MCP_INTERRUPT_SUFFIX}"}],
        "isError": True,
    }


def _strings(obj: Any) -> Iterator[str]:
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for key, value in obj.items():
            yield from _strings(key)
            yield from _strings(value)
    elif isinstance(obj, (list, tuple)):
        for item in obj:
            yield from _strings(item)


def _page_error(text: str) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": text}], "isError": True}


def _attach_page_data(
    app: Any, entry: Any, name: str, result: dict[str, Any], page_data: Any
) -> dict[str, Any] | None:
    """GH-291: put ``page_data`` in ``result["_meta"]`` or return the isError
    result that replaces ``result``. Runs last, on a result already known to be
    writable. Every log line carries the tool name only (SI-2)."""
    if app is None or entry.decl.ui is None or app.state.settings.mcp_apps == "off":
        logger.warning("mcp tool page data dropped tool=%s", name)
        return None
    try:
        if not isinstance(page_data, dict) or not all(isinstance(k, str) for k in page_data):
            raise TypeError("page_data")
        meta = {PAGE_DATA_META_KEY: to_jsonable_python(page_data)}
        meta_text = dumps_strict(meta)
    except Exception:
        logger.error("mcp tool output not serializable tool=%s", name)
        return _page_error(_NOT_SERIALIZABLE)
    total = len(meta_text) + sum(
        len(dumps_strict(result[key])) for key in ("content", "structuredContent") if key in result
    )
    if total > PAGE_DATA_MAX_CHARS:
        logger.error("mcp tool output over the page size limit tool=%s", name)
        return _page_error(_PAGE_DATA_TOO_LARGE)
    holder = getattr(app.state, "page_secrets", None)
    secrets = holder.scan_values() if holder is not None else None
    if secrets is None:
        logger.error("mcp tool page data unavailable tool=%s", name)
        return _page_error(_PAGE_DATA_UNAVAILABLE)
    if (
        find_secret_field(meta_text, secrets) is not None
        or find_secret_field("\n".join(_strings(meta)), secrets) is not None
    ):
        logger.error("mcp tool page data refused tool=%s", name)
        return _page_error(_PAGE_DATA_REFUSED)
    result["_meta"] = meta
    return None


def _finish_tool_result(
    entry: Any,
    name: str,
    artifact: Any,
    page_data: dict[str, Any] | None = None,
    *,
    app: Any = None,
) -> dict[str, Any]:
    """Fold a tool's (or a ``resume_handler``'s) return into the tools/call
    result: emits coercion, None artifact, outputSchema rules, structuredContent
    (GH-224 moved this out of ``_handle_tools_call`` so both returns share it).

    GH-291: ``page_data`` (from ``invoke_any(with_page_data=True)``, or a
    ``ToolResult`` still wrapping ``artifact``, as a ``resume_handler`` returns
    it) becomes ``_meta`` on a successful result only."""
    artifact, peeled = peel_tool_result(artifact)
    if page_data is None:
        page_data = peeled
    if isinstance(artifact, Reusable):
        artifact = artifact.value
    emits_members = entry.decl.emits_types
    # RT-001/RT-002: a drained async-generator with no terminal yield resolves
    # to ToolTerminalResult(value=None) (registry.py's invoke_gen), and a plain
    # coroutine tool may simply `return None` — symmetric cases, and this holds
    # REGARDLESS of whether the tool declares `emits`. loop.py's run_loop folds
    # this identical None result into a SUCCESS toolResult
    # (fold_result_content(None) -> {"text": ""}, status "success") on the
    # A2A/AG-UI surfaces. §5.6 requires Tier-1 tools to behave identically
    # across surfaces, so MCP must not diverge into isError: true here — that
    # would make the same void tool call succeed over A2A/AG-UI yet fail over
    # MCP. _tool_text(None) below folds to "" (not the literal "None"); no
    # structuredContent is emitted (the SC-C1 coercion attempt below is
    # skipped for a None artifact, so `emits_type.model_validate(None)` is
    # never reached to raise), which is spec-consistent: MCP §4 only requires
    # structuredContent when the tool actually produces output to describe.
    if artifact is None:
        logger.info(
            "mcp tool produced no result tool=%s emits_declared=%s",
            name,
            bool(emits_members),
        )
    elif emits_members and not isinstance(artifact, BaseModel):
        # SC-C1: if the tool declares emits but the artifact is a raw dict/scalar,
        # attempt to coerce it into the declared emits model so structuredContent
        # can be emitted (MCP §4 MUST when outputSchema is advertised).
        # GH-225: members are tried in declaration order; the first that
        # validates wins. Per-member ValidationError text carries raw tool
        # output, so only exception type names are kept (SI-2).
        coerced: BaseModel | None = None
        failure_types: list[str] = []
        for member in emits_members:
            try:
                coerced = member.model_validate(artifact)
                break
            except Exception as member_exc:
                failure_types.append(type(member_exc).__name__)
        if coerced is not None:
            artifact = coerced
        else:
            exc_types = ",".join(failure_types)
            # MCP §4: structuredContent MUST be present when outputSchema is declared.
            # Coercion failure → surface as isError so clients can detect the contract
            # violation rather than receiving a silent success with no structuredContent.
            # SI-2: tool name and exc type go to the structured log only — never echoed
            # to the caller in the isError text.
            logger.warning(
                "mcp tool output coercion failed tool=%s exc_type=%s",
                name,
                exc_types,
            )
            return {
                "content": [{"type": "text", "text": "tool output coercion failed"}],
                "isError": True,
            }

    elif emits_members and match_emits_type(emits_members, artifact) is None:
        # LRN-469: a model of an undeclared type under an advertised
        # outputSchema can neither carry conforming structuredContent nor
        # succeed without it (MCP §4), so it is a tool fault. SI-2: the type
        # name goes to the log only.
        logger.warning(
            "mcp tool output type not declared in emits tool=%s type=%s",
            name,
            type(artifact).__name__,
        )
        return {
            "content": [{"type": "text", "text": "tool output does not match its declared type"}],
            "isError": True,
        }

    result: dict[str, Any] = {
        "content": [{"type": "text", "text": _tool_text(artifact)}],
        "isError": False,
    }
    # structuredContent ONLY when the tool declares emits, whether or not
    # tools/list lists its outputSchema (GH-287), and only
    # when the artifact actually is a model we can serialize against it.
    # RTGA-001: MarketBriefing is the sole prose-exception type. On the
    # AG-UI/A2A wire its value is a bare markdown string (to_markdown()),
    # never the field dict (wire()) — see DESIGN §4.3: "MarketBriefing is
    # the only type whose wire data is a markdown string — the translator
    # emits model.to_markdown(), never model_dump()."
    # GH-105: on THIS (MCP) surface, MCP 2025-06-18 requires structuredContent
    # to always be a JSON object, so the markdown is wrapped as
    # {"markdown": to_markdown()}; content[0].text still carries the raw
    # markdown unchanged, and the AG-UI/A2A bare-string wire contract
    # (translator.py) is untouched.
    if (
        entry.output_schema() is not None
        and isinstance(artifact, BaseModel)
    ):
        if isinstance(artifact, MarketBriefing):
            dumped: Any = {"markdown": artifact.to_markdown()}
        elif isinstance(artifact, ContentModel):
            wired = artifact.wire()
            try:
                # Same coercion as the A2A DataPart and AG-UI frames (no
                # fallback=): Decimal/datetime/UUID become strings.
                dumped = to_jsonable_python(wired)
            except Exception as exc:
                logger.warning("mcp tool output conversion failed: %s", type(exc).__name__)
                dumped = None
            # MCP 2025-06-18: structuredContent is always a JSON object.
            if not isinstance(dumped, dict):
                logger.error("mcp tool output not serializable tool=%s", name)
                return {
                    "content": [{"type": "text", "text": "tool output not serializable"}],
                    "isError": True,
                }
            dumped = _restore_required_nulls(artifact, dumped)
        else:
            dumped = _restore_required_nulls(
                artifact,
                artifact.model_dump(mode="json", by_alias=True, exclude_none=True),
            )
        result["structuredContent"] = dumped
    # GH-173: a value that bypassed validation (model_construct, assignment
    # after construction, a domain list[float]) can still hold nan/inf here.
    # The strict writers would refuse it and the route would 500 or drop the
    # reply. A tool fault is a RESULT on this surface (§5.5), so report it as
    # isError with fixed text; log the tool name only, never the value (SI-2).
    if not _is_writable(result):
        logger.error("mcp tool output not serializable tool=%s", name)
        return {
            "content": [{"type": "text", "text": "tool output not serializable"}],
            "isError": True,
        }
    if page_data is not None:
        failure = _attach_page_data(app, entry, name, result, page_data)
        if failure is not None:
            return failure
    return result


async def _handle_tools_call(
    app: Any, params: dict[str, Any], call: CallState | None = None
) -> dict[str, Any]:
    """Validate → invoke → fold. Protocol-shape faults surface via sentinels:
    - ``__jrpc_error__``: invalid-params (-32602) — missing/non-string name,
      non-dict arguments.
    - ``__jrpc_unknown_tool__``: invalid-params (-32602, per the MCP spec) —
      unknown tool name (Tier 2 tools are indistinguishable from unknown on this surface, §5.6).
    Anything raised INSIDE the tool — AgentError or otherwise — is an
    ``isError: true`` RESULT, never a JSON-RPC error (§5.5)."""
    name = params.get("name")
    if not isinstance(name, str) or not name:
        return {"__jrpc_error__": "tools/call requires a 'name' string"}
    arguments = params.get("arguments")
    if arguments is None:
        arguments = {}
    if not isinstance(arguments, dict):
        return {"__jrpc_error__": "tools/call 'arguments' must be an object"}

    skills = _mcp_skills(app) if name == _LOAD_SKILL and _skills_mode(app) == "tool" else []
    if skills:
        requested = arguments.get("name")
        bad_keys = [str(k) for k in arguments if k != "name"]
        if bad_keys:
            # SI-2/GH-196: the registry's argument-error shape; key names only
            # (C-050 sanitises them), never a value.
            text = safe_validation_message(
                _LOAD_SKILL, _unknown_argument_error(bad_keys, tool_name=_LOAD_SKILL).validation_error
            )
            return {"content": [{"type": "text", "text": text}], "isError": True}
        if not isinstance(requested, str):
            # Missing or non-string name: pydantic's own error, so the text
            # says "required"/"expected a string", not "unknown argument".
            try:
                _LoadSkillArgs.model_validate(arguments)
            except ValidationError as exc:
                text = safe_validation_message(_LOAD_SKILL, exc)
                return {"content": [{"type": "text", "text": text}], "isError": True}
        for skill in skills:
            if isinstance(requested, str) and skill.name == requested:
                return {"content": [{"type": "text", "text": skill.body}], "isError": False}
        # SI-2: fixed text, the requested name is never echoed or logged.
        return {
            "content": [{"type": "text", "text": _SKILL_NOT_FOUND}],
            "isError": True,
        }

    entry = app.state.registry.get(name)
    # A Tier 2 tool must be indistinguishable from an unknown name on this
    # surface (§5.6 — MCP exposes Tier 1 only).
    if (
        entry is None
        or entry.tier != 1
        or (entry.app_only and app.state.settings.mcp_apps == "off")
    ):
        # SI-2: never reflect user-supplied tool name in error text.
        return {"__jrpc_unknown_tool__": "tool not found"}
    if call is not None:
        call.tool = name

    timeout = resolve_tool_timeout(name, entry, app.state.loop_policies)
    try:
        # RT-001: dispatch through the shared ToolEntry.invoke_any() helper
        # (registry.py) rather than re-implementing the is_generator branch
        # here — it also resolves a long_running=True coroutine tool's
        # DeferredResult inline (tools/call has no background task delivery
        # channel to hand it off to, unlike agent/runner.py), under the
        # SAME single timeout deadline as the initial invoke/drain (RT-003:
        # the handle gets only the REMAINING budget, never a fresh `timeout`
        # seconds on top) — never folding the DeferredResult itself (its
        # repr, including the raw handle coroutine object, must never reach
        # the wire, and the handle must never be silently dropped unawaited).
        artifact, page_data = await entry.invoke_any(
            arguments, app.state.adapters, timeout=timeout, with_page_data=True
        )
    except ToolInterrupt as interrupt:
        if call is not None:
            return await _elicit_interrupt(app, call, entry, name, timeout, interrupt)
        return _interrupt_result(name, interrupt)
    except Exception as exc:
        return _tool_failure(exc, name, entry, timeout)
    return _finish_tool_result(entry, name, artifact, page_data, app=app)


# ---------------------------------------------------------------------------
# Streamable HTTP — POST / GET / DELETE /mcp
# ---------------------------------------------------------------------------


def _is_jsonrpc_response(message: dict[str, Any]) -> bool:
    """result|error and no method: a client replying to a server request (id may be null)."""
    return "method" not in message and ("result" in message or "error" in message)


def _declares_form_elicitation(initialize: dict[str, Any]) -> bool:
    """``capabilities.elicitation`` present and form-capable: ``{}`` counts as
    form mode; a declaration naming only ``url`` does not (GH-224)."""
    params = initialize.get("params")
    caps = params.get("capabilities") if isinstance(params, dict) else None
    declared = caps.get("elicitation") if isinstance(caps, dict) else None
    return isinstance(declared, dict) and (not declared or "form" in declared)


def _version_at_least(version: str, floor: str) -> bool:
    """Position compare in the newest-first ``SUPPORTED_PROTOCOL_VERSIONS``
    (LRN-191), never a date string compare."""
    return SUPPORTED_PROTOCOL_VERSIONS.index(version) <= SUPPORTED_PROTOCOL_VERSIONS.index(floor)


def _elicitation_trigger(request: Request, session_id: str, live_version: str) -> bool:
    """The three GH-224 conditions. ``live_version`` came from ``_session_alive``
    (ownership + touch); the stored capability is read only after it."""
    if live_version not in SUPPORTED_PROTOCOL_VERSIONS:
        return False
    if not _version_at_least(live_version, _ELICITATION_MIN_VERSION):
        return False
    if "text/event-stream" not in request.headers.get("accept", "").lower():
        return False
    return _session_elicitation(request.app).get(session_id, False)


def _elicit_text_result(text: str) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": text}], "isError": True}


async def _elicit_interrupt(
    app: Any,
    call: CallState,
    entry: Any,
    name: str,
    timeout: float,
    interrupt: ToolInterrupt,
) -> dict[str, Any]:
    """GH-224: ask the user through ``elicitation/create`` and fold the answer
    back. Runs inside the SSE-mode worker. Every path that cannot elicit ends
    with today's interrupt isError (the same object JSON mode sends)."""
    # Phase move body -> wait is refused after a disconnect: no entry, no frame.
    if call.disconnected:
        logger.info("mcp elicitation skipped, client gone tool=%s", name)
        return _interrupt_result(name, interrupt)
    # SI-4: an auth interrupt never elicits (runner.py's substring test,
    # case-insensitive as the action gate applies it).
    if "auth" in str(interrupt.reason).lower():
        return _interrupt_result(name, interrupt)
    requested = convert_schema(interrupt.response_schema)
    if requested is None:
        logger.info("mcp elicitation schema not convertible tool=%s", name)
        return _interrupt_result(name, interrupt)
    params: dict[str, Any] = {
        "message": safe_line_text(str(interrupt.message), max_len=TITLE_TEXT_MAX_LEN)
        or _MCP_INTERRUPT_FALLBACK,
        "requestedSchema": requested,
    }
    if _version_at_least(call.version, _ELICITATION_FORM_MODE_VERSION):
        params["mode"] = "form"
    request_id = secrets.token_urlsafe(16)
    try:
        wire = dumps_strict(
            {"jsonrpc": "2.0", "id": request_id, "method": "elicitation/create", "params": params}
        )
    except (ValueError, TypeError):
        logger.info("mcp elicitation request not serializable tool=%s", name)
        return _interrupt_result(name, interrupt)
    table = _pending_table(app)
    future = table.add(request_id, call.owner, call.session_id, call.call_id, call.rpc_id)
    if future is None:
        logger.info("mcp elicitation refused, too many pending tool=%s", name)
        return _interrupt_result(name, interrupt)
    call.request_id = request_id
    call.phase = "wait"
    call.put(sse_data(wire))
    try:
        answer = await asyncio.wait_for(future, app.state.settings.mcp_elicitation_timeout_seconds)
    except asyncio.TimeoutError:
        # MCP cancellation: tell the client its form is no longer wanted
        # before the final response ends the stream.
        call.put(
            sse_data(
                dumps_strict(
                    {
                        "jsonrpc": "2.0",
                        "method": "notifications/cancelled",
                        "params": {"requestId": request_id},
                    }
                )
            )
        )
        return _elicit_text_result(MCP_ELICIT_NO_ANSWER)
    except ElicitationDisconnected:
        logger.info("mcp elicitation abandoned, client gone tool=%s", name)
        return _elicit_text_result(MCP_ELICIT_CANCELLED)
    except ElicitationCancelled:
        return _elicit_text_result(MCP_ELICIT_CANCELLED)
    finally:
        table.discard(request_id)
    # The phase flips in the same step the accept is taken (no await between).
    call.phase = "resume"
    reply = answer.message
    if "error" in reply:
        return _elicit_text_result(MCP_ELICIT_ERROR)
    result = reply.get("result")
    action = result.get("action") if isinstance(result, dict) else None
    if action == "decline":
        return _elicit_text_result(MCP_ELICIT_DECLINED)
    if action == "cancel":
        return _elicit_text_result(MCP_ELICIT_CANCELLED)
    if action != "accept" or not isinstance(result, dict):
        return _elicit_text_result(MCP_ELICIT_INVALID)
    content = result.get("content")
    if content is None:
        content = {}
    if not validate_content(requested, content):
        return _elicit_text_result(MCP_ELICIT_INVALID)
    handler = interrupt.resume_handler
    if handler is None:
        # User content never goes through _finish_tool_result / emits coercion.
        if entry.decl.emits_types:
            return _elicit_text_result(MCP_ELICIT_NO_HANDLER_EMITS)
        # The envelope agent/loop.py folds for a handler-less resume. The
        # reason is tool-authored; sanitized like today's interrupt log.
        try:
            body = dumps_strict(
                {"interrupt": sanitize_text(str(interrupt.reason)), "user_response": content}
            )
        except (ValueError, TypeError):
            logger.error("mcp elicitation content not serializable tool=%s", name)
            return _elicit_text_result("tool output not serializable")
        if len(body) > _ELICIT_CONTENT_MAX_CHARS:
            return _elicit_text_result(MCP_ELICIT_TOO_LARGE)
        return {"content": [{"type": "text", "text": body}], "isError": False}
    try:
        enforce_tool_access(entry.decl, answer.identity)
    except ToolAccessDenied as denied:
        return _tool_failure(denied, name, entry, timeout, resumed=True)
    try:
        artifact = await asyncio.wait_for(handler({"status": None, "payload": content}), timeout)
    except ToolInterrupt:
        logger.info("mcp elicitation re-raised, answering with the first interrupt tool=%s", name)
        return _interrupt_result(name, interrupt)
    except Exception as exc:
        return _tool_failure(exc, name, entry, timeout, resumed=True)
    return _finish_tool_result(entry, name, artifact, app=app)


async def _open_answer_stream(
    request: Request,
    message: dict[str, Any],
    identity: Identity,
    owner: str,
    session_id: str,
    version: str,
    base_headers: dict[str, str],
) -> StreamingResponse | None:
    """GH-224 SSE answer mode for ``tools/call``. Admits the call against its
    own budget (``_answer_streams()``, never the GET budget); ``None`` (budget
    full) means: answer in JSON mode, never 429."""
    app = request.app
    streams = _answer_streams(app)
    await _prune_get_streams(streams)
    if len(streams) >= _MAX_ANSWER_STREAMS or count_for_owner(
        streams, owner
    ) >= _max_answer_streams_per_identity(app):
        params = message.get("params")
        tool = params.get("name") if isinstance(params, dict) else None
        # SI-2: only a registry-resolved name is logged, never caller text.
        known = isinstance(tool, str) and app.state.registry.get(tool) is not None
        logger.info("mcp answer stream budget full, JSON fallback tool=%s", tool if known else "-")
        return None
    forwarded = forwarding.parse_header(request.headers.get(forwarding.HEADER_NAME))
    request_task = asyncio.current_task()
    assert request_task is not None
    call = CallState(uuid.uuid4().hex, session_id, owner, version)
    table = _pending_table(app)
    request_id = message.get("id")
    call.rpc_id = request_id

    def _free() -> None:
        # Idempotent, sync, event-loop thread. Only reached once no work runs.
        streams.pop(call.call_id, None)
        table.drop_call(call.call_id)
        if call.anchor is not None and not call.anchor.done():
            call.anchor.cancel()

    async def release() -> None:
        call.ended = True
        if not call.delivered:
            # The response cycle is over without the final frame (Starlette
            # cancelled the body task while the generator sat suspended at a
            # yield, so its own `finally` has not run): same as a disconnect.
            call.disconnected = True
            table.drop_call(call.call_id)
        if call.worker is None or call.worker.done():
            _free()

    def _worker_done(_task: "asyncio.Task[None]") -> None:
        if call.ended or request_task.done():
            _free()

    async def _anchor(worker: "asyncio.Task[None]") -> None:
        await asyncio.wait({request_task, worker})

    async def _sse_worker() -> None:
        identity_token = bind_identity(identity)
        credentials_token = forwarding.bind(forwarded)
        try:
            try:
                response = await _dispatch(app, message, call)
                if response is None:
                    response = _error(None, _INVALID_REQUEST, "invalid request")
                frame = dumps_strict(_writable_response(response))
            except Exception as exc:
                # SI-2: class name and frame locations only, never str(exc).
                logger.error(
                    "mcp stream response failed error_type=%s frames=%s",
                    type(exc).__name__,
                    frame_locations(exc),
                )
                safe_id = request_id if _is_writable(request_id) else None
                frame = dumps_strict(_error(safe_id, _INTERNAL_ERROR, "internal error"))
            call.put(sse_data(frame), final=True)
        finally:
            unbind_identity(identity_token)
            forwarding.unbind(credentials_token)

    async def stream() -> AsyncIterator[bytes]:
        final_sent = False
        try:
            worker = asyncio.create_task(_sse_worker())
            call.worker = worker
            call.anchor = asyncio.create_task(_anchor(worker))
            slot = streams.get(call.call_id)
            if slot is not None:
                slot.owning_task = call.anchor
            worker.add_done_callback(_worker_done)
            while True:
                getter = asyncio.ensure_future(call.queue.get())
                try:
                    await asyncio.wait(
                        {getter, worker},
                        timeout=sse_mod.STREAM_HEARTBEAT_SECONDS,
                        return_when=asyncio.FIRST_COMPLETED,
                    )
                finally:
                    if not getter.done():
                        getter.cancel()
                if not getter.done() or getter.cancelled():
                    if worker.done() and call.queue.empty():
                        # The worker ended (e.g. a leaked CancelledError)
                        # without its final frame: end the stream here.
                        logger.error("mcp stream worker ended without a response")
                        final_sent = True
                        call.delivered = True
                        safe_id = request_id if _is_writable(request_id) else None
                        yield sse_data(dumps_strict(_error(safe_id, _INTERNAL_ERROR, "internal error")))
                        return
                    if worker.done():
                        continue
                    if call.phase == "wait" and call.request_id is not None:
                        if _session_alive(_sessions(app), session_id, owner) is None:
                            table.fail(call.request_id, ElicitationCancelled())
                    yield HEARTBEAT
                    continue
                frame, final = getter.result()
                if final:
                    final_sent = True
                    call.delivered = True
                yield frame
                if final:
                    return
        finally:
            if not final_sent:
                call.disconnected = True
                if call.request_id is not None:
                    table.fail(call.request_id, ElicitationDisconnected())

    streams[call.call_id] = StreamSlot(owner=owner, owning_task=request_task, release=release)
    headers = {**SSE_HEADERS, **base_headers}
    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers=headers,
        background=BackgroundTask(release),
    )



@router.post("/", include_in_schema=False)
@router.post("")
async def mcp_post(
    request: Request, identity: Identity = Depends(require_identity)
) -> Response:
    guard_origin(request)
    sessions = _sessions(request.app)
    _prune_sessions(sessions)
    owner = _identity_key(identity)

    # GH-273: early exits echo the version of a session the caller OWNS (an
    # unknown, expired or other-owner id gets the newest, SI-5). touch=False:
    # a request rejected here must not refresh the session's last-seen.
    early_id = request.headers.get(_SESSION_ID_HEADER)
    session_version: str | None = None
    if early_id is not None and len(early_id) <= 64:
        session_version = _check_mcp_session(
            request.app, early_id, owner, touch=False, peek=True, quiet=True
        )
    early_headers = {
        _PROTOCOL_VERSION_HEADER: (
            session_version
            if session_version in SUPPORTED_PROTOCOL_VERSIONS
            else SUPPORTED_PROTOCOL_VERSIONS[0]
        )
    }

    # MCP Streamable HTTP 2025-06-18 §3.2.1: clients MUST send
    # Content-Type: application/json.  Reject non-conforming requests with 415;
    # a missing header passes through (dev tools often omit it), and the compare
    # is case-insensitive and also takes a +json type (is_json_content_type).
    ct = request.headers.get("content-type", "")
    if ct and not is_json_content_type(ct):
        return JSONResponse(
            status_code=415,
            content={"error": "Content-Type must be application/json"},
            headers=early_headers,
        )

    # RTGA-006: parse the message FIRST so we can determine is_initialize before
    # validating MCP-Protocol-Version.  initialize must bypass the version-header
    # 400 and proceed to body-level negotiation (DESIGN §5.5).
    try:
        raw = await read_capped_body(request, _MAX_BODY_BYTES)
    except BodyTooLarge:
        return JSONResponse(
            status_code=413, content={"error": "request body too large"},
            headers=early_headers,
        )
    try:
        message = loads_strict(raw.decode("utf-8")) if raw else {}
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        return JSONResponse(
            content=_error(None, _PARSE_ERROR, _parse_failure_text(exc)),
            headers=early_headers,
        )
    if not isinstance(message, dict):
        return JSONResponse(
            content=_error(None, _INVALID_REQUEST, "invalid request"),
            headers=early_headers,
        )

    is_initialize = message.get("method") == "initialize"

    # RTGA-006: validate MCP-Protocol-Version only on post-init requests.  An
    # initialize request must always proceed — the negotiation result in the
    # response body is authoritative, so even a future/unsupported header value
    # is not grounds for 400 here.
    version = _negotiated_version(request)
    if version is None and not is_initialize:
        # Present but unrecognized → 400 (spec); an ABSENT header is resolved
        # below, after the session checks (GH-200).
        return JSONResponse(
            status_code=400,
            content={"error": "unsupported MCP-Protocol-Version"},
            headers=early_headers,
        )
    # Absent/unrecognized on initialize: fall back to our highest so
    # base_headers is always a valid version string.
    effective_version = (
        version
        if isinstance(version, str)
        else SUPPORTED_PROTOCOL_VERSIONS[0]
    )
    base_headers = {_PROTOCOL_VERSION_HEADER: effective_version}

    # Session lifecycle: an unknown/expired Mcp-Session-Id is a 404 — except
    # for initialize itself, the recovery path after a server restart.
    presented_session = request.headers.get(_SESSION_ID_HEADER)
    # SI-3: cap header length before any lookup — server-issued ids are sealed
    # tokens (51 chars, GH-293); 64 chars bounds memory and comparison cost. Value is never logged or echoed (SI-2).
    if presented_session is not None and len(presented_session) > 64:
        return JSONResponse(
            status_code=400,
            content={"error": "invalid session id"},
            headers=base_headers,
        )
    live_version: str | None = None
    if presented_session is not None and not is_initialize:
        live_version = _check_mcp_session(request.app, presented_session, owner, peek=True)
        if live_version is None:
            return JSONResponse(
                status_code=404, content={"error": "session not found"}, headers=base_headers
            )
        # GH-273: decided only from the owner-checked lookup above, so it is
        # never an existence/version oracle for another identity's session.
        if isinstance(version, str) and version != live_version:
            return JSONResponse(
                status_code=400,
                content={"error": "unsupported MCP-Protocol-Version"},
                headers={_PROTOCOL_VERSION_HEADER: SUPPORTED_PROTOCOL_VERSIONS[0]},
            )
        # GH-295: register a revived id only after the 400 check passed.
        _commit_revived_session(request.app, presented_session, owner)
    # GH-200: absent header on a non-initialize request → the version the
    # session negotiated at initialize, else 2025-03-26. Only values from
    # SUPPORTED_PROTOCOL_VERSIONS are ever echoed.
    if version is _HEADER_ABSENT and not is_initialize:
        fallback = "2025-03-26"
        if live_version in SUPPORTED_PROTOCOL_VERSIONS:
            fallback = live_version
        base_headers = {_PROTOCOL_VERSION_HEADER: fallback}

    if _is_jsonrpc_response(message):
        # GH-224: only after require_identity and the owner-checked
        # _session_alive above (live_version is None for a session-less POST).
        if live_version is not None and presented_session is not None:
            if not _pending_table(request.app).resolve(
                message.get("id"), owner, presented_session, message, identity
            ):
                logger.info("mcp client response ignored")
        return Response(status_code=202, headers=base_headers)

    if (
        message.get("method") == "notifications/cancelled"
        and live_version is not None
        and presented_session is not None
    ):
        # GH-224: the protocol's cancel channel for a parked SSE-mode tools/call.
        cancelled = message.get("params")
        if isinstance(cancelled, dict):
            _pending_table(request.app).cancel_call(
                cancelled.get("requestId"), owner, presented_session
            )

    if (
        message.get("method") == "tools/call"
        and presented_session is not None
        and live_version is not None
        and _elicitation_trigger(request, presented_session, live_version)
    ):
        streamed = await _open_answer_stream(
            request, message, identity, owner, presented_session, live_version, base_headers
        )
        if streamed is not None:
            return streamed

    # Per-call forwarded credentials are request-scoped: bind around dispatch
    # (synchronous, same task as the tool invoke) and unbind in finally.
    token = forwarding.bind(forwarding.parse_header(request.headers.get(forwarding.HEADER_NAME)))
    identity_token = bind_identity(identity)
    try:
        response = await _dispatch(request.app, message)
    finally:
        unbind_identity(identity_token)
        forwarding.unbind(token)

    # Notifications → 202 Accepted, empty.
    if response is None:
        return Response(status_code=202, headers=base_headers)

    response = _writable_response(response)
    headers = dict(base_headers)
    if is_initialize and "result" in response:
        # GH-201 (reverses RTGA-010 evict-all): evict only the session this
        # initialize replaces — the presented id, if live AND owned by the
        # caller. A foreign id is never touched (owner binding).
        if presented_session is not None:
            replaced = sessions.get(presented_session)
            if replaced is not None and replaced[1] == owner:
                _remove_session(sessions, presented_session)
            _deny_session(request.app, presented_session, owner)
        _evict_identity_lru(sessions, owner, _max_sessions_per_identity(request.app))
        negotiated_ver = response["result"].get("protocolVersion")
        session_version = (
            negotiated_ver if negotiated_ver in SUPPORTED_PROTOCOL_VERSIONS else "2025-03-26"
        )
        elicits = _declares_form_elicitation(message)
        session_id = _seal_session_id(
            _session_key(request.app), owner, session_version, elicits
        )
        sessions[session_id] = (time.time(), owner, session_version)  # bound to the caller
        sessions.elicitation[session_id] = elicits
        _prune_sessions(sessions)
        headers[_SESSION_ID_HEADER] = session_id
        # P6-00: override the response version header with the negotiated
        # version from the initialize result body (the request may have carried
        # no MCP-Protocol-Version header, so base_headers holds the fallback
        # default; the body always contains the real negotiated version).
        if negotiated_ver:
            headers[_PROTOCOL_VERSION_HEADER] = negotiated_ver

    return JSONResponse(content=response, headers=headers)


@router.get("/", response_model=None, include_in_schema=False)
@router.get("", response_model=None)
async def mcp_get(
    request: Request, identity: Identity = Depends(require_identity)
) -> StreamingResponse | JSONResponse:
    """Server→client SSE channel. We send no server-initiated messages
    (``listChanged: false``) so the stream is idle heartbeats — but it MUST
    exist: Claude.ai Desktop treats the connection as established only once
    this GET returns 200 text/event-stream (LRN-053; 405 breaks it)."""
    guard_origin(request)

    # GH-111: mirror mcp_post's validation — a present-but-unrecognized
    # MCP-Protocol-Version must 400 here too; absent is allowed (no
    # negotiation body to validate against on this verb).  The message names
    # the ACTUAL trigger (present-but-unrecognized): an absent header is
    # accepted here (as on mcp_post since GH-200), so "header required" would
    # misdirect a client that DID send a version (RT-005).
    if _negotiated_version(request) is None:
        return JSONResponse(
            status_code=400,
            content={"error": "unsupported MCP-Protocol-Version"},
            headers={_PROTOCOL_VERSION_HEADER: SUPPORTED_PROTOCOL_VERSIONS[0]},
        )

    # GH-221: same Mcp-Session-Id checks as mcp_post. Static bodies (SI-2); an
    # other-owner session is indistinguishable from an unknown one (SI-5).
    presented_session = request.headers.get(_SESSION_ID_HEADER)
    if presented_session is not None:
        if len(presented_session) > 64:
            return JSONResponse(
                status_code=400,
                content={"error": "invalid session id"},
                headers={_PROTOCOL_VERSION_HEADER: SUPPORTED_PROTOCOL_VERSIONS[0]},
            )
        sessions = _sessions(request.app)
        _prune_sessions(sessions)
        if (
            _check_mcp_session(
                request.app, presented_session, _identity_key(identity), peek=True
            )
            is None
        ):
            return JSONResponse(
                status_code=404,
                content={"error": "session not found"},
                headers={_PROTOCOL_VERSION_HEADER: SUPPORTED_PROTOCOL_VERSIONS[0]},
            )

    # GH-143: cap concurrent open heartbeat streams — global cap first (bounds
    # total process load, shared with mcp_sse below), then per-identity cap
    # (one caller can't consume every other tenant's share) — BEFORE the
    # StreamingResponse is created. See _MAX_GET_STREAMS's comment for why
    # this rejects rather than evicts.
    streams = _get_streams(request.app)
    # RT-001: reclaim any slot layers 1/2 in _get_streams()'s docstring missed
    # — keyed on owning-task liveness, not elapsed time — before checking the
    # cap against it.
    await _prune_get_streams(streams)
    if len(streams) >= _MAX_GET_STREAMS:
        return JSONResponse(
            status_code=429,
            content={"error": "too many concurrent MCP GET streams"},
            headers={
                "Retry-After": "5",
                _PROTOCOL_VERSION_HEADER: SUPPORTED_PROTOCOL_VERSIONS[0],
            },
        )
    owner = _identity_key(identity)
    owner_count = count_for_owner(streams, owner)
    if owner_count >= _max_streams_per_identity(request.app):
        return JSONResponse(
            status_code=429,
            content={"error": "too many concurrent MCP GET streams for this identity"},
            headers={
                "Retry-After": "5",
                _PROTOCOL_VERSION_HEADER: SUPPORTED_PROTOCOL_VERSIONS[0],
            },
        )
    if presented_session is not None:
        # GH-295: register a revived id only after both 429 checks passed.
        _commit_revived_session(request.app, presented_session, owner)
    stream_id = uuid.uuid4().hex
    # RT-001: the ASGI request task itself is the liveness fact _prune_get_streams
    # keys on — it stays not-done for the entire response cycle, StreamingResponse
    # body and background task included, so a still-open stream is never mistaken
    # for a stale one no matter how long it has held its connection.
    owning_task = asyncio.current_task()
    assert owning_task is not None

    async def release() -> None:
        # The COMPLETE teardown for this slot — this route registers nothing
        # else, so it is a single pop. Idempotent: all three release layers
        # (heartbeats()'s finally, the BackgroundTask, _prune_get_streams)
        # call this same callable.
        #
        # RT-001: MUST be `async def`, not `def` — Starlette's BackgroundTask
        # dispatches a plain `def` via run_in_threadpool (an AnyIO worker
        # thread), which would mutate `streams` (event-loop-owned state the
        # loop concurrently iterates in `_prune_get_streams` and the
        # per-identity `owner_count` scan above) off-loop, racing that
        # iteration and able to raise "dict mutated during iteration".
        # `async def` makes Starlette await it in-loop instead.
        streams.pop(stream_id, None)

    streams[stream_id] = StreamSlot(owner=owner, owning_task=owning_task, release=release)

    # Last-Event-ID not implemented: server emits no server-initiated messages (listChanged=False), so nothing to resume.
    async def heartbeats() -> AsyncIterator[bytes]:
        try:
            # Padding comment forces proxy buffers to flush the first chunk so
            # the client marks the channel open immediately.
            yield b": " + b"x" * 256 + b"\n\n"
            while True:
                if await request.is_disconnected():
                    return
                await asyncio.sleep(_HEARTBEAT_SECONDS)
                yield HEARTBEAT
        finally:
            # Fast path — fires on any disconnect/cancellation once the
            # generator body has actually started running.
            await release()

    return StreamingResponse(
        heartbeats(),
        media_type="text/event-stream",
        headers=dict(SSE_HEADERS),
        background=BackgroundTask(release),
    )


@router.delete("/", include_in_schema=False)
@router.delete("")
async def mcp_delete(
    request: Request, identity: Identity = Depends(require_identity)
) -> Response:
    """Session termination — idempotent (an already-gone id is still 204).
    Only the owning caller can terminate a session; a mismatch is a silent
    no-op 204 so one caller can never delete another's session."""
    guard_origin(request)
    # GH-111: mirror mcp_post / mcp_get's validation — a present-but-
    # unrecognized MCP-Protocol-Version must 400 here too; absent is allowed.
    # Message names the actual trigger (present-but-unrecognized), since an
    # absent header is accepted on this verb — "header required" would mislead
    # a client that DID send a version (RT-005).
    if _negotiated_version(request) is None:
        return JSONResponse(
            status_code=400,
            content={"error": "unsupported MCP-Protocol-Version"},
            headers={_PROTOCOL_VERSION_HEADER: SUPPORTED_PROTOCOL_VERSIONS[0]},
        )
    session_id = request.headers.get(_SESSION_ID_HEADER)
    # SI-3: cap header length before any lookup — mirrors mcp_post() (line 517)
    # and mcp_messages() (line 700). A value over 64 chars can never be a
    # server-issued sealed id (51 chars, GH-293), so reject it with 400 rather than
    # letting an oversized id fall through to a silent idempotent 204.
    if session_id is not None and len(session_id) > 64:
        return JSONResponse(
            status_code=400,
            content={"error": "invalid session id"},
            headers={_PROTOCOL_VERSION_HEADER: SUPPORTED_PROTOCOL_VERSIONS[0]},
        )
    if session_id:
        sessions = _sessions(request.app)
        owner = _identity_key(identity)
        rec = sessions.get(session_id)
        if rec is not None and rec[1] == owner:
            _remove_session(sessions, session_id)
        _deny_session(request.app, session_id, owner)
    return Response(status_code=204)


# ---------------------------------------------------------------------------
# Legacy SSE transport — GET /mcp/sse + POST /mcp/messages
# ---------------------------------------------------------------------------


@router.get("/sse", response_model=None)
async def mcp_sse(
    request: Request, identity: Identity = Depends(require_identity)
) -> StreamingResponse | JSONResponse:
    """Legacy HTTP+SSE pair: announce the session-bound messages endpoint as
    the first event; JSON-RPC responses ride this channel as message events.

    RT-001 (GH-143 follow-up): this is an authenticated, indefinitely-held
    text/event-stream identical in kind to mcp_get's — it must be admitted
    under the SAME global + per-identity budget (_get_streams(), see its
    docstring), checked BEFORE the StreamingResponse is created, and rejected
    (never evicted) once at capacity. See _MAX_GET_STREAMS's comment for the
    reject-over-evict rationale, including why evict-oldest here specifically
    was also a cross-tenant DoS on other callers' live session routes.
    """
    guard_origin(request)

    streams = _get_streams(request.app)
    await _prune_get_streams(streams)
    if len(streams) >= _MAX_GET_STREAMS:
        return JSONResponse(
            status_code=429,
            content={"error": "too many concurrent MCP GET streams"},
            headers={"Retry-After": "5"},
        )
    owner = _identity_key(identity)
    owner_count = count_for_owner(streams, owner)
    if owner_count >= _max_streams_per_identity(request.app):
        return JSONResponse(
            status_code=429,
            content={"error": "too many concurrent MCP GET streams for this identity"},
            headers={"Retry-After": "5"},
        )

    session_id = uuid.uuid4().hex
    owning_task = asyncio.current_task()
    assert owning_task is not None

    queues = _sse_queues(request.app)
    queue: asyncio.Queue[str] = asyncio.Queue(maxsize=256)

    async def release() -> None:
        # RT-001: the COMPLETE teardown for this slot — this route registers
        # TWO structures under `session_id`, so both are dropped here. All
        # three release layers (stream()'s finally, the BackgroundTask, and
        # _prune_get_streams) call this same callable, so the backstop can
        # never reclaim less than the fast paths do. Idempotent.
        #
        # RT-001: MUST be `async def` — see mcp_get's `release` for why a
        # plain `def` here races the loop's own iteration of `streams` off
        # a threadpool worker thread (Starlette's BackgroundTask dispatch).
        streams.pop(session_id, None)
        queues.pop(session_id, None)

    # Registered together under one key and released together — that pairing
    # is the invariant set(_sse_queues()) ⊆ set(_get_streams()), which is what
    # bounds _sse_queues() by _MAX_GET_STREAMS. No await separates these two
    # statements, so no other task can observe a half-registered session.
    streams[session_id] = StreamSlot(owner=owner, owning_task=owning_task, release=release)
    queues[session_id] = (queue, owner)  # bound to the caller

    async def stream() -> AsyncIterator[bytes]:
        try:
            yield (
                f"event: endpoint\ndata: /mcp/messages?session_id={session_id}\n\n"
            ).encode()
            while True:
                try:
                    payload = await asyncio.wait_for(queue.get(), timeout=_HEARTBEAT_SECONDS)
                except asyncio.TimeoutError:
                    if await request.is_disconnected():
                        return
                    yield HEARTBEAT
                    continue
                yield f"event: message\ndata: {payload}\n\n".encode()
        finally:
            await release()

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers=dict(SSE_HEADERS),
        background=BackgroundTask(release),
    )


@router.post("/messages")
async def mcp_messages(
    request: Request,
    session_id: str,
    identity: Identity = Depends(require_identity),
) -> Response:
    """Same JSON-RPC dispatch as POST /mcp; the response is enqueued onto the
    session's SSE channel and the POST acks with 202. The caller must own the
    session (mismatch → 404, no existence oracle)."""
    guard_origin(request)
    # SI-3: cap query-param length before any lookup — mirrors the 64-char guard
    # in mcp_post() on the Mcp-Session-Id header.  Value is never logged or
    # echoed in the error response (SI-2).
    if session_id and len(session_id) > 64:
        raise HTTPException(status_code=400, detail="session_id too long")
    rec = _sse_queues(request.app).get(session_id)
    if rec is None or rec[1] != _identity_key(identity):
        return JSONResponse(status_code=404, content={"error": "session not found"})
    queue = rec[0]

    # RT-001/RTGA-006: parse the body FIRST so is_initialize can be detected
    # before the MCP-Protocol-Version gate — mirroring mcp_post.
    # An initialize request on the legacy HTTP+SSE path carries no version header
    # on first contact and must not be rejected with 400 before negotiation.
    ct = request.headers.get("content-type", "")
    if ct and not is_json_content_type(ct):
        return JSONResponse(
            status_code=415,
            content={"error": "Content-Type must be application/json"},
            headers={_PROTOCOL_VERSION_HEADER: SUPPORTED_PROTOCOL_VERSIONS[0]},
        )
    try:
        raw = await read_capped_body(request, _MAX_BODY_BYTES)
    except BodyTooLarge:
        return JSONResponse(
            status_code=413, content={"error": "request body too large"},
            headers={_PROTOCOL_VERSION_HEADER: SUPPORTED_PROTOCOL_VERSIONS[0]},
        )
    try:
        message = loads_strict(raw.decode("utf-8")) if raw else {}
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        # RTGA-003: use put_nowait to avoid blocking indefinitely on a full/dead queue.
        try:
            queue.put_nowait(
                dumps_strict(_error(None, _PARSE_ERROR, _parse_failure_text(exc)))
            )
        except asyncio.QueueFull:
            return _queue_full()
        return Response(status_code=202)
    if not isinstance(message, dict):
        try:
            queue.put_nowait(dumps_strict(_error(None, _INVALID_REQUEST, "invalid request")))
        except asyncio.QueueFull:
            return _queue_full()
        return Response(status_code=202)

    is_initialize = message.get("method") == "initialize"

    version = _negotiated_version(request)
    # Legacy path: _HEADER_ABSENT (header omitted) → tolerate for back-compat (§10 SHOULD);
    # None (header present but unrecognized) → 400. Streamable path accepts
    # absent too (GH-200).
    # NOTE: _dispatch() below is version-agnostic — no resolved version value is threaded
    # into it, so this branch is purely an admission check, not a version assumption.
    if version is None and not is_initialize:
        return JSONResponse(
            status_code=400,
            content={"error": "unsupported MCP-Protocol-Version"},
            headers={_PROTOCOL_VERSION_HEADER: SUPPORTED_PROTOCOL_VERSIONS[0]},
        )

    if _is_jsonrpc_response(message):
        return Response(status_code=202)

    token = forwarding.bind(forwarding.parse_header(request.headers.get(forwarding.HEADER_NAME)))
    identity_token = bind_identity(identity)
    try:
        response = await _dispatch(request.app, message)
    finally:
        unbind_identity(identity_token)
        forwarding.unbind(token)
    if response is not None:
        # RTGA-003: put_nowait matches the SDK pattern in tasks/store.py (lines 44-54);
        # await queue.put() would block indefinitely when the SSE consumer is slow or gone.
        try:
            queue.put_nowait(dumps_strict(_writable_response(response)))
        except asyncio.QueueFull:
            return _queue_full()
    return Response(status_code=202)
