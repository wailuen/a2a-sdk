"""GH-283: access token lifetime is a setting (AGENT_SDK_OAUTH_ACCESS_TTL_SECONDS)."""

from __future__ import annotations

import gc
from urllib.parse import parse_qs, urlencode, urlparse

import httpx
import pytest
from pydantic import ValidationError

from agent_sdk import BaseAgentSettings
from agent_sdk.auth import oauth_tokens
from agent_sdk.auth.oauth_tokens import ACCESS_TTL_SECONDS, OAuthTokenStore
from agent_sdk.credentials.encrypted_sqlite import EncryptedSqliteStore
from agent_sdk.example.agent import make_agent
from agent_sdk.testing import FakeModelClient
from tests.test_gh152_idp_authorize_flow import pkce

ISSUER = "https://a.example"
CB = "https://x.example/cb"
FORM = {"content-type": "application/x-www-form-urlencoded"}
T0 = 1_800_000_000.0


@pytest.fixture
def clock(monkeypatch):
    box = {"now": T0}
    monkeypatch.setattr(oauth_tokens, "_now", lambda: box["now"])
    return box


def _store(tmp_path, **kw):
    cred = EncryptedSqliteStore(tmp_path / "c.db", "k" * 32)
    return OAuthTokenStore(cred, issuer=ISSUER, canonical_resource=f"{ISSUER}/mcp", **kw)


def _pair(store, user=None):
    return store.mint_token_pair(
        client_id="c1", scope="mcp", audience=store.canonical_resource, user=user
    )


def test_default_ttl_is_3600(tmp_path, clock):
    assert ACCESS_TTL_SECONDS == 3600
    assert _pair(_store(tmp_path))["expires_in"] == 3600
    assert BaseAgentSettings(DEV_MODE=True, AGENT_NAME="t").oauth_access_ttl_seconds == 3600


def test_custom_ttl_applies_and_verify_expires(tmp_path, clock):
    store = _store(tmp_path, access_ttl_seconds=600)
    p = _pair(store)
    assert p["expires_in"] == 600
    clock["now"] = T0 + 599
    assert store.verify(p["access_token"]) is not None
    clock["now"] = T0 + 601
    assert store.verify(p["access_token"]) is None


def test_sibling_pairs_use_same_ttl(tmp_path, clock):
    store = _store(tmp_path, access_ttl_seconds=600)
    first = _pair(store)
    a = store.rotate_refresh(first["refresh_token"], client_id="c1")
    clock["now"] = T0 + 1
    b = store.rotate_refresh(first["refresh_token"], client_id="c1")
    assert a is not None and b is not None
    assert a["expires_in"] == 600
    assert b["expires_in"] == 600


def test_ttl_clamped_to_family_time_left(tmp_path, clock):
    store = _store(tmp_path, access_ttl_seconds=3600, session_ttl_seconds=1800, require_user=True)
    p = _pair(store, user="t:u")
    assert p["expires_in"] == 1800
    clock["now"] = T0 + 1000
    q = store.rotate_refresh(p["refresh_token"], client_id="c1")
    assert q is not None and q["expires_in"] == 800


def test_under_one_second_of_family_left_is_refused(tmp_path, clock):
    store = _store(tmp_path, access_ttl_seconds=600, session_ttl_seconds=1800, require_user=True)
    p = _pair(store, user="t:u")
    clock["now"] = T0 + 1799.5
    assert store.rotate_refresh(p["refresh_token"], client_id="c1") is None
    assert store.verify(p["access_token"]) is None
    with pytest.raises(ValueError):
        store.mint_token_pair(
            client_id="c1",
            scope="mcp",
            audience=store.canonical_resource,
            user="t:u",
            family_id="f",
            family_expires_at=clock["now"] + 0.5,
        )


def test_exactly_one_second_left_is_accepted(tmp_path, clock):
    store = _store(tmp_path, access_ttl_seconds=600, session_ttl_seconds=1800, require_user=True)
    p = _pair(store, user="t:u")
    clock["now"] = T0 + 1799.0
    q = store.rotate_refresh(p["refresh_token"], client_id="c1")
    assert q is not None and q["expires_in"] == 1


@pytest.mark.parametrize("bad", [0, -5])
def test_constructor_rejects_ttl_below_one(tmp_path, bad):
    with pytest.raises(ValueError):
        _store(tmp_path, access_ttl_seconds=bad)


def test_clock_advancing_between_check_and_mint_never_raises(tmp_path, monkeypatch):
    store = _store(tmp_path, access_ttl_seconds=600, session_ttl_seconds=1800, require_user=True)
    box = {"now": T0}
    monkeypatch.setattr(oauth_tokens, "_now", lambda: box["now"])
    p = _pair(store, user="t:u")

    def tick():
        box["now"] += 0.01
        return box["now"]

    box["now"] = T0 + 1800 - 1.015
    monkeypatch.setattr(oauth_tokens, "_now", tick)
    q = store.rotate_refresh(p["refresh_token"], client_id="c1")
    assert q is not None and q["expires_in"] >= 1


def test_setting_bounds():
    for bad in (599, 86401):
        with pytest.raises(ValidationError):
            BaseAgentSettings(DEV_MODE=True, AGENT_NAME="t", AGENT_SDK_OAUTH_ACCESS_TTL_SECONDS=bad)
    for ok in (600, 86400):
        s = BaseAgentSettings(DEV_MODE=True, AGENT_NAME="t", AGENT_SDK_OAUTH_ACCESS_TTL_SECONDS=ok)
        assert s.oauth_access_ttl_seconds == ok


