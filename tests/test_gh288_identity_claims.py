"""GH-288: Identity carries the IdP roles/groups verified at sign-in."""

from __future__ import annotations

import dataclasses
import gc
import json
import logging
from urllib.parse import parse_qs, urlencode, urlparse

import httpx
import pytest

from agent_sdk.auth import oauth_tokens
from agent_sdk.auth.identity import Identity
from agent_sdk.auth.oauth_tokens import OAuthTokenStore
from agent_sdk.credentials.encrypted_sqlite import EncryptedSqliteStore
from agent_sdk.credentials.store import NS_OAUTH_IDP, NS_OAUTH_REFRESH
from agent_sdk.example.agent import make_agent
from agent_sdk.testing import FakeModelClient
from tests.test_gh152_idp_authorize_flow import (  # noqa: F401  (fixtures)
    CB,
    FORM,
    FakeIdp,
    _consent_body,
    _token,
    callback,
    cookie_value,
    ic,
    idp,
    idp_app,
    idp_settings,
    start,
    ticket_of,
)
from tests.test_gh152_oidc_rp import Idp, _claims, _rp, _tok

ROLE_M = "ROLE-MARKER-7f3a"
GROUP_M = "GROUP-MARKER-9c1e"
ISSUER = "https://a.example"
T0 = 1_800_000_000.0


async def _signin(c, idp, claims):
    cid, verifier, q, cookie = await start(c, idp)
    page = await callback(c, idp, q, cookie, claims=claims)
    assert page.status_code == 200, page.text
    r = await c.post(
        "/oauth/idp/consent",
        content=_consent_body(ticket_of(page)),
        headers={**FORM, "Cookie": f"{cookie.name}={cookie}"},
    )
    code = parse_qs(urlparse(r.headers["location"]).query)["code"][0]
    tok = await _token(c, cid, verifier, code)
    assert tok.status_code == 200, tok.text
    return cid, tok.json()


async def _refresh(c, cid, refresh):
    return await c.post(
        "/oauth/token",
        content=urlencode({"grant_type": "refresh_token", "refresh_token": refresh, "client_id": cid}),
        headers=FORM,
    )


# 1, 2
async def test_claims_flow_to_verify_refresh_and_grace_sibling(ic, idp):
    cid, tok = await _signin(ic, idp, {"roles": ["Portfolio.Read"], "groups": ["g1"]})
    oauth = ic.app.state.oauth
    ident = oauth.verify(tok["access_token"])
    assert ident.roles == frozenset({"Portfolio.Read"})
    assert ident.groups == frozenset({"g1"})
    r1 = await _refresh(ic, cid, tok["refresh_token"])
    assert r1.status_code == 200
    assert oauth.verify(r1.json()["access_token"]).roles == frozenset({"Portfolio.Read"})
    r2 = await _refresh(ic, cid, tok["refresh_token"])  # grace-window sibling
    assert r2.status_code == 200
    sib = oauth.verify(r2.json()["access_token"])
    assert sib.roles == frozenset({"Portfolio.Read"}) and sib.groups == frozenset({"g1"})
    r3 = await _refresh(ic, cid, r1.json()["refresh_token"])
    assert oauth.verify(r3.json()["access_token"]).groups == frozenset({"g1"})


async def test_new_signin_family_has_new_values_old_family_keeps_its_own(ic, idp):
    """The family minted by the new sign-in carries the new values; the earlier family keeps its own."""
    _, a = await _signin(ic, idp, {"roles": ["A"]})
    _, b = await _signin(ic, idp, {"roles": ["B"]})
    oauth = ic.app.state.oauth
    assert oauth.verify(a["access_token"]).roles == frozenset({"A"})
    assert oauth.verify(b["access_token"]).roles == frozenset({"B"})


# 3, 4, 5 (relying party level)
async def _result(claims, **cfg):
    rp = _rp(Idp(), **cfg)
    return await rp.validate_id_token_claims(_tok(_claims(**claims)), "n-1")


