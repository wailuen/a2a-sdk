"""GH-282: refresh reuse grace window with sibling pairs.

Ruling: https://github.com/wailuen/a2a-sdk/issues/282#issuecomment-7232997319
"""

from __future__ import annotations

import asyncio
import gc
import json
import logging
from urllib.parse import urlencode

import httpx
import pytest
from pydantic import ValidationError

from agent_sdk import BaseAgentSettings
from agent_sdk.auth import oauth_tokens
from agent_sdk.auth.oauth_tokens import OAuthTokenStore, _hash
from agent_sdk.credentials.encrypted_sqlite import EncryptedSqliteStore
from agent_sdk.credentials.store import NS_OAUTH_REFRESH
from agent_sdk.example.agent import make_agent
from agent_sdk.testing import FakeModelClient

ISSUER = "https://a.example"
FORM = {"content-type": "application/x-www-form-urlencoded"}
T0 = 1_800_000_000.0


class Clock:
    def __init__(self, monkeypatch, start: float = T0) -> None:
        self.now = start
        monkeypatch.setattr(oauth_tokens, "_now", lambda: self.now)


@pytest.fixture
def clock(monkeypatch):
    return Clock(monkeypatch)


def _store(tmp_path, *, window=30, session=None, require_user=False):
    cred = EncryptedSqliteStore(tmp_path / "c.db", "k" * 32)
    return OAuthTokenStore(
        cred,
        issuer=ISSUER,
        canonical_resource=f"{ISSUER}/mcp",
        session_ttl_seconds=session,
        require_user=require_user,
        refresh_reuse_window_seconds=window,
    )


def _pair(store, *, client="c1", user=None):
    return store.mint_token_pair(
        client_id=client, scope="mcp", audience=store.canonical_resource, user=user
    )


def _live(store, pair) -> bool:
    return store.verify(pair["access_token"]) is not None


def _rows(store):
    return {
        h: json.loads(store._store.get(NS_OAUTH_REFRESH, h))
        for h in store._store.list_fields(NS_OAUTH_REFRESH)
    }


def test_window_zero_reuse_revokes_family(tmp_path, clock):
    store = _store(tmp_path, window=0)
    first = _pair(store)
    second = store.rotate_refresh(first["refresh_token"], client_id="c1")
    assert second is not None
    assert store.rotate_refresh(first["refresh_token"], client_id="c1") is None
    assert not _live(store, second)
    assert store.rotate_refresh(second["refresh_token"], client_id="c1") is None


def test_reuse_inside_window_mints_sibling_pair(tmp_path, clock):
    store = _store(tmp_path)
    first = _pair(store)
    a = store.rotate_refresh(first["refresh_token"], client_id="c1")
    clock.now += 1
    b = store.rotate_refresh(first["refresh_token"], client_id="c1")
    assert a is not None and b is not None
    assert a["access_token"] != b["access_token"]
    assert a["refresh_token"] != b["refresh_token"]
    assert _live(store, a) and _live(store, b)
    assert store.rotate_refresh(b["refresh_token"], client_id="c1") is not None


def test_reuse_after_window_revokes_family(tmp_path, clock):
    store = _store(tmp_path)
    first = _pair(store)
    a = store.rotate_refresh(first["refresh_token"], client_id="c1")
    assert a is not None
    clock.now += 31
    assert store.rotate_refresh(first["refresh_token"], client_id="c1") is None
    assert not _live(store, a)
    assert store.rotate_refresh(a["refresh_token"], client_id="c1") is None


def test_other_client_inside_window_refused_without_revoking(tmp_path, clock):
    store = _store(tmp_path)
    first = _pair(store)
    a = store.rotate_refresh(first["refresh_token"], client_id="c1")
    assert a is not None
    before = len(_rows(store))
    assert store.rotate_refresh(first["refresh_token"], client_id="evil") is None
    assert len(_rows(store)) == before
    assert _live(store, a)
    assert store.rotate_refresh(a["refresh_token"], client_id="c1") is not None


def test_other_client_on_live_token_does_not_revoke_family(tmp_path, clock):
    store = _store(tmp_path, session=3600, require_user=True)
    pair = _pair(store, user="u")
    assert store.rotate_refresh(pair["refresh_token"], client_id="evil") is None
    assert store.rotate_refresh(pair["refresh_token"], client_id="c1") is not None


def test_fourth_presentation_past_cap_revokes(tmp_path, clock):
    store = _store(tmp_path)
    first = _pair(store)
    pairs = []
    for _ in range(3):
        p = store.rotate_refresh(first["refresh_token"], client_id="c1")
        assert p is not None
        pairs.append(p)
        clock.now += 1
    assert store.rotate_refresh(first["refresh_token"], client_id="c1") is None
    for p in pairs:
        assert not _live(store, p)
        assert store.rotate_refresh(p["refresh_token"], client_id="c1") is None


