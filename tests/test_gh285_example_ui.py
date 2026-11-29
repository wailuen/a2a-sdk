"""GH-285: a tracked sample page is served end to end over MCP (LRN-560)."""

from __future__ import annotations

import gc
from pathlib import Path

import httpx
import pytest
from pydantic import BaseModel

from agent_sdk import BaseAgentSettings, UiResource
from agent_sdk.agent.registry import ToolSet
from agent_sdk.app import Agent
from agent_sdk.testing import FakeModelClient
from agent_sdk.testing.mcp import McpClient

FIXTURE = Path(__file__).parent / "fixtures" / "gh285_map.html"
URI = "ui://gh285/map"


class In(BaseModel):
    place: str = ""


def _agent(tmp_path: Path) -> Agent:
    ts = ToolSet()

    @ts.tool(tier=1, ui=UiResource(uri=URI, html=FIXTURE))
    async def show_map(inp: In) -> str:
        """Show a map."""
        return "ok"

    return Agent(
        settings=BaseAgentSettings(
            DEV_MODE=True, DATA_DIR=str(tmp_path / "data"), AGENT_NAME="test-agent"
        ),
        model_client=FakeModelClient(),
        persona="p",
        toolsets=[ts],
    )


@pytest.mark.asyncio
async def test_fixture_page_is_served_over_mcp(tmp_path: Path) -> None:
    app = _agent(tmp_path).build_app()
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        _, token = app.state.auth.api_keys.mint("t", admin=True)
        key_file = tmp_path / "key"
        key_file.write_text(token)
        async with McpClient("http://test", key_file=key_file, transport=transport) as c:
            tools = await c.list_tools()
            meta = next(t for t in tools if t["name"] == "show_map")["_meta"]
            assert meta["ui"]["resourceUri"] == URI
            assert meta["ui/resourceUri"] == URI
            resources = await c.list_resources()
            assert [r["uri"] for r in resources] == [URI]
            read = await c.read_resource(URI)
            text = read["contents"][0]["text"]
    assert text == FIXTURE.read_bytes().decode("utf-8")
    app.state.credential_store.close()
    gc.collect()
