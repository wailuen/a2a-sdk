"""GH-295: a sealed id is registered only after the GET 429 and POST 400 checks
pass, so a refused request cannot evict a live sibling or cancel its parked
elicitation.

Ruling: https://github.com/wailuen/a2a-sdk/issues/293#issuecomment-7279971155
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any

import httpx
import pytest

from agent_sdk.routes import mcp as mcp_mod
from agent_sdk.routes.mcp import _sessions

from ._log_capture import capture_agent_sdk_logs, record_text
from .test_gh293_mcp_sealed_session import _get, _h, _init, _list, _owner

REVIVED = "mcp session revived"


@dataclass
class Scene:
    revivable: str
    sibling: str
    other: str
    future: Any


async def _scene(c: httpx.AsyncClient, monkeypatch) -> Scene:
    """Per-identity cap 2: the revivable id is LRU-evicted, the sibling is the
    oldest live session and holds a parked elicitation."""
    monkeypatch.setattr(mcp_mod, "_MAX_SESSIONS_PER_IDENTITY", 2)
    denied = await _init(c)
    assert (await c.delete("/mcp", headers=_h(denied))).status_code == 204
    revivable = await _init(c)
    sibling = await _init(c)
    other = await _init(c)
    sessions = _sessions(c.app)  # type: ignore[attr-defined]
    assert revivable not in sessions
    assert sibling in sessions and other in sessions
    future = sessions.pending.add("req-1", _owner(c), sibling, "call-1")
    assert future is not None
    assert mcp_mod._deny_set(c.app).contains(denied)  # type: ignore[attr-defined]
    return Scene(revivable, sibling, other, future)


def _table(c: httpx.AsyncClient) -> tuple[list[str], dict[str, bool], list[str], dict[str, float]]:
    sessions = _sessions(c.app)  # type: ignore[attr-defined]
    deny = mcp_mod._deny_set(c.app)  # type: ignore[attr-defined]
    return (
        list(sessions),
        dict(sessions.elicitation),
        list(sessions.pending._entries),
        dict(deny._entries),
    )


def _revived(records: list[Any]) -> list[Any]:
    return [r for r in records if REVIVED in record_text(r)]


async def _refused_get(
    c: httpx.AsyncClient, monkeypatch, *, global_cap: bool = False
) -> tuple[Scene, Any, Any]:
    scene = await _scene(c, monkeypatch)
    before = _table(c)
    if global_cap:
        monkeypatch.setattr(mcp_mod, "_MAX_GET_STREAMS", 0)
    else:
        monkeypatch.setattr(mcp_mod, "_max_streams_per_identity", lambda app: 0)
    with capture_agent_sdk_logs() as records:
        r = await _get(c, scene.revivable)
    assert r is not None and r.status_code == 429
    return scene, before, (_table(c), records)


async def _refused_post(c: httpx.AsyncClient, monkeypatch) -> tuple[Scene, Any, Any]:
    scene = await _scene(c, monkeypatch)
    before = _table(c)
    with capture_agent_sdk_logs() as records:
        r = await _list(c, scene.revivable, version="2025-03-26")
    assert r.status_code == 400
    return scene, before, (_table(c), records)


@pytest.mark.parametrize("global_cap", [False, True])
async def test_get_429_does_not_register_or_evict(
    client: httpx.AsyncClient, monkeypatch, global_cap: bool
) -> None:
    scene, before, (after, records) = await _refused_get(client, monkeypatch, global_cap=global_cap)
    assert after == before
    assert scene.revivable not in _sessions(client.app)  # type: ignore[attr-defined]
    assert not scene.future.done()
    assert _revived(records) == []


async def test_post_400_does_not_register_or_evict(client: httpx.AsyncClient, monkeypatch) -> None:
    scene, before, (after, records) = await _refused_post(client, monkeypatch)
    assert after == before
    assert scene.revivable not in _sessions(client.app)  # type: ignore[attr-defined]
    assert not scene.future.done()
    assert _revived(records) == []


async def test_refused_requests_leave_deny_set_unchanged(
    client: httpx.AsyncClient, monkeypatch
) -> None:
    for refuse in (_refused_get, _refused_post):
        _, before, (after, _) = await refuse(client, monkeypatch)
        assert before[3], "deny set must be seeded so the check can fail"
        assert after[3] == before[3]


async def test_post_passing_checks_revives_and_logs(client: httpx.AsyncClient, monkeypatch) -> None:
    scene = await _scene(client, monkeypatch)
    sessions = _sessions(client.app)  # type: ignore[attr-defined]
    with capture_agent_sdk_logs() as records:
        r = await _list(client, scene.revivable)
    assert r.status_code == 200
    assert scene.revivable in sessions
    assert scene.sibling not in sessions  # the revive itself evicts per-identity LRU
    assert len(_revived(records)) == 1


async def test_get_passing_checks_revives_and_logs(client: httpx.AsyncClient, monkeypatch) -> None:
    scene = await _scene(client, monkeypatch)
    sessions = _sessions(client.app)  # type: ignore[attr-defined]
    with capture_agent_sdk_logs() as records:
        task = asyncio.ensure_future(client.get("/mcp", headers=_h(scene.revivable)))
        await asyncio.sleep(0.5)
        task.cancel()
    assert scene.revivable in sessions
    assert len(_revived(records)) == 1


def _eager_register(monkeypatch) -> None:
    real = mcp_mod._check_mcp_session

    def eager(app: Any, sid: str, owner: str, **kw: Any) -> str | None:
        kw["peek"] = False
        return real(app, sid, owner, **kw)

    monkeypatch.setattr(mcp_mod, "_check_mcp_session", eager)


async def test_mutation_early_register_is_caught_post(client: httpx.AsyncClient, monkeypatch) -> None:
    """With the pre-fix behaviour (register inside the peek) the refused-request
    assertions above must fail."""
    _eager_register(monkeypatch)
    scene, before, (after, records) = await _refused_post(client, monkeypatch)
    assert after != before
    assert scene.future.done()
    assert len(_revived(records)) == 1


@pytest.mark.parametrize("global_cap", [False, True])
async def test_mutation_early_register_is_caught_get(
    client: httpx.AsyncClient, monkeypatch, global_cap: bool
) -> None:
    _eager_register(monkeypatch)
    scene, before, (after, records) = await _refused_get(client, monkeypatch, global_cap=global_cap)
    assert after != before
    assert scene.future.done()
    assert len(_revived(records)) == 1