def test_family_expired_inside_window_refused(tmp_path, clock):
    store = _store(tmp_path, session=100)
    first = _pair(store)
    a = store.rotate_refresh(first["refresh_token"], client_id="c1")
    assert a is not None
    clock.now = T0 + 101
    assert store.rotate_refresh(first["refresh_token"], client_id="c1") is None
    assert not _live(store, a)


def test_require_user_userless_record_refused_inside_window(tmp_path, clock):
    legacy = _store(tmp_path, require_user=False)
    first = _pair(legacy)
    a = legacy.rotate_refresh(first["refresh_token"], client_id="c1")
    assert a is not None
    strict = OAuthTokenStore(
        legacy._store,
        issuer=ISSUER,
        canonical_resource=f"{ISSUER}/mcp",
        require_user=True,
        refresh_reuse_window_seconds=30,
    )
    assert strict.rotate_refresh(first["refresh_token"], client_id="c1") is None
    assert legacy.rotate_refresh(a["refresh_token"], client_id="c1") is None


def _live_rows(store):
    return {h: r for h, r in _rows(store).items() if not r.get("rotated")}


def test_rotating_one_sibling_retires_unused_siblings(tmp_path, clock):
    store = _store(tmp_path)
    first = _pair(store)
    a = store.rotate_refresh(first["refresh_token"], client_id="c1")
    b = store.rotate_refresh(first["refresh_token"], client_id="c1")
    c = store.rotate_refresh(first["refresh_token"], client_id="c1")
    assert a and b and c
    clock.now += 3600
    nxt = store.rotate_refresh(b["refresh_token"], client_id="c1")
    assert nxt is not None
    assert not _live(store, a) and not _live(store, c)
    assert _live(store, nxt)
    assert list(_live_rows(store)) == [_hash(nxt["refresh_token"])]
    assert store.rotate_refresh(nxt["refresh_token"], client_id="c1") is not None


def test_siblings_kept_inside_parent_window_then_retired_after_it(tmp_path, clock):
    store = _store(tmp_path)
    first = _pair(store)
    a = store.rotate_refresh(first["refresh_token"], client_id="c1")
    b = store.rotate_refresh(first["refresh_token"], client_id="c1")
    assert a and b
    clock.now += 2
    a2 = store.rotate_refresh(a["refresh_token"], client_id="c1")
    assert a2 is not None
    assert _live(store, b)
    assert _hash(b["refresh_token"]) in _live_rows(store)
    clock.now += 60
    a3 = store.rotate_refresh(a2["refresh_token"], client_id="c1")
    assert a3 is not None
    assert not _live(store, b)
    assert _hash(b["refresh_token"]) not in _live_rows(store)


