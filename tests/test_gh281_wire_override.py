"""GH-281: a content type's wire() override reaches every surface that ships
the card, not only MCP structuredContent, the AG-UI AGENT_ARTIFACT frame and
the A2UI translator.

Ruling (option a): https://github.com/wailuen/a2a-sdk/issues/281#issuecomment-7232996844
A2A DataPart (and its text fallback) and AG-UI TOOL_CALL_RESULT use wire();
MarketBriefing keeps its field-dict exception (LRN-377); the model-loop fold
uses wire() only when the class overrides ``_Wire.wire`` (w050 RT-001 r8).
"""

from __future__ import annotations

import json
from typing import Any, ClassVar

import pytest
from pydantic_core import PydanticSerializationError

from agent_sdk.a2ui.translator import A2uiCapabilities, translate
from agent_sdk.agent.events import ArtifactEvent, ToolResultEvent
from agent_sdk.agent.loop import TRANSCRIPT_DUMP_CONTEXT, fold_result_content
from agent_sdk.agent.registry import ToolRegistry, ToolSet
from agent_sdk.agent.runner import apply_output_modes, build_artifact
from agent_sdk.common.json_strict import dumps_strict
from agent_sdk.models.a2a import DataPart, TextPart
from agent_sdk.models.content_types import (
    _REGISTRY,
    ContentModel,
    DocumentItem,
    DocumentList,
    MarketBriefing,
    register_content_type,
)
from agent_sdk.routes.ag_ui import _RunMapper

_CATALOG = "urn:test-gh281-catalog:v1"
_CAPS_OFF = A2uiCapabilities(tier="none")
_CAPS_ON = A2uiCapabilities(tier="core", catalogs=[_CATALOG])


class _RoundedCard(ContentModel):
    data_type: ClassVar[str] = "_test_gh281_rounded_card"
    component: ClassVar[str] = "TestGh281RoundedCard"
    catalog_id: ClassVar[str] = _CATALOG
    amount: float = 1.23456789

    def _body_text(self) -> str:
        return f"amount {round(self.amount, 2)}"

    def wire(self) -> dict[str, Any]:
        return {"amount": round(self.amount, 2), "metadata": {"caveats": ["rounded"]}}


class _NonDictCard(ContentModel):
    data_type: ClassVar[str] = "_test_gh281_non_dict_card"
    component: ClassVar[str] = "TestGh281NonDictCard"
    catalog_id: ClassVar[str] = _CATALOG

    def _body_text(self) -> str:
        return "x"

    def wire(self) -> Any:  # type: ignore[override]
        return ["not", "a", "dict"]


@pytest.fixture(autouse=True)
def _register_cards():
    register_content_type(_RoundedCard)
    register_content_type(_NonDictCard)
    yield
    _REGISTRY.pop(_RoundedCard.data_type, None)
    _REGISTRY.pop(_NonDictCard.data_type, None)


def _event(model: Any) -> ArtifactEvent:
    return ArtifactEvent(data_type=model.data_type, tool_name="t", model=model)


def _parts(artifact):
    texts = [p for p in artifact.parts if isinstance(p, TextPart)]
    datas = [p for p in artifact.parts if isinstance(p, DataPart)]
    return texts, datas


def _mapper() -> _RunMapper:
    return _RunMapper("t1", "r1", A2uiCapabilities.from_metadata(None))


def test_a2a_datapart_is_wire_and_textpart_is_plain_text():
    card = _RoundedCard()
    assert card.wire() != card.model_dump(mode="json", by_alias=True, exclude_none=True)
    texts, datas = _parts(build_artifact(_event(card), _CAPS_OFF))
    assert datas[0].data == card.wire()
    assert texts[0].text == card.to_plain_text()


def test_a2a_text_fallback_is_dumps_strict_of_wire():
    card = _RoundedCard()
    art = build_artifact(_event(card), _CAPS_OFF)
    data_only = art.model_copy(update={"parts": _parts(art)[1]})
    out = apply_output_modes(data_only, ["text/plain"])
    assert len(out.parts) == 1
    assert out.parts[0].text == dumps_strict(card.wire())


