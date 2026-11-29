"""GH-286: allow-listed custom validator messages (SI-2)."""

from __future__ import annotations

import gc
import re
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import BaseModel, ValidationError, field_validator, model_validator
from pydantic_core import PydanticCustomError, core_schema

from agent_sdk.agent.loop import _VALIDATION_TYPE_PHRASES, safe_validation_message
from agent_sdk.agent.registry import ToolSet
from agent_sdk.example.agent import make_agent
from agent_sdk.testing import reply, tool_call

from .conftest import sse_frames

MARKER = "MARKER_secret_gh286"
MESSAGE = "give address or latitude+longitude, not both"
GENERIC = "input failed validation"
ROOT = Path(__file__).resolve().parent.parent


class PlaceIn(BaseModel):
    address: str | None = None
    latitude: float | None = None

    @model_validator(mode="after")
    def _xor(self) -> "PlaceIn":
        if self.address is not None and self.latitude is not None:
            raise PydanticCustomError("location_xor", MESSAGE)
        return self


class BraceIn(BaseModel):
    address: str | None = None

    @model_validator(mode="after")
    def _b(self) -> "BraceIn":
        raise PydanticCustomError("location_xor", "bad {x} here")


class CtxIn(BaseModel):
    address: str | None = None

    @model_validator(mode="after")
    def _c(self) -> "CtxIn":
        raise PydanticCustomError("location_xor", "bad {x} here", {"x": MARKER})


class CtxNoBraceIn(BaseModel):
    address: str | None = None

    @model_validator(mode="after")
    def _c(self) -> "CtxNoBraceIn":
        raise PydanticCustomError("location_xor", "plain text", {"x": MARKER})


class FstringIn(BaseModel):
    address: str

    @model_validator(mode="after")
    def _f(self) -> "FstringIn":
        raise PydanticCustomError("location_xor", f"got {self.address}")


class HostileIn(BaseModel):
    address: str | None = None

    @model_validator(mode="after")
    def _h(self) -> "HostileIn":
        raise PydanticCustomError("location_xor", "bad\u202e input\u2066 here")


class LongIn(BaseModel):
    address: str | None = None
    n: int = 201

    @model_validator(mode="after")
    def _l(self) -> "LongIn":
        raise PydanticCustomError("location_xor", "x" * self.n)


class PlainErrIn(BaseModel):
    address: str

    @field_validator("address")
    @classmethod
    def _p(cls, v: str) -> str:
        raise ValueError(f"bad {v}")


class KeyedInner(BaseModel):
    a: int = 0

    @model_validator(mode="after")
    def _k(self) -> "KeyedInner":
        raise PydanticCustomError("location_xor", MESSAGE)


class KeyedIn(BaseModel):
    by_key: dict[str, KeyedInner]


ALLOW = frozenset({"location_xor"})

tools = ToolSet()


def _register(name: str, model: type[BaseModel], allow: bool) -> None:
    async def _fn(inp: Any) -> dict[str, Any]:
        return {}

    _fn.__doc__ = f"GH-286 tool {name}."
    _fn.__annotations__["inp"] = model
    kwargs: dict[str, Any] = {"input_error_types": {"location_xor"}} if allow else {}
    tools.tool(tier=1, name=name, **kwargs)(_fn)


def _register_gen(name: str, model: type[BaseModel], allow: bool) -> None:
    async def _fn(inp: Any) -> Any:
        yield {}

    _fn.__doc__ = f"GH-286 generator tool {name}."
    _fn.__annotations__["inp"] = model
    kwargs: dict[str, Any] = {"input_error_types": {"location_xor"}} if allow else {}
    tools.tool(tier=1, name=name, **kwargs)(_fn)


_register_gen("gen_allowed", PlaceIn, True)
_register_gen("gen_plain", PlaceIn, False)
_register("place_allowed", PlaceIn, True)
_register("place_plain", PlaceIn, False)
_register("brace_allowed", BraceIn, True)
_register("ctx_allowed", CtxIn, True)
_register("ctxnobrace_allowed", CtxNoBraceIn, True)
_register("fstring_allowed", FstringIn, True)
_register("hostile_allowed", HostileIn, True)
_register("long_allowed", LongIn, True)
_register("plainerr_allowed", PlainErrIn, True)
_register("keyed_allowed", KeyedIn, True)

BOTH = {"address": "x", "latitude": 1.0}


@pytest.fixture
async def gh286(settings, fake_model):
    agent = make_agent(settings, model_client=fake_model)
    agent.toolsets = agent.toolsets + [tools]
    app = agent.build_app()
    async with app.router.lifespan_context(app):
        _, token = app.state.auth.api_keys.mint("test-admin", admin=True)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
            headers={"Authorization": f"Bearer {token}"},
        ) as c:
            yield c, fake_model
    app.state.credential_store.close()
    gc.collect()


def _flatten(obj: Any) -> str:
    if isinstance(obj, dict):
        return " ".join(_flatten(v) for v in obj.values())
    if isinstance(obj, (list, tuple)):
        return " ".join(_flatten(v) for v in obj)
    return obj if isinstance(obj, str) else ""


