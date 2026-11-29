"""GH-288: per-tool require_role / require_group gate on every dispatch surface.

Ruling: https://github.com/wailuen/a2a-sdk/issues/288#issuecomment-7251541276
"""

from __future__ import annotations

import asyncio
import json
import logging
import types
import uuid
from pathlib import Path
from typing import Annotated, Any

import httpx
import pytest
from pydantic import BaseModel

from agent_sdk import Agent, BaseAgentSettings
from agent_sdk.agent.loop import ToolInterrupt
from agent_sdk.agent.registry import ToolRegistry, ToolSet
from agent_sdk.agent.reuse import ReuseKind
from agent_sdk.auth.context import bind_identity, unbind_identity
from agent_sdk.auth.identity import Identity
from agent_sdk.contrib.commitments.executor import CommitmentExecutor
from agent_sdk.contrib.commitments.store import STATUS_FAILED, STATUS_FIRED, CommitmentStore
from agent_sdk.testing import FakeModelClient, reply, tool_call
from tests.test_gh224_mcp_elicitation import ELICIT, RawCall, accept, init_session, open_call

REFUSAL = "You do not have access to this tool."
ROLE = "REQROLE-MARKER-1b2c"
GROUP = "REQGROUP-MARKER-3d4e"
HELD_ROLE = "HELDROLE-MARKER-5f6a"
HELD_GROUP = "HELDGROUP-MARKER-7b8c"
MARKERS = (ROLE, GROUP, HELD_ROLE, HELD_GROUP)

OPEN_TEXT = "open-fixed-result"
ROLE_TEXT = "role-fixed-result"
GROUP_TEXT = "group-fixed-result"
BOTH_TEXT = "both-fixed-result"
GEN_TEXT = "gen-fixed-result"

STATE = types.SimpleNamespace()


def _reset() -> None:
    STATE.runs = {}
    STATE.handler_calls = 0


_reset()


def _ran(name: str) -> None:
    STATE.runs[name] = STATE.runs.get(name, 0) + 1


def _count(name: str) -> int:
    return STATE.runs.get(name, 0)


class In(BaseModel):
    x: str = "X"


tools = ToolSet()


@tools.tool(tier=1)
async def g288_open(inp: In) -> str:
    """Ungated tool."""
    _ran("g288_open")
    return OPEN_TEXT


@tools.tool(tier=1, require_role=ROLE)
async def g288_role(inp: In) -> str:
    """Role gated tool."""
    _ran("g288_role")
    return ROLE_TEXT


@tools.tool(tier=1, require_group=GROUP)
async def g288_group(inp: In) -> str:
    """Group gated tool."""
    _ran("g288_group")
    return GROUP_TEXT


@tools.tool(tier=1, require_role=ROLE, require_group=GROUP)
async def g288_both(inp: In) -> str:
    """Role and group gated tool."""
    _ran("g288_both")
    return BOTH_TEXT


@tools.tool(tier=1, require_role=ROLE)
async def g288_gen(inp: In):  # type: ignore[no-untyped-def]
    """Role gated async generator tool."""
    _ran("g288_gen")
    yield GEN_TEXT


class ReuseIn(BaseModel):
    entity_id: Annotated[str, ReuseKind("entity_id")]


@tools.tool(tier=1, require_role=ROLE)
async def g288_reuse(inp: ReuseIn) -> str:
    """Role gated tool with a reuse field."""
    _ran("g288_reuse")
    return ROLE_TEXT


NAME_SCHEMA = {
    "type": "object",
    "properties": {"name": {"type": "string", "maxLength": 5}},
    "required": ["name"],
}


async def _handler(value: Any) -> str:
    STATE.handler_calls += 1
    payload = value.get("payload") if isinstance(value, dict) else value
    return "resumed:" + json.dumps(payload, sort_keys=True)


@tools.tool(tier=1, require_role=ROLE)
async def g288_ask(inp: In) -> str:
    """Role gated tool that pauses for input."""
    _ran("g288_ask")
    raise ToolInterrupt(
        "needs_input", "Pick a name", response_schema=NAME_SCHEMA, resume_handler=_handler
    )


async def _open_handler(value: Any) -> str:
    return "open-resumed"


@tools.tool(tier=1)
async def g288_open_ask(inp: In) -> str:
    """Ungated tool that pauses for input."""
    _ran("g288_open_ask")
    raise ToolInterrupt(
        "needs_input", "Pick a name", response_schema=NAME_SCHEMA, resume_handler=_open_handler
    )