async def test_groups_overage_is_unknown():
    r = await _result({"groups": ["g1"], "_claim_names": {"groups": "src1"}})
    assert r.groups is None
    r = await _result({"groups": ["g1"], "hasgroups": True})
    assert r.groups is None


async def test_absent_none_and_empty_is_empty_set():
    r = await _result({})
    assert r.roles is None and r.groups is None
    r = await _result({"roles": [], "groups": []})
    assert r.roles == frozenset() and r.groups == frozenset()


async def test_non_list_and_non_str_and_caps():
    r = await _result({"roles": "Admin", "groups": {"a": 1}})
    assert r.roles is None and r.groups is None
    r = await _result({"roles": ["a", 1, None, {"x": 1}, "b"]})
    assert r.roles == frozenset({"a", "b"})
    assert (await _result({"roles": [f"r{i}" for i in range(257)]})).roles is None
    assert (await _result({"roles": [f"r{i}" for i in range(256)]})).roles is not None
    long = "x" * 300
    r = await _result({"roles": [long, "ok"]})
    assert r.roles == frozenset({"ok"})
    assert "x" * 256 not in r.roles and long not in r.roles
    assert (await _result({"roles": ["y" * 256]})).roles == frozenset({"y" * 256})


def test_claim_set_serialized_size_cap_fails_closed():
    from agent_sdk.auth.identity import CLAIM_MAX_SERIALIZED, claim_set, stored_claim_set

    wide = [f"{i:04d}" + "x" * 200 for i in range(100)]
    assert len(json.dumps(wide)) > CLAIM_MAX_SERIALIZED
    assert claim_set(wide) is None
    assert stored_claim_set(wide) is None
    wide_unicode = [f"{i}" + "\u00e9" * 250 for i in range(6)]  # 6 bytes each once escaped
    assert claim_set(wide_unicode) is None
    ok = [f"{i:04d}" + "x" * 200 for i in range(30)]
    assert len(json.dumps(sorted(ok))) <= CLAIM_MAX_SERIALIZED
    assert claim_set(ok) == frozenset(ok)
    assert stored_claim_set(ok) == frozenset(ok)


def test_largest_allowed_claims_fit_smallest_backend_row(tmp_path, clock):
    store = _store(tmp_path)
    ascii_max = frozenset(f"{i:03d}" + "x" * 252 for i in range(31))
    uni_max = frozenset(f"{i}" + "\u00e9" * 250 for i in range(4))
    for big in (ascii_max, uni_max):
        p = _mint(store, roles=big, groups=big)
        raw = store._store.get(NS_OAUTH_REFRESH, oauth_tokens._hash(p["refresh_token"]))
        row = json.loads(raw)
        assert row["roles"] and row["groups"]
        # base64 of the encrypted value is at most 4/3 of the plaintext plus a small header;
        # Azure Table string properties cap at ~32K chars.
        assert len(raw) * 4 // 3 + 128 < 32_000


def test_oversize_claims_are_stored_as_unknown(tmp_path, clock):
    store = _store(tmp_path)
    huge = frozenset(f"{i:04d}" + "x" * 250 for i in range(200))
    p = _mint(store, roles=huge, groups=frozenset({"g"}))
    row = json.loads(store._store.get(NS_OAUTH_REFRESH, oauth_tokens._hash(p["refresh_token"])))
    assert "roles" not in row and row["groups"] == ["g"]
    i = store.verify(p["access_token"])
    assert i.roles is None and i.groups == frozenset({"g"})


# 9, 12
async def test_required_role_checks_unchanged_for_big_and_dirty_lists():
    big = [f"r{i}" for i in range(299)] + ["Agent.User"]
    r = await _result({"roles": big}, required_role="Agent.User")
    assert r.roles is None
    r = await _result({"roles": [1, None, "Agent.User", "z" * 300]}, required_role="Agent.User")
    assert r.roles == frozenset({"Agent.User"})
    r = await _result({"groups": [1, "G"] + [f"g{i}" for i in range(300)]}, required_group="G")
    assert r.groups is None