def test_live_rows_stay_bounded_with_short_access_ttl(tmp_path, clock):
    store = _store(tmp_path, window=300)
    cur = _pair(store)
    counts = []
    for k in range(200):
        clock.now += 60
        got = [store.rotate_refresh(cur["refresh_token"], client_id="c1") for _ in range(3)]
        assert all(got), f"round {k}"
        cur = got[0]
        counts.append(len(_live_rows(store)))
    bound = 2 * (300 // 60 + 1) + 1
    assert max(counts) <= bound
    assert counts[-1] <= counts[bound]


def test_two_siblings_rotated_after_window_revokes_family(tmp_path, clock):
    store = _store(tmp_path)
    first = _pair(store)
    real = store.rotate_refresh(first["refresh_token"], client_id="c1")
    thief = store.rotate_refresh(first["refresh_token"], client_id="c1")
    assert real and thief
    clock.now += 100
    mine = store.rotate_refresh(real["refresh_token"], client_id="c1")
    assert mine is not None
    assert store.rotate_refresh(thief["refresh_token"], client_id="c1") is None
    assert not _live(store, mine)
    assert _rows(store) == {}


def test_second_sibling_rotated_inside_window_still_allowed(tmp_path, clock):
    store = _store(tmp_path)
    first = _pair(store)
    a = store.rotate_refresh(first["refresh_token"], client_id="c1")
    b = store.rotate_refresh(first["refresh_token"], client_id="c1")
    assert a and b
    clock.now += 2
    assert store.rotate_refresh(a["refresh_token"], client_id="c1") is not None
    assert store.rotate_refresh(b["refresh_token"], client_id="c1") is not None


def test_second_sibling_after_window_revokes_even_before_any_cleanup(tmp_path, clock):
    store = _store(tmp_path)
    first = _pair(store)
    a = store.rotate_refresh(first["refresh_token"], client_id="c1")
    b = store.rotate_refresh(first["refresh_token"], client_id="c1")
    assert a and b
    clock.now += 2
    a2 = store.rotate_refresh(a["refresh_token"], client_id="c1")
    assert a2 is not None
    clock.now += 100
    assert store.rotate_refresh(b["refresh_token"], client_id="c1") is None
    assert not _live(store, a2)


def test_pre_upgrade_tombstone_without_group_revokes_without_error(tmp_path, clock):
    store = _store(tmp_path)
    first = _pair(store)
    a = store.rotate_refresh(first["refresh_token"], client_id="c1")
    assert a
    key = _hash(first["refresh_token"])
    row = json.loads(store._store.get(NS_OAUTH_REFRESH, key))
    row.pop("group")
    row.pop("grace_count")
    store._store.set(NS_OAUTH_REFRESH, key, json.dumps(row))
    clock.now += 1
    assert store.rotate_refresh(first["refresh_token"], client_id="c1") is None
    assert not _live(store, a)
    assert _rows(store) == {}


def test_revoke_family_removes_every_sibling_row(tmp_path, clock):
    store = _store(tmp_path)
    first = _pair(store)
    pairs = [store.rotate_refresh(first["refresh_token"], client_id="c1") for _ in range(3)]
    assert all(pairs)
    store.revoke_by_value(
        pairs[0]["refresh_token"],
        caller=__import__("agent_sdk.auth.identity", fromlist=["Identity"]).Identity(
            kind="api_key", subject="k", admin=True, label="k"
        ),
    )
    assert _rows(store) == {}
    assert not any(_live(store, p) for p in pairs)


def test_no_token_material_in_logs_or_rows(tmp_path, clock, caplog):
    caplog.set_level(logging.DEBUG)
    store = _store(tmp_path)
    first = _pair(store)
    a = store.rotate_refresh(first["refresh_token"], client_id="c1")
    b = store.rotate_refresh(first["refresh_token"], client_id="c1")
    assert a and b
    family = json.loads(store._store.get(NS_OAUTH_REFRESH, _hash(first["refresh_token"])))[
        "family_id"
    ]
    assert family
    store.rotate_refresh(first["refresh_token"], client_id="evil")
    clock.now += 100
    store.rotate_refresh(a["refresh_token"], client_id="c1")
    store.rotate_refresh(b["refresh_token"], client_id="c1")
    assert _rows(store) == {}
    store.rotate_refresh(first["refresh_token"], client_id="c1")

    store2 = _store(tmp_path, window=30)
    f2 = _pair(store2)
    a2 = store2.rotate_refresh(f2["refresh_token"], client_id="c1")
    b2 = store2.rotate_refresh(f2["refresh_token"], client_id="c1")
    assert a2 and b2
    families = {family}
    families |= {r["family_id"] for r in _rows(store2).values()}
    clock.now += 100
    store2.rotate_refresh(a2["refresh_token"], client_id="c1")
    store2.rotate_refresh(f2["refresh_token"], client_id="c1")

    logged = "\n".join(r.getMessage() for r in caplog.records)
    assert "reuse" in logged
    sensitive = set(families)
    for p in (first, a, b, f2, a2, b2):
        sensitive |= {
            p["access_token"],
            p["refresh_token"],
            _hash(p["refresh_token"]),
            _hash(p["access_token"]),
        }
    assert len(families) == 2
    for item in sensitive:
        assert item not in logged

    store3 = _store(tmp_path, window=30)
    f3 = _pair(store3)
    a3 = store3.rotate_refresh(f3["refresh_token"], client_id="c1")
    b3 = store3.rotate_refresh(f3["refresh_token"], client_id="c1")
    assert a3 and b3
    hashes = {_hash(p[k]) for p in (f3, a3, b3) for k in ("refresh_token", "access_token")}
    for row in _rows(store3).values():
        blob = json.dumps(row)
        for h in hashes:
            assert h not in blob
        for p in (f3, a3, b3):
            assert p["refresh_token"] not in blob and p["access_token"] not in blob


def _revoke_records(caplog):
    return [r for r in caplog.records if "oauth refresh refused" in r.getMessage() and "revoked=yes" in r.getMessage()]


def test_plain_reuse_logs_its_own_reason(tmp_path, clock, caplog):
    caplog.set_level(logging.WARNING)
    store = _store(tmp_path, window=0)
    first = _pair(store)
    assert store.rotate_refresh(first["refresh_token"], client_id="c1")
    assert store.rotate_refresh(first["refresh_token"], client_id="c1") is None
    (rec,) = _revoke_records(caplog)
    assert rec.getMessage() == "oauth refresh refused reason=reuse revoked=yes client_id=c1..."


def test_retired_sibling_presented_logs_its_own_reason(tmp_path, clock, caplog):
    store = _store(tmp_path)
    first = _pair(store)
    a = store.rotate_refresh(first["refresh_token"], client_id="c1")
    b = store.rotate_refresh(first["refresh_token"], client_id="c1")
    assert a and b
    clock.now += 100
    assert store.rotate_refresh(a["refresh_token"], client_id="c1")
    caplog.set_level(logging.WARNING)
    assert store.rotate_refresh(b["refresh_token"], client_id="c1") is None
    (rec,) = _revoke_records(caplog)
    assert "reason=retired_sibling_presented" in rec.getMessage()


def test_second_sibling_after_window_logs_its_own_reason(tmp_path, clock, caplog):
    store = _store(tmp_path)
    first = _pair(store)
    a = store.rotate_refresh(first["refresh_token"], client_id="c1")
    b = store.rotate_refresh(first["refresh_token"], client_id="c1")
    assert a and b
    clock.now += 2
    assert store.rotate_refresh(a["refresh_token"], client_id="c1")
    clock.now += 100
    caplog.set_level(logging.WARNING)
    assert store.rotate_refresh(b["refresh_token"], client_id="c1") is None
    (rec,) = _revoke_records(caplog)
    assert "reason=second_sibling_after_window" in rec.getMessage()


def test_retired_row_lifetime_is_capped(tmp_path, clock):
    store = _store(tmp_path)
    first = _pair(store)
    a = store.rotate_refresh(first["refresh_token"], client_id="c1")
    b = store.rotate_refresh(first["refresh_token"], client_id="c1")
    assert a and b
    clock.now += 100
    assert store.rotate_refresh(a["refresh_token"], client_id="c1")
    row = _rows(store)[_hash(b["refresh_token"])]
    assert row["stray"] is True
    assert row["expires_at"] == clock.now + oauth_tokens.RETIRED_ROW_TTL_SECONDS
    clock.now += oauth_tokens.RETIRED_ROW_TTL_SECONDS + 1
    assert store.rotate_refresh(_pair(store)["refresh_token"], client_id="c1")
    assert _hash(b["refresh_token"]) not in _rows(store)


def test_total_refresh_rows_stay_bounded_with_parallel_refreshes(tmp_path, clock):
    store = _store(tmp_path)
    cur = _pair(store)
    hours = 72
    strays = []
    totals = []
    for k in range(hours):
        clock.now += 3600
        got = [store.rotate_refresh(cur["refresh_token"], client_id="c1") for _ in range(3)]
        assert all(got), f"hour {k}"
        cur = got[0]
        rows = _rows(store)
        totals.append(len(rows))
        strays.append(sum(1 for r in rows.values() if r.get("stray")))
    # Two siblings are retired per hour and each marker lives 24h, so retired
    # markers hold at 2 * (24 + 1). Redeemed-token tombstones (one per hour,
    # kept for reuse detection until family expiry) are the pre-existing
    # 1-row-per-rotation growth, not 3.
    retired_bound = 2 * (oauth_tokens.RETIRED_ROW_TTL_SECONDS // 3600 + 1)
    assert max(strays) <= retired_bound, (max(strays), retired_bound)
    assert strays[-1] == strays[retired_bound]
    assert totals[-1] <= hours + retired_bound + 2, (totals[-1], hours + retired_bound + 2)


def test_setting_bounds():
    ok = BaseAgentSettings(DEV_MODE=True, AGENT_NAME="t")
    assert ok.oauth_refresh_reuse_window_seconds == 30
    for bad in (-1, 301):
        with pytest.raises(ValidationError):
            BaseAgentSettings(
                DEV_MODE=True,
                AGENT_NAME="t",
                AGENT_SDK_OAUTH_REFRESH_REUSE_WINDOW_SECONDS=bad,
            )
    zero = BaseAgentSettings(
        DEV_MODE=True, AGENT_NAME="t", AGENT_SDK_OAUTH_REFRESH_REUSE_WINDOW_SECONDS=0
    )
    assert zero.oauth_refresh_reuse_window_seconds == 0


_IDP_KW = dict(
    AGENT_SDK_OAUTH_IDP="oidc",
    AGENT_SDK_OAUTH_IDP_ISSUER="https://login.microsoftonline.com/11111111-2222-3333-4444-555555555555/v2.0",
    AGENT_SDK_OAUTH_IDP_CLIENT_ID="cid",
    AGENT_SDK_OAUTH_IDP_ALLOW_ALL_ISSUER_USERS=True,
)


@pytest.mark.parametrize("idp", [False, True])
@pytest.mark.parametrize("window", [0, 120])
def test_build_app_passes_reuse_window(tmp_path, window, idp):
    s = BaseAgentSettings(
        DEV_MODE=True,
        DATA_DIR=str(tmp_path / "d"),
        AGENT_NAME="t",
        AGENT_SDK_OAUTH_REFRESH_REUSE_WINDOW_SECONDS=window,
        **(_IDP_KW if idp else {}),
    )
    app = make_agent(s, model_client=FakeModelClient()).build_app()
    assert app.state.oauth._refresh_reuse_window == window
    app.state.credential_store.close()
    gc.collect()


async def test_route_window_zero_second_refresh_revokes(tmp_path):
    s = BaseAgentSettings(
        DEV_MODE=True,
        DATA_DIR=str(tmp_path / "data"),
        AGENT_NAME="t",
        AGENT_SDK_OAUTH_REFRESH_REUSE_WINDOW_SECONDS=0,
    )
    app = make_agent(s, model_client=FakeModelClient()).build_app()
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as c:
            store = app.state.oauth
            cid = store.register_client(["https://x.example/cb"])["client_id"]
            pair = store.mint_token_pair(
                client_id=cid, scope="mcp", audience=store.canonical_resource
            )

            async def refresh():
                return await c.post(
                    "/oauth/token",
                    content=urlencode(
                        {
                            "grant_type": "refresh_token",
                            "client_id": cid,
                            "refresh_token": pair["refresh_token"],
                        }
                    ),
                    headers=FORM,
                )

            async def mcp(tok):
                return await c.post(
                    "/mcp",
                    json={
                        "jsonrpc": "2.0",
                        "id": 1,
                        "method": "initialize",
                        "params": {
                            "protocolVersion": "2025-06-18",
                            "capabilities": {},
                            "clientInfo": {"name": "t", "version": "1"},
                        },
                    },
                    headers={"Authorization": f"Bearer {tok}"},
                )

            r1 = await refresh()
            assert r1.status_code == 200
            r2 = await refresh()
            assert r2.status_code == 400
            assert r2.json()["error"] == "invalid_grant"
            assert (await mcp(r1.json()["access_token"])).status_code == 401
            assert (await mcp(pair["access_token"])).status_code == 401
    app.state.credential_store.close()
    gc.collect()


@pytest.fixture
async def app_client(tmp_path):
    s = BaseAgentSettings(DEV_MODE=True, DATA_DIR=str(tmp_path / "data"), AGENT_NAME="t")
    app = make_agent(s, model_client=FakeModelClient()).build_app()
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as c:
            c.app = app  # type: ignore[attr-defined]
            yield c
    app.state.credential_store.close()
    gc.collect()


async def test_route_concurrent_refresh_grants_both_succeed(app_client):
    store = app_client.app.state.oauth
    assert store._refresh_reuse_window == 30
    cid = store.register_client(["https://x.example/cb"])["client_id"]
    pair = store.mint_token_pair(client_id=cid, scope="mcp", audience=store.canonical_resource)

    async def refresh():
        return await app_client.post(
            "/oauth/token",
            content=urlencode(
                {
                    "grant_type": "refresh_token",
                    "client_id": cid,
                    "refresh_token": pair["refresh_token"],
                }
            ),
            headers=FORM,
        )

    r1, r2 = await asyncio.gather(refresh(), refresh())
    assert r1.status_code == 200 and r2.status_code == 200
    for r in (r1, r2):
        tok = r.json()["access_token"]
        resp = await app_client.post(
            "/mcp",
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-06-18",
                    "capabilities": {},
                    "clientInfo": {"name": "t", "version": "1"},
                },
            },
            headers={"Authorization": f"Bearer {tok}"},
        )
        assert resp.status_code == 200, resp.text