# ---------------------------------------------------------------------------
# Fixtures and helpers
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _fresh():
    _reset()


@pytest.fixture
def model() -> FakeModelClient:
    return FakeModelClient()


@pytest.fixture
def app(tmp_path, model):
    settings = BaseAgentSettings(
        DEV_MODE=True, DATA_DIR=str(tmp_path / "data"), AGENT_NAME="g288-agent"
    )
    agent = Agent(
        settings=settings,
        persona="g288",
        skills_dir=Path(__file__).parent.parent / "agent_sdk" / "example" / "skills",
        toolsets=[tools],
        model_client=model,
    )
    built = agent.build_app()
    yield built
    built.state.credential_store.close()


@pytest.fixture
async def live(app):
    async with app.router.lifespan_context(app):
        yield app


@pytest.fixture
def sdk_logs():
    records: list[logging.LogRecord] = []

    class _H(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            records.append(record)

    handler = _H()
    lg = logging.getLogger("agent_sdk")
    old = lg.level
    lg.setLevel(logging.DEBUG)
    lg.addHandler(handler)
    yield records
    lg.removeHandler(handler)
    lg.setLevel(old)


def _log_text(records: list[logging.LogRecord]) -> list[str]:
    out = []
    for r in records:
        out.append(r.getMessage())
        out.append(str(r.msg))
        out.append(repr(r.args))
        out.append(str(r.exc_text))
    return out


def _client(app: Any, token: str) -> httpx.AsyncClient:
    c = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
        headers={"Authorization": f"Bearer {token}"},
    )
    c.app = app  # type: ignore[attr-defined]
    c.token = token  # type: ignore[attr-defined]
    return c


def _oauth_token(
    app: Any,
    *,
    roles: frozenset[str] | None = frozenset(),
    groups: frozenset[str] | None = frozenset(),
    user: str | None = "user-1",
) -> str:
    store = app.state.auth.oauth
    pair = store.mint_token_pair(
        client_id="c1",
        scope="mcp",
        audience=store.canonical_resource,
        user=user,
        roles=roles,
        groups=groups,
    )
    return pair["access_token"]


def _role_holder(app: Any) -> str:
    return _oauth_token(app, roles=frozenset({ROLE, HELD_ROLE}), groups=frozenset({GROUP, HELD_GROUP}))


def _role_less(app: Any) -> str:
    return _oauth_token(app, roles=frozenset({HELD_ROLE}), groups=frozenset({HELD_GROUP}))


def _key_token(app: Any, *, service: bool = False) -> str:
    _, tok = app.state.auth.api_keys.mint("k", service=service)
    return tok


