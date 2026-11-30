"""GH-293: Mcp-Session-Id is a sealed, self-verifying token, so a session
survives a restart, idle expiry and LRU eviction (MCP Apps relay keeps its id).

Ruling: https://github.com/wailuen/a2a-sdk/issues/293#issuecomment-7279971155
"""

from __future__ import annotations

import asyncio
import base64
import gc
import re
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncIterator

import httpx
import pytest
from pydantic import BaseModel

from agent_sdk import BaseAgentSettings, UiResource
from agent_sdk.agent.registry import ToolSet
from agent_sdk.app import Agent
from agent_sdk.credentials.crypto import derive_subkey
from agent_sdk.routes import mcp as mcp_mod
from agent_sdk.routes.mcp import _identity_key, _sessions
from agent_sdk.testing import FakeModelClient

from ._log_capture import capture_agent_sdk_logs, record_text

MASTER = "k" * 40
URI = "ui://gh293/page"
HTML = "<!doctype html><html><body>gh293</body></html>"
INFO = b"agent-sdk/mcp-session-id/v1"
ELICIT = {"elicitation": {}}
SSE_ACCEPT = "application/json, text/event-stream"


class In(BaseModel):
    x: str = ""


def _agent(tmp_path: Path, master: str = MASTER) -> Agent:
    ts = ToolSet()

    @ts.tool(tier=1, ui=UiResource(uri=URI, html=HTML))
    async def show_page(inp: In) -> str:
        """Show a page."""
        return "ok"

    @ts.tool(tier=1)
    async def plain(inp: In) -> str:
        """Plain tool."""
        return "plain-done"

    return Agent(
        settings=BaseAgentSettings(
            DEV_MODE=True,
            DATA_DIR=str(tmp_path / "data"),
            AGENT_NAME="test-agent",
            MASTER_KEY=master,
        ),
        model_client=FakeModelClient(),
        persona="p",
        toolsets=[ts],
    )


@asynccontextmanager
async def _running(
    tmp_path: Path, *, master: str = MASTER, token: str | None = None
) -> AsyncIterator[httpx.AsyncClient]:
    app = _agent(tmp_path, master).build_app()
    async with app.router.lifespan_context(app):
        if token is None:
            _, token = app.state.auth.api_keys.mint("t", admin=True)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
            headers={"Authorization": f"Bearer {token}"},
        ) as c:
            c.app = app  # type: ignore[attr-defined]
            c.token = token  # type: ignore[attr-defined]
            yield c
    app.state.credential_store.close()
    gc.collect()


def _rpc(method: str, params: dict[str, Any] | None = None, rid: int = 2) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": rid, "method": method, "params": params or {}}


async def _init(
    c: httpx.AsyncClient,
    *,
    caps: dict[str, Any] | None = None,
    version: str = "2025-06-18",
    presented: str | None = None,
) -> str:
    headers = {"Mcp-Session-Id": presented} if presented else {}
    r = await c.post(
        "/mcp",
        json=_rpc(
            "initialize",
            {"protocolVersion": version, "capabilities": caps or {}},
            rid=1,
        ),
        headers=headers,
    )
    assert r.status_code == 200, r.text
    return r.headers["mcp-session-id"]


def _h(sid: str, version: str | None = "2025-06-18") -> dict[str, str]:
    headers = {"Mcp-Session-Id": sid}
    if version:
        headers["MCP-Protocol-Version"] = version
    return headers


async def _list(c: httpx.AsyncClient, sid: str, version: str | None = "2025-06-18") -> httpx.Response:
    return await c.post("/mcp", json=_rpc("tools/list"), headers=_h(sid, version))


async def _get(c: httpx.AsyncClient, sid: str) -> httpx.Response | None:
    """GET /mcp: a rejection answers at once; an accepted one streams forever."""
    task = asyncio.ensure_future(c.get("/mcp", headers=_h(sid)))
    done, _ = await asyncio.wait({task}, timeout=0.5)
    if not done:
        task.cancel()
        return None
    return task.result()


def _owner(c: httpx.AsyncClient) -> str:
    identity = c.app.state.auth.api_keys.verify(c.headers["authorization"].split()[1])  # type: ignore[attr-defined]
    return _identity_key(identity)


def _key(c: httpx.AsyncClient) -> bytes:
    return c.app.state.mcp_session_key  # type: ignore[attr-defined]