@pytest.mark.parametrize("pick", ["first", "last"])
def test_thirty_day_session_stays_signed_in(tmp_path, clock, pick):
    hours = 720
    store = _store(tmp_path, session=hours * 3600, require_user=True)
    cur = store.mint_token_pair(
        client_id="c1", scope="mcp", audience=store.canonical_resource, user="t:u"
    )
    end = T0 + hours * 3600
    k = 0
    while True:
        k += 1
        clock.now = T0 + k * 3600 + 1
        if clock.now >= end:
            break
        got = []
        for i in range(3):
            clock.now = T0 + k * 3600 + 1 + i
            p = store.rotate_refresh(cur["refresh_token"], client_id="c1")
            assert p is not None, f"round {k} grant {i}"
            got.append(p)
        assert any(_live(store, p) for p in got), f"round {k}"
        cur = got[0] if pick == "first" else got[-1]
        assert any(
            r.get("family_id") for r in _rows(store).values()
        ), "family must survive"
    assert store.rotate_refresh(cur["refresh_token"], client_id="c1") is None
    assert k == hours


# ── w072 G1 round 3: expired retired siblings, malformed rows ──


def _refused_records(caplog):
    return [r for r in caplog.records if "oauth refresh refused" in r.getMessage() and "revoked=no" in r.getMessage()]