async def mcp_call(c: httpx.AsyncClient, name: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
    r = await c.post(
        "/mcp",
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": name, "arguments": args or {}},
        },
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert "error" not in body, body
    return body["result"]


def _a2a_body(text: str = "go", task_id: str | None = None) -> dict[str, Any]:
    msg: dict[str, Any] = {
        "role": "user",
        "parts": [{"kind": "text", "text": text}],
        "messageId": uuid.uuid4().hex,
    }
    if task_id:
        msg["taskId"] = task_id
    return {"message": msg}


async def _wait_state(c: httpx.AsyncClient, tid: str, state: str) -> dict[str, Any]:
    for _ in range(400):
        task = (await c.get(f"/v1/tasks/{tid}")).json()
        if task["status"]["state"] == state:
            return task
        await asyncio.sleep(0.02)
    raise AssertionError(f"task never reached {state}")


async def a2a_run(c: httpx.AsyncClient) -> dict[str, Any]:
    r = await c.post("/v1/message:send", json=_a2a_body())
    assert r.status_code == 200, r.text
    return await _wait_state(c, r.json()["id"], "completed")


def _ag_body(**extra: Any) -> dict[str, Any]:
    return {
        "threadId": uuid.uuid4().hex,
        "runId": uuid.uuid4().hex,
        "messages": [{"id": "m1", "role": "user", "content": "go"}],
        "state": {},
        "tools": [],
        "context": [],
        "forwardedProps": {},
        **extra,
    }


def _frames(text: str) -> list[dict[str, Any]]:
    out = []
    for line in text.splitlines():
        if line.startswith("data:"):
            try:
                out.append(json.loads(line[5:].strip()))
            except ValueError:
                pass
    return out


async def ag_run(c: httpx.AsyncClient, **extra: Any) -> list[dict[str, Any]]:
    r = await c.post("/ag-ui/run", json=_ag_body(**extra))
    assert r.status_code == 200, r.text
    return _frames(r.text)


def folded_results(m: FakeModelClient) -> list[tuple[str | None, str]]:
    """(status, text) of every toolResult the model saw on its latest call."""
    out: list[tuple[str | None, str]] = []
    for msg in m.calls[-1]["messages"]:
        for block in msg.get("content") or []:
            if isinstance(block, dict) and "toolResult" in block:
                tr = block["toolResult"]
                parts = []
                for c in tr.get("content") or []:
                    parts.append(c["text"] if "text" in c else json.dumps(c.get("json")))
                out.append((tr.get("status"), " ".join(parts)))
    return out


def _is_failed(status: str | None) -> bool:
    return status == "error"


# ---------------------------------------------------------------------------
# 9: decoration
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("kw", ["require_role", "require_group"])
@pytest.mark.parametrize(
    "bad",
    [
        "",
        " ",
        "a b",
        "a\tb",
        "a\nb",
        "a\x00b",
        "a\x7fb",
        "a\u200bb",
        "a\u202eb",
        "a\u2028b",
        "x" * 257,
        5,
        b"role",
        ["r"],
    ],
)
def test_decoration_rejects_bad_gate_values(kw, bad):
    ts = ToolSet()
    with pytest.raises(ValueError) as exc:
        ts.tool(**{kw: bad})
    assert kw in str(exc.value)
    if isinstance(bad, str) and bad.strip():
        assert bad not in str(exc.value)
    assert ts.decls == []


def test_decoration_accepts_valid_and_default_is_ungated():
    ts = ToolSet()

    @ts.tool(require_role="x" * 256, require_group="Group.A")
    async def a(inp: In) -> str:
        """A."""
        return "a"

    @ts.tool()
    async def b(inp: In) -> str:
        """B."""
        return "b"

    assert ts.decls[0].require_role == "x" * 256
    assert ts.decls[0].require_group == "Group.A"
    assert ts.decls[1].require_role is None and ts.decls[1].require_group is None


# ---------------------------------------------------------------------------
# 1-5: MCP tools/call
# ---------------------------------------------------------------------------


async def test_mcp_oauth_with_role_calls_gated_tool(live):
    c = _client(live, _role_holder(live))
    res = await mcp_call(c, "g288_role")
    assert res["isError"] is False
    assert res["content"][0]["text"] == ROLE_TEXT
    assert _count("g288_role") == 1


async def test_mcp_oauth_without_role_is_refused_and_body_not_run(live):
    c = _client(live, _role_less(live))
    res = await mcp_call(c, "g288_role")
    assert res == {"content": [{"type": "text", "text": REFUSAL}], "isError": True}
    assert _count("g288_role") == 0


async def test_mcp_key_and_service_key_refused(live):
    for svc in (False, True):
        c = _client(live, _key_token(live, service=svc))
        res = await mcp_call(c, "g288_role")
        assert res == {"content": [{"type": "text", "text": REFUSAL}], "isError": True}
    assert _count("g288_role") == 0


async def test_mcp_groups_overage_refused_on_group_tool(live):
    c = _client(live, _oauth_token(live, roles=frozenset({ROLE}), groups=None))
    res = await mcp_call(c, "g288_group")
    assert res["isError"] is True and res["content"][0]["text"] == REFUSAL
    assert _count("g288_group") == 0
    ok = _client(live, _oauth_token(live, groups=frozenset({GROUP})))
    res = await mcp_call(ok, "g288_group")
    assert res["isError"] is False and res["content"][0]["text"] == GROUP_TEXT


async def test_mcp_both_gates_need_both(live):
    only_role = _client(live, _oauth_token(live, roles=frozenset({ROLE}), groups=frozenset()))
    only_group = _client(live, _oauth_token(live, roles=frozenset(), groups=frozenset({GROUP})))
    for c in (only_role, only_group):
        res = await mcp_call(c, "g288_both")
        assert res["isError"] is True and res["content"][0]["text"] == REFUSAL
    assert _count("g288_both") == 0
    both = _client(live, _oauth_token(live, roles=frozenset({ROLE}), groups=frozenset({GROUP})))
    res = await mcp_call(both, "g288_both")
    assert res["isError"] is False and res["content"][0]["text"] == BOTH_TEXT


async def test_mcp_oauth_without_user_refused(live):
    c = _client(live, _oauth_token(live, roles=frozenset({ROLE}), user=None))
    res = await mcp_call(c, "g288_role")
    assert res["isError"] is True and res["content"][0]["text"] == REFUSAL
    assert _count("g288_role") == 0


async def test_mcp_generator_tool_refused_and_allowed(live):
    res = await mcp_call(_client(live, _role_less(live)), "g288_gen")
    assert res["isError"] is True and res["content"][0]["text"] == REFUSAL
    assert _count("g288_gen") == 0
    res = await mcp_call(_client(live, _role_holder(live)), "g288_gen")
    assert res["isError"] is False and res["content"][0]["text"] == GEN_TEXT


# ---------------------------------------------------------------------------
# 6: A2A and AG-UI
# ---------------------------------------------------------------------------


async def test_a2a_oauth_with_role_runs_gated_tool(live, model):
    model.script(tool_call("g288_role", {}), reply("done"))
    await a2a_run(_client(live, _role_holder(live)))
    res = folded_results(model)
    assert len(res) == 1 and not _is_failed(res[0][0]) and res[0][1] == ROLE_TEXT
    assert _count("g288_role") == 1


@pytest.mark.parametrize("tool", ["g288_role", "g288_gen"])
async def test_a2a_oauth_without_role_gets_failed_tool_result(live, model, tool):
    model.script(tool_call(tool, {}), reply("done"))
    await a2a_run(_client(live, _role_less(live)))
    assert folded_results(model) == [("error", REFUSAL)]
    assert _count(tool) == 0


async def test_a2a_key_caller_refused_and_task_continues(live, model):
    model.script(tool_call("g288_role", {}), reply("done"))
    task = await a2a_run(_client(live, _key_token(live)))
    assert task["status"]["state"] == "completed"
    assert folded_results(model) == [("error", REFUSAL)]
    assert _count("g288_role") == 0


async def test_a2a_refusal_precedes_reuse_resolution(live, model):
    model.script(tool_call("g288_reuse", {"entity_id": "$ref:entity_id"}), reply("done"))
    await a2a_run(_client(live, _key_token(live)))
    assert folded_results(model) == [("error", REFUSAL)]
    assert _count("g288_reuse") == 0


async def test_ag_ui_oauth_with_role_runs_gated_tool(live, model):
    model.script(tool_call("g288_role", {}), reply("done"))
    frames = await ag_run(_client(live, _role_holder(live)))
    assert frames[-1]["type"] == "RUN_FINISHED"
    res = folded_results(model)
    assert len(res) == 1 and not _is_failed(res[0][0]) and res[0][1] == ROLE_TEXT
    assert _count("g288_role") == 1


@pytest.mark.parametrize("tool", ["g288_role", "g288_gen"])
async def test_ag_ui_oauth_without_role_gets_failed_tool_result(live, model, tool):
    model.script(tool_call(tool, {}), reply("done"))
    frames = await ag_run(_client(live, _role_less(live)))
    assert frames[-1]["type"] == "RUN_FINISHED"
    assert folded_results(model) == [("error", REFUSAL)]
    assert any(f["type"] == "TOOL_CALL_RESULT" and REFUSAL in json.dumps(f) for f in frames)
    assert _count(tool) == 0


async def test_ag_ui_key_caller_refused(live, model):
    model.script(tool_call("g288_role", {}), reply("done"))
    await ag_run(_client(live, _key_token(live)))
    assert folded_results(model) == [("error", REFUSAL)]
    assert _count("g288_role") == 0


# ---------------------------------------------------------------------------
# 7: admin try
# ---------------------------------------------------------------------------


async def test_admin_try_refuses_key_caller(live):
    _, tok = live.state.auth.api_keys.mint("adm", admin=True)
    c = _client(live, tok)
    r = await c.post("/admin/api/tools/g288_role/try", json={})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ok"] is False
    assert body["error"]["message"] == REFUSAL
    assert _count("g288_role") == 0


# ---------------------------------------------------------------------------
# 8: ungated tools unchanged, one test per surface
# ---------------------------------------------------------------------------


async def test_ungated_mcp_tools_call_unchanged(live):
    for token in (_key_token(live), _role_less(live)):
        before = _count("g288_open")
        res = await mcp_call(_client(live, token), "g288_open")
        assert res["isError"] is False
        assert res["content"][0]["text"] == OPEN_TEXT
        assert _count("g288_open") == before + 1
    assert _count("g288_open") == 2


async def test_ungated_a2a_call_unchanged(live, model):
    for token in (_key_token(live), _role_less(live)):
        model.script(tool_call("g288_open", {}), reply("done"))
        await a2a_run(_client(live, token))
        res = folded_results(model)
        assert len(res) == 1
        assert not _is_failed(res[0][0])
        assert res[0][1] == OPEN_TEXT
    assert _count("g288_open") == 2


async def test_ungated_ag_ui_call_unchanged(live, model):
    for token in (_key_token(live), _role_less(live)):
        model.script(tool_call("g288_open", {}), reply("done"))
        frames = await ag_run(_client(live, token))
        assert frames[-1]["type"] == "RUN_FINISHED"
        res = folded_results(model)
        assert len(res) == 1
        assert not _is_failed(res[0][0])
        assert res[0][1] == OPEN_TEXT
    assert _count("g288_open") == 2


async def test_ungated_admin_try_unchanged(live):
    _, tok = live.state.auth.api_keys.mint("adm", admin=True)
    r = await _client(live, tok).post("/admin/api/tools/g288_open/try", json={})
    body = r.json()
    assert body["ok"] is True
    assert body["result"] == OPEN_TEXT
    assert body["result"] != REFUSAL
    assert _count("g288_open") == 1


# ---------------------------------------------------------------------------
# 10: redaction
# ---------------------------------------------------------------------------


def _assert_no_markers(blobs: list[str]) -> None:
    for blob in blobs:
        for marker in MARKERS:
            assert marker not in blob, marker


def _reason_lines(records: list[logging.LogRecord], tool: str, reason: str) -> list[str]:
    return [t for t in _log_text(records) if tool in t and f"reason={reason}" in t]


async def test_refusals_log_tool_and_reason_class_never_marker_values(live, model, sdk_logs):
    bodies: list[str] = []

    async def mcp(token: str, tool: str) -> None:
        r = await _client(live, token).post(
            "/mcp",
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": tool, "arguments": {}},
            },
        )
        bodies.append(r.text)
        assert r.json()["result"]["content"][0]["text"] == REFUSAL

    held = frozenset({HELD_ROLE})
    heldg = frozenset({HELD_GROUP})
    cases = {
        "missing_role": (_oauth_token(live, roles=held, groups=heldg), "g288_role"),
        "missing_group": (_oauth_token(live, roles=held, groups=heldg), "g288_group"),
        "unknown_claims": (_oauth_token(live, roles=None, groups=None), "g288_role"),
        "no_user": (_key_token(live), "g288_role"),
    }
    for reason, (token, tool) in cases.items():
        sdk_logs.clear()
        await mcp(token, tool)
        assert _reason_lines(sdk_logs, tool, reason), (reason, _log_text(sdk_logs))
        _assert_no_markers(_log_text(sdk_logs))

    # one loop surface (A2A): one refused call per reason class
    for reason, (token, tool) in cases.items():
        sdk_logs.clear()
        model.script(tool_call(tool, {}), reply("done"))
        r = await _client(live, token).post("/v1/message:send", json=_a2a_body())
        bodies.append(r.text)
        done = await _wait_state(_client(live, token), r.json()["id"], "completed")
        bodies.append(json.dumps(done))
        assert folded_results(model) == [("error", REFUSAL)]
        assert _reason_lines(sdk_logs, tool, reason), (reason, _log_text(sdk_logs))
        _assert_no_markers(_log_text(sdk_logs))

    # one allowed call
    sdk_logs.clear()
    res = await mcp_call(_client(live, _role_holder(live)), "g288_role")
    bodies.append(json.dumps(res))
    assert res["isError"] is False
    _assert_no_markers(_log_text(sdk_logs))
    _assert_no_markers(bodies)
    assert _count("g288_role") == 1


