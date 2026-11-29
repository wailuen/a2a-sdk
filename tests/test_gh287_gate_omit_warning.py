"""GH-287 follow-up: run_gate warns when structuredContent arrives without a listed outputSchema."""

from __future__ import annotations

import httpx
from pydantic import BaseModel, Field

from agent_sdk import BaseAgentSettings
from agent_sdk.agent.registry import ToolSet
from agent_sdk.app import Agent
from agent_sdk.testing import FakeModelClient
from agent_sdk.testing.mcp import McpClient, run_gate


class _In(BaseModel):
    a: str = Field(default="", description="d")


class _Out(BaseModel):
    n: int


async def _run(tmp_path, **env: str):
    ts = ToolSet()

    @ts.tool(tier=1, read_only=True, emits=_Out)
    async def good(inp: _In) -> _Out:
        """Returns an object."""
        return _Out(n=1)

    app = Agent(
        settings=BaseAgentSettings(DEV_MODE=True, DATA_DIR=str(tmp_path / "data"), AGENT_NAME="t", **env),
        model_client=FakeModelClient(),
        persona="p",
        toolsets=[ts],
    ).build_app()
    async with app.router.lifespan_context(app):
        _, token = app.state.auth.api_keys.mint("t", admin=True)
        key_file = tmp_path / "key"
        key_file.write_text(token)
        async with McpClient("http://test", key_file=key_file, transport=httpx.ASGITransport(app=app)) as c:
            res = await run_gate(c, {"good": {"a": "x"}})
    app.state.credential_store.close()
    return res


async def test_gate_warns_when_structured_content_has_no_listed_schema(tmp_path):
    res = await _run(tmp_path, AGENT_SDK_MCP_OUTPUT_SCHEMA="omit")
    assert res.failures == []
    assert res.called == ["good"]
    assert any("good" in w and "structuredContent" in w and "outputSchema" in w for w in res.warnings)


async def test_gate_no_such_warning_in_full_mode(tmp_path):
    res = await _run(tmp_path / "f")
    assert res.failures == []
    assert not any("structuredContent" in w for w in res.warnings)
