"""GH-296: boot checks use the effective visibility, so the agent-wide default is covered."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel

from agent_sdk import BaseAgentSettings, UiResource
from agent_sdk.agent.registry import ToolSet
from agent_sdk.app import Agent
from agent_sdk.testing import FakeModelClient

from ._log_capture import capture_agent_sdk_logs

HTML = "<!doctype html><html><body>page</body></html>"
URI = "ui://app/view"


class In(BaseModel):
    x: str = ""


def _ts(*, ui: bool, page_vis: Any = None) -> ToolSet:
    ts = ToolSet()

    @ts.tool(
        tier=1,
        name="page_tool",
        ui=UiResource(uri=URI, html=HTML) if ui else None,
        visibility=page_vis,
    )
    async def page_tool(inp: In) -> str:
        """Page tool."""
        return "p"

    return ts


def _agent(tmp_path: Path, ts: ToolSet, **kw: Any) -> Agent:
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
        **kw,
    )


def _warned(records: list[logging.LogRecord]) -> bool:
    return any(
        "page_tool" in r.getMessage()
        and "app-only" in r.getMessage()
        and r.levelno == logging.WARNING for r in records
    )


def test_boot_error_default_app_without_ui_tool(tmp_path):
    with pytest.raises(ValueError) as exc:
        _agent(tmp_path, _ts(ui=False), default_tool_visibility={"app"}).build_app()
    assert "page_tool" in str(exc.value)
    assert "ui" in str(exc.value)


def test_boot_warning_ui_tool_app_only_via_default(tmp_path):
    with capture_agent_sdk_logs() as records:
        app = _agent(tmp_path, _ts(ui=True), default_tool_visibility={"app"}).build_app()
    app.state.credential_store.close()
    assert _warned(records)


def test_tool_level_override_clears_warning(tmp_path):
    with capture_agent_sdk_logs() as records:
        app = _agent(
            tmp_path,
            _ts(ui=True, page_vis={"model", "app"}),
            default_tool_visibility={"app"},
        ).build_app()
    app.state.credential_store.close()
    assert not _warned(records)
