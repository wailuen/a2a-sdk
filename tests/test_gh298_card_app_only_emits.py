"""GH-298: app-only tools do not feed the card / A2UI emits set."""
from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel

from agent_sdk import BaseAgentSettings, UiResource
from agent_sdk.agent.registry import ToolSet
from agent_sdk.app import Agent
from agent_sdk.models.content_types import _REGISTRY, ContentModel, register_content_type
from agent_sdk.testing import FakeModelClient

from .test_gh289_tool_visibility import HTML, URI, _running

A2UI_MODE = "application/a2ui+json"
CAT_APP = "urn:test-gh298-app:v1"
CAT_NORMAL = "urn:test-gh298-normal:v1"


class In(BaseModel):
    x: str = ""


class _AppCard(ContentModel):
    data_type = "gh298_app"
    component = "Gh298App"
    catalog_id = CAT_APP
    text: str = ""


class _NormalCard(ContentModel):
    data_type = "gh298_normal"
    component = "Gh298Normal"
    catalog_id = CAT_NORMAL
    text: str = ""


@pytest.fixture(autouse=True)
def _registered() -> Iterator[None]:
    register_content_type(_AppCard)
    register_content_type(_NormalCard)
    try:
        yield
    finally:
        _REGISTRY.pop("gh298_app", None)
        _REGISTRY.pop("gh298_normal", None)


def _agent(tmp_path: Path, ts: ToolSet) -> Agent:
    return Agent(
        settings=BaseAgentSettings(
            DEV_MODE=True,
            DATA_DIR=str(tmp_path / "data"),
            AGENT_NAME="test-agent",
            AGENT_SDK_MCP_APPS="on",
        ),
        model_client=FakeModelClient(),
        persona="p",
        toolsets=[ts],
    )


def _toolset(*, app: bool, normal: bool, normal_visibility: Any = None) -> ToolSet:
    ts = ToolSet()

    @ts.tool(tier=1, name="page_tool", ui=UiResource(uri=URI, html=HTML))
    async def page_tool(inp: In) -> str:
        """Page tool."""
        return "p"

    if app:
        @ts.tool(tier=1, name="app_tool", emits=_AppCard, visibility={"app"})
        async def app_tool(inp: In) -> _AppCard:
            """App tool."""
            return _AppCard()

    if normal:
        @ts.tool(tier=1, name="normal_tool", emits=_NormalCard, visibility=normal_visibility)
        async def normal_tool(inp: In) -> _NormalCard:
            """Normal tool."""
            return _NormalCard()

    return ts


def _catalogs(card: dict) -> list[str]:
    for ext in card["capabilities"].get("extensions", []):
        if "a2ui" in ext["uri"]:
            return list(ext["params"]["supportedCatalogIds"])
    return []


def _has_a2ui_ext(card: dict) -> bool:
    return any("a2ui" in e["uri"] for e in card["capabilities"].get("extensions", []))


@pytest.mark.asyncio
async def test_only_app_only_emitter_turns_a2ui_off(tmp_path: Path) -> None:
    async with _running(_agent(tmp_path, _toolset(app=True, normal=False))) as (app, _):
        card = app.state.agent_card
        assert app.state.a2ui_enabled is False
        assert not _has_a2ui_ext(card)
        assert A2UI_MODE not in card["defaultOutputModes"]


@pytest.mark.asyncio
async def test_mixed_emitters_list_only_the_normal_catalog(tmp_path: Path) -> None:
    async with _running(_agent(tmp_path, _toolset(app=True, normal=True))) as (app, _):
        card = app.state.agent_card
        assert app.state.a2ui_enabled is True
        assert _catalogs(card) == [CAT_NORMAL]
        assert A2UI_MODE in card["defaultOutputModes"]


@pytest.mark.asyncio
async def test_no_visibility_card_unchanged(tmp_path: Path) -> None:
    import json

    from agent_sdk.routes.agent_card import build_agent_card, compute_a2ui_enabled

    ts = _toolset(app=False, normal=True)

    @ts.tool(tier=2, name="tier2_tool", emits=_NormalCard)
    async def tier2_tool(inp: In) -> _NormalCard:
        """Tier 2 tool."""
        return _NormalCard()

    async with _running(_agent(tmp_path, ts)) as (app, _):
        legacy = [m for e in app.state.registry.all() for m in e.decl.emits_types]
        ref = build_agent_card(
            app.state.settings,
            app.state.registry,
            app.state.credential_fields,
            allowed_components=None,
            a2ui_enabled=compute_a2ui_enabled(None, legacy),
            emits=legacy,
        )
        assert json.dumps(app.state.agent_card, separators=(",", ":")) == json.dumps(
            ref, separators=(",", ":")
        )
        assert app.state.a2ui_enabled is True
        assert _catalogs(app.state.agent_card) == [CAT_NORMAL]


@pytest.mark.asyncio
async def test_card_builder_fallback_filters_app_only(tmp_path: Path) -> None:
    from agent_sdk.routes.agent_card import build_agent_card

    async with _running(_agent(tmp_path, _toolset(app=True, normal=True))) as (app, _):
        registry = app.state.registry
        settings = app.state.settings
        card = build_agent_card(settings, registry, a2ui_enabled=True, allowed_components=None)
        assert _catalogs(card) == [CAT_NORMAL]


@pytest.mark.asyncio
async def test_app_only_tool_still_in_mcp_tools_list(tmp_path: Path) -> None:
    async with _running(_agent(tmp_path, _toolset(app=True, normal=False))) as (_, c):
        r = await c.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}})
        tools = {t["name"]: t for t in r.json()["result"]["tools"]}
        assert "app_tool" in tools
        assert "outputSchema" in tools["app_tool"]
