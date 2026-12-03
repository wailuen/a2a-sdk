"""GH-303 — a successful verify makes the access token most recently used."""

from __future__ import annotations

import pytest

from agent_sdk.auth import oauth_tokens
from agent_sdk.auth.oauth_tokens import OAuthTokenStore, _hash

CAP = 3


@pytest.fixture
def store(app, monkeypatch) -> OAuthTokenStore:
    monkeypatch.setattr(oauth_tokens, "_MAX_ACCESS_TOKENS", CAP)
    return OAuthTokenStore(
        app.state.credential_store, issuer="http://test", canonical_resource="http://test/mcp"
    )


def _mint(store, *, audience="http://test/mcp", now=None, client="c"):
    return store.mint_token_pair(
        client_id=client, scope="", audience=audience, user="u", refresh=False, now=now
    )["access_token"]


def test_verified_token_survives_eviction(store):
    tokens = [_mint(store) for _ in range(CAP)]
    assert store.verify(tokens[0]) is not None
    _mint(store)
    assert store.verify(tokens[0]) is not None
    assert store.verify(tokens[1]) is None


def test_wrong_audience_verify_does_not_reorder(store):
    bad = _mint(store, audience="http://other")
    good = [_mint(store) for _ in range(CAP - 1)]
    assert store.verify(bad) is None
    _mint(store)
    assert _hash(bad) not in store._access
    assert store.verify(good[0]) is not None


def test_expired_verify_removes_and_keeps_order(store):
    others = [_mint(store) for _ in range(CAP - 1)]
    expired = _mint(store, now=1.0)
    before = list(store._access)
    assert _hash(expired) in before
    assert store.verify(expired) is None
    assert list(store._access) == [h for h in before if h != _hash(expired)]
    assert all(store.verify(t) for t in others)


def test_unknown_token_does_not_reorder(store):
    [_mint(store) for _ in range(CAP)]
    before = list(store._access)
    assert store.verify("nope") is None
    assert list(store._access) == before


def test_revoke_does_not_reorder(store):
    t = [_mint(store) for _ in range(CAP)]
    caller = store.verify(t[0])
    assert caller is not None
    before = list(store._access)
    store.revoke_by_value(t[1], caller=caller)
    assert list(store._access) == [h for h in before if h != _hash(t[1])]
    store.revoke_by_client_id(t[2], client_id="c")
    assert list(store._access) == [h for h in before if h not in (_hash(t[1]), _hash(t[2]))]


def test_failed_revoke_does_not_reorder(store):
    other = store.verify(_mint(store, client="other"))
    assert other is not None
    t2 = [_mint(store) for _ in range(CAP)]
    before = list(store._access)
    store.revoke_by_value(t2[0], caller=other)
    assert list(store._access) == before
    _mint(store)
    assert store.verify(t2[0]) is None


def test_wrong_client_revoke_keeps_oldest_first(store):
    t = [_mint(store) for _ in range(CAP)]
    before = list(store._access)
    store.revoke_by_client_id(t[0], client_id="other")
    assert list(store._access) == before
    _mint(store)
    assert store.verify(t[0]) is None


def test_reorder_race_returns_none(store, monkeypatch):
    from collections import OrderedDict

    class Racy(OrderedDict):
        def move_to_end(self, key, last=True):
            raise KeyError(key)

    tok = _mint(store)
    store._access = Racy(store._access)
    assert store.verify(tok) is None
