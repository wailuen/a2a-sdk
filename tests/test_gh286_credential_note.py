"""GH-286: the MCP credential note depends on the caller's identity kind.

Ruling: https://github.com/wailuen/a2a-sdk/issues/286#issuecomment-7248176960
"""

from __future__ import annotations

import asyncio
import json
import uuid

import pytest

from agent_sdk.auth.context import bind_identity, unbind_identity
from agent_sdk.auth.identity import Identity
from agent_sdk.common.admission import identity_key
from agent_sdk.credentials.card import (
    credential_forwarding_extension,
    forwarding_instructions,
)
from agent_sdk.credentials.forwarding import HEADER_NAME
from agent_sdk.routes.mcp import _handle_initialize, _sse_queues

SHORT = (
    "If a tool reports a configuration or authentication error, the credential "
    "is unavailable — ask the user to configure it rather than retrying."
)
FULL_LITERAL = (
    "This server uses vendor API credentials configured by the operator "
    "(recognized sources and fields — vendorsrc: secret_field). A calling "
    "client may also forward them per request via the X-Agent-Credentials "
    "header; you do not set these yourself. If a tool reports a configuration "
    "or authentication error, the credential is unavailable — ask the user to "
    "configure it rather than retrying. Credential values are never logged or "
    "echoed."
)
AGENT_TEXT = "Agent rule."
_INIT = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {"protocolVersion": "2025-06-18", "capabilities": {}},
}
_ACCEPT = {"Accept": "application/json, text/event-stream"}


def _fields(app):
    app.state.credential_fields = {
        "vendorsrc": [type("F", (), {"name": "secret_field"})()]
    }
    app.state.mcp_instructions = AGENT_TEXT


def _oauth_token(app) -> str:
    return app.state.oauth.mint_token_pair(
        client_id="c-286", scope="", audience=app.state.oauth.canonical_resource
    )["access_token"]


async def _init(client, token: str) -> dict:
    r = await client.post(
        "/mcp", json=_INIT, headers={**_ACCEPT, "Authorization": f"Bearer {token}"}
    )
    assert r.status_code == 200, r.text
    return r.json()["result"]


def _assert_short(instr: str) -> None:
    assert instr == f"{SHORT}\n\n{AGENT_TEXT}"
    for leaked in ("vendorsrc", "secret_field", HEADER_NAME):
        assert leaked not in instr


async def test_oauth_gets_short_note(client, app):
    _fields(app)
    res = await _init(client, _oauth_token(app))
    _assert_short(res["instructions"])


async def test_api_and_service_key_get_full_text(client, app):
    _fields(app)
    full = forwarding_instructions(app.state.credential_fields, restricted=False)
    assert full == FULL_LITERAL
    _, svc = app.state.auth.api_keys.mint("svc", service=True)
    _, plain = app.state.auth.api_keys.mint("plain")
    for token in (client.headers["authorization"].removeprefix("Bearer "), svc, plain):
        res = await _init(client, token)
        assert res["instructions"] == f"{full}\n\n{AGENT_TEXT}"


def test_bootstrap_gets_full_text(app):
    _fields(app)
    full = forwarding_instructions(app.state.credential_fields, restricted=False)
    assert full == FULL_LITERAL
    tok = bind_identity(Identity(kind="bootstrap", subject="b"))
    try:
        res = _handle_initialize(app, {"protocolVersion": "2025-06-18"})
    finally:
        unbind_identity(tok)
    assert res["instructions"] == f"{full}\n\n{AGENT_TEXT}"


def _init_as(app, identity):
    tok = bind_identity(identity) if identity is not None else None
    try:
        return _handle_initialize(app, {"protocolVersion": "2025-06-18"})
    finally:
        if tok is not None:
            unbind_identity(tok)


def test_unbound_identity_gets_short_note(app):
    _fields(app)
    _assert_short(_init_as(app, None)["instructions"])


def test_unknown_kind_gets_short_note(app):
    _fields(app)
    _assert_short(_init_as(app, Identity(kind="other", subject="x"))["instructions"])


async def test_no_credential_fields_no_note(client, app):
    app.state.credential_fields = {}
    app.state.mcp_instructions = None
    plain = client.headers["authorization"].removeprefix("Bearer ")
    for token in (_oauth_token(app), plain):
        assert "instructions" not in await _init(client, token)