async def _mcp(client: httpx.AsyncClient, name: str, args: dict[str, Any]) -> str:
    r = await client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": "initialize",
              "params": {"protocolVersion": "2025-06-18", "capabilities": {}}},
    )
    headers = {"MCP-Protocol-Version": "2025-06-18"}
    if r.headers.get("mcp-session-id"):
        headers["Mcp-Session-Id"] = r.headers["mcp-session-id"]
    r = await client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 2, "method": "tools/call",
              "params": {"name": name, "arguments": args}},
        headers=headers,
    )
    result = r.json()["result"]
    assert result["isError"] is True
    return result["content"][0]["text"]


async def _a2a(gh: Any, name: str, args: dict[str, Any]) -> str:
    client, fake = gh
    fake.script(tool_call(name, args), reply("done"))
    async with client.stream(
        "POST",
        "/v1/message:stream",
        json={"message": {"messageId": "m1", "role": "user",
                          "parts": [{"kind": "text", "text": "go"}]}},
    ) as r:
        assert r.status_code == 200
        body = (await r.aread()).decode()
    assert sse_frames(body)
    assert len(fake.calls) == 2
    return _flatten(fake.calls[1]["messages"][-1])


async def _ag_ui(gh: Any, name: str, args: dict[str, Any]) -> str:
    client, fake = gh
    fake.script(tool_call(name, args), reply("done"))
    body = {"threadId": "t1", "runId": "r1",
            "messages": [{"id": "m1", "role": "user", "content": "go"}],
            "state": {}, "tools": [], "context": [], "forwardedProps": {}}
    r = await client.post("/ag-ui/run", json=body)
    assert r.status_code == 200
    results = [f for f in sse_frames(r.text) if f["type"] == "TOOL_CALL_RESULT"]
    assert results
    return _flatten(results)


async def _admin(client: httpx.AsyncClient, name: str, args: dict[str, Any]) -> dict[str, Any]:
    r = await client.post(f"/admin/api/tools/{name}/try", json=args)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ok"] is False
    return body


# (1) allowed + (2) not allowed, per surface

async def test_mcp_allowed_message_shown(gh286) -> None:
    assert MESSAGE in await _mcp(gh286[0], "place_allowed", BOTH)


async def test_mcp_without_allow_list_generic(gh286) -> None:
    text = await _mcp(gh286[0], "place_plain", BOTH)
    assert MESSAGE not in text
    assert GENERIC in text


async def test_a2a_allowed_message_shown(gh286) -> None:
    assert MESSAGE in await _a2a(gh286, "place_allowed", BOTH)


async def test_a2a_without_allow_list_generic(gh286) -> None:
    text = await _a2a(gh286, "place_plain", BOTH)
    assert MESSAGE not in text
    assert GENERIC in text


async def test_ag_ui_allowed_message_shown(gh286) -> None:
    assert MESSAGE in await _ag_ui(gh286, "place_allowed", BOTH)


async def test_ag_ui_without_allow_list_generic(gh286) -> None:
    text = await _ag_ui(gh286, "place_plain", BOTH)
    assert MESSAGE not in text
    assert GENERIC in text


async def test_a2a_generator_tool_allowed_message_shown(gh286) -> None:
    assert MESSAGE in await _a2a(gh286, "gen_allowed", BOTH)


async def test_a2a_generator_tool_without_allow_list_generic(gh286) -> None:
    text = await _a2a(gh286, "gen_plain", BOTH)
    assert MESSAGE not in text
    assert GENERIC in text


async def test_ag_ui_generator_tool_allowed_message_shown(gh286) -> None:
    assert MESSAGE in await _ag_ui(gh286, "gen_allowed", BOTH)


async def test_ag_ui_generator_tool_without_allow_list_generic(gh286) -> None:
    text = await _ag_ui(gh286, "gen_plain", BOTH)
    assert MESSAGE not in text
    assert GENERIC in text


async def test_admin_try_tool_allowed_message_shown(gh286) -> None:
    body = await _admin(gh286[0], "place_allowed", BOTH)
    assert body["error"]["category"] == "validation"
    assert MESSAGE in body["error"]["message"]


async def test_admin_try_tool_without_allow_list_generic(gh286) -> None:
    body = await _admin(gh286[0], "place_plain", BOTH)
    assert MESSAGE not in body["error"]["message"]
    assert GENERIC in body["error"]["message"]


# (3), (3b), (5), (4)

async def test_template_with_placeholder_and_ctx_generic(gh286) -> None:
    text = await _mcp(gh286[0], "ctx_allowed", {"address": "a"})
    assert GENERIC in text
    assert MARKER not in text


async def test_brace_check_alone_generic(gh286) -> None:
    text = await _mcp(gh286[0], "brace_allowed", {"address": "a"})
    assert GENERIC in text
    assert "{x}" not in text


async def test_allowed_type_with_ctx_generic(gh286) -> None:
    text = await _mcp(gh286[0], "ctxnobrace_allowed", {"address": "a"})
    assert GENERIC in text
    assert "plain text" not in text
    assert MARKER not in text


