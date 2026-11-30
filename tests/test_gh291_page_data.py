"""GH-291: ``ToolResult(value, page_data)`` carries raw values to a ``ui=`` page
through the MCP result ``_meta["io.a2a-sdk/page"]``; every other surface sees
only ``.value``."""

from __future__ import annotations

import asyncio
import dataclasses
import gc
import json
import logging
import re
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import BaseModel

import agent_sdk
from agent_sdk import BaseAgentSettings, UiResource
from agent_sdk.agent.deferred import DeferredResult
from agent_sdk.agent.loop import ToolInterrupt
from agent_sdk.agent.registry import (
    TOOL_ACCESS_REFUSAL,
    ToolAccessDenied,
    ToolSet,
)
from agent_sdk.agent.reuse import Reusable, ToolResult
from agent_sdk.app import Agent
from agent_sdk.common.json_strict import dumps_strict
from agent_sdk.credentials.fields import CredentialField
from agent_sdk.models.content_types import BarChart, BarItem
from agent_sdk.sources import SourceAdapter
from agent_sdk.testing import FakeModelClient, reply, tool_call
from tests._log_capture import capture_agent_sdk_logs, record_text
from tests.conftest import wait_for_state
from tests.test_gh173_mcp_non_finite_output import _legacy_post, _legacy_session_for
from tests.test_gh224_mcp_elicitation import ELICIT, accept, init_session, open_call

KEY = "io.a2a-sdk/page"
HTML = "<!doctype html><html><body>page</body></html>"
LIMIT = 150_000
SECRET = "gh291-secret-value-0123456789abcdef"
MARK = "gh291-page-marker-value-4471"
LONE = json.loads('"a\\ud800b"')
PAGE = {"rows": [1, 2, {"n": "x"}], "mark": MARK}
RAN: list[str] = []
LEAK = [SECRET]


class In(BaseModel):
    mode: str = "ok"
    n: int = 0


def _ui(name: str) -> UiResource:
    return UiResource(uri=f"ui://app/{name}", html=HTML)


def _chain(depth: int, final: Any) -> Any:
    loop = asyncio.get_running_loop()
    inner = final
    for _ in range(depth):
        fut: asyncio.Future[Any] = loop.create_future()
        fut.set_result(inner)
        inner = DeferredResult(fut)
    return inner


def _bars() -> BarChart:
    return BarChart(bars=[BarItem(category="a", value=1.5)])