# ---------------------------------------------------------------------------
# 11: listing unchanged
# ---------------------------------------------------------------------------


async def test_mcp_tools_list_shows_gated_tool_to_key_and_roleless_oauth(live):
    for token in (_key_token(live), _role_less(live)):
        r = await _client(live, token).post(
            "/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
        )
        names = [t["name"] for t in r.json()["result"]["tools"]]
        assert "g288_role" in names and "g288_open" in names
        gated = next(t for t in r.json()["result"]["tools"] if t["name"] == "g288_role")
        assert ROLE not in json.dumps(gated)


async def test_agent_card_lists_gated_tool(live):
    for token in (_key_token(live), _role_less(live)):
        r = await _client(live, token).get("/.well-known/agent-card.json")
        assert r.status_code == 200
        skills = json.dumps(r.json()["skills"])
        assert "g288_role" in skills and "g288_open" in skills
        assert ROLE not in r.text


async def test_ag_ui_run_hands_model_the_gated_tool_spec(live, model):
    for token in (_key_token(live), _role_less(live)):
        model.script(reply("done"))
        await ag_run(_client(live, token))
        specs = json.dumps(model.calls[-1]["tools"])
        assert "g288_role" in specs and "g288_open" in specs
        assert ROLE not in specs


# ---------------------------------------------------------------------------
# 12: commitments executor
# ---------------------------------------------------------------------------


