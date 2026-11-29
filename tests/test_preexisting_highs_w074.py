"""Pre-existing high findings fixed alongside w073/w074: LRN-191, LRN-388,
LRN-221/296, LRN-354."""

from __future__ import annotations

import json
import logging
from typing import Any, ClassVar

import httpx
import pytest

from agent_sdk.agent.events import ToolResultEvent
from agent_sdk.agent.loop import fold_result_content
from agent_sdk.agent.registry import ToolRegistry, ToolSet
from agent_sdk.a2ui.translator import A2uiCapabilities
from agent_sdk.models.content_types import _REGISTRY, ContentModel, register_content_type
from agent_sdk.routes.ag_ui import _RunMapper
from agent_sdk.routes.mcp import SUPPORTED_PROTOCOL_VERSIONS

_SECRET = "secret-detail-7f3a"


class _Opaque:
    def __str__(self) -> str:
        return _SECRET


class _OpaqueCard(ContentModel):
    data_type: ClassVar[str] = "_test_w074_opaque_card"
    component: ClassVar[str] = "TestW074OpaqueCard"
    catalog_id: ClassVar[str] = "urn:test-w074-catalog:v1"

    def _body_text(self) -> str:
        return "x"

    def wire(self) -> dict[str, Any]:
        return {"obj": _Opaque()}


class _BoomCard(_OpaqueCard):
    data_type: ClassVar[str] = "_test_w074_boom_card"
    component: ClassVar[str] = "TestW074BoomCard"
    catalog_id: ClassVar[str] = "urn:test-w074-catalog:v1"

    def wire(self) -> dict[str, Any]:
        raise RuntimeError(_SECRET)


@pytest.fixture
def cards():
    for c in (_OpaqueCard, _BoomCard):
        register_content_type(c)
    yield
    for c in (_OpaqueCard, _BoomCard):
        _REGISTRY.pop(c.data_type, None)


async def _admin_get(client, path):
    key = client.app.state.auth.api_keys.mint("adm", admin=True)[1]
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=client.app), base_url="http://test"
    ) as c:
        return await c.get(path, headers={"Authorization": f"Bearer {key}"})


async def test_selfcheck_info_reports_newest_mcp_version(client):
    r = await _admin_get(client, "/admin/api/selfcheck-info")
    assert r.status_code == 200
    assert r.json()["mcp_protocol_version"] == SUPPORTED_PROTOCOL_VERSIONS[0]


async def test_bootstrap_label_is_capped_and_line_safe_in_log(client, sdk_caplog):
    auth = client.app.state.auth
    auth.bootstrap._token = "boot-token"
    auth.bootstrap._expires_at = 1e18
    label = "a\n\x1b[31m" + "b" * 5000
    with sdk_caplog("agent_sdk.admin", logging.WARNING) as records:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=client.app), base_url="http://test"
        ) as c:
            await c.post(
                "/admin/api/keys",
                headers={"Authorization": "Bearer x", "X-Bootstrap-Token": "boot-token"},
                json={"label": label},
            )
    line = next(r.getMessage() for r in records if "mint attempted" in r.getMessage())
    assert "\n" not in line and "\x1b" not in line
    assert len(line) < 600
    assert "b" * 1000 not in line


def test_loop_fold_wire_failure_logs_exception_type_not_text(sdk_caplog, cards):
    with sdk_caplog("agent_sdk.agent.loop", logging.WARNING) as records:
        fold_result_content(_BoomCard())
    logged = "\n".join(r.getMessage() for r in records)
    assert "RuntimeError" in logged
    assert _SECRET not in logged


def test_ag_ui_unserializable_result_logs_exception_type_not_text(sdk_caplog, cards):
    mapper = _RunMapper("t1", "r1", A2uiCapabilities.from_metadata(None))
    with sdk_caplog("agent_sdk.ag_ui", logging.WARNING) as records:
        frames = mapper.map(
            ToolResultEvent(tool_call_id="c", tool_name="t", ok=True, result=_OpaqueCard())
        )
    content = next(f for f in frames if f["type"] == "TOOL_CALL_RESULT")["content"]
    assert content == "tool result not serializable"
    logged = "\n".join(r.getMessage() for r in records)
    assert "PydanticSerializationError" in logged
    assert _SECRET not in logged


_tools = ToolSet()


@_tools.tool(tier=1, emits=_OpaqueCard, read_only=True)
async def opaque_w074() -> _OpaqueCard:
    """Returns a card whose wire() holds an unconvertible value."""
    return _OpaqueCard()


async def test_mcp_unserializable_output_logs_exception_type_not_text(client, sdk_caplog, cards):
    client.app.state.registry = ToolRegistry([_tools], {})
    init = await client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": "initialize",
              "params": {"protocolVersion": "2025-06-18", "capabilities": {}}},
    )
    headers = {"mcp-session-id": init.headers["mcp-session-id"], "mcp-protocol-version": "2025-06-18"}
    with sdk_caplog("agent_sdk.routes.mcp", logging.WARNING) as records:
        r = await client.post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                  "params": {"name": "opaque_w074", "arguments": {}}},
            headers=headers,
        )
    assert r.json()["result"]["isError"] is True
    logged = "\n".join(r.getMessage() for r in records)
    assert "PydanticSerializationError" in logged
    assert _SECRET not in logged
    assert _SECRET not in json.dumps(r.json())


async def test_mcp_stream_parse_error_frame_is_strict_json(client):
    """LRN-354: the queued parse-error frame goes through dumps_strict."""
    import inspect
    import agent_sdk.routes.mcp as mcp_mod

    assert "json.dumps(" not in inspect.getsource(mcp_mod)
