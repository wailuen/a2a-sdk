"""GH-284: every refused refresh grant logs one structured reason line.

Every refusal logs one ``oauth refresh refused reason=<code> revoked=yes|no``
line. Public contract unchanged: pair or None, route body generic.
"""

from __future__ import annotations

import gc
import hashlib
import json
import logging
import re
from urllib.parse import urlencode

import httpx
import pytest

from agent_sdk import BaseAgentSettings
from agent_sdk.auth import oauth_tokens
from agent_sdk.auth.oauth_tokens import (
    REFRESH_REASON_CODES,
    REFRESH_REVOKED_REASONS,
    OAuthTokenStore,
    _hash,
)
from agent_sdk.credentials.encrypted_sqlite import EncryptedSqliteStore
from agent_sdk.credentials.store import NS_OAUTH_REFRESH
from agent_sdk.example.agent import make_agent
from agent_sdk.testing import FakeModelClient

ISSUER = "https://a.example"
FORM = {"content-type": "application/x-www-form-urlencoded"}
T0 = 1_800_000_000.0
CID = "clientidentifier-1234"
PREFIX = "clientid"
LINE = re.compile(r"^oauth refresh refused reason=(\w+) revoked=(yes|no) client_id=(\S{8})\.\.\.$")


class Clock:
    def __init__(self, monkeypatch) -> None:
        self.now = T0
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


def _pair(store, *, user=None):
    return store.mint_token_pair(
        client_id=CID, scope="mcp", audience=store.canonical_resource, user=user
    )


def _reason_lines(caplog):
    out = []
    for r in caplog.records:
        m = r.getMessage()
        if m.startswith("oauth refresh refused"):
            out.append((r, m))
    return out


def _one(caplog, kind, code, prefix=PREFIX):
    lines = _reason_lines(caplog)
    assert len(lines) == 1, [m for _, m in lines]
    rec, msg = lines[0]
    m = LINE.match(msg)
    assert m, msg
    assert (m.group(1), m.group(2), m.group(3)) == (code, "yes" if kind == "revoked" else "no", prefix)
    assert rec.levelno == logging.WARNING
    assert code in REFRESH_REASON_CODES
    assert (kind == "revoked") == (code in REFRESH_REVOKED_REASONS)


def _rotate(store, token, client=CID):
    return store.rotate_refresh(token, client_id=client)


def _material(store, token):
    out = {token, _hash(token), hashlib.sha256(token.encode()).hexdigest()}
    raw = store._store.get(NS_OAUTH_REFRESH, _hash(token))
    if raw:
        fid = json.loads(raw).get("family_id")
        if fid:
            out.add(fid)
    return out


def _scenario_unknown(store, clock):
    return "refused", "unknown", lambda: _rotate(store, "no-such-token"), "no-such-token"


def _scenario_expired(store, clock):
    p = _pair(store)
    clock.now += oauth_tokens.REFRESH_TTL_SECONDS + 1
    return "refused", "expired", lambda: _rotate(store, p["refresh_token"]), p["refresh_token"]


def _scenario_client_mismatch(store, clock):
    p = _pair(store)
    return "refused", "client_mismatch", lambda: _rotate(store, p["refresh_token"], "other-client-9999"), p["refresh_token"]


def _scenario_reuse(store, clock):
    p = _pair(store)
    assert _rotate(store, p["refresh_token"])
    clock.now += 31
    return "revoked", "reuse", lambda: _rotate(store, p["refresh_token"]), p["refresh_token"]


def _scenario_retired_sibling_presented(store, clock):
    p = _pair(store)
    a = _rotate(store, p["refresh_token"])
    b = _rotate(store, p["refresh_token"])
    assert a and b
    clock.now += 100
    assert _rotate(store, a["refresh_token"])
    return "revoked", "retired_sibling_presented", lambda: _rotate(store, b["refresh_token"]), b["refresh_token"]


def _scenario_second_sibling(store, clock):
    p = _pair(store)
    a = _rotate(store, p["refresh_token"])
    b = _rotate(store, p["refresh_token"])
    assert a and b
    clock.now += 2
    assert _rotate(store, a["refresh_token"])
    clock.now += 100
    return "revoked", "second_sibling_after_window", lambda: _rotate(store, b["refresh_token"]), b["refresh_token"]