async def test_denied_signin_stores_nothing_and_subset_on_pass():
    from agent_sdk.auth.oidc import IdpDenied

    rp = _rp(Idp(), required_role="Agent.User")
    with pytest.raises(IdpDenied):
        await rp.validate_id_token_claims(_tok(_claims(roles=["Other"])), "n-1")
    raw = ["Agent.User", "x", 5]
    r = await rp.validate_id_token_claims(_tok(_claims(roles=raw)), "n-1")
    assert r.roles == frozenset({"Agent.User", "x"})
    assert r.roles <= {v for v in raw if isinstance(v, str)}


# 6
def test_other_identities_have_none(tmp_path):
    from agent_sdk.auth.api_keys import ApiKeyStore  # noqa: F401

    i = Identity("api_key", "k1", False, "lbl")
    assert i.roles is None and i.groups is None
    # No code path builds kind="bootstrap" (only a bootstrap token header that
    # mints an api_key); the default pins None for anything that ever does.
    b = Identity("bootstrap", "b")
    assert b.roles is None and b.groups is None
    app = make_agent(
        idp_settings(tmp_path, AGENT_SDK_OAUTH_IDP_ALLOW_ALL_ISSUER_USERS=True),
        model_client=FakeModelClient(),
    ).build_app()
    try:
        keys = app.state.auth.api_keys
        _, tok = keys.mint("svc", service=True)
        got = keys.verify(tok)
        assert got is not None and got.roles is None and got.groups is None
        _, tok2 = keys.mint("adm", admin=True)
        got2 = keys.verify(tok2)
        assert got2 is not None and got2.roles is None and got2.groups is None
    finally:
        app.state.credential_store.close()
        gc.collect()


# 10
def test_positional_compat_and_frozen():
    i = Identity("oauth", "c", False, "l", "u", True)
    assert i.roles is None and i.groups is None
    with pytest.raises(dataclasses.FrozenInstanceError):
        i.roles = frozenset()  # type: ignore[misc]


# 8 (repr)
def test_identity_repr_never_shows_values():
    i = Identity("oauth", "c", roles=frozenset({ROLE_M}), groups=frozenset({GROUP_M}))
    for text in (repr(i), str(i), f"{i}", f"{i!r}"):
        assert ROLE_M not in text and GROUP_M not in text


# store-level helpers
@pytest.fixture
def clock(monkeypatch):
    box = {"now": T0}
    monkeypatch.setattr(oauth_tokens, "_now", lambda: box["now"])
    return box


def _store(tmp_path):
    cred = EncryptedSqliteStore(tmp_path / "c.db", "k" * 32)
    return OAuthTokenStore(cred, issuer=ISSUER, canonical_resource=f"{ISSUER}/mcp")


def _mint(store, **kw):
    return store.mint_token_pair(client_id="c1", scope="mcp", audience=store.canonical_resource, user="u", **kw)


# 7
def test_legacy_record_loads_none(tmp_path, clock):
    store = _store(tmp_path)
    p = _mint(store)
    i = store.verify(p["access_token"])
    assert i is not None and i.roles is None and i.groups is None
    nxt = store.rotate_refresh(p["refresh_token"], client_id="c1")
    assert store.verify(nxt["access_token"]).roles is None


MALFORMED = {
    "str": "Admin",
    "dict": {"a": 1},
    "int_entry": ["a", 1],
    "257": [f"r{i}" for i in range(257)],
    "long": ["x" * 300],
}