def _toolset() -> ToolSet:
    ts = ToolSet()

    @ts.tool(tier=1, name="page_tool", ui=_ui("page"), long_running=True)
    async def page_tool(inp: In) -> Any:
        """Page tool."""
        m = inp.mode
        if m == "ok":
            return ToolResult("v", page_data=PAGE)
        if m == "none":
            return ToolResult("v")
        if m == "wrap_reusable":
            return ToolResult(Reusable("v", "entity_id", "L"), page_data=PAGE)
        if m == "reusable_wrap":
            return Reusable(ToolResult("v", page_data=PAGE), "entity_id", "L")
        if m == "deferred":
            return _chain(2, ToolResult("v", page_data=PAGE))
        if m == "deferred_deep":
            return _chain(3, ToolResult("v", page_data=PAGE))
        if m == "list":
            return ToolResult("v", page_data=[1])
        if m == "intkey":
            return ToolResult("v", page_data={1: "a"})
        if m == "nan":
            return ToolResult("v", page_data={"x": float("nan"), "mark": MARK})
        if m == "surrogate":
            return ToolResult("v", page_data={"x": LONE, "mark": MARK})
        if m == "blob":
            return ToolResult("v", page_data={"blob": "x" * inp.n})
        if m == "secret":
            return ToolResult("v", page_data={"leak": SECRET, "mark": MARK})
        if m == "leak":
            return ToolResult("v", page_data={"leak": LEAK[0]})
        raise AssertionError(m)

    @ts.tool(tier=1, name="gen_tool", ui=_ui("gen"), long_running=True)
    async def gen_tool(inp: In):
        """Generator tool."""
        yield {"progress": 1}
        yield ToolResult("v", page_data=PAGE)

    @ts.tool(tier=1, name="emits_tool", ui=_ui("emits"), emits=BarChart)
    async def emits_tool(inp: In) -> Any:
        """Emits tool."""
        if inp.mode == "bad":
            return ToolResult(5, page_data=PAGE)
        if inp.mode == "dict":
            return ToolResult(
                {"bars": [{"category": "a", "value": 1.5}]}, page_data=PAGE
            )
        return ToolResult(_bars(), page_data=PAGE)

    @ts.tool(tier=1, name="gated_tool", ui=_ui("gated"), require_role="reader")
    async def gated_tool(inp: In) -> Any:
        """Gated tool."""
        RAN.append("gated_tool")
        return ToolResult("v", page_data=PAGE)

    @ts.tool(tier=1, name="plain_tool")
    async def plain_tool(inp: In) -> Any:
        """No page."""
        return ToolResult("v", page_data=PAGE)

    @ts.tool(tier=1, name="resume_tool", ui=_ui("resume"))
    async def resume_tool(inp: In) -> Any:
        """Asks, then answers with page data."""

        async def handler(value: Any) -> Any:
            if inp.mode == "secret":
                return ToolResult("done", page_data={"leak": SECRET, "mark": MARK})
            return ToolResult("done", page_data={"picked": value["payload"]["name"]})

        raise ToolInterrupt(
            "needs_input",
            "Pick a name",
            response_schema={
                "type": "object",
                "properties": {"name": {"type": "string"}},
                "required": ["name"],
            },
            resume_handler=handler,
        )

    @ts.tool(tier=1, name="par_wrapped", emits=BarChart)
    async def par_wrapped(inp: In) -> Any:
        """Wrapper return."""
        return ToolResult(_bars(), page_data=PAGE)

    @ts.tool(tier=1, name="par_plain", emits=BarChart)
    async def par_plain(inp: In) -> Any:
        """Plain return."""
        return _bars()

    return ts


class VendorSource(SourceAdapter):
    source_name = "vendor"
    allowed_hosts = ["api.example.com"]

    async def health_check(self) -> None:
        return None


FIELDS = [CredentialField(name="api_key", label="API key")]


def _agent(tmp_path: Path, model: Any = None, apps: str = "on") -> Agent:
    agent = Agent(
        settings=BaseAgentSettings(
            DEV_MODE=True,
            DATA_DIR=str(tmp_path / "data"),
            AGENT_NAME="test-agent",
            AGENT_SDK_MCP_APPS=apps,
        ),
        model_client=model or FakeModelClient(),
        persona="p",
        toolsets=[_toolset()],
    )
    agent.register_source(VendorSource, credentials=FIELDS)
    return agent


def _seed(tmp_path: Path, value: str) -> None:
    store = _agent(tmp_path)._build_credential_store()
    store.set("vendor", "api_key", value)
    store.close()
    gc.collect()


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
        client.app = app  # type: ignore[attr-defined]
        client.token = token  # type: ignore[attr-defined]
        try:
            yield client
        finally:
            await client.aclose()
    app.state.credential_store.close()
    gc.collect()


def _rpc(name: str, **arguments: Any) -> dict:
    return {
        "jsonrpc": "2.0",
        "id": 7,
        "method": "tools/call",
        "params": {"name": name, "arguments": arguments},
    }


async def _call(c: httpx.AsyncClient, name: str, **arguments: Any) -> dict:
    r = await c.post("/mcp", json=_rpc(name, **arguments))
    assert r.status_code == 200, r.text
    return r.json()["result"]


def _text(result: dict) -> str:
    return result["content"][0]["text"]


def _assert_clean(records: list[logging.LogRecord], tool: str, *values: str) -> None:
    assert records
    assert any(tool in record_text(r) for r in records)
    for record in records:
        for value in values:
            assert value not in record_text(record)


# --- the type ---------------------------------------------------------------


def test_tool_result_is_frozen_dataclass_with_defaults():
    tr = ToolResult("v")
    assert tr.value == "v" and tr.page_data is None
    assert dataclasses.is_dataclass(tr)
    with pytest.raises(dataclasses.FrozenInstanceError):
        tr.value = "x"  # type: ignore[misc]