def _executor_parts(tmp_path, **kw):
    store = CommitmentStore(str(tmp_path / "commitments.db"))
    store.initialize()
    failed: list[tuple[str, Any]] = []
    real = store.mark_failed

    def spy(cid: str, reason: Any) -> bool:
        failed.append((cid, reason))
        return real(cid, reason)

    store.mark_failed = spy  # type: ignore[method-assign]
    ex = CommitmentExecutor(store, ToolRegistry([tools], {}), {}, **kw)
    return store, ex, failed


def _due(store: CommitmentStore, tool: str) -> str:
    return store.add(tool=tool, args={}, fire_at="2020-01-01T00:00:00Z")


def _holder_identity() -> Identity:
    return Identity(
        kind="oauth",
        subject="c1",
        user="user-1",
        roles=frozenset({ROLE}),
        groups=frozenset({GROUP}),
    )


async def test_commitment_gated_tool_refused_with_bound_role_no_fire_auth(tmp_path, sdk_logs):
    store, ex, failed = _executor_parts(tmp_path)
    cid = _due(store, "g288_role")
    token = bind_identity(_holder_identity())
    try:
        await ex.tick_once()
    finally:
        unbind_identity(token)
    assert _count("g288_role") == 0
    assert failed == [(cid, "no_user")]
    assert store.get(cid).status == STATUS_FAILED
    assert any("g288_role" in t and "no_user" in t for t in _log_text(sdk_logs))
    _assert_no_markers(_log_text(sdk_logs))