def test_a2a_market_briefing_keeps_field_dict_and_matches_ag_ui_frame():
    mb = MarketBriefing(title="T", as_of="2026-01-01", prose="body")
    _, datas = _parts(build_artifact(_event(mb), _CAPS_OFF))
    assert isinstance(datas[0].data, dict)
    frames = _mapper().map(_event(mb))
    frame = next(f for f in frames if f.get("name") == "AGENT_ARTIFACT")
    assert datas[0].data == frame["value"]["data"]


def test_a2a_profile_type_datapart_parity_with_wire():
    """Parity check only: a non-overriding type's wire() already equals its
    model_dump, so this would pass before GH-281 too. test_a2a_datapart_is_wire
    is the guard for an overriding card."""
    doc = DocumentItem(id="1", name="n", web_url="https://x.example/d", last_modified="2026-02-03")
    dl = DocumentList(documents=[doc])
    _, datas = _parts(build_artifact(_event(dl), _CAPS_OFF))
    item = datas[0].data["documents"][0]
    assert "web_url" not in item and "last_modified" not in item
    assert datas[0].data == dl.wire()


def test_loop_fold_uses_wire_only_when_overridden():
    card = _RoundedCard()
    assert fold_result_content(card) == {"json": card.wire()}


def test_loop_fold_strips_resolved_key_from_overriding_wire():
    class _Marked(_RoundedCard):
        data_type: ClassVar[str] = "_test_gh281_marked_card"
        component: ClassVar[str] = "TestGh281MarkedCard"

        def wire(self) -> dict[str, Any]:
            return {"amount": 1, "__resolved__": {"forged": True}}

    folded = fold_result_content(_Marked())
    assert folded == {"json": {"amount": 1}}


def test_loop_fold_non_dict_wire_override_uses_transcript_dump():
    card = _NonDictCard()
    expected = card.model_dump(
        mode="json", by_alias=True, exclude_none=True,
        context={TRANSCRIPT_DUMP_CONTEXT: True},
    )
    assert fold_result_content(card) == {"json": expected}


def test_loop_fold_market_briefing_keeps_metadata_dump():
    mb = MarketBriefing(
        title="T", as_of="2026-01-01", prose="body",
        metadata={"caveats": ["stale prices"]},
    )
    expected = mb.model_dump(
        mode="json", by_alias=True, exclude_none=True,
        context={TRANSCRIPT_DUMP_CONTEXT: True},
    )
    folded = fold_result_content(mb)
    assert folded == {"json": expected}
    assert folded["json"]["metadata"]["caveats"] == ["stale prices"]


def test_loop_fold_non_overriding_class_keeps_transcript_dump():
    doc = DocumentItem(id="1", name="n", web_url="u", last_modified="d")
    folded = fold_result_content(DocumentList(documents=[doc]))["json"]["documents"][0]
    assert folded["web_url"] == "u" and folded["last_modified"] == "d"


def test_ag_ui_tool_call_result_is_wire_json_and_matches_artifact_frame():
    card = _RoundedCard()
    m = _mapper()
    frames = m.map(ToolResultEvent(tool_call_id="c1", tool_name="t", ok=True, result=card))
    content = next(f for f in frames if f["type"] == "TOOL_CALL_RESULT")["content"]
    assert json.loads(content) == card.wire()
    art = next(
        f for f in _mapper().map(_event(card)) if f.get("name") == "AGENT_ARTIFACT"
    )
    assert json.loads(content) == art["value"]["data"]


def test_ag_ui_tool_call_result_market_briefing_keeps_field_dict():
    mb = MarketBriefing(title="T", as_of="2026-01-01", prose="body")
    frames = _mapper().map(ToolResultEvent(tool_call_id="c1", tool_name="t", ok=True, result=mb))
    content = next(f for f in frames if f["type"] == "TOOL_CALL_RESULT")["content"]
    assert json.loads(content) == mb.model_dump(mode="json", by_alias=True, exclude_none=True)


def test_a2a_non_dict_wire_on_non_exempt_type_raises_value_error():
    with pytest.raises(ValueError):
        build_artifact(_event(_NonDictCard()), _CAPS_OFF)