def _scenario_retired_sibling_expired(store, clock):
    p = _pair(store)
    a = _rotate(store, p["refresh_token"])
    b = _rotate(store, p["refresh_token"])
    assert a and b
    clock.now += 100
    assert _rotate(store, a["refresh_token"])
    clock.now += oauth_tokens.RETIRED_ROW_TTL_SECONDS + 1
    return "refused", "retired_sibling_expired", lambda: _rotate(store, b["refresh_token"]), b["refresh_token"]


def _scenario_cap_exceeded(store, clock):
    p = _pair(store)
    for _ in range(oauth_tokens.MAX_PAIRS_PER_REFRESH):
        assert _rotate(store, p["refresh_token"])
    return "revoked", "cap_exceeded", lambda: _rotate(store, p["refresh_token"]), p["refresh_token"]


def _scenario_family_cap(store, clock):
    p = _pair(store)
    clock.now += 1001
    return "refused", "family_cap", lambda: _rotate(store, p["refresh_token"]), p["refresh_token"]


def _scenario_family_expired_live_row(store, clock):
    p = _pair(store)
    clock.now += 999.5
    return "revoked", "family_expired", lambda: _rotate(store, p["refresh_token"]), p["refresh_token"]


def _scenario_family_expired_tombstone(store, clock):
    p = _pair(store)
    clock.now += 990
    assert _rotate(store, p["refresh_token"])
    clock.now += 9.5
    return "revoked", "family_expired", lambda: _rotate(store, p["refresh_token"]), p["refresh_token"]


def _scenario_no_user(store, clock):
    p = _pair(store, user=None)
    return "revoked", "no_user", lambda: _rotate(store, p["refresh_token"]), p["refresh_token"]


def _scenario_no_user_tombstone(store, clock):
    p = _pair(store)
    assert _rotate(store, p["refresh_token"])
    h = _hash(p["refresh_token"])
    row = json.loads(store._store.get(NS_OAUTH_REFRESH, h))
    row.pop("user", None)
    store._store.set(NS_OAUTH_REFRESH, h, json.dumps(row))
    store._require_user = True
    return "revoked", "no_user", lambda: _rotate(store, p["refresh_token"]), p["refresh_token"]


SCENARIOS = {
    "unknown": (_scenario_unknown, {}),
    "expired": (_scenario_expired, {}),
    "client_mismatch": (_scenario_client_mismatch, {}),
    "reuse": (_scenario_reuse, {}),
    "reuse_window_zero": (_scenario_reuse, {"window": 0}),
    "retired_sibling_presented": (_scenario_retired_sibling_presented, {}),
    "second_sibling_after_window": (_scenario_second_sibling, {}),
    "retired_sibling_expired": (_scenario_retired_sibling_expired, {}),
    "cap_exceeded": (_scenario_cap_exceeded, {}),
    "family_cap": (_scenario_family_cap, {"session": 1000}),
    "family_expired_live_row": (_scenario_family_expired_live_row, {"session": 1000}),
    "family_expired_tombstone": (_scenario_family_expired_tombstone, {"session": 1000}),
    "no_user": (_scenario_no_user, {"require_user": True}),
    "no_user_tombstone": (_scenario_no_user_tombstone, {}),
}


@pytest.mark.parametrize("name", sorted(SCENARIOS))
def test_refusal_logs_exactly_one_reason_line(name, tmp_path, clock, caplog):
    build, kw = SCENARIOS[name]
    store = _store(tmp_path, **kw)
    kind, code, act, _token = build(store, clock)
    caplog.clear()
    caplog.set_level(logging.DEBUG)
    assert act() is None
    _one(caplog, kind, code, "other-cl" if name == "client_mismatch" else PREFIX)
    warned = [
        r.getMessage()
        for r in caplog.records
        if r.name == "agent_sdk.auth.oauth_tokens" and r.levelno >= logging.WARNING
    ]
    assert warned == [_reason_lines(caplog)[0][1]]


def test_every_reason_code_is_covered(tmp_path_factory, monkeypatch, caplog):
    exercised = set()
    caplog.set_level(logging.DEBUG)
    for name, (build, kw) in SCENARIOS.items():
        store = _store(tmp_path_factory.mktemp(name), **kw)
        kind, code, act, _token = build(store, Clock(monkeypatch))
        caplog.clear()
        assert act() is None
        (_, msg), = _reason_lines(caplog)
        logged = LINE.match(msg).group(1)
        assert logged == code, name
        exercised.add(logged)
        store._store.close()
    assert exercised == set(REFRESH_REASON_CODES)


