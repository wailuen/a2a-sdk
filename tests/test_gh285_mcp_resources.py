"""GH-285: MCP Apps resources/* over POST /mcp and /mcp/messages."""

from __future__ import annotations

import asyncio
import base64
import gc
import json
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
import pytest
from pydantic import BaseModel

from agent_sdk import BaseAgentSettings, UiCsp, UiResource
from agent_sdk.agent.registry import ToolSet
from agent_sdk.app import Agent
from agent_sdk.routes import mcp as mcp_route
from agent_sdk.routes.mcp import _PAGE_SIZE
from agent_sdk.testing import FakeModelClient, reply, tool_call
from agent_sdk.testing.mcp import McpClient, McpError

from .conftest import sse_frames

HTML = "<!doctype html><html><body>Tëst page 1 &amp; 2</body></html>"
URI = "ui://app/view"
DOMAIN = "a" * 32 + ".claudemcpcontent.com"


class In(BaseModel):
    x: str = ""


def _toolset(*uis: tuple[str, UiResource | None]) -> ToolSet:
    ts = ToolSet()
    for name, ui in uis:

        @ts.tool(tier=1, name=name, ui=ui)
        async def fn(inp: In) -> str:
            """Tool doc."""
            return "x"

    return ts


def _agent(tmp_path: Path, ts: ToolSet, **kw) -> Agent:
    return Agent(
        **kw,
        settings=BaseAgentSettings(
            DEV_MODE=True, DATA_DIR=str(tmp_path / "data"), AGENT_NAME="test-agent"
        ),
        model_client=FakeModelClient(),
        persona="p",
        toolsets=[ts],
    )


@asynccontextmanager
async def _running(ts: ToolSet, tmp_path: Path, **kw):
    app = _agent(tmp_path, ts, **kw).build_app()
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        _, token = app.state.auth.api_keys.mint("t", admin=True)
        key_file = tmp_path / "key"
        key_file.write_text(token)
        async with McpClient("http://test", key_file=key_file, transport=transport) as c:
            yield app, c, transport, token
    app.state.credential_store.close()
    gc.collect()


async def _raw(transport, token, body, path="/mcp"):
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        return await c.post(path, json=body, headers=headers)


def _rpc(method, params=None, id_=1):
    return {"jsonrpc": "2.0", "id": id_, "method": method, "params": params or {}}


def _full_ui() -> UiResource:
    return UiResource(
        uri=URI,
        html=HTML,
        csp=UiCsp(
            connect_domains=["https://api.example.com", "wss://ws.example.com"],
            resource_domains=["https://cdn.example.com"],
        ),
        prefers_border=False,
        domain=DOMAIN,
    )


# --- initialize / tools/list ------------------------------------------------


async def test_initialize_capability_gated(tmp_path):
    async with _running(_toolset(("ui_tool", _full_ui())), tmp_path) as (_, c, _t, _k):
        init = await c.initialize()
        assert init["capabilities"]["resources"] == {"listChanged": False}
        assert "extensions" not in init["capabilities"]
    (tmp_path / "b").mkdir()
    async with _running(_toolset(("plain", None)), tmp_path / "b") as (_, c, _t, _k):
        init = await c.initialize()
        assert "resources" not in init["capabilities"]


async def test_tools_list_meta_only_on_ui_tool(tmp_path):
    ts = _toolset(("ui_tool", _full_ui()), ("plain", None))
    async with _running(ts, tmp_path) as (_, c, _t, _k):
        tools = {t["name"]: t for t in await c.list_tools()}
        assert tools["ui_tool"]["_meta"] == {"ui": {"resourceUri": URI}, "ui/resourceUri": URI}
        assert "csp" not in json.dumps(tools["ui_tool"]["_meta"])
        assert "_meta" not in tools["plain"]


# --- list / read -------------------------------------------------------------