async def test_commitment_gated_tool_refused_before_fire_auth_that_binds_role(tmp_path):
    from contextlib import asynccontextmanager

    entered = {"n": 0}

    @asynccontextmanager
    async def fire_auth(commitment):
        entered["n"] += 1
        token = bind_identity(_holder_identity())
        try:
            yield
        finally:
            unbind_identity(token)

    store, ex, failed = _executor_parts(tmp_path, fire_auth=fire_auth)
    cid = _due(store, "g288_group")
    await ex.tick_once()
    assert entered["n"] == 0
    assert _count("g288_group") == 0
    assert failed == [(cid, "no_user")]


async def test_ungated_commitment_fires(tmp_path):
    store, ex, failed = _executor_parts(tmp_path)
    cid = _due(store, "g288_open")
    await ex.tick_once()
    assert failed == []
    assert store.get(cid).status == STATUS_FIRED
    assert _count("g288_open") == 1


class _StubRegistry:
    def __init__(self, entry: Any) -> None:
        self._entry = entry

    def get(self, name: str) -> Any:
        return self._entry


def _stub_executor(tmp_path, entry: Any):
    store = CommitmentStore(str(tmp_path / "stub-commitments.db"))
    store.initialize()
    failed: list[tuple[str, Any]] = []
    real = store.mark_failed

    def spy(cid: str, reason: Any) -> bool:
        failed.append((cid, reason))
        return real(cid, reason)

    store.mark_failed = spy  # type: ignore[method-assign]
    return store, CommitmentExecutor(store, _StubRegistry(entry), {}), failed  # type: ignore[arg-type]


async def test_commitment_entry_without_decl_still_fires(tmp_path):
    fired: list[int] = []

    class NoDecl:
        async def invoke_any(self, args: dict, adapters: dict) -> Any:
            fired.append(1)

    store, ex, failed = _stub_executor(tmp_path, NoDecl())
    cid = _due(store, "anything")
    await ex.tick_once()
    assert fired == [1]
    assert failed == []
    assert store.get(cid).status == STATUS_FIRED


