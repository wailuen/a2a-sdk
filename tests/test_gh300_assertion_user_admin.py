"""GH-300 — assertion-grant (access-only) users in the admin list and revoke route."""

from __future__ import annotations

from urllib.parse import quote

import pytest

from tests._log_capture import capture_agent_sdk_logs, record_text
from tests.test_gh294_assertion_grant import (  # noqa: F401
    ISS_A,
    CLAUDE_ISS,
    EMAIL_MARK,
    SUB_MARK,
    app,
    assertion,
    c,
    form,
    post,
    stub,
)

LIST = "/admin/api/oauth/identities"


def _admin(c):
    _, tok = c.app.state.auth.api_keys.mint("adm", admin=True)
    return {"Authorization": f"Bearer {tok}"}


async def _grant(c, **kw):
    r = await post(c, form(assertion(c.app, **kw)))
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def _target(user):
    return f"{LIST}/{quote(user, safe='')}"


async def test_access_only_users_listed_and_revoked(c):
    adm = _admin(c)
    store = c.app.state.oauth
    claude_tok = await _grant(c)
    other_tok = await _grant(
        c, iss=ISS_A, sub="u/1#x", email_verified=True, email=f"{EMAIL_MARK}@allowed.com"
    )
    pair = store.mint_token_pair(
        client_id="c1", scope="", audience=store.canonical_resource, user="t1:alice", label="a"
    )
    r = await c.get(LIST, headers=adm)
    assert r.status_code == 200
    rows = {i["user"]: i for i in r.json()["identities"]}
    cu, ou = "claude:bob@allowed.com", f"{ISS_A}#u/1#x"
    assert set(rows) == {cu, ou, "t1:alice"}
    for u in (cu, ou):
        row = rows[u]
        assert row["access_only"] is True and row["families"] == 0
        assert row["client_ids"] and row["earliest_created"] <= row["latest_expiry"]
        assert row["earliest_created"] > 1_000_000_000
    assert rows["t1:alice"]["access_only"] is False and rows["t1:alice"]["families"] == 1
    secrets_ = {claude_tok, other_tok, pair["access_token"], pair["refresh_token"], *store._access}
    for s in secrets_:
        assert s not in r.text
    for row in rows.values():
        assert not (set(map(str, row.values())) & set(store._access))

    with capture_agent_sdk_logs() as recs:
        for user, tok in ((cu, claude_tok), (ou, other_tok)):
            d = await c.delete(_target(user), headers=adm)
            assert d.status_code == 200, d.text
            assert d.json() == {"user": user, "revoked": 0, "access_tokens": 1}
            assert store.verify(tok) is None
        d = await c.delete(_target("t1:alice"), headers=adm)
        assert d.json() == {"user": "t1:alice", "revoked": 1, "access_tokens": 1}
        assert store.verify(pair["access_token"]) is None
        again = await c.delete(_target(cu), headers=adm)
        assert again.json() == {"user": cu, "revoked": 0, "access_tokens": 0}
    texts = [record_text(x) for x in recs]
    assert any("oauth user revoked by admin" in t for t in texts)
    blob = "\n".join(texts)
    for marker in (SUB_MARK, EMAIL_MARK, claude_tok, other_tok):
        assert marker not in blob
    assert (await c.get(LIST, headers=adm)).json()["count"] == 0


async def test_unknown_user_is_not_an_error(c):
    d = await c.delete(_target("nobody#x/y"), headers=_admin(c))
    assert d.status_code == 200
    assert d.json() == {"user": "nobody#x/y", "revoked": 0, "access_tokens": 0}


async def test_revoke_user_counts_and_expired_not_listed(c):
    store = c.app.state.oauth
    store.mint_token_pair(
        client_id="c1", scope="", audience=store.canonical_resource, user="u1", refresh=False
    )
    store.mint_token_pair(
        client_id="c1", scope="", audience=store.canonical_resource, user="u2", refresh=False,
        now=1.0,
    )
    assert [r["user"] for r in store.list_identities()] == ["u1"]
    assert store.revoke_user_counts("u1") == (0, 1)
    assert store.revoke_user("u1") == 0


async def test_non_admin_callers_refused_on_slash_hash_key(c):
    store = c.app.state.oauth
    tok = await _grant(c, iss=ISS_A, sub="u1", email_verified=True)
    _, std = c.app.state.auth.api_keys.mint("std", admin=False)
    svc = None
    try:
        _, svc = c.app.state.auth.api_keys.mint("svc", admin=False, service=True)
    except TypeError:
        pass
    callers = [{"Authorization": f"Bearer {std}"}, {"Authorization": f"Bearer {tok}"}]
    if svc:
        callers.append({"Authorization": f"Bearer {svc}"})
    for h in callers:
        assert (await c.get(LIST, headers=h)).status_code in {401, 403}
        assert (await c.delete(_target(f"{ISS_A}#u1"), headers=h)).status_code in {401, 403}
    assert store.verify(tok) is not None