def _raw(sid: str) -> bytes:
    return base64.urlsafe_b64decode(sid + "=" * (-len(sid) % 4))


def _stable(r: httpx.Response) -> dict[str, str]:
    return {k: v for k, v in r.headers.items() if k != "x-request-id"}


def _flip_tag_char(sid: str) -> str:
    i = len(sid) - 6
    return sid[:i] + ("A" if sid[i] != "A" else "B") + sid[i + 1 :]


# ---------------------------------------------------------------------------
# derive_subkey + key wiring
# ---------------------------------------------------------------------------


def test_derive_subkey_is_deterministic_32_bytes() -> None:
    a = derive_subkey(MASTER, INFO)
    assert isinstance(a, bytes) and len(a) == 32
    assert a == derive_subkey(MASTER, INFO)


def test_derive_subkey_differs_by_info_and_key() -> None:
    assert derive_subkey(MASTER, INFO) != derive_subkey(MASTER, b"other")
    assert derive_subkey(MASTER, INFO) != derive_subkey("z" * 40, INFO)


def test_derive_subkey_error_never_carries_the_key() -> None:
    with pytest.raises(Exception) as exc:
        derive_subkey(MASTER, 5)  # type: ignore[arg-type]
    assert MASTER not in str(exc.value) and MASTER not in repr(exc.value)


def test_derive_subkey_is_exported() -> None:
    from agent_sdk.credentials import crypto

    assert "derive_subkey" in crypto.__all__


async def test_same_master_key_same_session_key(tmp_path: Path) -> None:
    async with _running(tmp_path / "a") as c1:
        k1 = _key(c1)
    async with _running(tmp_path / "b") as c2:
        k2 = _key(c2)
    async with _running(tmp_path / "c", master="q" * 40) as c3:
        k3 = _key(c3)
    assert k1 == k2 == derive_subkey(MASTER, INFO)
    assert k3 != k1


def test_master_key_has_one_reader() -> None:
    root = Path(mcp_mod.__file__).resolve().parent.parent
    app_src = (root / "app.py").read_text()
    assert app_src.count("settings.master_key") == 1
    assert app_src.count("_DEV_MASTER_KEY") == 2  # definition + the one resolver
    for path in (root / "routes").glob("*.py"):
        text = path.read_text()
        assert "settings.master_key" not in text, path
        assert "_DEV_MASTER_KEY" not in text, path


# ---------------------------------------------------------------------------
# id format + unseal
# ---------------------------------------------------------------------------


async def test_sealed_id_format(client: httpx.AsyncClient) -> None:
    owner = _owner(client)
    a = await _init(client)
    b = await _init(client)
    assert a != b
    for sid in (a, b):
        assert len(sid) <= 64
        assert re.fullmatch(r"[A-Za-z0-9_-]+", sid)
        raw = _raw(sid)
        assert raw[0] == 0x01 and len(raw) == 38
        assert owner.encode() not in raw
        assert int.from_bytes(raw[1:5], "big") == 20250618
        assert raw[21] & 1 == 0


async def test_sealed_id_flag_bit(client: httpx.AsyncClient) -> None:
    sid = await _init(client, caps=ELICIT)
    assert _raw(sid)[21] & 1 == 1


async def test_unseal_rejections(client: httpx.AsyncClient) -> None:
    key, owner = _key(client), _owner(client)
    seal, unseal = mcp_mod._seal_session_id, mcp_mod._unseal_session_id
    now = time.time()
    good = seal(key, owner, "2025-06-18", False)
    ok = unseal(key, good, owner)
    assert not isinstance(ok, str) and ok.version == "2025-06-18" and ok.elicitation is False
    assert unseal(key, "!!!notbase64!!!", owner) == "malformed"
    assert unseal(key, good[:-4], owner) == "malformed"
    assert unseal(key, base64.urlsafe_b64encode(b"\x02" + _raw(good)[1:]).decode().rstrip("="), owner) == "malformed"
    assert unseal(key, good, owner + "x") == "invalid"
    assert unseal(key, _flip_tag_char(good), owner) == "invalid"
    assert unseal(key, good, owner, now=now + 7 * 86400 + 5) == "expired"
    assert unseal(key, seal(key, owner, "2025-06-18", False, issued_at=int(now) + 120), owner) == "invalid"
    assert unseal(key, seal(key, owner, "2024-01-01", False), owner) == "unsupported_version"


# ---------------------------------------------------------------------------
# restart / idle / eviction
# ---------------------------------------------------------------------------