async def test_commitment_tool_access_denied_from_ungated_decl_is_stored_by_reason(
    tmp_path, sdk_logs
):
    from agent_sdk.agent.registry import ToolAccessDenied

    class Refusing:
        decl = types.SimpleNamespace(require_role=None, require_group=None)

        async def invoke_any(self, args: dict, adapters: dict) -> Any:
            raise ToolAccessDenied("t", "missing_role")

    store, ex, failed = _stub_executor(tmp_path, Refusing())
    cid = _due(store, "t")
    await ex.tick_once()
    assert failed == [(cid, "missing_role")]
    lines = [t for t in _log_text(sdk_logs) if "refused" in t and "reason=missing_role" in t]
    assert lines and all("tool=t" in t for t in lines)
    assert not any("ToolAccessDenied" in t for t in lines)


# ---------------------------------------------------------------------------
# 13: resume re-check
# ---------------------------------------------------------------------------


async def _a2a_interrupted(c: httpx.AsyncClient) -> str:
    r = await c.post("/v1/message:send", json=_a2a_body())
    tid = r.json()["id"]
    await _wait_state(c, tid, "input-required")
    return tid


async def test_a2a_resume_with_dropped_role_is_refused(live, model):
    model.script(tool_call("g288_ask", {}), reply("done"))
    holder = _client(live, _role_holder(live))
    tid = await _a2a_interrupted(holder)
    new_signin = _client(live, _role_less(live))
    r = await new_signin.post("/v1/message:send", json=_a2a_body('{"x": 1}', tid))
    assert r.status_code == 200, r.text
    await _wait_state(new_signin, tid, "completed")
    assert folded_results(model) == [("error", REFUSAL)]
    assert STATE.handler_calls == 0


async def test_a2a_resume_keeping_role_runs_handler_and_folds_its_text(live, model):
    model.script(tool_call("g288_ask", {}), reply("done"))
    tid = await _a2a_interrupted(_client(live, _role_holder(live)))
    again = _client(live, _role_holder(live))
    r = await again.post("/v1/message:send", json=_a2a_body("bob", tid))
    assert r.status_code == 200, r.text
    await _wait_state(again, tid, "completed")
    res = folded_results(model)
    assert len(res) == 1 and not _is_failed(res[0][0])
    assert res[0][1] == 'resumed:"bob"'
    assert STATE.handler_calls == 1


async def _ag_interrupt(c: httpx.AsyncClient) -> str:
    frames = await ag_run(c)
    assert frames[-1]["type"] == "RUN_FINISHED"
    return frames[-1]["outcome"]["interrupts"][0]["id"]


def _resume(iid: str) -> dict[str, Any]:
    return {
        "resume": [{"interrupt_id": iid, "status": "resolved", "payload": {"name": "bob"}}]
    }


async def test_ag_ui_resume_with_dropped_role_is_refused(live, model):
    model.script(tool_call("g288_ask", {}), reply("done"))
    iid = await _ag_interrupt(_client(live, _role_holder(live)))
    frames = await ag_run(_client(live, _role_less(live)), **_resume(iid))
    assert frames[-1]["type"] == "RUN_FINISHED"
    assert folded_results(model) == [("error", REFUSAL)]
    assert STATE.handler_calls == 0


async def test_ag_ui_resume_keeping_role_runs_handler_and_folds_its_text(live, model):
    model.script(tool_call("g288_ask", {}), reply("done"))
    iid = await _ag_interrupt(_client(live, _role_holder(live)))
    frames = await ag_run(_client(live, _role_holder(live)), **_resume(iid))
    assert frames[-1]["type"] == "RUN_FINISHED"
    res = folded_results(model)
    assert len(res) == 1 and not _is_failed(res[0][0])
    assert res[0][1] == 'resumed:{"name": "bob"}'
    assert STATE.handler_calls == 1


async def _mcp_parked(app: Any, first: str) -> tuple[httpx.AsyncClient, dict[str, str], RawCall, Any]:
    c = _client(app, first)
    sess = await init_session(c, ELICIT)
    call = open_call(c, sess, {"_tool": "g288_ask"})
    await call.wait_events(1)
    return c, sess, call, call.events[0]["id"]