@pytest.mark.parametrize("pruned_first", [False, True])
def test_expired_retired_sibling_refused_without_revoking(tmp_path, clock, caplog, pruned_first):
    """RT-301: after its 24h marker life a retired sibling is unknown. The
    outcome must not depend on whether another rotation pruned it first."""
    store = _store(tmp_path)
    first = _pair(store)
    a = store.rotate_refresh(first["refresh_token"], client_id="c1")
    b = store.rotate_refresh(first["refresh_token"], client_id="c1")
    assert a and b
    clock.now += 100
    nxt = store.rotate_refresh(a["refresh_token"], client_id="c1")
    assert nxt is not None
    b_key = _hash(b["refresh_token"])
    assert _rows(store)[b_key]["stray"] is True
    clock.now += oauth_tokens.RETIRED_ROW_TTL_SECONDS + 1
    if pruned_first:
        # Another user's rotation runs the bulk prune and removes the marker.
        assert store.rotate_refresh(_pair(store, client="c2")["refresh_token"], client_id="c2")
        assert b_key not in _rows(store)
    caplog.set_level(logging.INFO)
    assert store.rotate_refresh(b["refresh_token"], client_id="c1") is None
    assert b_key not in _rows(store)
    assert _revoke_records(caplog) == []
    assert _hash(nxt["refresh_token"]) in _rows(store)
    assert store.rotate_refresh(nxt["refresh_token"], client_id="c1") is not None
    refused = _refused_records(caplog)
    (rec,) = refused
    code = "unknown" if pruned_first else "retired_sibling_expired"
    assert rec.getMessage() == f"oauth refresh refused reason={code} revoked=no client_id=c1..."
    assert b["refresh_token"] not in rec.getMessage()
    assert b_key not in rec.getMessage()