async def test_restart_revives_session(tmp_path: Path) -> None:
    async with _running(tmp_path) as c1:
        sid = await _init(c1)
        token = c1.token  # type: ignore[attr-defined]
    async with _running(tmp_path, token=token) as c2:
        assert sid not in _sessions(c2.app)  # type: ignore[attr-defined]
        r = await _list(c2, sid)
        assert r.status_code == 200
        assert r.headers["mcp-protocol-version"] == "2025-06-18"
        assert sid in _sessions(c2.app)  # type: ignore[attr-defined]
        read = await c2.post(
            "/mcp", json=_rpc("resources/read", {"uri": URI}), headers=_h(sid)
        )
        assert read.status_code == 200
        assert read.json()["result"]["contents"][0]["uri"] == URI


async def test_different_master_key_is_404(tmp_path: Path) -> None:
    async with _running(tmp_path) as c1:
        sid = await _init(c1)
        token = c1.token  # type: ignore[attr-defined]
    async with _running(tmp_path, token=token) as c2:
        c2.app.state.mcp_session_key = derive_subkey("z" * 40, INFO)  # type: ignore[attr-defined]
        assert (await _list(c2, sid)).status_code == 404


async def test_idle_expiry_revives(client: httpx.AsyncClient) -> None:
    sid = await _init(client)
    sessions = _sessions(client.app)  # type: ignore[attr-defined]
    rec = sessions[sid]
    sessions[sid] = (0.0, rec[1], rec[2])
    assert (await _list(client, sid)).status_code == 200
    assert sessions[sid][0] > 0.0


async def test_lru_evicted_id_revives(client: httpx.AsyncClient, monkeypatch) -> None:
    monkeypatch.setattr(mcp_mod, "_MAX_SESSIONS_PER_IDENTITY", 2)
    s1 = await _init(client)
    await _init(client)
    await _init(client)
    assert s1 not in _sessions(client.app)  # type: ignore[attr-defined]
    assert (await _list(client, s1)).status_code == 200


async def test_wrong_owner_is_identical_to_unknown(client: httpx.AsyncClient) -> None:
    other_app = client.app
    _, token = other_app.state.auth.api_keys.mint("other", admin=True)  # type: ignore[attr-defined]
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=other_app),
        base_url="http://test",
        headers={"Authorization": f"Bearer {token}"},
    ) as other:
        theirs = await _init(other)
        unknown = await _list(client, "A" * 51)
        foreign = await _list(client, theirs)
        assert foreign.status_code == unknown.status_code == 404
        assert foreign.content == unknown.content
        assert _stable(foreign) == _stable(unknown)
        assert (await _list(other, theirs)).status_code == 200
        assert theirs in _sessions(client.app)  # type: ignore[attr-defined]


async def test_tampered_too_old_future_all_404_identically(client: httpx.AsyncClient) -> None:
    key, owner = _key(client), _owner(client)
    good = await _init(client)
    unknown = await _list(client, "A" * 51)
    now = int(time.time())
    bad = [
        _flip_tag_char(good),
        mcp_mod._seal_session_id(key, owner, "2025-06-18", False, issued_at=now - 8 * 86400),
        mcp_mod._seal_session_id(key, owner, "2025-06-18", False, issued_at=now + 120),
    ]
    for sid in bad:
        r = await _list(client, sid)
        assert r.status_code == 404
        assert r.content == unknown.content
        assert _stable(r) == _stable(unknown)
        assert sid not in _sessions(client.app)  # type: ignore[attr-defined]


async def test_replaced_id_is_404(client: httpx.AsyncClient) -> None:
    a = await _init(client)
    b = await _init(client, presented=a)
    assert (await _list(client, a)).status_code == 404
    assert (await _list(client, b)).status_code == 200


async def test_deleted_id_is_404_live_and_after_restart(tmp_path: Path) -> None:
    async with _running(tmp_path) as c1:
        live = await _init(c1)
        gone = await _init(c1)
        token = c1.token  # type: ignore[attr-defined]
        assert (await c1.delete("/mcp", headers=_h(live))).status_code == 204
        assert (await _list(c1, live)).status_code == 404
        assert (await c1.delete("/mcp", headers=_h(live))).status_code == 204
    async with _running(tmp_path, token=token) as c2:
        # lost deny set: the owner's own deleted id is revivable again after a
        # restart (bounded, in-memory deny set), but DELETE after restart denies
        assert (await c2.delete("/mcp", headers=_h(gone))).status_code == 204
        assert (await _list(c2, gone)).status_code == 404
        assert (await c2.delete("/mcp", headers=_h("A" * 51))).status_code == 204


