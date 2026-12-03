"""GH-302 — list_identities survives unreadable stored times."""

from __future__ import annotations

import json
import time

from agent_sdk.auth.oauth_tokens import NS_OAUTH_REFRESH, _hash
from tests._log_capture import capture_agent_sdk_logs, record_text
from tests.test_gh294_assertion_grant import app, c, stub  # noqa: F401

LIST = "/admin/api/oauth/identities"
M_CAP, M_EXP, M_CREATED = "MARK-cap-zq1", "MARK-exp-zq2", "MARK-created-zq3"


def _admin(c):
    _, tok = c.app.state.auth.api_keys.mint("adm", admin=True)
    return {"Authorization": f"Bearer {tok}"}


def _mint(store, user):
    pair = store.mint_token_pair(
        client_id="c1", scope="", audience=store.canonical_resource, user=user, label="x"
    )
    return pair["refresh_token"]


def _overwrite(store, token, mutate):
    key = _hash(token)
    record = json.loads(store._store.get(NS_OAUTH_REFRESH, key))
    mutate(record)
    store._store.set(NS_OAUTH_REFRESH, key, json.dumps(record))


def _seed(store):
    good = _mint(store, "t1:good")
    bad_created = _mint(store, "t1:badcreated")
    bad_exp = _mint(store, "t1:badexp")
    bad_cap = _mint(store, "t1:badcap")

    def set_created(r):
        r["created_at"] = M_CREATED

    def set_exp(r):
        r["expires_at"] = M_EXP
        r.pop("family_expires_at", None)

    def set_cap(r):
        r["family_expires_at"] = M_CAP

    _overwrite(store, bad_created, set_created)
    _overwrite(store, bad_exp, set_exp)
    _overwrite(store, bad_cap, set_cap)
    store._access.clear()


def test_list_identities_skips_unreadable_rows(c):
    store = c.app.state.oauth
    _seed(store)
    with capture_agent_sdk_logs() as recs:
        rows = {r["user"]: r for r in store.list_identities()}
    assert set(rows) == {"t1:good", "t1:badcreated"}
    assert rows["t1:good"]["earliest_created"] > 1_000_000_000
    assert rows["t1:badcreated"]["earliest_created"] is None
    blob = "\n".join(record_text(x) for x in recs)
    for marker in (M_CAP, M_EXP, M_CREATED):
        assert marker not in blob


async def test_admin_route_survives_unreadable_rows(c):
    store = c.app.state.oauth
    _seed(store)
    with capture_agent_sdk_logs() as recs:
        r = await c.get(LIST, headers=_admin(c))
    assert r.status_code == 200, r.text
    rows = {i["user"]: i for i in r.json()["identities"]}
    assert set(rows) == {"t1:good", "t1:badcreated"}
    for row in rows.values():
        assert set(row) == {
            "user", "client_ids", "families", "access_only", "earliest_created", "latest_expiry",
        }
    for marker in (M_CAP, M_EXP, M_CREATED):
        assert marker not in r.text
        assert marker not in "\n".join(record_text(x) for x in recs)


def test_skipped_row_access_token_is_not_listed_as_access_only(c):
    """Ruling https://github.com/wailuen/a2a-sdk/issues/302#issuecomment-7381217594:
    a live access token from a skipped refresh row's family does not make
    that user an access-only (assertion-style) row."""
    store = c.app.state.oauth
    bad_cap = _mint(store, "t1:badcap")
    bad_exp = _mint(store, "t1:badexp")

    def set_cap(r):
        r["family_expires_at"] = M_CAP

    def set_exp(r):
        r["expires_at"] = M_EXP
        r.pop("family_expires_at", None)

    _overwrite(store, bad_cap, set_cap)
    _overwrite(store, bad_exp, set_exp)
    assert any(rec.user == "t1:badcap" for rec in store._access.values())
    rows = {r["user"]: r for r in store.list_identities()}
    assert "t1:badcap" not in rows
    assert "t1:badexp" not in rows


def test_assertion_token_still_listed_as_access_only(c):
    store = c.app.state.oauth
    store.mint_token_pair(
        client_id="c2", scope="", audience=store.canonical_resource,
        user="claude:a@example.com", label="x", refresh=False,
    )
    rows = {r["user"]: r for r in store.list_identities()}
    assert rows["claude:a@example.com"]["access_only"] is True


def test_future_cap_with_unreadable_row_expiry_is_not_listed(c):
    store = c.app.state.oauth
    tok = _mint(store, "t1:rowexp")

    def mutate(r):
        r["family_expires_at"] = time.time() + 3600
        r["expires_at"] = M_EXP

    _overwrite(store, tok, mutate)
    store._access.clear()
    assert "t1:rowexp" not in {r["user"] for r in store.list_identities()}


def test_null_cap_falls_back_to_row_expiry(c):
    store = c.app.state.oauth
    tok = _mint(store, "t1:nullcap")
    exp = time.time() + 1234

    def mutate(r):
        r["family_expires_at"] = None
        r["expires_at"] = exp

    _overwrite(store, tok, mutate)
    store._access.clear()
    rows = {r["user"]: r for r in store.list_identities()}
    assert rows["t1:nullcap"]["latest_expiry"] == exp


def test_client_eviction_survives_unreadable_created_at(app):
    from agent_sdk.auth.oauth_tokens import MAX_CLIENTS, NS_OAUTH_CLIENTS, OAuthTokenStore

    store = OAuthTokenStore(
        app.state.credential_store, issuer="http://test", canonical_resource="http://test/mcp"
    )
    uris = ["https://x.example/cb"]
    ids = [store.register_client(uris)["client_id"] for _ in range(MAX_CLIENTS)]
    bad = ids[-1]
    record = json.loads(store._store.get(NS_OAUTH_CLIENTS, bad))
    record["created_at"] = M_CREATED
    store._store.set(NS_OAUTH_CLIENTS, bad, json.dumps(record))
    store.register_client(uris)
    assert store.get_client(bad) is None