def test_retired_sibling_inside_its_lifetime_still_revokes(tmp_path, clock):
    store = _store(tmp_path)
    first = _pair(store)
    a = store.rotate_refresh(first["refresh_token"], client_id="c1")
    b = store.rotate_refresh(first["refresh_token"], client_id="c1")
    assert a and b
    clock.now += 100
    nxt = store.rotate_refresh(a["refresh_token"], client_id="c1")
    assert nxt is not None
    clock.now += oauth_tokens.RETIRED_ROW_TTL_SECONDS - 10
    assert store.rotate_refresh(b["refresh_token"], client_id="c1") is None
    assert _rows(store) == {}


def _put_raw(store, key: str, raw: str) -> None:
    store._store.set(NS_OAUTH_REFRESH, key, raw)


_BAD_ROWS = [
    '{"client_id": "c9", "family_id": "f9", "expires_at": "soon"}',
    '{"client_id": "c9", "family_id": "f9", "expires_at": NaN}',
    '{"client_id": "c9", "family_id": "f9", "expires_at": Infinity}',
    '{"client_id": "c9", "family_id": "f9", "expires_at": [1]}',
    '{"client_id": "c9", "family_id": "f9", "expires_at": 1e400}',
    '{"client_id": "c9", "family_id": "f9", "expires_at": 9e9, "parent_rotated_at": "x"}',
    '{"client_id": "c9", "family_id": "f9", "expires_at": 9e9, "parent_group": [1]}',
    '{"client_id": "c9", "family_id": "f9", "expires_at": 9e9, "parent_group": {"a": 1}}',
    '["not", "an", "object"]',
    "not json",
]


@pytest.mark.parametrize("raw", _BAD_ROWS)
def test_malformed_row_does_not_break_other_users_refresh(tmp_path, clock, raw):
    """RT-303: one bad row used to raise in the bulk pass for every user."""
    store = _store(tmp_path)
    _put_raw(store, "bad", raw)
    pair = _pair(store)
    nxt = store.rotate_refresh(pair["refresh_token"], client_id="c1")
    assert nxt is not None
    assert "bad" not in store._store.list_fields(NS_OAUTH_REFRESH)
    assert store.rotate_refresh(nxt["refresh_token"], client_id="c1") is not None


@pytest.mark.parametrize("value", ['"soon"', "NaN", "[1]", "1e400"])
def test_presented_row_with_malformed_expiry_is_refused(tmp_path, clock, value):
    store = _store(tmp_path)
    pair = _pair(store)
    key = _hash(pair["refresh_token"])
    row = json.loads(store._store.get(NS_OAUTH_REFRESH, key))
    blob = json.dumps(row)[:-1] + f', "expires_at": {value}}}'
    _put_raw(store, key, blob)
    assert store.rotate_refresh(pair["refresh_token"], client_id="c1") is None
    assert key not in store._store.list_fields(NS_OAUTH_REFRESH)


def test_live_client_scan_tolerates_malformed_expiry(tmp_path, clock):
    store = _store(tmp_path)
    _put_raw(store, "bad", '{"client_id": "c9", "expires_at": "soon"}')
    _pair(store, client="c1")
    assert store._clients_with_live_refresh() == {"c1"}


# ── w072 G1 round 5: malformed lineage, cleanup failure, presented-row fields ──