_tools = ToolSet()


@_tools.tool(tier=1, emits=_NonDictCard, read_only=True)
async def non_dict_card() -> _NonDictCard:
    """Returns a card whose wire() is not an object."""
    return _NonDictCard()


@_tools.tool(tier=1, emits=_RoundedCard, read_only=True)
async def rounded_card() -> _RoundedCard:
    """Returns the rounded card."""
    return _RoundedCard()


async def test_cross_surface_parity(client):
    card = _RoundedCard()
    expected = card.wire()

    client.app.state.registry = ToolRegistry([_tools], {})
    init = await client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": "initialize",
              "params": {"protocolVersion": "2025-06-18", "capabilities": {}}},
    )
    headers = {"mcp-session-id": init.headers["mcp-session-id"], "mcp-protocol-version": "2025-06-18"}
    r = await client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 2, "method": "tools/call",
              "params": {"name": "rounded_card", "arguments": {}}},
        headers=headers,
    )
    assert r.json()["result"]["structuredContent"] == expected

    art = next(f for f in _mapper().map(_event(card)) if f.get("name") == "AGENT_ARTIFACT")
    assert art["value"]["data"] == expected

    result = _mapper().map(ToolResultEvent(tool_call_id="c", tool_name="t", ok=True, result=card))
    content = next(f for f in result if f["type"] == "TOOL_CALL_RESULT")["content"]
    assert json.loads(content) == expected

    _, datas = _parts(build_artifact(_event(card), _CAPS_OFF))
    assert datas[0].data == expected

    messages = translate(card, capabilities=_CAPS_ON)
    update = next(m for m in messages if "updateDataModel" in m)
    assert update["updateDataModel"]["value"] == expected


async def test_non_dict_wire_card_fails_task_with_32006(client, fake_model):
    from agent_sdk.testing import reply, tool_call

    from tests.test_a2a_error_envelope import _send_body, wait_for_state

    client.app.state.registry = ToolRegistry([_tools], {})
    fake_model.script(tool_call("non_dict_card", {}), reply("done"))
    r = await client.post("/v1/message:send", json=_send_body("go"))
    assert r.status_code == 200
    task_id = r.json()["id"]
    await wait_for_state(client, task_id, {"completed", "failed", "canceled"})
    task = (await client.get(f"/v1/tasks/{task_id}")).json()
    assert task["status"]["state"] == "failed"
    assert json.dumps(task).count("-32006") >= 1


def test_loop_fold_override_returning_decimal_and_datetime_is_json_safe():
    import datetime
    import decimal
    import uuid

    class _Money(_RoundedCard):
        data_type: ClassVar[str] = "_test_gh281_money_card"
        component: ClassVar[str] = "TestGh281MoneyCard"

        def wire(self) -> dict[str, Any]:
            return {
                "rounded": decimal.Decimal("1.23"),
                "at": datetime.datetime(2026, 1, 2, 3, 4, 5),
                "id": uuid.UUID(int=1),
                "nested": [decimal.Decimal("2.5")],
            }

    folded = fold_result_content(_Money())
    assert json.loads(dumps_strict(folded["json"]))["rounded"] == "1.23"
    assert folded["json"]["at"] == "2026-01-02T03:04:05"


def test_loop_fold_override_that_raises_falls_back_to_transcript_dump():
    class _Boom(_RoundedCard):
        data_type: ClassVar[str] = "_test_gh281_boom_card"
        component: ClassVar[str] = "TestGh281BoomCard"

        def wire(self) -> dict[str, Any]:
            raise RuntimeError("secret detail")

    card = _Boom()
    expected = card.model_dump(
        mode="json", by_alias=True, exclude_none=True,
        context={TRANSCRIPT_DUMP_CONTEXT: True},
    )
    assert fold_result_content(card) == {"json": expected}