def test_tool_result_exported_and_pinned():
    assert "ToolResult" in agent_sdk.__all__
    assert agent_sdk.ToolResult is ToolResult


# --- value and page_data on MCP ---------------------------------------------


async def test_page_data_reaches_meta_and_value_unchanged(tmp_path):
    async with _running(_agent(tmp_path)) as c:
        result = await _call(c, "page_tool")
    assert result["isError"] is False
    assert _text(result) == "v"
    assert result["_meta"] == {KEY: PAGE}


async def test_no_page_data_no_meta(tmp_path):
    async with _running(_agent(tmp_path)) as c:
        result = await _call(c, "page_tool", mode="none")
    assert result["isError"] is False and "_meta" not in result


@pytest.mark.parametrize("mode", ["wrap_reusable", "reusable_wrap", "deferred"])
async def test_nesting_resolves_to_same_value_and_page_data(tmp_path, mode):
    async with _running(_agent(tmp_path)) as c:
        result = await _call(c, "page_tool", mode=mode)
    assert result["isError"] is False
    assert _text(result) == "v"
    assert result["_meta"] == {KEY: PAGE}


async def test_deferred_depth_cap_still_applies(tmp_path):
    async with _running(_agent(tmp_path)) as c:
        result = await _call(c, "page_tool", mode="deferred_deep")
    assert result["isError"] is True
    assert "_meta" not in result


async def test_generator_terminal_yield_carries_page_data(tmp_path):
    async with _running(_agent(tmp_path)) as c:
        result = await _call(c, "gen_tool")
    assert result["isError"] is False
    assert result["_meta"] == {KEY: PAGE}


async def test_emits_uses_value_only(tmp_path):
    async with _running(_agent(tmp_path)) as c:
        for mode in ("ok", "dict"):
            result = await _call(c, "emits_tool", mode=mode)
            assert result["isError"] is False
            assert result["structuredContent"]["bars"][0]["value"] == 1.5
            assert result["_meta"] == {KEY: PAGE}


async def test_emits_failure_has_no_meta(tmp_path):
    async with _running(_agent(tmp_path)) as c:
        result = await _call(c, "emits_tool", mode="bad")
    assert result["isError"] is True
    assert "_meta" not in result


# --- invoke_any -------------------------------------------------------------


async def test_invoke_any_strips_by_default_and_returns_pair_on_opt_in(tmp_path):
    async with _running(_agent(tmp_path)) as c:
        entry = c.app.state.registry.get("page_tool")
        adapters = c.app.state.adapters
        assert await entry.invoke_any({}, adapters) == "v"
        assert await entry.invoke_any({}, adapters, with_page_data=True) == ("v", PAGE)
        assert await entry.invoke_any(
            {"mode": "none"}, adapters, with_page_data=True
        ) == ("v", None)
        plain = c.app.state.registry.get("par_plain")
        assert await plain.invoke_any({}, adapters, with_page_data=True) == (
            _bars(),
            None,
        )


async def test_require_role_still_refuses_through_opt_in_mode(tmp_path):
    RAN.clear()
    async with _running(_agent(tmp_path)) as c:
        entry = c.app.state.registry.get("gated_tool")
        with pytest.raises(ToolAccessDenied):
            await entry.invoke_any({}, c.app.state.adapters, with_page_data=True)
        result = await _call(c, "gated_tool")
    assert result["isError"] is True
    assert _text(result) == TOOL_ACCESS_REFUSAL
    assert "_meta" not in result
    assert RAN == []


# --- other surfaces never see the wrapper -----------------------------------


def _strip(obj: Any) -> Any:
    drop = {
        "toolCallName", "toolCallId", "messageId", "timestamp", "id", "taskId",
        "artifactId", "tool_name", "toolName",
    }
    if isinstance(obj, dict):
        return {k: _strip(v) for k, v in obj.items() if k not in drop}
    if isinstance(obj, list):
        return [_strip(v) for v in obj]
    return obj


def _a2a_body() -> dict:
    return {
        "message": {
            "role": "user",
            "parts": [{"kind": "text", "text": "go"}],
            "messageId": uuid.uuid4().hex,
        }
    }


