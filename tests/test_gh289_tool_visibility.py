"""GH-289: tool ``visibility`` (model / app) for MCP Apps tools."""

from __future__ import annotations

import gc
import json
import logging
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import BaseModel

from agent_sdk import BaseAgentSettings, UiResource
from agent_sdk.agent.registry import ToolSet
from agent_sdk.app import Agent
from agent_sdk.testing import FakeModelClient, reply, tool_call

from ._log_capture import capture_agent_sdk_logs
from .conftest import wait_for_state

HTML = "<!doctype html><html><body>page</body></html>"
URI = "ui://app/view"
RAN: list[str] = []


class In(BaseModel):
    x: str = ""


def _ts(
    *,
    app_vis: Any = frozenset({"app"}),
    page: bool = True,
    page_vis: Any = None,
    plain_vis: Any = None,
) -> ToolSet:
    ts = ToolSet()
    ui = UiResource(uri=URI, html=HTML) if page else None

    @ts.tool(tier=1, name="page_tool", ui=ui, visibility=page_vis)
    async def page_tool(inp: In) -> str:
        """Page tool."""
        RAN.append("page_tool")
        return "p"

    @ts.tool(tier=1, name="app_tool", visibility=app_vis)
    async def app_tool(inp: In) -> str:
        """App tool."""
        RAN.append("app_tool")
        return "a"

    @ts.tool(tier=1, name="plain_tool", visibility=plain_vis)
    async def plain_tool(inp: In) -> str:
        """Plain tool."""
        RAN.append("plain_tool")
        return "n"

    return ts


def _agent(tmp_path: Path, ts: ToolSet, model: Any = None, apps: str = "on", **kw: Any) -> Agent:
    return Agent(
        settings=BaseAgentSettings(
            DEV_MODE=True,
            DATA_DIR=str(tmp_path / "data"),
            AGENT_NAME="test-agent",
            AGENT_SDK_MCP_APPS=apps,
        ),
        model_client=model or FakeModelClient(),
        persona="p",
        toolsets=[ts],
        **kw,
    )


@asynccontextmanager
async def _running(agent: Agent):
    app = agent.build_app()
    async with app.router.lifespan_context(app):
        _, token = app.state.auth.api_keys.mint("t", admin=True)
        client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
            headers={"Authorization": f"Bearer {token}"},
        )
        try:
            yield app, client
        finally:
            await client.aclose()
    app.state.credential_store.close()
    gc.collect()