def test_ag_ui_tool_call_result_decimal_wire_does_not_crash():
    import decimal

    class _Money2(_RoundedCard):
        data_type: ClassVar[str] = "_test_gh281_money2_card"
        component: ClassVar[str] = "TestGh281Money2Card"

        def wire(self) -> dict[str, Any]:
            return {"rounded": decimal.Decimal("1.23")}

    frames = _mapper().map(
        ToolResultEvent(tool_call_id="c1", tool_name="t", ok=True, result=_Money2())
    )
    content = next(f for f in frames if f["type"] == "TOOL_CALL_RESULT")["content"]
    assert json.loads(content) == {"rounded": "1.23"}


# ── w072 G1 round 3: fold fallback is logged; no str() fallback ──


class _Opaque:
    def __str__(self) -> str:
        return "OPAQUE-STR-SENTINEL"


def _transcript_dump(card: Any) -> dict[str, Any]:
    return card.model_dump(
        mode="json", by_alias=True, exclude_none=True,
        context={TRANSCRIPT_DUMP_CONTEXT: True},
    )


def _fold_warnings(caplog) -> list[str]:
    return [
        r.getMessage() for r in caplog.records
        if r.name == "agent_sdk.agent.loop" and "wire() failed" in r.getMessage()
    ]


def test_loop_fold_unconvertible_wire_value_uses_transcript_dump(caplog):
    """RT-305: an arbitrary object is never folded as its str()."""

    class _OpaqueCard(_RoundedCard):
        data_type: ClassVar[str] = "_test_gh281_opaque_card"
        component: ClassVar[str] = "TestGh281OpaqueCard"

        def wire(self) -> dict[str, Any]:
            return {"amount": 1, "obj": _Opaque()}

    card = _OpaqueCard()
    caplog.set_level("WARNING", logger="agent_sdk.agent.loop")
    folded = fold_result_content(card)
    assert folded == {"json": _transcript_dump(card)}
    assert "OPAQUE-STR-SENTINEL" not in json.dumps(folded)
    assert _fold_warnings(caplog) == [
        "wire() failed for _OpaqueCard; folding transcript dump"
    ]


def test_loop_fold_raising_wire_logs_class_name_only(caplog):
    """RT-304: the fallback is logged, without the exception text (SI-2)."""

    class _Boom2(_RoundedCard):
        data_type: ClassVar[str] = "_test_gh281_boom2_card"
        component: ClassVar[str] = "TestGh281Boom2Card"

        def wire(self) -> dict[str, Any]:
            raise RuntimeError("secret detail 7f3a")

    card = _Boom2()
    caplog.set_level("WARNING", logger="agent_sdk.agent.loop")
    assert fold_result_content(card) == {"json": _transcript_dump(card)}
    assert _fold_warnings(caplog) == ["wire() failed for _Boom2; folding transcript dump"]
    logged = "\n".join(r.getMessage() + str(r.exc_info) + str(r.args) for r in caplog.records)
    assert "secret detail 7f3a" not in logged


def test_loop_fold_successful_and_non_dict_wire_do_not_warn(caplog):
    caplog.set_level("WARNING", logger="agent_sdk.agent.loop")
    fold_result_content(_RoundedCard())
    fold_result_content(_NonDictCard())
    fold_result_content(MarketBriefing(title="T", as_of="2026-01-01", prose="b"))
    assert _fold_warnings(caplog) == []


# ── w072 phase round: coercion parity, empty wire(), MarketBriefing row ──

import datetime as _dt
import decimal as _decimal
import uuid as _uuid


class _CoercedCard(ContentModel):
    data_type: ClassVar[str] = "_test_gh281_coerced_card"
    component: ClassVar[str] = "TestGh281CoercedCard"
    catalog_id: ClassVar[str] = _CATALOG

    def _body_text(self) -> str:
        return "x"

    def wire(self) -> dict[str, Any]:
        return {
            "price": _decimal.Decimal("1.5"),
            "at": _dt.datetime(2026, 1, 2, 3, 4, 5),
            "id": _uuid.UUID(int=1),
        }


class _EmptyCard(_CoercedCard):
    data_type: ClassVar[str] = "_test_gh281_empty_card"
    component: ClassVar[str] = "TestGh281EmptyCard"

    def wire(self) -> dict[str, Any]:
        return {}