@pytest.mark.parametrize("field", ["roles", "groups"])
@pytest.mark.parametrize("shape", sorted(MALFORMED))
def test_malformed_stored_field_is_none_and_outcome_unchanged(tmp_path, clock, field, shape):
    bad = MALFORMED[shape]
    # access row (in-memory)
    store = _store(tmp_path)
    p = _mint(store, roles=frozenset({"ok"}), groups=frozenset({"ok"}))
    rec = store._access[oauth_tokens._hash(p["access_token"])]
    setattr(rec, field, bad)
    got = store.verify(p["access_token"])
    assert got is not None and getattr(got, field) is None
    # refresh row (JSON)
    h = oauth_tokens._hash(p["refresh_token"])
    row = json.loads(store._store.get(NS_OAUTH_REFRESH, h))
    row[field] = bad
    store._store.set(NS_OAUTH_REFRESH, h, json.dumps(row))
    nxt = store.rotate_refresh(p["refresh_token"], client_id="c1")
    assert nxt is not None  # same as a legacy row
    ident = store.verify(nxt["access_token"])
    assert ident is not None and getattr(ident, field) is None


@pytest.mark.parametrize("field", ["roles", "groups"])
@pytest.mark.parametrize("shape", sorted(MALFORMED))
async def test_malformed_refresh_row_through_refresh_grant_matches_legacy(
    ic, idp, field, shape
):
    cid, tok = await _signin(ic, idp, {"roles": ["a"], "groups": ["g"]})
    oauth = ic.app.state.oauth
    legacy_cid, legacy = await _signin(ic, idp, {})
    h = oauth_tokens._hash(tok["refresh_token"])
    row = json.loads(oauth._store.get(NS_OAUTH_REFRESH, h))
    row[field] = MALFORMED[shape]
    oauth._store.set(NS_OAUTH_REFRESH, h, json.dumps(row))
    bad = await _refresh(ic, cid, tok["refresh_token"])
    ref = await _refresh(ic, legacy_cid, legacy["refresh_token"])
    assert bad.status_code == ref.status_code == 200
    assert getattr(oauth.verify(bad.json()["access_token"]), field) is None

    # grace-window sibling minted from a tombstone whose stored claim is malformed
    tomb = json.loads(oauth._store.get(NS_OAUTH_REFRESH, h))
    assert tomb["rotated"] is True
    tomb[field] = MALFORMED[shape]
    oauth._store.set(NS_OAUTH_REFRESH, h, json.dumps(tomb))
    sib = await _refresh(ic, cid, tok["refresh_token"])
    assert sib.status_code == 200
    assert getattr(oauth.verify(sib.json()["access_token"]), field) is None


def test_well_formed_stored_field_loads(tmp_path, clock):
    store = _store(tmp_path)
    p = _mint(store, roles=frozenset({"a"}), groups=frozenset())
    row = json.loads(store._store.get(NS_OAUTH_REFRESH, oauth_tokens._hash(p["refresh_token"])))
    assert row["roles"] == ["a"] and row["groups"] == []
    nxt = store.rotate_refresh(p["refresh_token"], client_id="c1")
    i = store.verify(nxt["access_token"])
    assert i.roles == frozenset({"a"}) and i.groups == frozenset()


# 8 (redaction)
class _Capture(logging.Handler):
    def __init__(self):
        super().__init__(logging.DEBUG)
        self.records: list[logging.LogRecord] = []

    def emit(self, record):
        self.records.append(record)

    def text(self) -> str:
        out = []
        for r in self.records:
            out.append(r.getMessage())
            out.append(repr(r.args))
            out.append(self.format(r))
        return "\n".join(out)


@pytest.fixture
def agent_logs():
    lg = logging.getLogger("agent_sdk")
    h = _Capture()
    old = lg.level
    lg.setLevel(logging.DEBUG)
    lg.addHandler(h)
    yield h
    lg.removeHandler(h)
    lg.setLevel(old)