async def test_agent_instructions_present_for_both(client, app):
    app.state.credential_fields = {}
    app.state.mcp_instructions = AGENT_TEXT
    plain = client.headers["authorization"].removeprefix("Bearer ")
    for token in (_oauth_token(app), plain):
        assert (await _init(client, token))["instructions"] == AGENT_TEXT


async def test_legacy_messages_oauth_gets_short_note(client, app):
    _fields(app)
    token = _oauth_token(app)
    identity = app.state.oauth.verify(token)
    assert identity is not None and identity.kind == "oauth"
    sid = uuid.uuid4().hex
    queue: asyncio.Queue[str] = asyncio.Queue(maxsize=256)
    _sse_queues(app)[sid] = (queue, identity_key(identity))
    try:
        r = await client.post(
            "/mcp/messages",
            params={"session_id": sid},
            json=_INIT,
            headers={"Authorization": f"Bearer {token}"},
        )
        assert r.status_code == 202, r.text
        res = json.loads(queue.get_nowait())["result"]
    finally:
        _sse_queues(app).pop(sid, None)
    _assert_short(res["instructions"])


async def test_served_agent_card_extension_unchanged(tmp_path):
    import gc
    from pathlib import Path

    import httpx

    from agent_sdk import Agent, BaseAgentSettings, CredentialField, SourceAdapter
    from agent_sdk.credentials.card import EXTENSION_URI
    from agent_sdk.testing import FakeModelClient

    class CardSource(SourceAdapter):
        source_name = "vendorsrc"
        _no_http = True
        allowed_hosts: list[str] = []

    agent = Agent(
        settings=BaseAgentSettings(
            DEV_MODE=True, DATA_DIR=str(tmp_path / "data"), AGENT_NAME="card-agent"
        ),
        persona="card",
        skills_dir=Path(__file__).parent.parent / "agent_sdk" / "example" / "skills",
        toolsets=[],
        model_client=FakeModelClient(),
    )
    agent.register_source(
        CardSource, credentials=[CredentialField(name="secret_field", label="Key")]
    )
    built = agent.build_app()
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=built), base_url="http://test"
        ) as c:
            r = await c.get("/.well-known/agent-card.json")
        assert r.status_code == 200, r.text
        exts = [
            e
            for e in r.json()["capabilities"].get("extensions", [])
            if e["uri"] == EXTENSION_URI
        ]
        assert len(exts) == 1
        assert exts[0]["params"]["header"] == HEADER_NAME
        assert exts[0]["params"]["sources"] == {"vendorsrc": ["secret_field"]}
        assert HEADER_NAME in exts[0]["description"]
    finally:
        built.state.credential_store.close()
        gc.collect()


def test_agent_card_extension_unchanged(app):
    _fields(app)
    ext = credential_forwarding_extension(app.state.credential_fields)
    assert ext is not None
    assert ext.params["header"] == HEADER_NAME
    assert ext.params["sources"] == {"vendorsrc": ["secret_field"]}
    assert HEADER_NAME in ext.description


def test_forwarding_instructions_audience_switch():
    fields = {"s": [type("F", (), {"name": "k"})()]}
    assert forwarding_instructions(fields, restricted=True) == SHORT
    assert forwarding_instructions({}, restricted=True) is None
    assert forwarding_instructions(fields, restricted=False) != SHORT
    with pytest.raises(TypeError):
        forwarding_instructions(fields)  # type: ignore[call-arg]


async def test_legacy_messages_api_key_gets_full_text(client, app):
    """The legacy path must read the caller identity: an API-key caller gets the
    full note. Without this, dropping bind_identity on /mcp/messages would go
    unseen, because an unbound caller also gets the short note."""
    _fields(app)
    token = client.headers["authorization"].removeprefix("Bearer ")
    identity = app.state.auth.api_keys.verify(token)
    sid = uuid.uuid4().hex
    q: asyncio.Queue[str] = asyncio.Queue(maxsize=256)
    _sse_queues(app)[sid] = (q, identity_key(identity))
    r = await client.post("/mcp/messages", params={"session_id": sid}, json=_INIT)
    assert r.status_code == 202, r.text
    res = json.loads(q.get_nowait())["result"]
    assert res["instructions"] == f"{FULL_LITERAL}\n\n{AGENT_TEXT}"
