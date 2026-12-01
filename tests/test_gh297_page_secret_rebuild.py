"""GH-297: a failed ``page_secrets`` rebuild after an admin credential write
never turns the committed write into a 500, and ``page_data`` fails closed until
a rebuild succeeds."""

from __future__ import annotations

import asyncio
import json
import threading

import pytest

from agent_sdk.app import PageSecrets
from tests._log_capture import capture_agent_sdk_logs, record_text
from tests.test_gh291_page_data import (
    SECRET,
    _agent,
    _call,
    _running,
    _seed,
    _text,
)

PUT = "/admin/api/credentials/vendor/api_key"
BAD = "gh297-leaky-exception-text-5b1d9e"
FIXED = "tool output unavailable"


def _boom(*_a, **_k):
    raise RuntimeError(f"bad row {BAD}")


def _assert_no_leak(records, *values: str) -> None:
    for record in records:
        for value in values:
            assert value not in record_text(record)


def _failure_lines(records):
    return [r for r in records if "rebuild failed" in r.getMessage()]


async def test_put_with_failing_rebuild_is_200_and_page_data_fails_closed(tmp_path):
    _seed(tmp_path, SECRET)
    async with _running(_agent(tmp_path)) as c:
        holder = c.app.state.page_secrets
        good = holder._build
        assert (await _call(c, "page_tool", mode="ok"))["isError"] is False
        holder._build = _boom
        with capture_agent_sdk_logs() as records:
            r = await c.put(PUT, json={"value": "gh297-new-value-aaaaaaaaaaaaaaaa"})
        assert r.status_code == 200, r.text
        assert r.json()["set"] is True
        assert len(_failure_lines(records)) == 1
        assert "RuntimeError" in record_text(_failure_lines(records)[0])
        _assert_no_leak(records, BAD, SECRET, "gh297-new-value")
        assert BAD not in r.text
        result = await _call(c, "page_tool", mode="ok")
        assert result["isError"] is True
        assert "_meta" not in result
        assert _text(result) == FIXED
        # recovery: the next successful rebuild clears the failure
        holder._build = good
        r = await c.put(PUT, json={"value": "gh297-newer-value-bbbbbbbbbbbbbbb"})
        assert r.status_code == 200
        recovered = await _call(c, "page_tool", mode="ok")
        assert recovered["isError"] is False
        assert "_meta" in recovered


async def test_delete_with_failing_rebuild_is_200_and_fails_closed(tmp_path):
    _seed(tmp_path, SECRET)
    async with _running(_agent(tmp_path)) as c:
        c.app.state.page_secrets._build = _boom
        with capture_agent_sdk_logs() as records:
            r = await c.delete(PUT)
        assert r.status_code == 200, r.text
        assert len(_failure_lines(records)) == 1
        _assert_no_leak(records, BAD, SECRET)
        result = await _call(c, "page_tool", mode="ok")
        assert result["isError"] is True and "_meta" not in result
        assert _text(result) == FIXED


async def test_missing_holder_fails_closed(tmp_path):
    async with _running(_agent(tmp_path)) as c:
        del c.app.state.page_secrets
        result = await _call(c, "page_tool", mode="ok")
    assert result["isError"] is True
    assert "_meta" not in result
    assert _text(result) == FIXED


async def test_failed_rebuild_keeps_stale_value_out_of_the_scan_result(tmp_path):
    _seed(tmp_path, SECRET)
    async with _running(_agent(tmp_path)) as c:
        c.app.state.page_secrets._build = _boom
        await c.put(PUT, json={"value": "gh297-new-value-aaaaaaaaaaaaaaaa"})
        result = await _call(c, "page_tool", mode="secret")
    assert result["isError"] is True
    assert SECRET not in json.dumps(result)


async def test_rebuild_runs_off_the_event_loop(tmp_path):
    seen: list[int] = []
    main = threading.get_ident()

    def build() -> dict[str, str]:
        seen.append(threading.get_ident())
        return {"k": "v" * 20}

    holder = PageSecrets(build)
    await holder.rebuild_async()
    assert seen and seen[0] != main
    assert holder.values() == {"k": "v" * 20}


async def test_no_build_never_reports_failed():
    holder = PageSecrets(None, {"a": "b" * 20})
    await holder.rebuild_async()
    holder.rebuild()
    assert holder.scan_values() == {"a": "b" * 20}


async def test_older_rebuild_finishing_late_cannot_overwrite_or_clear():
    gate = threading.Event()
    calls: list[str] = []

    def slow() -> dict[str, str]:
        calls.append("slow")
        gate.wait(5)
        return {"old": "o" * 20}

    holder = PageSecrets(slow, {"init": "i" * 20})
    older = asyncio.create_task(holder.rebuild_async())
    while not calls:
        await asyncio.sleep(0.01)

    holder._build = lambda: {"new": "n" * 20}
    await holder.rebuild_async()
    assert holder.values() == {"new": "n" * 20}
    gate.set()
    await older
    assert holder.values() == {"new": "n" * 20}

    gate.clear()
    holder._build = slow
    older = asyncio.create_task(holder.rebuild_async())
    while len(calls) < 2:
        await asyncio.sleep(0.01)
    holder._build = _boom
    await holder.rebuild_async()
    assert holder.scan_values() is None
    gate.set()
    await older
    assert holder.scan_values() is None


async def test_failed_holder_repr_shows_no_value():
    holder = PageSecrets(_boom, {"a": "b" * 20})
    await holder.rebuild_async()
    assert "b" * 20 not in repr(holder) and BAD not in repr(holder)


async def test_scan_values_fails_closed_while_rebuild_in_flight():
    gate = threading.Event()
    started = threading.Event()

    def slow() -> dict[str, str]:
        started.set()
        gate.wait(5)
        return {"new": "n" * 20}

    holder = PageSecrets(slow, {"old": "o" * 20})
    task = asyncio.create_task(holder.rebuild_async())
    while not started.is_set():
        await asyncio.sleep(0.01)
    assert holder.scan_values() is None
    gate.set()
    await task
    assert holder.scan_values() == {"new": "n" * 20}


async def test_page_data_fails_closed_with_new_secret_while_rebuild_in_flight(tmp_path):
    _seed(tmp_path, SECRET)
    async with _running(_agent(tmp_path)) as c:
        holder = c.app.state.page_secrets
        good = holder._build
        gate = threading.Event()
        started = threading.Event()

        def slow() -> dict[str, str]:
            started.set()
            gate.wait(5)
            return good()

        holder._build = slow
        put = asyncio.create_task(c.put(PUT, json={"value": "gh297-new-value-aaaaaaaaaaaaaaaa"}))
        while not started.is_set():
            await asyncio.sleep(0.01)
        result = await _call(c, "page_tool", mode="secret")
        gate.set()
        await put
    assert result["isError"] is True
    assert "_meta" not in result
    assert _text(result) == FIXED