async def test_list_read_round_trip(tmp_path):
    async with _running(_toolset(("ui_tool", _full_ui())), tmp_path) as (_, c, _t, _k):
        await c.initialize()
        (entry,) = await c.list_resources()
        assert entry == {
            "uri": URI,
            "name": "ui_tool",
            "title": "Ui Tool",
            "description": "Tool doc.",
            "mimeType": "text/html;profile=mcp-app",
            "_meta": {
                "ui": {
                    "csp": {
                        "connectDomains": ["https://api.example.com", "wss://ws.example.com"],
                        "resourceDomains": ["https://cdn.example.com"],
                    },
                    "prefersBorder": False,
                    "domain": DOMAIN,
                }
            },
        }
        read = await c.read_resource(URI)
        (content,) = read["contents"]
        assert content["text"] == HTML
        assert content["uri"] == URI
        assert content["mimeType"] == "text/html;profile=mcp-app"
        assert content["_meta"] == entry["_meta"]


async def test_minimal_page_omits_optional_fields(tmp_path):
    async with _running(_toolset(("ui_tool", UiResource(uri=URI, html=HTML))), tmp_path) as (_, c, _t, _k):
        await c.initialize()
        (entry,) = await c.list_resources()
        assert entry["_meta"] == {"ui": {}}
        (content,) = (await c.read_resource(URI))["contents"]
        assert content["_meta"] == {"ui": {}}


async def test_path_page_round_trip(tmp_path):
    page = tmp_path / "p.html"
    page.write_text(HTML, encoding="utf-8")
    ts = _toolset(("ui_tool", UiResource(uri=URI, html=page)))
    async with _running(ts, tmp_path) as (_, c, _t, _k):
        await c.initialize()
        assert (await c.read_resource(URI))["contents"][0]["text"] == HTML


async def test_templates_list_empty(tmp_path):
    async with _running(_toolset(("ui_tool", _full_ui())), tmp_path) as (_, c, t, k):
        r = await _raw(t, k, _rpc("resources/templates/list"))
        assert r.json()["result"] == {"resourceTemplates": []}


@pytest.mark.parametrize(
    "uri",
    [
        "ui://x/../../etc/passwd",
        "file:///etc/passwd",
        "ui%3A%2F%2Fapp%2Fview",
        "ui://app/%76iew",
        "UI://app/view",
        "ui://APP/view",
        URI + "/",
        URI + "?x=1",
        "",
        "ui://app",
    ],
)
async def test_unknown_uri_is_32002(tmp_path, uri):
    async with _running(_toolset(("ui_tool", _full_ui())), tmp_path) as (_, c, t, k):
        r = await _raw(t, k, _rpc("resources/read", {"uri": uri}))
        err = r.json()["error"]
        assert err == {"code": -32002, "message": "resource not found"}
        assert uri not in r.text or uri == ""


@pytest.mark.parametrize("params", [{}, {"uri": 5}, {"uri": None}, {"uri": ["a"]}])
async def test_bad_uri_param_is_32602(tmp_path, params):
    async with _running(_toolset(("ui_tool", _full_ui())), tmp_path) as (_, c, t, k):
        r = await _raw(t, k, _rpc("resources/read", params))
        assert r.json()["error"]["code"] == -32602


async def test_pagination(tmp_path):
    n = _PAGE_SIZE + 1
    ts = _toolset(*((f"t{i:03d}", UiResource(uri=f"ui://app/v{i:03d}", html=HTML)) for i in range(n)))
    async with _running(ts, tmp_path) as (_, c, t, k):
        first = (await _raw(t, k, _rpc("resources/list"))).json()["result"]
        assert len(first["resources"]) == _PAGE_SIZE and first["nextCursor"]
        second = (
            await _raw(t, k, _rpc("resources/list", {"cursor": first["nextCursor"]}))
        ).json()["result"]
        assert [r["uri"] for r in second["resources"]] == [f"ui://app/v{n - 1:03d}"]
        assert "nextCursor" not in second
        await c.initialize()
        assert len(await c.list_resources()) == n