class _OpaqueWireCard(_CoercedCard):
    data_type: ClassVar[str] = "_test_gh281_opaque_wire_card"
    component: ClassVar[str] = "TestGh281OpaqueWireCard"

    def wire(self) -> dict[str, Any]:
        return {"obj": _Opaque()}


_COERCED = {"price": "1.5", "at": "2026-01-02T03:04:05", "id": str(_uuid.UUID(int=1))}


@pytest.fixture
def _extra_cards():
    cards = (_CoercedCard, _EmptyCard, _OpaqueWireCard)
    for c in cards:
        register_content_type(c)
    yield
    for c in cards:
        _REGISTRY.pop(c.data_type, None)


@_tools.tool(tier=1, emits=_CoercedCard, read_only=True)
async def coerced_card() -> _CoercedCard:
    """Returns a card whose wire() holds Decimal, datetime and UUID."""
    return _CoercedCard()


@pytest.mark.usefixtures("_extra_cards")
async def test_decimal_wire_override_agrees_on_every_surface(client):
    card = _CoercedCard()
    client.app.state.registry = ToolRegistry([_tools], {})
    init = await client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": "initialize",
              "params": {"protocolVersion": "2025-06-18", "capabilities": {}}},
    )
    headers = {"mcp-session-id": init.headers["mcp-session-id"], "mcp-protocol-version": "2025-06-18"}
    r = await client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 2, "method": "tools/call",
              "params": {"name": "coerced_card", "arguments": {}}},
        headers=headers,
    )
    body = r.json()["result"]
    assert not body.get("isError")
    assert body["structuredContent"] == _COERCED

    art = next(f for f in _mapper().map(_event(card)) if f.get("name") == "AGENT_ARTIFACT")
    assert art["value"]["data"] == _COERCED
    _, datas = _parts(build_artifact(_event(card), _CAPS_OFF))
    assert datas[0].data == _COERCED
    frames = _mapper().map(ToolResultEvent(tool_call_id="c", tool_name="t", ok=True, result=card))
    content = next(f for f in frames if f["type"] == "TOOL_CALL_RESULT")["content"]
    assert json.loads(content) == _COERCED

    _, datas = _parts(build_artifact(_event(card), _CAPS_ON))
    update = next(m for m in datas[0].data["messages"] if "updateDataModel" in m)
    assert update["updateDataModel"]["value"] == _COERCED
    on = _RunMapper("t1", "r1", _CAPS_ON).map(_event(card))
    a2ui = next(f for f in on if f.get("name") == "A2UI_UPDATE")
    update = next(m for m in a2ui["value"]["messages"] if "updateDataModel" in m)
    assert update["updateDataModel"]["value"] == _COERCED


@pytest.mark.usefixtures("_extra_cards")
def test_a2a_unconvertible_wire_value_still_raises_value_error():
    with pytest.raises(ValueError):
        build_artifact(_event(_OpaqueWireCard()), _CAPS_OFF)


@pytest.mark.usefixtures("_extra_cards")
def test_ag_ui_artifact_unconvertible_wire_value_is_not_str_coerced():
    with pytest.raises(PydanticSerializationError):
        _mapper().map(_event(_OpaqueWireCard()))


@pytest.mark.usefixtures("_extra_cards")
def test_ag_ui_tool_call_result_unconvertible_wire_uses_fallback():
    frames = _mapper().map(
        ToolResultEvent(tool_call_id="c", tool_name="t", ok=True, result=_OpaqueWireCard())
    )
    content = next(f for f in frames if f["type"] == "TOOL_CALL_RESULT")["content"]
    assert content == "tool result not serializable"
    assert "OPAQUE-STR-SENTINEL" not in content


@pytest.mark.usefixtures("_extra_cards")
def test_a2a_empty_object_wire_keeps_text_fallback():
    art = build_artifact(_event(_EmptyCard()), _CAPS_OFF)
    data_only = art.model_copy(update={"parts": _parts(art)[1]})
    out = apply_output_modes(data_only, ["text/plain"])
    assert out.parts[0].text == "{}"