async def test_mcp_elicitation_resume_with_dropped_role_is_refused(live):
    _, sess, call, rid = await _mcp_parked(live, _role_holder(live))
    new_signin = _client(live, _role_less(live))
    r = await accept(new_signin, sess, rid, {"name": "bob"})
    assert r.status_code == 202
    await call.finish()
    result = call.events[-1]["result"]
    assert result == {"content": [{"type": "text", "text": REFUSAL}], "isError": True}
    assert STATE.handler_calls == 0


async def test_mcp_elicitation_resume_keeping_role_returns_handler_text(live):
    _, sess, call, rid = await _mcp_parked(live, _role_holder(live))
    r = await accept(_client(live, _role_holder(live)), sess, rid, {"name": "bob"})
    assert r.status_code == 202
    await call.finish()
    result = call.events[-1]["result"]
    assert result["isError"] is False
    assert result["content"][0]["text"] == 'resumed:{"name": "bob"}'
    assert STATE.handler_calls == 1


async def test_mcp_losing_reply_without_role_does_not_change_checked_identity(live):
    _, sess, call, rid = await _mcp_parked(live, _role_holder(live))
    winner = _client(live, _role_holder(live))
    loser = _client(live, _role_less(live))
    assert (await accept(winner, sess, rid, {"name": "bob"})).status_code == 202
    assert (await accept(loser, sess, rid, {"name": "eve"})).status_code == 202
    await call.finish()
    result = call.events[-1]["result"]
    assert result["isError"] is False
    assert result["content"][0]["text"] == 'resumed:{"name": "bob"}'
    assert STATE.handler_calls == 1


async def test_mcp_losing_reply_with_role_cannot_rescue_a_refused_resume(live):
    _, sess, call, rid = await _mcp_parked(live, _role_holder(live))
    winner = _client(live, _role_less(live))
    loser = _client(live, _role_holder(live))
    assert (await accept(winner, sess, rid, {"name": "bob"})).status_code == 202
    assert (await accept(loser, sess, rid, {"name": "eve"})).status_code == 202
    await call.finish()
    assert call.events[-1]["result"]["content"][0]["text"] == REFUSAL
    assert STATE.handler_calls == 0


# ---------------------------------------------------------------------------
# 14: cache hit after a resume
# ---------------------------------------------------------------------------


async def test_cached_gated_result_not_returned_after_resume_drops_role(live, model):
    model.script(
        tool_call("g288_role", {"x": "X"}),
        tool_call("g288_open_ask", {}),
        tool_call("g288_role", {"x": "X"}),
        reply("done"),
    )
    holder = _client(live, _role_holder(live))
    r = await holder.post("/v1/message:send", json=_a2a_body())
    tid = r.json()["id"]
    await _wait_state(holder, tid, "input-required")
    assert _count("g288_role") == 1
    new_signin = _client(live, _role_less(live))
    r = await new_signin.post("/v1/message:send", json=_a2a_body("go on", tid))
    assert r.status_code == 200, r.text
    await _wait_state(new_signin, tid, "completed")
    res = folded_results(model)
    assert not _is_failed(res[0][0]) and res[0][1] == ROLE_TEXT
    assert res[-1] == ("error", REFUSAL)
    assert _count("g288_role") == 1


# ---------------------------------------------------------------------------
# RT-005: empty-string user, empty claim entries, directly built ToolDecl
# ---------------------------------------------------------------------------


async def _noop(inp: In) -> str:
    return "x"


def _decl(**gate: Any):
    from agent_sdk.agent.registry import ToolDecl

    return ToolDecl(
        fn=_noop, name="n", description="d", tier=1, emits=None, sample=None,
        input_model=None, adapter_params={}, **gate,
    )


def test_empty_string_user_is_no_user():
    from agent_sdk.agent.registry import tool_access_reason

    ident = Identity(
        kind="oauth", subject="s", user="", roles=frozenset({"R"}), groups=frozenset({"G"})
    )
    assert tool_access_reason(_decl(require_role="R"), ident) == "no_user"


def test_claim_set_drops_empty_strings():
    from agent_sdk.auth.identity import claim_set

    assert claim_set(["", "A"]) == frozenset({"A"})
    assert claim_set([""]) == frozenset()


@pytest.mark.parametrize("field", ["require_role", "require_group"])
@pytest.mark.parametrize("bad", ["", "has space", "x" * 257])
def test_directly_built_decl_rejects_bad_gate(field, bad):
    with pytest.raises(ValueError):
        _decl(**{field: bad})