def _results(model: FakeModelClient) -> list[Any]:
    out = []
    for msg in model.calls[-1]["messages"]:
        for block in msg.get("content") or []:
            if isinstance(block, dict) and "toolResult" in block:
                out.append(block["toolResult"]["content"])
    return out


async def _a2a_run(tmp_path: Path, name: str) -> tuple[Any, Any]:
    model = FakeModelClient([tool_call(name, {}), reply("done")])
    async with _running(_agent(tmp_path, model)) as c:
        r = await c.post("/v1/message:send", json=_a2a_body())
        task = await wait_for_state(c, r.json()["id"])
    return _strip(task["artifacts"]), _results(model)


async def test_a2a_output_identical_for_wrapper_and_plain(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    wrapped = await _a2a_run(tmp_path / "a", "par_wrapped")
    plain = await _a2a_run(tmp_path / "b", "par_plain")
    assert wrapped == plain
    assert wrapped[0]


async def _a2ui_run(tmp_path: Path, name: str) -> str:
    from agent_sdk.models.content_types import A2UI_EXTENSION_URI

    model = FakeModelClient([tool_call(name, {}), reply("done")])
    body = _a2a_body()
    body["configuration"] = {"acceptedOutputModes": ["application/a2ui+json"]}
    async with _running(_agent(tmp_path, model)) as c:
        r = await c.post(
            "/v1/message:send",
            json=body,
            headers={"X-A2A-Extensions": A2UI_EXTENSION_URI},
        )
        task = await wait_for_state(c, r.json()["id"])
    return re.sub(r"surface-[0-9a-f]{32}", "surface-X", json.dumps(_strip(task["artifacts"])))


async def test_a2ui_output_identical_for_wrapper_and_plain(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    wrapped = await _a2ui_run(tmp_path / "a", "par_wrapped")
    plain = await _a2ui_run(tmp_path / "b", "par_plain")
    assert wrapped == plain
    assert wrapped
    assert "application/a2ui+json" in wrapped
    assert "ToolResult(" not in wrapped and MARK not in wrapped


async def _fire(tmp_path: Path, name: str) -> tuple[Any, str]:
    from agent_sdk.agent.registry import ToolRegistry
    from agent_sdk.contrib.commitments import CommitmentExecutor, CommitmentStore

    store = CommitmentStore(str(tmp_path / "commitments.db"))
    store.initialize()
    real_registry = ToolRegistry([_toolset()], {})
    seen: list[Any] = []

    class _Spy:
        def __init__(self, inner: Any) -> None:
            self._inner = inner

        async def invoke_any(self, *args: Any, **kwargs: Any) -> Any:
            out = await self._inner.invoke_any(*args, **kwargs)
            seen.append(out)
            return out

        def __getattr__(self, attr: str) -> Any:
            return getattr(self._inner, attr)

    class _Registry:
        def get(self, tool: str) -> Any:
            return _Spy(real_registry.get(tool))

    registry = _Registry()
    cid = store.add(tool=name, args={}, fire_at="2020-01-01T00:00:00Z")
    try:
        assert await CommitmentExecutor(store, registry, {}).tick_once() == 1
        status = store.get(cid).status
    finally:
        store.close()
    assert len(seen) == 1
    return seen[0], status


async def test_commitments_executor_identical_for_wrapper_and_plain(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    wrapped, wrapped_status = await _fire(tmp_path / "a", "par_wrapped")
    plain, plain_status = await _fire(tmp_path / "b", "par_plain")
    assert wrapped_status == plain_status
    assert wrapped == plain
    assert not isinstance(wrapped, ToolResult)
    assert "ToolResult(" not in repr(wrapped) and MARK not in repr(wrapped)


async def _agui_run(tmp_path: Path, name: str) -> list[Any]:
    model = FakeModelClient([tool_call(name, {}), reply("done")])
    body = {
        "threadId": "thread-1",
        "runId": "run-1",
        "messages": [{"id": "m1", "role": "user", "content": "go"}],
        "state": {},
        "tools": [],
        "context": [],
        "forwardedProps": {},
    }
    async with _running(_agent(tmp_path, model)) as c:
        r = await c.post("/ag-ui/run", json=body)
        assert r.status_code == 200
    frames = [
        _strip(json.loads(line[5:]))
        for line in r.text.splitlines()
        if line.startswith("data:") and line[5:].strip().startswith("{")
    ]
    return frames


async def test_agui_output_identical_for_wrapper_and_plain(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    wrapped = await _agui_run(tmp_path / "a", "par_wrapped")
    plain = await _agui_run(tmp_path / "b", "par_plain")
    assert wrapped == plain
    assert wrapped


async def test_admin_try_identical_for_wrapper_and_plain(tmp_path):
    async with _running(_agent(tmp_path)) as c:
        wrapped = (await c.post("/admin/api/tools/par_wrapped/try", json={})).json()
        plain = (await c.post("/admin/api/tools/par_plain/try", json={})).json()
    assert wrapped == plain
    assert wrapped["ok"] is True


# --- serialization, size, secrets -------------------------------------------


@pytest.mark.parametrize("mode", ["list", "intkey", "nan", "surrogate"])
async def test_unserializable_page_data_is_fixed_error(tmp_path, mode):
    async with _running(_agent(tmp_path)) as c:
        with capture_agent_sdk_logs() as records:
            result = await _call(c, "page_tool", mode=mode)
    assert result["isError"] is True
    assert _text(result) == "tool output not serializable"
    assert "_meta" not in result
    _assert_clean(records, "page_tool", MARK, "nan")


async def test_size_limit_boundary(tmp_path):
    async with _running(_agent(tmp_path)) as c:
        base = await _call(c, "page_tool", mode="blob", n=0)
        fixed = len(dumps_strict(base["content"])) + len(dumps_strict(base["_meta"]))
        at_limit = await _call(c, "page_tool", mode="blob", n=LIMIT - fixed)
        with capture_agent_sdk_logs() as records:
            over = await _call(c, "page_tool", mode="blob", n=LIMIT - fixed + 1)
    assert at_limit["isError"] is False
    assert len(dumps_strict(at_limit["content"])) + len(dumps_strict(at_limit["_meta"])) == LIMIT
    assert over["isError"] is True
    assert "_meta" not in over
    assert _text(over) != "v"
    _assert_clean(records, "page_tool", "x" * 50)


async def test_secret_in_page_data_is_refused(tmp_path):
    _seed(tmp_path, SECRET)
    async with _running(_agent(tmp_path)) as c:
        with capture_agent_sdk_logs() as records:
            result = await _call(c, "page_tool", mode="secret")
    assert result["isError"] is True
    assert "_meta" not in result
    assert SECRET not in json.dumps(result)
    assert "vendor" not in json.dumps(result)
    _assert_clean(records, "page_tool", SECRET, MARK)


async def test_secret_holder_repr_shows_no_value(tmp_path):
    _seed(tmp_path, SECRET)
    async with _running(_agent(tmp_path)) as c:
        holder = c.app.state.page_secrets
        for text in (repr(holder), str(holder), f"{holder}", f"{holder!r}"):
            assert SECRET not in text


async def test_admin_put_changes_scan_and_delete_clears_it(tmp_path):
    NEW = "gh291-rotated-value-fedcba9876543210"
    async with _running(_agent(tmp_path)) as c:
        LEAK[0] = NEW
        assert (await _call(c, "page_tool", mode="leak"))["isError"] is False
        r = await c.put("/admin/api/credentials/vendor/api_key", json={"value": NEW})
        assert r.status_code == 200, r.text
        assert (await _call(c, "page_tool", mode="leak"))["isError"] is True
        r = await c.delete("/admin/api/credentials/vendor/api_key")
        assert r.status_code == 200, r.text
        assert (await _call(c, "page_tool", mode="leak"))["isError"] is False
    LEAK[0] = SECRET


# --- no ui / apps off -------------------------------------------------------


async def test_page_data_without_ui_is_dropped_with_one_warning(tmp_path):
    async with _running(_agent(tmp_path)) as c:
        with capture_agent_sdk_logs() as records:
            result = await _call(c, "plain_tool")
    assert result["isError"] is False
    assert _text(result) == "v" and "_meta" not in result
    warned = [
        r for r in records if r.levelno == logging.WARNING and "plain_tool" in record_text(r)
    ]
    assert len(warned) == 1
    _assert_clean(records, "plain_tool", MARK)


async def test_page_data_dropped_under_apps_off(tmp_path):
    async with _running(_agent(tmp_path, apps="off")) as c:
        with capture_agent_sdk_logs() as records:
            result = await _call(c, "page_tool")
    assert result["isError"] is False
    assert _text(result) == "v" and "_meta" not in result
    warned = [
        r for r in records if r.levelno == logging.WARNING and "page_tool" in record_text(r)
    ]
    assert len(warned) == 1
    _assert_clean(records, "page_tool", MARK)


# --- resume_handler and legacy transport ------------------------------------


async def _resume(c: httpx.AsyncClient, mode: str) -> dict:
    sess = await init_session(c, ELICIT)
    call = open_call(c, sess, {"_tool": "resume_tool", "mode": mode})
    await call.wait_events(1)
    await accept(c, sess, call.events[0]["id"], {"name": "bob"})
    await call.finish()
    return call.events[1]["result"]


async def test_resume_handler_carries_meta(tmp_path):
    async with _running(_agent(tmp_path)) as c:
        result = await _resume(c, "ok")
    assert result["isError"] is False
    assert _text(result) == "done"
    assert result["_meta"] == {KEY: {"picked": "bob"}}


async def test_resume_handler_secret_refused_and_not_logged(tmp_path):
    _seed(tmp_path, SECRET)
    async with _running(_agent(tmp_path)) as c:
        with capture_agent_sdk_logs() as records:
            result = await _resume(c, "secret")
    assert result["isError"] is True and "_meta" not in result
    assert SECRET not in json.dumps(result)
    _assert_clean(records, "resume_tool", SECRET, MARK)


async def test_legacy_messages_carry_meta(tmp_path):
    async with _running(_agent(tmp_path)) as c:
        sid, queue = await _legacy_session_for(c)
        r = await _legacy_post(c, sid, _rpc("page_tool"))
        assert r.status_code == 202
        frame = json.loads(queue.get_nowait())
    assert frame["result"]["_meta"] == {KEY: PAGE}


async def test_legacy_messages_secret_refused_and_not_logged(tmp_path):
    _seed(tmp_path, SECRET)
    async with _running(_agent(tmp_path)) as c:
        sid, queue = await _legacy_session_for(c)
        with capture_agent_sdk_logs() as records:
            r = await _legacy_post(c, sid, _rpc("page_tool", mode="secret"))
        assert r.status_code == 202
        raw = queue.get_nowait()
    result = json.loads(raw)["result"]
    assert result["isError"] is True and "_meta" not in result
    assert SECRET not in raw
    _assert_clean(records, "page_tool", SECRET, MARK)


async def test_secret_holder_empty_without_ui_tool(tmp_path):
    _seed(tmp_path, SECRET)
    ts = ToolSet()

    @ts.tool(tier=1, name="bare_tool")
    async def bare_tool(inp: In) -> Any:
        """No page."""
        return "v"

    agent = Agent(
        settings=BaseAgentSettings(
            DEV_MODE=True,
            DATA_DIR=str(tmp_path / "data"),
            AGENT_NAME="test-agent",
        ),
        model_client=FakeModelClient(),
        persona="p",
        toolsets=[ts],
        mcp_instructions="Use the tools.",
    )
    agent.register_source(VendorSource, credentials=FIELDS)
    async with _running(agent) as c:
        assert not c.app.state.page_secrets.values()


async def test_secret_holder_empty_under_apps_off(tmp_path):
    _seed(tmp_path, SECRET)
    async with _running(_agent(tmp_path, apps="off")) as c:
        assert not c.app.state.page_secrets.values()


def test_tool_result_refuses_deferred_value() -> None:
    import pytest

    from agent_sdk import ToolResult
    from agent_sdk.agent.reuse import Reusable

    async def work() -> int:
        return 1

    coro = work()
    handle = DeferredResult(coro)
    with pytest.raises(TypeError):
        ToolResult(handle, {"a": 1})
    with pytest.raises(TypeError):
        ToolResult(Reusable(value=handle, kind="k", label="l"))
    with pytest.raises(TypeError):
        ToolResult(ToolResult(1))
    coro.close()