def _rpc(method: str, params: dict | None = None) -> dict:
    return {"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}


async def _list(c: httpx.AsyncClient) -> list[dict]:
    r = await c.post("/mcp", json=_rpc("tools/list"))
    return r.json()["result"]["tools"]


# --- decoration -------------------------------------------------------------


@pytest.mark.parametrize(
    "good",
    [{"model"}, {"app"}, {"model", "app"}, frozenset({"app"})],
)
def test_decoration_accepts_valid(good):
    ts = ToolSet()

    @ts.tool(tier=1, visibility=good)
    async def t(inp: In) -> str:
        """d"""
        return ""

    assert ts.decls[0].visibility == frozenset(good)


def test_default_visibility_is_none():
    ts = ToolSet()

    @ts.tool(tier=1)
    async def t(inp: In) -> str:
        """d"""
        return ""

    assert ts.decls[0].visibility is None


SECRET = "sekret-value-289"


@pytest.mark.parametrize(
    "bad",
    [set(), frozenset(), ["app"], ("app",), "app", {"other"}, {"app", SECRET}, {1}, 5, {"App"}],
)
def test_decoration_rejects_bad_values_without_echo(bad):
    ts = ToolSet()
    with pytest.raises(ValueError) as exc:
        ts.tool(tier=1, visibility=bad)
    assert "visibility" in str(exc.value)
    assert SECRET not in str(exc.value)
    assert "other" not in str(exc.value)


def test_decoration_rejects_tier2():
    ts = ToolSet()
    with pytest.raises(ValueError) as exc:
        ts.tool(tier=2, visibility={"app"})
    assert "visibility" in str(exc.value)


@pytest.mark.parametrize("bad", [set(), ["app"], "app", {"x"}])
def test_agent_default_visibility_validated(tmp_path, bad):
    with pytest.raises(ValueError) as exc:
        _agent(tmp_path, _ts(), default_tool_visibility=bad)
    assert "visibility" in str(exc.value)


# --- tools/list -------------------------------------------------------------


async def test_tools_list_emits_visibility_merged(tmp_path):
    ts = _ts(page_vis={"model", "app"})
    async with _running(_agent(tmp_path, ts)) as (_, c):
        tools = {t["name"]: t for t in await _list(c)}
    assert tools["page_tool"]["_meta"]["ui"] == {
        "resourceUri": URI,
        "visibility": ["app", "model"],
    }
    assert tools["page_tool"]["_meta"]["ui/resourceUri"] == URI
    assert tools["app_tool"]["_meta"] == {"ui": {"visibility": ["app"]}}
    assert "_meta" not in tools["plain_tool"]


async def test_no_visibility_tools_list_unchanged(tmp_path):
    ts = ToolSet()

    @ts.tool(tier=1, name="plain")
    async def plain(inp: In) -> str:
        """d"""
        return ""

    ts2 = ToolSet()

    @ts2.tool(tier=1, name="plain")
    async def plain2(inp: In) -> str:
        """d"""
        return ""

    async with _running(_agent(tmp_path, ts)) as (_, c):
        a = await c.post("/mcp", json=_rpc("tools/list"))
    (tmp_path / "b").mkdir()
    async with _running(_agent(tmp_path / "b", ts2)) as (_, c):
        b = await c.post("/mcp", json=_rpc("tools/list"))
    assert a.content == b.content
    assert "_meta" not in a.json()["result"]["tools"][0]


async def test_agent_default_applies_and_tool_overrides(tmp_path):
    ts = _ts(app_vis=None, plain_vis={"model"})
    agent = _agent(tmp_path, ts, default_tool_visibility={"model", "app"})
    async with _running(agent) as (_, c):
        tools = {t["name"]: t for t in await _list(c)}
    assert tools["app_tool"]["_meta"]["ui"]["visibility"] == ["app", "model"]
    assert tools["plain_tool"]["_meta"]["ui"]["visibility"] == ["model"]
    assert tools["page_tool"]["_meta"]["ui"]["visibility"] == ["app", "model"]


async def test_tier2_not_given_default(tmp_path):
    ts = ToolSet()

    @ts.tool(tier=1, name="p", ui=UiResource(uri=URI, html=HTML))
    async def p(inp: In) -> str:
        """d"""
        return ""

    @ts.tool(tier=2, name="t2")
    async def t2(inp: In) -> str:
        """d"""
        return ""

    agent = _agent(tmp_path, ts, default_tool_visibility={"model"})
    async with _running(agent) as (app, _c):
        assert app.state.registry.get("t2").visibility is None


async def test_off_omits_visibility_and_app_only(tmp_path):
    ts = _ts(page_vis={"model", "app"}, plain_vis={"model"})
    async with _running(_agent(tmp_path, ts, apps="off")) as (_, c):
        tools = {t["name"]: t for t in await _list(c)}
    assert set(tools) == {"page_tool", "plain_tool"}
    assert all("_meta" not in t for t in tools.values())


async def test_off_tools_call_app_only_same_as_unknown(tmp_path):
    RAN.clear()
    async with _running(_agent(tmp_path, _ts(), apps="off")) as (_, c):
        unknown = await c.post("/mcp", json=_rpc("tools/call", {"name": "nope", "arguments": {}}))
        app_only = await c.post("/mcp", json=_rpc("tools/call", {"name": "app_tool", "arguments": {}}))
        assert app_only.json()["error"]["code"] == -32602
        assert app_only.content == unknown.content
        assert "app_tool" not in RAN
        ok = await c.post("/mcp", json=_rpc("tools/call", {"name": "plain_tool", "arguments": {}}))
        assert ok.json()["result"]["isError"] is False


async def test_on_tools_call_app_only_runs(tmp_path):
    RAN.clear()
    async with _running(_agent(tmp_path, _ts(), apps="on")) as (_, c):
        r = await c.post("/mcp", json=_rpc("tools/call", {"name": "app_tool", "arguments": {}}))
        assert r.json()["result"]["isError"] is False
    assert RAN == ["app_tool"]


async def test_off_legacy_messages_app_only_unknown(tmp_path):
    import asyncio

    from agent_sdk.routes import mcp as mcp_route

    RAN.clear()
    async with _running(_agent(tmp_path, _ts(), apps="off")) as (app, c):
        sid = "b" * 32
        queue: asyncio.Queue = asyncio.Queue(maxsize=8)
        orig = mcp_route._identity_key
        mcp_route._identity_key = lambda identity: "owner"  # type: ignore[assignment]
        try:
            mcp_route._sse_queues(app)[sid] = (queue, "owner")
            for name in ("nope", "app_tool"):
                r = await c.post(
                    f"/mcp/messages?session_id={sid}",
                    json={**_rpc("tools/call", {"name": name, "arguments": {}}), "id": 7},
                )
                assert r.status_code == 202
            frames = [await asyncio.wait_for(queue.get(), 2) for _ in range(2)]
        finally:
            mcp_route._identity_key = orig  # type: ignore[assignment]
    bodies = [json.dumps(f if isinstance(f, dict) else f, sort_keys=True, default=str) for f in frames]
    assert bodies[0] == bodies[1]
    assert "app_tool" not in RAN


# --- model surfaces ---------------------------------------------------------


def _a2a_body(text: str = "go") -> dict:
    return {
        "message": {
            "role": "user",
            "parts": [{"kind": "text", "text": text}],
            "messageId": uuid.uuid4().hex,
        }
    }


def _tool_names(model: FakeModelClient) -> set[str]:
    return {t["name"] for t in model.calls[0]["tools"]}


def _results(model: FakeModelClient) -> list[str]:
    out = []
    for msg in model.calls[-1]["messages"]:
        for block in msg.get("content") or []:
            if isinstance(block, dict) and "toolResult" in block:
                for part in block["toolResult"].get("content") or []:
                    out.append(part.get("text", ""))
    return out


async def test_a2a_model_never_sees_or_runs_app_only(tmp_path):
    RAN.clear()
    model = FakeModelClient([tool_call("app_tool", {}), reply("done")])
    async with _running(_agent(tmp_path, _ts(), model)) as (_, c):
        r = await c.post("/v1/message:send", json=_a2a_body())
        await wait_for_state(c, r.json()["id"])
    assert "app_tool" not in _tool_names(model)
    assert {"page_tool", "plain_tool"} <= _tool_names(model)
    assert "app_tool" not in RAN
    assert any("unknown tool" in t for t in _results(model))


async def test_agui_model_never_sees_or_runs_app_only(tmp_path):
    RAN.clear()
    model = FakeModelClient([tool_call("app_tool", {}), reply("done")])
    body = {
        "threadId": uuid.uuid4().hex,
        "runId": uuid.uuid4().hex,
        "messages": [{"id": "m1", "role": "user", "content": "go"}],
        "state": {},
        "tools": [],
        "context": [],
        "forwardedProps": {},
    }
    async with _running(_agent(tmp_path, _ts(), model)) as (_, c):
        r = await c.post("/ag-ui/run", json=body)
        assert r.status_code == 200
    assert "app_tool" not in _tool_names(model)
    assert "app_tool" not in RAN
    assert any("unknown tool" in t for t in _results(model))


# --- card and admin ---------------------------------------------------------


async def test_card_omits_app_only(tmp_path):
    async with _running(_agent(tmp_path, _ts())) as (_, c):
        card = (await c.get("/.well-known/agent-card.json")).json()
    ids = {s["id"] for s in card["skills"]}
    assert "app_tool" not in ids
    assert {"page_tool", "plain_tool"} <= ids


async def test_admin_lists_app_only_marked(tmp_path):
    async with _running(_agent(tmp_path, _ts())) as (_, c):
        tools = {t["name"]: t for t in (await c.get("/admin/api/tools")).json()["tools"]}
    assert tools["app_tool"]["app_only"] is True
    assert tools["plain_tool"]["app_only"] is False
    assert tools["page_tool"]["app_only"] is False


# --- boot checks ------------------------------------------------------------


def test_boot_error_app_only_without_ui_tool(tmp_path):
    with pytest.raises(ValueError) as exc:
        _agent(tmp_path, _ts(page=False)).build_app()
    assert "app_tool" in str(exc.value)
    assert "ui" in str(exc.value)


def test_boot_error_via_agent_default(tmp_path):
    ts = ToolSet()

    @ts.tool(tier=1, name="only_tool")
    async def only_tool(inp: In) -> str:
        """d"""
        return ""

    with pytest.raises(ValueError) as exc:
        _agent(tmp_path, ts, default_tool_visibility={"app"}).build_app()
    assert "only_tool" in str(exc.value)


def test_boot_warning_ui_tool_app_only(tmp_path):
    ts = _ts(app_vis=None, page_vis={"app"})
    with capture_agent_sdk_logs() as records:
        app = _agent(tmp_path, ts).build_app()
    app.state.credential_store.close()
    assert any("page_tool" in r.getMessage() and r.levelno == logging.WARNING for r in records)


def test_no_boot_error_when_ui_tool_present(tmp_path):
    app = _agent(tmp_path, _ts()).build_app()
    app.state.credential_store.close()