async def test_delete_of_foreign_id_does_not_deny_or_evict(client: httpx.AsyncClient) -> None:
    _, token = client.app.state.auth.api_keys.mint("other", admin=True)  # type: ignore[attr-defined]
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=client.app),
        base_url="http://test",
        headers={"Authorization": f"Bearer {token}"},
    ) as other:
        theirs = await _init(other)
        assert (await client.delete("/mcp", headers=_h(theirs))).status_code == 204
        assert (await _list(other, theirs)).status_code == 200


async def test_deny_set_is_bounded(client: httpx.AsyncClient, monkeypatch) -> None:
    monkeypatch.setattr(mcp_mod, "_MAX_SESSIONS", 3)
    ids = [await _init(client) for _ in range(5)]
    with capture_agent_sdk_logs() as records:
        for sid in ids:
            assert (await client.delete("/mcp", headers=_h(sid))).status_code == 204
    full = [r for r in records if "mcp session deny set full" in record_text(r)]
    assert len(full) == 2
    assert all(i not in record_text(r) for r in full for i in ids)
    assert (await _list(client, ids[0])).status_code == 200  # dropped from deny set
    assert (await _list(client, ids[4])).status_code == 404  # still denied


async def test_version_restored(tmp_path: Path) -> None:
    async with _running(tmp_path) as c1:
        sid = await _init(c1, version="2025-06-18")
        token = c1.token  # type: ignore[attr-defined]
    async with _running(tmp_path, token=token) as c2:
        bad = await _list(c2, sid, version="2025-11-25")
        assert bad.status_code == 400
        none = await _list(c2, sid, version=None)
        assert none.status_code == 200
        assert none.headers["mcp-protocol-version"] == "2025-06-18"


async def test_elicitation_flag_restored(tmp_path: Path) -> None:
    async with _running(tmp_path) as c1:
        sid = await _init(c1, caps=ELICIT)
        token = c1.token  # type: ignore[attr-defined]
    async with _running(tmp_path, token=token) as c2:
        r = await c2.post(
            "/mcp",
            json=_rpc("tools/call", {"name": "plain", "arguments": {}}),
            headers={**_h(sid), "Accept": SSE_ACCEPT},
        )
        assert r.status_code == 200
        assert r.headers["content-type"].startswith("text/event-stream")
        assert sid in c2.app.state.mcp_sessions.elicitation  # type: ignore[attr-defined]


async def test_lost_elicitation_answer_gets_202(tmp_path: Path) -> None:
    async with _running(tmp_path) as c1:
        sid = await _init(c1, caps=ELICIT)
        token = c1.token  # type: ignore[attr-defined]
    async with _running(tmp_path, token=token) as c2:
        r = await asyncio.wait_for(
            c2.post(
                "/mcp",
                json={"jsonrpc": "2.0", "id": 5, "result": {"action": "accept"}},
                headers=_h(sid),
            ),
            timeout=3,
        )
        assert r.status_code == 202


async def test_revived_session_counts_toward_cap(client: httpx.AsyncClient, monkeypatch) -> None:
    monkeypatch.setattr(mcp_mod, "_MAX_SESSIONS_PER_IDENTITY", 2)
    owner = _owner(client)
    sessions = _sessions(client.app)  # type: ignore[attr-defined]
    ids = [await _init(client) for _ in range(4)]
    for sid in ids:
        assert (await _list(client, sid)).status_code == 200
        assert sum(1 for rec in sessions.values() if rec[1] == owner) <= 2


async def test_revive_across_identities_does_not_evict_others(client: httpx.AsyncClient, monkeypatch) -> None:
    monkeypatch.setattr(mcp_mod, "_MAX_SESSIONS_PER_IDENTITY", 2)
    _, token = client.app.state.auth.api_keys.mint("other", admin=True)  # type: ignore[attr-defined]
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=client.app),
        base_url="http://test",
        headers={"Authorization": f"Bearer {token}"},
    ) as other:
        theirs = await _init(other)
        mine = [await _init(client) for _ in range(4)]
        for sid in mine:
            await _list(client, sid)
        assert theirs in _sessions(client.app)  # type: ignore[attr-defined]