async def test_markers_never_logged_or_echoed(ic, idp, agent_logs):
    claims = {"roles": [ROLE_M], "groups": [GROUP_M]}
    bodies: list[str] = []
    cid, verifier, q, cookie = await start(ic, idp)
    before = len(agent_logs.records)
    page = await callback(ic, idp, q, cookie, claims=claims)
    bodies.append(page.text)
    r = await ic.post(
        "/oauth/idp/consent",
        content=_consent_body(ticket_of(page)),
        headers={**FORM, "Cookie": f"{cookie.name}={cookie}"},
    )
    bodies.append(r.text)
    code = parse_qs(urlparse(r.headers["location"]).query)["code"][0]
    assert len(agent_logs.records) > before, "IdP callback and consent logged nothing"
    before = len(agent_logs.records)
    tok = await _token(ic, cid, verifier, code)
    bodies.append(tok.text)
    assert len(agent_logs.records) > before, "code exchange logged nothing"
    n = len(agent_logs.records)
    rr = await _refresh(ic, cid, tok.json()["refresh_token"])
    bodies.append(rr.text)
    assert len(agent_logs.records) > n, "refresh grant logged nothing"
    ident = ic.app.state.oauth.verify(rr.json()["access_token"])
    assert ident.roles == frozenset({ROLE_M})
    bodies += [repr(ident), str(ident)]
    # verify() itself logs nothing; a protected route using the token is the
    # only place its Identity reaches a request path.
    pr = await ic.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": "ping"},
        headers={
            "Authorization": f"Bearer {rr.json()['access_token']}",
            "MCP-Protocol-Version": "2025-06-18",
        },
    )
    bodies.append(pr.text)
    assert ROLE_M not in agent_logs.text() and GROUP_M not in agent_logs.text()
    for b in bodies:
        assert ROLE_M not in b and GROUP_M not in b


async def test_denied_signin_logs_without_markers(tmp_path, idp, agent_logs):
    app = make_agent(
        idp_settings(tmp_path, AGENT_SDK_OAUTH_IDP_REQUIRED_ROLE="Agent.User"),
        model_client=FakeModelClient(),
    ).build_app()
    app.state.idp_rp._transport = httpx.MockTransport(idp.handler)
    app.state.credential_store.set(NS_OAUTH_IDP, "client_secret", "s")
    try:
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
                _, _, q, cookie = await start(c, idp)
                before = len(agent_logs.records)
                r = await callback(c, idp, q, cookie, claims={"roles": [ROLE_M], "groups": [GROUP_M]})
                assert r.status_code == 302
                assert parse_qs(urlparse(r.headers["location"]).query)["error"] == ["access_denied"]
                assert ROLE_M not in r.text and ROLE_M not in r.headers["location"]
                assert GROUP_M not in r.text and GROUP_M not in r.headers["location"]
                assert any(
                    "oauth idp sign-in denied" in rec.getMessage()
                    for rec in agent_logs.records[before:]
                )
                assert ROLE_M not in agent_logs.text() and GROUP_M not in agent_logs.text()
                assert app.state.idp_flows._tickets == {}
                assert app.state.oauth._codes == {}
                assert app.state.oauth._access == {}
                assert app.state.credential_store.list_items(NS_OAUTH_REFRESH) == {}
    finally:
        app.state.credential_store.close()
        gc.collect()


async def test_passing_signin_twin_holds_one_consent_ticket(ic, idp):
    _, _, q, cookie = await start(ic, idp)
    page = await callback(ic, idp, q, cookie, claims={"roles": [ROLE_M]})
    assert page.status_code == 200
    assert len(ic.app.state.idp_flows._tickets) == 1
    assert ic.app.state.oauth._codes == {}
    assert ic.app.state.oauth._access == {}


# no IdP
def test_no_idp_identities_have_none(tmp_path, clock):
    store = _store(tmp_path)
    i = store.verify(_mint(store)["access_token"])
    assert i.roles is None and i.groups is None