@pytest.mark.parametrize(
    "cursor",
    [base64.b64encode(b"-5").decode(), "not-base64!!", base64.b64encode(b"abc").decode(), 7],
)
async def test_bad_cursor_is_32602(tmp_path, cursor):
    async with _running(_toolset(("ui_tool", _full_ui())), tmp_path) as (_, c, t, k):
        r = await _raw(t, k, _rpc("resources/list", {"cursor": cursor}))
        assert r.json()["error"] == {"code": -32602, "message": "invalid cursor"}


# --- no pages ---------------------------------------------------------------


@pytest.mark.parametrize(
    "method", ["resources/list", "resources/read", "resources/templates/list"]
)
async def test_no_pages_is_32601(tmp_path, method):
    async with _running(_toolset(("plain", None)), tmp_path) as (_, c, t, k):
        r = await _raw(t, k, _rpc(method, {"uri": URI}))
        assert r.json()["error"]["code"] == -32601
        with pytest.raises(McpError):
            await c._rpc(method, {"uri": URI})


# --- auth -------------------------------------------------------------------


async def test_unauthenticated_read_is_401(tmp_path):
    async with _running(_toolset(("ui_tool", _full_ui())), tmp_path) as (_, c, t, _k):
        for method in ("resources/list", "resources/read", "resources/templates/list"):
            r = await _raw(t, None, _rpc(method, {"uri": URI}))
            assert r.status_code == 401
            assert r.headers["WWW-Authenticate"].startswith("Bearer resource_metadata=")
            assert HTML not in r.text


def test_mcp_routes_keep_require_identity_guard():
    from fastapi.routing import APIRoute

    from agent_sdk.auth.middleware import require_identity

    def walks(dep) -> bool:
        return any(d.call is require_identity or walks(d) for d in dep.dependencies)

    routes = {
        (r.path, m): r
        for r in mcp_route.router.routes
        if isinstance(r, APIRoute)
        for m in r.methods
    }
    for key in (("/mcp/messages", "POST"), ("", "POST")):
        route = next(v for (p, m), v in routes.items() if (p.removeprefix("/mcp"), m) == key or (p, m) == key)
        assert walks(route.dependant), key


async def test_legacy_messages_read(tmp_path, monkeypatch):
    async with _running(_toolset(("ui_tool", _full_ui())), tmp_path) as (app, _c, t, k):
        monkeypatch.setattr(mcp_route, "_identity_key", lambda identity: "owner")
        queue: asyncio.Queue = asyncio.Queue(maxsize=8)
        mcp_route._sse_queues(app)["b" * 32] = (queue, "owner")
        r = await _raw(t, k, _rpc("resources/read", {"uri": URI}), path="/mcp/messages?session_id=" + "b" * 32)
        assert r.status_code == 202
        msg = json.loads(queue.get_nowait())
        assert msg["result"]["contents"][0]["text"] == HTML
        r = await _raw(t, k, _rpc("resources/read", {"uri": "ui://nope/x"}, 2), path="/mcp/messages?session_id=" + "b" * 32)
        assert json.loads(queue.get_nowait())["error"]["code"] == -32002
        r = await _raw(t, None, _rpc("resources/read", {"uri": URI}), path="/mcp/messages?session_id=" + "b" * 32)
        assert r.status_code == 401
        assert queue.empty()


# --- other surfaces unchanged -----------------------------------------------