def _patch_row(store, token: str, **fields_raw: str) -> str:
    """Rewrite one stored row with raw JSON values (so NaN/Infinity survive)."""
    key = _hash(token)
    row = json.loads(store._store.get(NS_OAUTH_REFRESH, key))
    for name in fields_raw:
        row.pop(name, None)
    blob = json.dumps(row)[:-1]
    for name, raw in fields_raw.items():
        blob += f', "{name}": {raw}'
    _put_raw(store, key, blob + "}")
    return key


@pytest.mark.parametrize("bad_group", ["[1]", '{"a": 1}'])
def test_malformed_parent_group_row_does_not_break_sibling_rotation(
    tmp_path, clock, bad_group
):
    """RT-401: the retire pass did a set lookup on every row's parent_group,
    so a list/dict value raised TypeError after the tombstone write."""
    store = _store(tmp_path)
    first = _pair(store)
    a = store.rotate_refresh(first["refresh_token"], client_id="c1")
    assert a is not None
    _put_raw(
        store,
        "bad",
        '{"client_id": "c9", "family_id": "f9", "expires_at": 9e9, '
        f'"rotated": false, "parent_group": {bad_group}, "parent_rotated_at": 1.0}}',
    )
    clock.now += 100
    nxt = store.rotate_refresh(a["refresh_token"], client_id="c1")
    assert nxt is not None
    assert "bad" not in store._store.list_fields(NS_OAUTH_REFRESH)
    assert store.rotate_refresh(nxt["refresh_token"], client_id="c1") is not None


def test_cleanup_failure_does_not_burn_presented_token(tmp_path, clock, caplog, monkeypatch):
    """RT-401: a failure in the retire pass must not turn a normal refresh into
    an error after the presented token was already tombstoned."""
    store = _store(tmp_path)
    first = _pair(store)

    def boom(rows, now):
        raise RuntimeError("detail-that-must-not-be-logged")

    monkeypatch.setattr(store, "_retire_unused_siblings", boom)
    caplog.set_level(logging.WARNING)
    nxt = store.rotate_refresh(first["refresh_token"], client_id="c1")
    assert nxt is not None
    assert _live(store, nxt)
    assert store.rotate_refresh(nxt["refresh_token"], client_id="c1") is not None
    msgs = [r.getMessage() for r in caplog.records if "cleanup failed" in r.getMessage()]
    assert msgs and all(m == "oauth refresh cleanup failed error=RuntimeError" for m in msgs)
    logged = "\n".join(r.getMessage() for r in caplog.records)
    assert "detail-that-must-not-be-logged" not in logged
    assert first["refresh_token"] not in logged and nxt["refresh_token"] not in logged


@pytest.mark.parametrize("value", ["NaN", "Infinity", '"1"', "[1]"])
def test_presented_sibling_with_malformed_parent_time_gets_no_window(tmp_path, clock, value):
    """RT-401 (variant): an unreadable parent_rotated_at used to skip the
    second-sibling theft check. It now counts as outside the window."""
    store = _store(tmp_path)
    first = _pair(store)
    a = store.rotate_refresh(first["refresh_token"], client_id="c1")
    b = store.rotate_refresh(first["refresh_token"], client_id="c1")
    assert a and b
    clock.now += 2
    a2 = store.rotate_refresh(a["refresh_token"], client_id="c1")
    assert a2 is not None
    _patch_row(store, b["refresh_token"], parent_rotated_at=value)
    # Still inside the parent's window, but the window cannot be read.
    assert store.rotate_refresh(b["refresh_token"], client_id="c1") is None
    assert not _live(store, a2)


def test_presented_row_with_malformed_parent_time_keeps_reuse_detection(tmp_path, clock):
    """With no second sibling the refresh proceeds, and the tombstone it leaves
    survives the bulk pass so a later replay is still caught."""
    store = _store(tmp_path)
    first = _pair(store)
    a = store.rotate_refresh(first["refresh_token"], client_id="c1")
    assert a is not None
    _patch_row(store, a["refresh_token"], parent_rotated_at="NaN")
    clock.now += 100
    nxt = store.rotate_refresh(a["refresh_token"], client_id="c1")
    assert nxt is not None
    assert store.rotate_refresh(_pair(store, client="c2")["refresh_token"], client_id="c2")
    assert _hash(a["refresh_token"]) in _rows(store)
    clock.now += 100
    assert store.rotate_refresh(a["refresh_token"], client_id="c1") is None
    assert not _live(store, nxt)


@pytest.mark.parametrize("value", ["[1]", '{"a": 1}'])
def test_presented_row_with_malformed_parent_group_keeps_reuse_detection(tmp_path, clock, value):
    """RT-501: a non-str parent_group on the PRESENTED row is stripped before the
    tombstone is saved, so the bulk pass keeps the tombstone and a later replay
    still revokes the family."""
    store = _store(tmp_path)
    first = _pair(store)
    a = store.rotate_refresh(first["refresh_token"], client_id="c1")
    assert a is not None
    _patch_row(store, a["refresh_token"], parent_group=value)
    clock.now += 100
    nxt = store.rotate_refresh(a["refresh_token"], client_id="c1")
    assert nxt is not None
    assert store.rotate_refresh(_pair(store, client="c2")["refresh_token"], client_id="c2")
    assert _hash(a["refresh_token"]) in _rows(store)
    clock.now += 100
    assert store.rotate_refresh(a["refresh_token"], client_id="c1") is None
    assert not _live(store, nxt)