async def test_reuse_outside_grace_revokes_family_for_old_and_successor_tokens(tmp_path, clock):
    app = make_agent(
        idp_settings(tmp_path, AGENT_SDK_OAUTH_IDP_ALLOW_ALL_ISSUER_USERS=True),
        model_client=FakeModelClient(),
    ).build_app()
    oauth = app.state.oauth
    aud = oauth.canonical_resource
    try:
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
                async def status(tok):
                    r = await c.post(
                        "/mcp",
                        json={"jsonrpc": "2.0", "id": 1, "method": "ping"},
                        headers={"Authorization": f"Bearer {tok}", "MCP-Protocol-Version": "2025-06-18"},
                    )
                    return r.status_code

                for kw in (
                    {"roles": frozenset({"r"}), "groups": frozenset({"g"})},
                    {},
                ):
                    old = oauth.mint_token_pair(client_id="c1", scope="mcp", audience=aud, user="u", **kw)
                    nxt = oauth.rotate_refresh(old["refresh_token"], client_id="c1")
                    assert nxt is not None
                    assert await status(old["access_token"]) == 200  # rotated-out, valid to expiry
                    assert await status(nxt["access_token"]) == 200
                    clock["now"] += oauth._refresh_reuse_window + 5
                    replay = await c.post(
                        "/oauth/token",
                        content=urlencode(
                            {"grant_type": "refresh_token", "refresh_token": old["refresh_token"], "client_id": "c1"}
                        ),
                        headers=FORM,
                    )
                    assert replay.status_code == 400
                    assert await status(old["access_token"]) == 401
                    assert await status(nxt["access_token"]) == 401
    finally:
        app.state.credential_store.close()
        gc.collect()


# 11 (through build_app over ASGI)
async def test_protected_route_outcomes_unchanged(tmp_path):
    app = make_agent(
        idp_settings(tmp_path, AGENT_SDK_OAUTH_IDP_ALLOW_ALL_ISSUER_USERS=True),
        model_client=FakeModelClient(),
    ).build_app()
    oauth = app.state.oauth
    aud = oauth.canonical_resource
    try:
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
                async def status(tok):
                    r = await c.post(
                        "/mcp",
                        json={"jsonrpc": "2.0", "id": 1, "method": "ping"},
                        headers={"Authorization": f"Bearer {tok}", "MCP-Protocol-Version": "2025-06-18"},
                    )
                    return r.status_code

                def pair(**kw):
                    return oauth.mint_token_pair(
                        client_id="c1", scope="mcp", audience=aud, user="u",
                        roles=frozenset({"r"}), groups=frozenset({"g"}), **kw,
                    )

                good = pair()
                assert await status(good["access_token"]) == 200
                legacy = oauth.mint_token_pair(client_id="c1", scope="mcp", audience=aud, user="u")
                assert await status(legacy["access_token"]) == 200
                revoked = pair()
                oauth.revoke_family(
                    oauth._access[oauth_tokens._hash(revoked["access_token"])].family_id
                )
                assert await status(revoked["access_token"]) == 401
                expired = pair()
                oauth._access[oauth_tokens._hash(expired["access_token"])].expires_at = 1.0
                assert await status(expired["access_token"]) == 401
                rotated = pair()
                nxt = oauth.rotate_refresh(rotated["refresh_token"], client_id="c1")
                assert nxt is not None
                assert await status(nxt["access_token"]) == 200
                assert await status(rotated["access_token"]) == 200
                replay = await c.post(
                    "/oauth/token",
                    content=urlencode(
                        {"grant_type": "refresh_token", "refresh_token": rotated["refresh_token"], "client_id": "c1"}
                    ),
                    headers=FORM,
                )
                assert replay.status_code == 200, replay.text
                assert replay.json()["refresh_token"] != nxt["refresh_token"]
                assert await status("garbage") == 401
    finally:
        app.state.credential_store.close()
        gc.collect()