async def test_card_unaffected(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    app_a = _agent(tmp_path / "a", _toolset(("ui_tool", _full_ui()))).build_app()
    app_b = _agent(tmp_path / "b", _toolset(("ui_tool", None))).build_app()
    try:
        outs = []
        for app in (app_a, app_b):
            transport = httpx.ASGITransport(app=app)
            async with app.router.lifespan_context(app):
                async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
                    card = (await c.get("/.well-known/agent-card.json")).json()
                outs.append(json.dumps(card, sort_keys=True))
        assert outs[0] == outs[1]
    finally:
        app_a.state.credential_store.close()
        app_b.state.credential_store.close()


_VOLATILE_KEYS = {"timestamp", "messageId", "toolCallId", "id", "runId", "threadId"}


def _normalise(value):
    if isinstance(value, dict):
        return {k: ("<v>" if k in _VOLATILE_KEYS else _normalise(v)) for k, v in value.items()}
    if isinstance(value, list):
        return [_normalise(v) for v in value]
    return value


async def test_agui_stream_unaffected(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    ts_a = _toolset(("ui_tool", _full_ui()))
    ts_b = _toolset(("ui_tool", None))
    streams = []
    for sub, ts in (("a", ts_a), ("b", ts_b)):
        agent = _agent(tmp_path / sub, ts)
        app = agent.build_app()
        app.state.model_client = FakeModelClient(
            [tool_call("ui_tool", {"x": "1"}, tool_call_id="tc1"), reply("done")]
        )
        try:
            async with app.router.lifespan_context(app):
                _, token = app.state.auth.api_keys.mint("t", admin=True)
                transport = httpx.ASGITransport(app=app)
                async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
                    r = await c.post(
                        "/ag-ui/run",
                        json={
                            "threadId": "t1",
                            "runId": "r1",
                            "messages": [{"id": "m1", "role": "user", "content": "go"}],
                            "state": {},
                            "tools": [],
                            "context": [],
                            "forwardedProps": {},
                        },
                        headers={"Authorization": f"Bearer {token}"},
                    )
            assert r.status_code == 200, r.text
            frames = sse_frames(r.text)
            assert any(f["type"] == "TOOL_CALL_RESULT" for f in frames)
            streams.append(_normalise(frames))
        finally:
            app.state.credential_store.close()
    assert streams[0] == streams[1]


# --- GH-285 redteam follow-ups ------------------------------------------------


async def test_resources_list_description_matches_tools_list_mcp_description(tmp_path):
    ts = ToolSet()

    @ts.tool(tier=1, name="ui_tool", ui=_full_ui(), mcp_description="MCP-FACING text")
    async def fn(inp: In) -> str:
        """LOOP-ONLY internal instructions."""
        return "x"

    async with _running(ts, tmp_path) as (_, c, _t, _k):
        await c.initialize()
        (tool,) = await c.list_tools()
        (entry,) = await c.list_resources()
        assert tool["description"] == "MCP-FACING text"
        assert entry["description"] == tool["description"]
        assert entry["title"] == tool["title"]
        assert "LOOP-ONLY" not in json.dumps(entry)


async def test_load_skill_entry_has_no_meta_next_to_ui_tool(tmp_path):
    skills = tmp_path / "skills"
    skills.mkdir()
    (skills / "s0.md").write_text(
        "---\nname: s0\ndescription: Does it\n---\nBody.\n", encoding="utf-8"
    )
    async with _running(
        _toolset(("ui_tool", _full_ui())), tmp_path, skills_dir=skills, mcp_skills="tool"
    ) as (_, c, _t, _k):
        await c.initialize()
        tools = {t["name"]: t for t in await c.list_tools()}
        assert "load_skill" in tools
        assert "_meta" not in tools["load_skill"]
        assert "_meta" in tools["ui_tool"]


async def test_initialize_and_tools_list_not_gated_on_client_extensions(tmp_path):
    results = []
    for sub, caps in (("a", {}), ("b", {"extensions": {"io.modelcontextprotocol/ui": {}}})):
        (tmp_path / sub).mkdir()
        async with _running(_toolset(("ui_tool", _full_ui())), tmp_path / sub) as (
            _,
            _c,
            transport,
            token,
        ):
            init = await _raw(
                transport,
                token,
                _rpc(
                    "initialize",
                    {"protocolVersion": "2025-06-18", "capabilities": caps, "clientInfo": {"name": "x", "version": "1"}},
                ),
            )
            sid = init.headers.get("mcp-session-id")
            headers = {"Authorization": f"Bearer {token}", "MCP-Protocol-Version": "2025-06-18"}
            if sid:
                headers["Mcp-Session-Id"] = sid
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as hc:
                tl = await hc.post("/mcp", json=_rpc("tools/list", id_=2), headers=headers)
            results.append((init.json()["result"]["capabilities"], tl.json()["result"]))
    assert results[0] == results[1]
    assert results[0][0]["resources"] == {"listChanged": False}