# ---------------------------------------------------------------------------
# unchanged paths
# ---------------------------------------------------------------------------


async def test_sessionless_post_never_revives(client: httpx.AsyncClient) -> None:
    with capture_agent_sdk_logs() as records:
        r = await client.post("/mcp", json=_rpc("tools/list"))
    assert r.status_code == 200
    assert not [x for x in records if "mcp session" in record_text(x)]


async def test_legacy_sse_unknown_session_still_404(client: httpx.AsyncClient) -> None:
    sid = await _init(client)
    for session_id in (sid, "0" * 32):
        r = await client.post(
            f"/mcp/messages?session_id={session_id}", json=_rpc("tools/list")
        )
        assert r.status_code == 404


# ---------------------------------------------------------------------------
# logs (SI-2): no id, key or owner on any path
# ---------------------------------------------------------------------------


def _assert_clean(records, c: httpx.AsyncClient, *ids: str) -> str:
    key = _key(c)
    secrets_ = [
        *ids,
        key.hex(),
        base64.b64encode(key).decode(),
        base64.urlsafe_b64encode(key).decode(),
        _owner(c),
    ]
    text = "\n".join(record_text(r) for r in records)
    for s in secrets_:
        assert s not in text
    return text


async def _restart_pair(tmp_path: Path, **init_kw: Any):
    async with _running(tmp_path) as c1:
        sid = await _init(c1, **init_kw)
        token = c1.token  # type: ignore[attr-defined]
    return sid, token


async def test_log_post_revive_and_not_revived(tmp_path: Path) -> None:
    sid, token = await _restart_pair(tmp_path)
    async with _running(tmp_path, token=token) as c:
        with capture_agent_sdk_logs() as records:
            assert (await _list(c, sid)).status_code == 200
        text = _assert_clean(records, c, sid)
        assert "mcp session revived" in text
        with capture_agent_sdk_logs() as records:
            assert (await _list(c, _flip_tag_char(sid))).status_code == 404
            assert (await _list(c, "A" * 51)).status_code == 404
        text = _assert_clean(records, c, sid, _flip_tag_char(sid))
        assert "mcp session not revived reason=invalid" in text
        assert "mcp session not revived reason=" in text


async def test_log_denied_reason(client: httpx.AsyncClient) -> None:
    sid = await _init(client)
    await client.delete("/mcp", headers=_h(sid))
    with capture_agent_sdk_logs() as records:
        assert (await _list(client, sid)).status_code == 404
    text = _assert_clean(records, client, sid)
    assert "mcp session not revived reason=denied" in text


async def test_log_get_revive_and_not_revived(tmp_path: Path) -> None:
    sid, token = await _restart_pair(tmp_path)
    async with _running(tmp_path, token=token) as c:
        with capture_agent_sdk_logs() as records:
            assert await _get(c, sid) is None  # streaming: accepted
        text = _assert_clean(records, c, sid)
        assert "mcp session revived" in text
        bad = _flip_tag_char(sid)
        with capture_agent_sdk_logs() as records:
            r = await _get(c, bad)
        assert r is not None and r.status_code == 404
        text = _assert_clean(records, c, sid, bad)
        assert "mcp session not revived reason=invalid" in text


async def test_log_delete_live_and_after_restart(tmp_path: Path) -> None:
    async with _running(tmp_path) as c1:
        live = await _init(c1)
        lost = await _init(c1)
        token = c1.token  # type: ignore[attr-defined]
        with capture_agent_sdk_logs() as records:
            assert (await c1.delete("/mcp", headers=_h(live))).status_code == 204
        _assert_clean(records, c1, live)
    async with _running(tmp_path, token=token) as c2:
        with capture_agent_sdk_logs() as records:
            assert (await c2.delete("/mcp", headers=_h(lost))).status_code == 204
        _assert_clean(records, c2, lost)


async def test_log_early_exit_echo_path(tmp_path: Path) -> None:
    sid, token = await _restart_pair(tmp_path)
    async with _running(tmp_path, token=token) as c:
        with capture_agent_sdk_logs() as records:
            r = await c.post(
                "/mcp",
                json=_rpc("tools/list"),
                headers={**_h(sid), "Content-Type": "text/plain"},
            )
        assert r.status_code == 415
        assert r.headers["mcp-protocol-version"] == "2025-06-18"
        assert sid not in _sessions(c.app)  # type: ignore[attr-defined]
        _assert_clean(records, c, sid)