def test_grace_grant_logs_one_info_line(tmp_path, clock, caplog):
    store = _store(tmp_path)
    p = _pair(store)
    assert _rotate(store, p["refresh_token"])
    clock.now += 1
    caplog.clear()
    caplog.set_level(logging.DEBUG)
    assert _rotate(store, p["refresh_token"])
    grace = [r for r in caplog.records if "reuse in grace window" in r.getMessage()]
    assert len(grace) == 1
    assert grace[0].levelno == logging.INFO
    assert grace[0].getMessage() == f"oauth refresh reuse in grace window client_id={PREFIX}..."
    assert _reason_lines(caplog) == []


def test_successful_first_rotation_logs_no_reason_line(tmp_path, clock, caplog):
    store = _store(tmp_path)
    p = _pair(store)
    caplog.set_level(logging.DEBUG)
    assert _rotate(store, p["refresh_token"])
    assert _reason_lines(caplog) == []


@pytest.mark.parametrize("name", sorted(SCENARIOS))
def test_no_token_material_in_any_log(name, tmp_path, clock, caplog):
    build, kw = SCENARIOS[name]
    store = _store(tmp_path, **kw)
    kind, code, act, token = build(store, clock)
    material = _material(store, token)
    assert len(material) >= (2 if name == "unknown" else 3)
    caplog.set_level(logging.DEBUG)
    assert act() is None
    assert caplog.records
    for secret in material:
        assert secret not in caplog.text
    assert CID not in caplog.text


def test_client_id_is_sanitised_in_every_refusal_line(tmp_path, clock, caplog):
    store = _store(tmp_path)
    p = _pair(store)
    caplog.set_level(logging.DEBUG)
    evil = "a\nb \x1b[3\u2028\u2029" + "x" * 20
    assert _rotate(store, "no-such-token", evil) is None
    assert _rotate(store, p["refresh_token"], evil) is None
    assert _rotate(store, _pair(store)["refresh_token"], CID) is not None
    assert len(caplog.records) >= 2
    for rec in caplog.records:
        msg = rec.getMessage()
        assert "\n" not in msg and "\x1b" not in msg
        assert "\u2028" not in msg and "\u2029" not in msg
    assert len(_reason_lines(caplog)) == 2


def test_no_token_material_with_known_tokens(tmp_path, clock, caplog):
    store = _store(tmp_path)
    p = _pair(store)
    a = _rotate(store, p["refresh_token"])
    assert a
    clock.now += 31
    caplog.set_level(logging.DEBUG)
    assert _rotate(store, p["refresh_token"]) is None
    logged = "\n".join(r.getMessage() for r in caplog.records)
    for secret in (
        p["refresh_token"],
        p["access_token"],
        a["refresh_token"],
        a["access_token"],
        _hash(p["refresh_token"]),
        hashlib.sha256(p["refresh_token"].encode()).hexdigest(),
    ):
        assert secret not in logged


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


async def test_route_refused_refresh_logs_reason_and_body_is_unchanged(app_client, caplog):
    store = app_client.app.state.oauth
    cid = store.register_client(["https://x.example/cb"])["client_id"]
    caplog.set_level(logging.DEBUG)
    r = await app_client.post(
        "/oauth/token",
        content=urlencode(
            {"grant_type": "refresh_token", "client_id": cid, "refresh_token": "bogus-token"}
        ),
        headers=FORM,
    )
    assert r.status_code == 400
    assert r.json() == {
        "error": "invalid_grant",
        "error_description": "token is invalid, expired, or rotated",
    }
    assert "unknown" not in r.text
    lines = [m for _, m in _reason_lines(caplog)]
    assert lines == [f"oauth refresh refused reason=unknown revoked=no client_id={cid[:8]}..."]
    assert "bogus-token" not in caplog.text


def test_failed_revoke_never_logs_revoked_yes(tmp_path, clock, caplog, monkeypatch):
    store = _store(tmp_path)
    p = _pair(store)
    assert _rotate(store, p["refresh_token"])
    clock.now += 31

    def _boom(family_id):
        raise RuntimeError("store down")

    monkeypatch.setattr(store, "revoke_family", _boom)
    caplog.set_level(logging.DEBUG)
    with pytest.raises(RuntimeError):
        _rotate(store, p["refresh_token"])
    assert not any("revoked=yes" in m for _, m in _reason_lines(caplog))