async def test_value_error_with_secret_generic(gh286) -> None:
    text = await _mcp(gh286[0], "plainerr_allowed", {"address": MARKER})
    assert "value failed a validation rule" in text
    assert MARKER not in text


# (6)

@pytest.mark.parametrize(
    "bad",
    [
        "value_error",
        "unknown_argument",
        next(c for c in core_schema.ErrorType.__args__ if c not in _VALIDATION_TYPE_PHRASES),  # type: ignore[attr-defined]
        "Bad-Name",
        "",
        1,
        "x" * 65,
        "1abc",
    ],
)
def test_decoration_rejects_bad_codes(bad: Any) -> None:
    ts = ToolSet()
    with pytest.raises(ValueError):
        ts.tool(input_error_types={bad})


@pytest.mark.parametrize("bad", ["", "abc", {}, 0, False, ["location_xor"], ("location_xor",)])
def test_decoration_rejects_non_set_containers(bad: Any) -> None:
    ts = ToolSet()
    with pytest.raises(ValueError):
        ts.tool(input_error_types=bad)


def test_decoration_accepts_good_code_and_default_empty() -> None:
    ts = ToolSet()

    @ts.tool(input_error_types={"location_xor"})
    async def a(inp: PlaceIn) -> dict[str, Any]:
        """A."""
        return {}

    @ts.tool()
    async def b(inp: PlaceIn) -> dict[str, Any]:
        """B."""
        return {}

    assert ts.decls[0].input_error_types == ALLOW
    assert ts.decls[1].input_error_types == frozenset()


# (8) dict-key loc

def test_dict_key_loc_redacted_and_message_shown() -> None:
    with pytest.raises(ValidationError) as ei:
        KeyedIn(by_key={MARKER: {"a": 1}})
    assert ei.value.errors()[0]["loc"] == ("by_key", MARKER)
    text = safe_validation_message("t", ei.value, KeyedIn, input_error_types=ALLOW)
    assert f"by_key.<key> — {MESSAGE}" in text
    assert MARKER not in text


# (10), (11)

async def test_hostile_chars_removed(gh286) -> None:
    text = await _mcp(gh286[0], "hostile_allowed", {"address": "a"})
    assert text.endswith("<root> — bad input here")
    assert "\u202e" not in text and "\u2066" not in text


class BlankIn(BaseModel):
    address: str | None = None

    @model_validator(mode="after")
    def _blank(self) -> "BlankIn":
        raise PydanticCustomError("location_xor", " \u202e\u2066 ")


def test_template_cleaning_to_empty_falls_back_to_generic() -> None:
    with pytest.raises(ValidationError) as ei:
        BlankIn()
    text = safe_validation_message("t", ei.value, BlankIn, input_error_types=ALLOW)
    assert text.endswith(GENERIC)
    assert "<root> — " + GENERIC in text


def test_template_201_chars_generic_and_200_shown() -> None:
    with pytest.raises(ValidationError) as ei:
        LongIn(n=201)
    assert GENERIC in safe_validation_message("t", ei.value, LongIn, input_error_types=ALLOW)
    with pytest.raises(ValidationError) as ei2:
        LongIn(n=200)
    assert "x" * 200 in safe_validation_message("t", ei2.value, LongIn, input_error_types=ALLOW)


def test_default_empty_set_keeps_generic() -> None:
    with pytest.raises(ValidationError) as ei:
        PlaceIn(**BOTH)
    text = safe_validation_message("t", ei.value, PlaceIn)
    assert MESSAGE not in text
    assert GENERIC in text


# (12)

def test_docs_state_literal_only_rule() -> None:
    for doc in ("docs/tools.md", "docs/security.md"):
        text = (ROOT / doc).read_text()
        assert "input_error_types" in text, doc
        flat = re.sub(r"\s+", " ", text)
        assert "must be a string literal" in flat, doc
        assert "cannot detect" in flat, doc
        assert "author owns that risk" in flat or "tool author owns that risk" in flat, doc


async def test_fstring_template_is_not_detected_documented_outcome(gh286) -> None:
    text = await _mcp(gh286[0], "fstring_allowed", {"address": MARKER})
    assert MARKER in text


# (13)

async def test_load_skill_unknown_argument_unchanged(settings, fake_model, tmp_path) -> None:
    skills = tmp_path / "skills"
    skills.mkdir()
    (skills / "s0.md").write_text(
        "---\nname: s0\ndescription: d\n---\nBody.\n", encoding="utf-8"
    )
    agent = make_agent(settings, model_client=fake_model)
    agent.skills_dir = skills
    agent.mcp_skills = "tool"
    app = agent.build_app()
    async with app.router.lifespan_context(app):
        _, token = app.state.auth.api_keys.mint("test-admin", admin=True)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
            headers={"Authorization": f"Bearer {token}"},
        ) as client:
            text = await _mcp(client, "load_skill", {"bogus": MARKER})
    app.state.credential_store.close()
    gc.collect()
    assert text == "tool 'load_skill' input invalid: bogus — unknown argument (not in the tool's input schema)"
    assert MARKER not in text
