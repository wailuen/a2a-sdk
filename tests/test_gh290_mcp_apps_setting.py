"""GH-290: AGENT_SDK_MCP_APPS=off hides MCP Apps pages on every MCP surface."""

from __future__ import annotations

import pytest
from pydantic import BaseModel, ValidationError

from agent_sdk import BaseAgentSettings, UiResource
from agent_sdk.agent.registry import ToolSet
from agent_sdk.app import Agent
from agent_sdk.testing import FakeModelClient

from ._log_capture import capture_agent_sdk_logs, record_text
from .test_gh285_mcp_resources import _raw, _rpc, _running

MARKER = "UNIQUE-PAGE-MARKER-290"
HTML = f"<!doctype html><html><body>{MARKER}</body></html>"
URI = "ui://app/view"
SID = "?session_id=" + "b" * 32


class In(BaseModel):
    x: str = ""


def _ts(with_ui: bool = True, html: object = HTML) -> ToolSet:
    ts = ToolSet()
    ui = UiResource(uri=URI, html=html) if with_ui else None  # type: ignore[arg-type]

    @ts.tool(tier=1, name="ui_tool", ui=ui)
    async def fn(inp: In) -> str:
        """Tool doc."""
        return "x"

    return ts


def _agent(tmp_path, ts, **env):
    return Agent(
        settings=BaseAgentSettings(
            DEV_MODE=True, DATA_DIR=str(tmp_path / "data"), AGENT_NAME="test-agent", **env
        ),
        model_client=FakeModelClient(),
        persona="p",
        toolsets=[ts],
    )


def test_setting_default_and_validation(tmp_path):
    assert BaseAgentSettings(DEV_MODE=True, DATA_DIR=str(tmp_path)).mcp_apps == "on"
    assert BaseAgentSettings(
        DEV_MODE=True, DATA_DIR=str(tmp_path), AGENT_SDK_MCP_APPS="off"
    ).mcp_apps == "off"
    with pytest.raises(ValidationError):
        BaseAgentSettings(DEV_MODE=True, DATA_DIR=str(tmp_path), AGENT_SDK_MCP_APPS="maybe")


def _off(tmp_path, ts, **env):
    return _agent(tmp_path, ts, AGENT_SDK_MCP_APPS="off", **env)


async def _snapshot(app, c):
    init = await c.initialize()
    return init, await c.list_tools()


async def test_off_identical_to_no_ui(tmp_path):
    from contextlib import asynccontextmanager  # noqa: F401

    import agent_sdk.testing.mcp as tm
    import httpx

    async def run(sub, ts, **env):
        (tmp_path / sub).mkdir()
        app = _agent(tmp_path / sub, ts, **env).build_app()
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            _, token = app.state.auth.api_keys.mint("t", admin=True)
            kf = tmp_path / f"{sub}.key"
            kf.write_text(token)
            async with tm.McpClient("http://test", key_file=kf, transport=transport) as c:
                out = await _snapshot(app, c)
            state = dict(app.state.ui_resources)
        app.state.credential_store.close()
        return out, state

    off_out, off_state = await run("a", _ts(True), AGENT_SDK_MCP_APPS="off")
    plain_out, _ = await run("b", _ts(False))
    assert off_state == {}
    assert off_out == plain_out
    assert "resources" not in off_out[0]["capabilities"]
    assert all("_meta" not in t for t in off_out[1])


async def test_off_resources_methods_not_found_after_auth(tmp_path, monkeypatch):
    import asyncio
    import contextlib
    import json

    import httpx

    from agent_sdk.routes import mcp as mcp_route

    app = _off(tmp_path, _ts(True)).build_app()
    async with contextlib.AsyncExitStack() as st:
        await st.enter_async_context(app.router.lifespan_context(app))
        transport = httpx.ASGITransport(app=app)
        _, token = app.state.auth.api_keys.mint("t", admin=True)
        monkeypatch.setattr(mcp_route, "_identity_key", lambda identity: "owner")
        queue: asyncio.Queue = asyncio.Queue(maxsize=8)
        mcp_route._sse_queues(app)["b" * 32] = (queue, "owner")
        for method, params in (
            ("resources/list", {}),
            ("resources/read", {"uri": URI}),
            ("resources/templates/list", {}),
        ):
            r = await _raw(transport, token, _rpc(method, params))
            assert r.json()["error"]["code"] == -32601, method
            r = await _raw(transport, token, _rpc(method, params), path="/mcp/messages" + SID)
            assert r.status_code == 202
            assert json.loads(queue.get_nowait())["error"]["code"] == -32601, method
            for path in ("/mcp", "/mcp/messages" + SID):
                r = await _raw(transport, None, _rpc(method, params), path=path)
                assert r.status_code == 401
        assert queue.empty()
    app.state.credential_store.close()


async def test_off_log_line_uris_only(tmp_path):
    with capture_agent_sdk_logs() as records:
        app = _off(tmp_path, _ts(True)).build_app()
    app.state.credential_store.close()
    texts = [record_text(r) for r in records]
    assert any("disabled" in t and URI in t for t in texts)
    assert not any(MARKER in t for t in texts)
    assert not any("registered" in t and URI in t for t in texts)


def test_off_still_fails_boot_on_broken_page(tmp_path):
    from pathlib import Path

    with pytest.raises(ValueError, match="missing or unreadable"):
        _off(tmp_path, _ts(True, html=Path(tmp_path / "nope.html"))).build_app()
    (tmp_path / "s").mkdir()
    with pytest.raises(ValueError, match="secret field"):
        Agent(
            settings=BaseAgentSettings(
                DEV_MODE=True,
                DATA_DIR=str(tmp_path / "s"),
                AGENT_NAME="test-agent",
                AGENT_SDK_MCP_APPS="off",
            ),
            model_client=FakeModelClient(),
            persona="p",
            toolsets=[_ts(True, html=f"<!doctype html><p>{'tok-' + MARKER}</p>")],
            artifact_vars={"K": __import__("pydantic").SecretStr("tok-" + MARKER)},
        ).build_app()


async def test_off_with_strict_schema_mode(tmp_path):
    import httpx

    import agent_sdk.testing.mcp as tm

    app = _off(tmp_path, _ts(True), AGENT_SDK_MCP_SCHEMA_MODE="strict").build_app()
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        _, token = app.state.auth.api_keys.mint("t", admin=True)
        kf = tmp_path / "k"
        kf.write_text(token)
        async with tm.McpClient("http://test", key_file=kf, transport=transport) as c:
            await c.initialize()
            tools = await c.list_tools()
    app.state.credential_store.close()
    assert tools and all("_meta" not in t for t in tools)


async def test_on_tools_list_meta_follows_registered_pages(tmp_path):
    async with _running(_ts(True), tmp_path) as (app, c, _t, _k):
        await c.initialize()
        assert (await c.list_tools())[0]["_meta"]["ui/resourceUri"] == URI
        app.state.ui_resources = {}
        assert "_meta" not in (await c.list_tools())[0]