def test_partial_retire_failure_never_leaves_retired_access_token_live(tmp_path, clock):
    """RT-502: if the store fails part-way through the retire pass, every row
    already marked retired has had its access token dropped first."""
    store = _store(tmp_path)
    first = _pair(store)
    a = store.rotate_refresh(first["refresh_token"], client_id="c1")
    assert a is not None
    clock.now += 1
    b = store.rotate_refresh(first["refresh_token"], client_id="c1")
    c = store.rotate_refresh(first["refresh_token"], client_id="c1")
    assert b is not None and c is not None
    assert _live(store, b) and _live(store, c)
    clock.now += 100  # past the 30 s window, well inside the access TTL
    real_set = store._store.set
    calls = {"n": 0}

    def flaky_set(ns, key, value):
        if ns == NS_OAUTH_REFRESH and '"stray": true' in value:
            calls["n"] += 1
            if calls["n"] == 2:
                raise RuntimeError("store down")
        return real_set(ns, key, value)

    store._store.set = flaky_set  # type: ignore[method-assign]
    try:
        assert store.rotate_refresh(a["refresh_token"], client_id="c1") is not None
    finally:
        store._store.set = real_set  # type: ignore[method-assign]
    assert calls["n"] == 2
    strays = [
        sib for sib in (b, c)
        if (_rows(store).get(_hash(sib["refresh_token"])) or {}).get("stray")
    ]
    assert len(strays) == 1  # exactly one save landed before the failure
    assert not _live(store, strays[0])


_BAD_TIMES = ['"soon"', "NaN", "Infinity", "[1]", "1e400"]


@pytest.mark.parametrize("value", _BAD_TIMES)
def test_live_row_with_malformed_family_cap_is_refused(tmp_path, clock, value):
    """RT-402: float(family_expires_at) raised on the presented row."""
    store = _store(tmp_path, session=3600)
    pair = _pair(store)
    key = _patch_row(store, pair["refresh_token"], family_expires_at=value)
    assert store.rotate_refresh(pair["refresh_token"], client_id="c1") is None
    assert key not in store._store.list_fields(NS_OAUTH_REFRESH)
    assert not _live(store, pair)


@pytest.mark.parametrize("value", _BAD_TIMES)
def test_tombstone_with_malformed_family_cap_gets_no_grace(tmp_path, clock, value):
    store = _store(tmp_path, session=3600)
    first = _pair(store)
    a = store.rotate_refresh(first["refresh_token"], client_id="c1")
    assert a is not None
    _patch_row(store, first["refresh_token"], family_expires_at=value)
    clock.now += 1
    assert store.rotate_refresh(first["refresh_token"], client_id="c1") is None
    assert not _live(store, a)


@pytest.mark.parametrize("value", _BAD_TIMES)
def test_tombstone_with_malformed_rotated_at_gets_no_grace(tmp_path, clock, value):
    """RT-402: float(rotated_at) raised; unreadable now means no grace."""
    store = _store(tmp_path)
    first = _pair(store)
    a = store.rotate_refresh(first["refresh_token"], client_id="c1")
    assert a is not None
    _patch_row(store, first["refresh_token"], rotated_at=value)
    clock.now += 1
    assert store.rotate_refresh(first["refresh_token"], client_id="c1") is None
    assert not _live(store, a)


@pytest.mark.parametrize("value", ['"x"', '"2"', "[1]", "NaN", "Infinity", "1.5", "0", "-1", "true"])
def test_tombstone_with_malformed_grace_count_gets_no_grace(tmp_path, clock, value):
    """RT-402: int(grace_count) raised (or let a bad count bypass the cap)."""
    store = _store(tmp_path)
    first = _pair(store)
    a = store.rotate_refresh(first["refresh_token"], client_id="c1")
    assert a is not None
    _patch_row(store, first["refresh_token"], grace_count=value)
    clock.now += 1
    assert store.rotate_refresh(first["refresh_token"], client_id="c1") is None
    assert not _live(store, a)


def test_tombstone_with_float_grace_count_still_gets_grace(tmp_path, clock):
    store = _store(tmp_path)
    first = _pair(store)
    a = store.rotate_refresh(first["refresh_token"], client_id="c1")
    assert a is not None
    _patch_row(store, first["refresh_token"], grace_count="1.0")
    clock.now += 1
    assert store.rotate_refresh(first["refresh_token"], client_id="c1") is not None