def test_market_briefing_row_matches_documented_shapes():
    mb = MarketBriefing(title="T", as_of="2026-01-01", prose="body")
    field_dict = mb.model_dump(mode="json", by_alias=True, exclude_none=True)

    _, datas = _parts(build_artifact(_event(mb), _CAPS_OFF))
    assert datas[0].data == field_dict
    art = next(f for f in _mapper().map(_event(mb)) if f.get("name") == "AGENT_ARTIFACT")
    assert art["value"]["data"] == field_dict
    frames = _mapper().map(ToolResultEvent(tool_call_id="c", tool_name="t", ok=True, result=mb))
    content = next(f for f in frames if f["type"] == "TOOL_CALL_RESULT")["content"]
    assert json.loads(content) == field_dict

    caps = A2uiCapabilities(tier="core", catalogs=[mb.catalog_id])
    messages = translate(mb, capabilities=caps)
    update = next(m for m in messages if "updateDataModel" in m)
    assert update["updateDataModel"]["value"] == mb.to_markdown()


def test_a2ui_active_a2a_and_ag_ui_update_value_equals_wire():
    card = _RoundedCard()
    art = build_artifact(_event(card), _CAPS_ON)
    _, datas = _parts(art)
    messages = datas[0].data["messages"]
    update = next(m for m in messages if "updateDataModel" in m)
    assert update["updateDataModel"]["value"] == card.wire()

    mapper = _RunMapper("t1", "r1", _CAPS_ON)
    frames = mapper.map(_event(card))
    a2ui = next(f for f in frames if f.get("name") == "A2UI_UPDATE")
    msgs = a2ui["value"]["messages"]
    update = next(m for m in msgs if "updateDataModel" in m)
    assert update["updateDataModel"]["value"] == card.wire()


class _RaisingWireCard(_CoercedCard):
    data_type: ClassVar[str] = "_test_gh281_raising_wire_card"
    component: ClassVar[str] = "TestGh281RaisingWireCard"

    def wire(self) -> dict[str, Any]:
        raise RuntimeError("boom")


_mcp_tools = ToolSet()


@_mcp_tools.tool(tier=1, emits=_RaisingWireCard, read_only=True)
async def raising_wire_card() -> _RaisingWireCard:
    """Returns a card whose wire() raises."""
    return _RaisingWireCard()


@_mcp_tools.tool(tier=1, emits=_OpaqueWireCard, read_only=True)
async def opaque_wire_card() -> _OpaqueWireCard:
    """Returns a card whose wire() holds an unconvertible value."""
    return _OpaqueWireCard()


@_mcp_tools.tool(tier=1, emits=_NonDictCard, read_only=True)
async def non_dict_mcp_card() -> _NonDictCard:
    """Returns a card whose wire() is a list."""
    return _NonDictCard()


async def _mcp_call(client, name):
    init = await client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": "initialize",
              "params": {"protocolVersion": "2025-06-18", "capabilities": {}}},
    )
    headers = {"mcp-session-id": init.headers["mcp-session-id"], "mcp-protocol-version": "2025-06-18"}
    r = await client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 2, "method": "tools/call",
              "params": {"name": name, "arguments": {}}},
        headers=headers,
    )
    return r.json()


@pytest.mark.usefixtures("_extra_cards")
@pytest.mark.parametrize(
    "tool", ["opaque_wire_card", "non_dict_mcp_card"]
)
async def test_mcp_unconvertible_or_non_object_wire_is_iserror(client, tool):
    client.app.state.registry = ToolRegistry([_mcp_tools], {})
    out = await _mcp_call(client, tool)
    result = out["result"]
    assert result["isError"] is True
    assert result["content"][0]["text"] == "tool output not serializable"
    assert "structuredContent" not in result
    assert "OPAQUE-STR-SENTINEL" not in json.dumps(out)


@pytest.mark.usefixtures("_extra_cards")
async def test_mcp_raising_wire_stays_internal_error(client):
    register_content_type(_RaisingWireCard)
    try:
        client.app.state.registry = ToolRegistry([_mcp_tools], {})
        out = await _mcp_call(client, "raising_wire_card")
    finally:
        _REGISTRY.pop(_RaisingWireCard.data_type, None)
    assert out["error"]["code"] == -32603
    assert "boom" not in json.dumps(out)