@pytest.mark.parametrize("idp", [False, True])
def test_build_app_passes_setting(tmp_path, monkeypatch, idp):
    kw = {}
    if idp:
        kw = dict(
            AGENT_SDK_OAUTH_IDP="oidc",
            AGENT_SDK_OAUTH_IDP_ISSUER="https://login.microsoftonline.com/11111111-2222-3333-4444-555555555555/v2.0",
            AGENT_SDK_OAUTH_IDP_CLIENT_ID="cid",
            AGENT_SDK_OAUTH_IDP_ALLOW_ALL_ISSUER_USERS=True,
        )
    s = BaseAgentSettings(
        DEV_MODE=True,
        DATA_DIR=str(tmp_path / "d"),
        AGENT_NAME="t",
        AGENT_SDK_OAUTH_ACCESS_TTL_SECONDS=600,
        **kw,
    )
    app = make_agent(s, model_client=FakeModelClient()).build_app()
    assert app.state.oauth._access_ttl == 600
    app.state.credential_store.close()
    gc.collect()


@pytest.fixture
async def client600(tmp_path):
    s = BaseAgentSettings(
        DEV_MODE=True,
        DATA_DIR=str(tmp_path / "data"),
        AGENT_NAME="t",
        AGENT_SDK_OAUTH_ACCESS_TTL_SECONDS=600,
    )
    app = make_agent(s, model_client=FakeModelClient()).build_app()
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as c:
            c.app = app  # type: ignore[attr-defined]
            yield c
    app.state.credential_store.close()
    gc.collect()


async def test_route_both_grants_report_600(client600):
    c = client600
    cid = (await c.post("/oauth/register", json={"redirect_uris": [CB], "client_name": "C"})).json()[
        "client_id"
    ]
    verifier, challenge = pkce()
    _, key = c.app.state.auth.api_keys.mint("adm", admin=True)
    r = await c.post(
        "/oauth/authorize",
        content=urlencode(
            {
                "client_id": cid,
                "redirect_uri": CB,
                "response_type": "code",
                "code_challenge": challenge,
                "code_challenge_method": "S256",
                "state": "st",
                "api_key": key,
            }
        ),
        headers=FORM,
    )
    code = parse_qs(urlparse(r.headers["location"]).query)["code"][0]
    t = await c.post(
        "/oauth/token",
        content=urlencode(
            {
                "grant_type": "authorization_code",
                "code": code,
                "client_id": cid,
                "redirect_uri": CB,
                "code_verifier": verifier,
            }
        ),
        headers=FORM,
    )
    assert t.status_code == 200 and t.json()["expires_in"] == 600
    r2 = await c.post(
        "/oauth/token",
        content=urlencode(
            {
                "grant_type": "refresh_token",
                "client_id": cid,
                "refresh_token": t.json()["refresh_token"],
            }
        ),
        headers=FORM,
    )
    assert r2.status_code == 200 and r2.json()["expires_in"] == 600


async def _tokens(c):
    cid = (await c.post("/oauth/register", json={"redirect_uris": [CB], "client_name": "C"})).json()[
        "client_id"
    ]
    verifier, challenge = pkce()
    _, key = c.app.state.auth.api_keys.mint("adm", admin=True)
    r = await c.post(
        "/oauth/authorize",
        content=urlencode(
            {
                "client_id": cid,
                "redirect_uri": CB,
                "response_type": "code",
                "code_challenge": challenge,
                "code_challenge_method": "S256",
                "state": "st",
                "api_key": key,
            }
        ),
        headers=FORM,
    )
    code = parse_qs(urlparse(r.headers["location"]).query)["code"][0]
    t = await c.post(
        "/oauth/token",
        content=urlencode(
            {
                "grant_type": "authorization_code",
                "code": code,
                "client_id": cid,
                "redirect_uri": CB,
                "code_verifier": verifier,
            }
        ),
        headers=FORM,
    )
    return cid, t.json()


async def test_route_access_token_rejected_after_600s(client600, monkeypatch):
    c = client600
    box = {"now": T0}
    monkeypatch.setattr(oauth_tokens, "_now", lambda: box["now"])
    _, tok = await _tokens(c)
    h = {"Authorization": f"Bearer {tok['access_token']}"}
    assert (await c.get("/v1/tasks", headers=h)).status_code != 401
    box["now"] = T0 + 601
    assert (await c.get("/v1/tasks", headers=h)).status_code == 401


async def _refresh(c, cid, token):
    return await c.post(
        "/oauth/token",
        content=urlencode(
            {"grant_type": "refresh_token", "client_id": cid, "refresh_token": token}
        ),
        headers=FORM,
    )


async def _near_cap_pair(c, monkeypatch, *, armed_start):
    box = {"now": T0, "armed": False}

    def clock():
        if box["armed"]:
            box["now"] += 0.01
        return box["now"]

    monkeypatch.setattr(oauth_tokens, "_now", clock)
    cid, _ = await _tokens(c)
    store = c.app.state.oauth
    cap = T0 + 1800
    pair = store.mint_token_pair(
        client_id=cid,
        scope="mcp",
        audience=store.canonical_resource,
        user="t:u",
        family_expires_at=cap,
    )
    box["now"] = cap - armed_start
    box["armed"] = True
    return cid, store, pair


async def test_route_clock_race_is_200_not_500(client600, monkeypatch):
    cid, _, pair = await _near_cap_pair(client600, monkeypatch, armed_start=1.015)
    r = await _refresh(client600, cid, pair["refresh_token"])
    assert r.status_code == 200 and r.json()["expires_in"] >= 1
