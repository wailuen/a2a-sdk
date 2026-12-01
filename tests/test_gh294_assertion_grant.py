"""GH-294: ID-JAG (jwt-bearer) assertion grant at /oauth/token."""

from __future__ import annotations

import base64
import builtins
import gc
import hashlib
import json
import logging
import secrets
import time
import uuid
from urllib.parse import parse_qs, quote_plus, urlparse

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec, rsa

from agent_sdk import BaseAgentSettings
from agent_sdk.agent.registry import ToolDecl, tool_access_reason
from agent_sdk.auth import oidc
from agent_sdk.auth.id_jag import IdJagVerifier, JtiReplayStore, email_domain_allowed
from agent_sdk.auth.oidc import IdpDenied, OidcConfig, OidcRelyingParty
from agent_sdk.example.agent import make_agent
from agent_sdk.testing import FakeModelClient
from tests._log_capture import capture_agent_sdk_logs, record_text

JWT_BEARER = "urn:ietf:params:oauth:grant-type:jwt-bearer"
CLAUDE_CID = "https://claude.ai/oauth/mcp-oauth-client-metadata"
CLAUDE_CB = "https://claude.ai/api/mcp/auth_callback"
CLAUDE_ISS = "https://identity.anthropic.com/issuers/abc123"
CLAUDE_JWKS = "https://keys.anthropic.com/jwks"
ISS_A = "https://idp.example.com/tenant"
ISS_B = "https://idp.example.com/tenant/sub"
JWKS_A = "https://idp.example.com/jwks-a"
JWKS_B = "https://idp.example.com/jwks-b"
DOMAIN = "allowed.com"
GOOD_EMAIL = "Bob@Allowed.com"
SUB_MARK = "SUBMARK-7731"
EMAIL_MARK = "markperson"
SECRET_MARK = "SECRETMARK-9912"

EC_KEY = ec.generate_private_key(ec.SECP256R1())
RSA_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER_RSA = rsa.generate_private_key(public_exponent=65537, key_size=2048)
HS_SECRET = "h" * 48


def _jwk(alg_cls, key, kid, alg):
    d = json.loads(alg_cls.to_jwk(key.public_key()))
    d.update(kid=kid, use="sig", alg=alg)
    return d


KEYSET = {
    "keys": [
        _jwk(jwt.algorithms.ECAlgorithm, EC_KEY, "ec1", "ES256"),
        _jwk(jwt.algorithms.RSAAlgorithm, RSA_KEY, "rsa1", "RS256"),
    ]
}
KEYS = {"ES256": ("ec1", EC_KEY), "RS256": ("rsa1", RSA_KEY)}
JWKS_BY_ISS = {CLAUDE_ISS: CLAUDE_JWKS, ISS_A: JWKS_A, ISS_B: JWKS_B}
DEL = object()


class Stub:
    def __init__(self):
        self.requests: list[httpx.Request] = []
        self.jwks_uri_override: dict[str, str] = {}
        self.issuer_override: dict[str, str] = {}
        self.keyset = KEYSET

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        url = str(request.url)
        for iss, jwks in JWKS_BY_ISS.items():
            if url == f"{iss}/.well-known/openid-configuration":
                return httpx.Response(200, json={
                    "issuer": self.issuer_override.get(iss, iss),
                    "jwks_uri": self.jwks_uri_override.get(iss, jwks),
                })
            if url == jwks:
                return httpx.Response(200, json=self.keyset)
        return httpx.Response(404)

    def hosts(self) -> set[str]:
        return {r.url.host for r in self.requests}


def _settings(tmp_path, **extra):
    base = {
        "AGENT_SDK_OAUTH_ASSERTION_ISSUERS": [CLAUDE_ISS, ISS_A, ISS_B],
        "AGENT_SDK_OAUTH_ASSERTION_EMAIL_DOMAINS": [DOMAIN],
    }
    base.update(extra)
    return BaseAgentSettings(
        DEV_MODE=True, DATA_DIR=str(tmp_path / "data"), AGENT_NAME="test-agent", **base
    )


def _build(settings):
    return make_agent(settings, model_client=FakeModelClient()).build_app()


@pytest.fixture
def stub():
    return Stub()


@pytest.fixture
def app(tmp_path, stub):
    built = _build(_settings(tmp_path))
    built.state.id_jag._transport = httpx.MockTransport(stub.handler)
    yield built
    built.state.credential_store.close()
    gc.collect()


@pytest.fixture
async def c(app):
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            client.app = app  # type: ignore[attr-defined]
            yield client


def assertion(
    app, iss=CLAUDE_ISS, *, alg="ES256", headers=None, key=None, **over
) -> str:
    now = int(time.time())
    claims = {
        "iss": iss, "sub": SUB_MARK, "aud": app.state.oauth.issuer, "client_id": CLAUDE_CID,
        "jti": uuid.uuid4().hex, "iat": now, "exp": now + 300, "email": GOOD_EMAIL,
    }
    claims.update(over)
    claims = {k: v for k, v in claims.items() if v is not DEL}
    kid, signing = KEYS[alg] if alg in KEYS else (None, None)
    hdr = {"typ": "oauth-id-jag+jwt", "kid": kid}
    hdr.update(headers or {})
    return jwt.encode(claims, key or signing, algorithm=alg, headers=hdr)


def form(token, **over):
    data = {"grant_type": JWT_BEARER, "assertion": token, "client_id": CLAUDE_CID}
    data.update(over)
    return {k: v for k, v in data.items() if v is not DEL}


async def post(c, data, headers=None):
    return await c.post("/oauth/token", data=data, headers=headers or {})


def raw(header, claims) -> str:
    return f"{b64(header)}.{b64(claims)}.QUFBQQ"


def b64(obj) -> str:
    return base64.urlsafe_b64encode(json.dumps(obj).encode()).rstrip(b"=").decode()


# ── feature off ─────────────────────────────────────────────────────────────

@pytest.fixture
async def off_client(tmp_path):
    built = make_agent(
        BaseAgentSettings(DEV_MODE=True, DATA_DIR=str(tmp_path / "off"), AGENT_NAME="t"),
        model_client=FakeModelClient(),
    ).build_app()
    async with built.router.lifespan_context(built):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=built), base_url="http://test"
        ) as client:
            client.app = built  # type: ignore[attr-defined]
            yield client
    built.state.credential_store.close()
    gc.collect()


async def test_feature_off_metadata_and_grant(off_client):
    assert off_client.app.state.id_jag is None
    meta = (await off_client.get("/.well-known/oauth-authorization-server")).json()
    assert meta["grant_types_supported"] == ["authorization_code", "refresh_token"]
    assert "client_id_metadata_document_supported" not in meta
    assert meta["token_endpoint_auth_methods_supported"] == ["none", "client_secret_post", "client_secret_basic"]
    with capture_agent_sdk_logs() as records:
        r = await post(off_client, {"grant_type": JWT_BEARER, "assertion": "ASSERT-MARK"})
    assert r.status_code == 400
    assert r.json() == {
        "error": "unsupported_grant_type",
        "error_description": "grant_type must be authorization_code or refresh_token",
    }
    assert any("unsupported_grant_type" in record_text(x) or "disabled" in record_text(x) for x in records)
    assert not any("ASSERT-MARK" in record_text(x) for x in records)


async def test_feature_off_claude_client_is_unknown(off_client):
    v, ch = _pkce()
    r = await off_client.get("/oauth/authorize", params=_authz(ch))
    assert r.status_code == 400


# ── feature on: metadata, CIMD client ───────────────────────────────────────

async def test_metadata_with_feature_on(c):
    meta = (await c.get("/.well-known/oauth-authorization-server")).json()
    assert meta["grant_types_supported"] == ["authorization_code", "refresh_token", JWT_BEARER]
    assert meta["client_id_metadata_document_supported"] is True
    assert "none" in meta["token_endpoint_auth_methods_supported"]


def _pkce():
    verifier = secrets.token_urlsafe(32)
    ch = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    return verifier, ch


def _authz(ch, **over):
    p = {
        "client_id": CLAUDE_CID, "redirect_uri": CLAUDE_CB, "response_type": "code",
        "code_challenge": ch, "code_challenge_method": "S256", "state": "st",
    }
    p.update(over)
    return p


def _location_query(r) -> dict[str, list[str]]:
    return parse_qs(urlparse(r.headers["location"]).query)


async def test_claude_client_admin_approval_refused(c):
    """The Claude client id is shared by every Claude user. With IdP sign-in
    off there is no user to tell connections apart, so an admin approval
    would put them all on one (oauth, client_id) binding (SI-5). Fallback
    from the GH-294 HUMAN GATE: GET and POST /oauth/authorize refuse it with
    unauthorized_client and mint no code, even with a valid admin key."""
    _, admin = c.app.state.auth.api_keys.mint("adm", admin=True)
    _, ch = _pkce()
    oauth = c.app.state.auth.oauth
    codes_before = len(oauth._codes)
    with capture_agent_sdk_logs() as records:
        page = await c.get("/oauth/authorize", params=_authz(ch))
        r = await c.post(
            "/oauth/authorize", data=_authz(ch), headers={"Authorization": f"Bearer {admin}"}
        )
    for resp in (page, r):
        assert resp.status_code == 302, resp.text
        assert resp.headers["location"].startswith(CLAUDE_CB + "?")
        qs = _location_query(resp)
        assert qs["error"] == ["unauthorized_client"]
        assert qs["state"] == ["st"]
        assert "code" not in qs
    assert len(oauth._codes) == codes_before
    assert not oauth.get_client(CLAUDE_CID)["consented"]
    text = " ".join(record_text(x) for x in records)
    assert "static client needs idp sign-in" in text
    assert admin not in text


async def test_claude_client_refused_under_one_time_consent(tmp_path, stub):
    built = _build(_settings(tmp_path, AGENT_SDK_OAUTH_ONE_TIME_CONSENT=True))
    built.state.id_jag._transport = httpx.MockTransport(stub.handler)
    try:
        async with built.router.lifespan_context(built):
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=built), base_url="http://test"
            ) as client:
                _, admin = built.state.auth.api_keys.mint("adm", admin=True)
                _, ch = _pkce()
                first = await client.post(
                    "/oauth/authorize", data=_authz(ch),
                    headers={"Authorization": f"Bearer {admin}"},
                )
                again = await client.get("/oauth/authorize", params=_authz(ch))
                for resp in (first, again):
                    assert resp.status_code == 302
                    qs = _location_query(resp)
                    assert qs["error"] == ["unauthorized_client"]
                    assert "code" not in qs
    finally:
        built.state.credential_store.close()
        gc.collect()


async def test_dcr_client_admin_approval_unchanged(c):
    """The refusal is for static clients only: a DCR client is approved and
    redeemed exactly as before, with a refresh token."""
    _, admin = c.app.state.auth.api_keys.mint("adm", admin=True)
    reg = await c.post(
        "/oauth/register", json={"redirect_uris": [CLAUDE_CB], "client_name": "Claude"}
    )
    assert reg.status_code == 201
    cid = reg.json()["client_id"]
    verifier, ch = _pkce()
    r = await c.post(
        "/oauth/authorize", data=_authz(ch, client_id=cid),
        headers={"Authorization": f"Bearer {admin}"},
    )
    assert r.status_code == 303
    code = _location_query(r)["code"][0]
    t = await post(c, {
        "grant_type": "authorization_code", "code": code, "client_id": cid,
        "redirect_uri": CLAUDE_CB, "code_verifier": verifier,
    })
    assert t.status_code == 200, t.text
    assert t.json()["refresh_token"]


async def test_claude_client_authorization_code_round_trip_with_idp(tmp_path, stub):
    """The Claude client id gets a code through IdP sign-in: authorize
    federates, the signed-in user consents, and the token carries that user,
    so every connection has its own binding (ruling 7279973002)."""
    from tests.test_gh152_idp_authorize_flow import (
        FORM, FakeIdp, cookie_value, idp_settings, ticket_of,
    )
    from agent_sdk.credentials.store import NS_OAUTH_IDP

    idp = FakeIdp()
    settings = idp_settings(
        tmp_path,
        AGENT_SDK_OAUTH_ASSERTION_ISSUERS=[CLAUDE_ISS],
        AGENT_SDK_OAUTH_ASSERTION_EMAIL_DOMAINS=[DOMAIN],
    )
    built = _build(settings)
    built.state.idp_rp._transport = httpx.MockTransport(idp.handler)
    built.state.id_jag._transport = httpx.MockTransport(stub.handler)
    built.state.credential_store.set(NS_OAUTH_IDP, "client_secret", "the-secret")
    try:
        async with built.router.lifespan_context(built):
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=built), base_url="http://test"
            ) as client:
                verifier, ch = _pkce()
                r = await client.get("/oauth/authorize", params=_authz(ch))
                assert r.status_code == 302, r.text
                q = {k: v[0] for k, v in _location_query(r).items()}
                cookie = cookie_value(r)
                idp.claims = {"id_token": idp.id_token(q["nonce"])}
                page = await client.get(
                    "/oauth/idp/callback", params={"code": "idp-code", "state": q["state"]},
                    headers={"Cookie": f"{cookie.name}={cookie}"},
                )
                assert page.status_code == 200, page.text
                done = await client.post(
                    "/oauth/idp/consent",
                    content=f"ticket={quote_plus(ticket_of(page))}&decision=allow",
                    headers={**FORM, "Cookie": f"{cookie.name}={cookie}"},
                )
                assert done.status_code in (302, 303), done.text
                assert done.headers["location"].startswith(CLAUDE_CB + "?")
                code = _location_query(done)["code"][0]
                t = await post(client, {
                    "grant_type": "authorization_code", "code": code, "client_id": CLAUDE_CID,
                    "redirect_uri": CLAUDE_CB, "code_verifier": verifier,
                })
                assert t.status_code == 200, t.text
                identity = built.state.auth.oauth.verify(t.json()["access_token"])
                assert identity is not None and identity.user
                assert identity.binding == ("oauth", f"{CLAUDE_CID}|{identity.user}")
                assert t.json()["refresh_token"]
    finally:
        built.state.credential_store.close()
        gc.collect()


async def test_claude_client_other_redirect_refused(c):
    _, ch = _pkce()
    r = await c.get("/oauth/authorize", params=_authz(ch, redirect_uri="https://evil.example/cb"))
    assert r.status_code == 400
    assert "location" not in r.headers


# ── success ─────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("alg", ["ES256", "RS256"])
async def test_success_access_only(c, alg):
    r = await post(c, form(assertion(c.app, alg=alg)))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["token_type"] == "Bearer"
    assert isinstance(body["expires_in"], int) and body["expires_in"] > 0
    assert "refresh_token" not in body
    ident = c.app.state.oauth.verify(body["access_token"])
    assert ident is not None
    assert ident.user == "claude:bob@allowed.com"
    assert ident.label == GOOD_EMAIL
    assert ident.roles is None and ident.groups is None
    assert ident.subject == CLAUDE_CID
    assert not c.app.state.credential_store.list_fields("__oauth_refresh__")


async def test_one_element_aud_list_and_resource(c):
    aud = c.app.state.oauth.issuer
    r = await post(c, form(assertion(c.app, aud=[aud]), resource=aud + "/mcp"))
    assert r.status_code == 200, r.text


async def test_basic_header_client_id_used_when_form_absent(c):
    basic = base64.b64encode(f"{quote_plus(CLAUDE_CID)}:".encode()).decode()
    r = await post(c, form(assertion(c.app), client_id=DEL), {"Authorization": f"Basic {basic}"})
    assert r.status_code == 200, r.text


async def test_role_gated_tools_refuse_assertion_callers(c):
    r = await post(c, form(assertion(c.app)))
    ident = c.app.state.oauth.verify(r.json()["access_token"])
    for kw in ({"require_role": "admin"}, {"require_group": "g"}):
        decl = ToolDecl(
            fn=lambda: None, name="t", description="d", tier=1, emits=None, sample=None,
            input_model=None, adapter_params={}, **kw,
        )
        assert tool_access_reason(decl, ident) == "unknown_claims"


# ── refusals: every one invalid_grant, with SI-2 checks ─────────────────────

def _case(name, build, cls, **kw):
    return pytest.param(name, build, cls, kw, id=name)


CASES = [
    _case("wrong_iss", lambda a: assertion(a, iss="https://identity.anthropic.com/issuers/other"), "bad_iss"),
    _case("iss_prefix", lambda a: assertion(a, iss=CLAUDE_ISS[:-1]), "bad_iss"),
    _case("iss_trailing_slash", lambda a: assertion(a, iss=CLAUDE_ISS + "/"), "bad_iss"),
    _case("iss_not_str", lambda a: raw({"alg": "ES256", "typ": "oauth-id-jag+jwt", "kid": "ec1"}, {"iss": ["x"]}), "bad_iss"),
    _case("bad_aud", lambda a: assertion(a, aud="https://other.example"), "bad_aud"),
    _case("aud_two_elements", lambda a: assertion(a, aud=[a.state.oauth.issuer, "https://o.example"]), "bad_aud"),
    _case("client_id_claim_mismatch", lambda a: assertion(a, client_id="other-client"), "bad_client"),
    _case("client_id_claim_missing", lambda a: assertion(a, client_id=DEL), "bad_client"),
    _case("expired", lambda a: assertion(a, exp=int(time.time()) - 400), "expired"),
    _case("iat_future", lambda a: assertion(a, iat=int(time.time()) + 400), "not_yet_valid"),
    _case("nbf_future", lambda a: assertion(a, nbf=int(time.time()) + 400), "not_yet_valid"),
    _case("missing_exp", lambda a: assertion(a, exp=DEL), "missing_claim"),
    _case("missing_typ", lambda a: assertion(a, headers={"typ": None}), "bad_typ"),
    _case("wrong_typ", lambda a: assertion(a, headers={"typ": "JWT"}), "bad_typ"),
    _case("alg_none", lambda a: f"{b64({'alg': 'none', 'typ': 'oauth-id-jag+jwt', 'kid': 'ec1'})}.{b64({'iss': CLAUDE_ISS, 'sub': 'x', 'aud': a.state.oauth.issuer, 'client_id': CLAUDE_CID, 'jti': 'j', 'exp': int(time.time()) + 300, 'iat': int(time.time()), 'email': GOOD_EMAIL})}.", "bad_alg"),
    _case("alg_hs256", lambda a: assertion(a, alg="HS256", key=HS_SECRET, headers={"kid": "ec1"}), "bad_alg"),
    _case("bad_signature", lambda a: assertion(a, alg="RS256", key=OTHER_RSA), "bad_signature"),
    _case("alg_key_type_mismatch", lambda a: assertion(a, alg="ES256", headers={"kid": "rsa1"}), "invalid_token"),
    _case("alg_key_type_mismatch_reverse", lambda a: assertion(a, alg="RS256", headers={"kid": "ec1"}), "invalid_token"),
    _case("unknown_kid", lambda a: assertion(a, headers={"kid": "nope"}), "unknown_kid"),
    _case("missing_kid", lambda a: raw({"alg": "ES256", "typ": "oauth-id-jag+jwt"}, {"iss": CLAUDE_ISS}), "unknown_kid"),
    _case("kid_only_via_jku", lambda a: assertion(a, headers={"kid": "evilkid", "jku": "https://evil.example/jwks"}), "unknown_kid"),
    _case("kid_only_via_jwk", lambda a: assertion(a, headers={"kid": "evilkid", "jwk": KEYSET["keys"][0]}), "unknown_kid"),
    _case("garbage", lambda a: "not.a.jwt", "malformed"),
    _case("oversize", lambda a: "a" * 9000, "malformed"),
    _case("email_outside_allowlist", lambda a: assertion(a, email=f"{EMAIL_MARK}@outside.example"), "email_domain"),
    _case("claude_missing_email", lambda a: assertion(a, email=DEL), "email_missing"),
    _case("claude_email_not_str", lambda a: assertion(a, email=12345), "email_invalid"),
    _case("claude_email_control_char", lambda a: assertion(a, email=f"{EMAIL_MARK}\n@allowed.com"), "email_invalid"),
    _case("claude_email_too_long", lambda a: assertion(a, email=EMAIL_MARK + "a" * 300 + "@allowed.com"), "email_invalid"),
    _case("claude_lookalike_prefix", lambda a: assertion(a, email=f"{EMAIL_MARK}@evilallowed.com"), "email_domain"),
    _case("claude_lookalike_suffix", lambda a: assertion(a, email=f"{EMAIL_MARK}@allowed.com.evil.example"), "email_domain"),
    _case("claude_lookalike_subdomain", lambda a: assertion(a, email=f"{EMAIL_MARK}@sub.allowed.com"), "email_domain"),
    _case("claude_email_no_at", lambda a: assertion(a, email="allowed.com"), "email_domain"),
    _case("claude_sub_number", lambda a: assertion(a, sub=123), "bad_sub"),
    _case("claude_sub_empty", lambda a: assertion(a, sub=""), "bad_sub"),
    _case("jti_number", lambda a: assertion(a, jti=123), "bad_jti"),
    _case("jti_empty", lambda a: assertion(a, jti=""), "bad_jti"),
    _case("jti_missing", lambda a: assertion(a, jti=DEL), "bad_jti"),
    _case("other_no_email", lambda a: assertion(a, iss=ISS_A, email=DEL, email_verified=True), "email_missing"),
    _case("other_outside_domain", lambda a: assertion(a, iss=ISS_A, email=f"{EMAIL_MARK}@outside.example", email_verified=True), "email_domain"),
    _case("other_lookalike_prefix", lambda a: assertion(a, iss=ISS_A, email=f"{EMAIL_MARK}@evilallowed.com", email_verified=True), "email_domain"),
    _case("other_lookalike_suffix", lambda a: assertion(a, iss=ISS_A, email=f"{EMAIL_MARK}@allowed.com.evil.example", email_verified=True), "email_domain"),
    _case("other_lookalike_subdomain", lambda a: assertion(a, iss=ISS_A, email=f"{EMAIL_MARK}@sub.allowed.com", email_verified=True), "email_domain"),
    _case("other_email_no_at", lambda a: assertion(a, iss=ISS_A, email="allowed.com", email_verified=True), "email_domain"),
    _case("other_unverified_missing", lambda a: assertion(a, iss=ISS_A, email=f"{EMAIL_MARK}@allowed.com"), "email_unverified"),
    _case("other_unverified_false", lambda a: assertion(a, iss=ISS_A, email=f"{EMAIL_MARK}@allowed.com", email_verified=False), "email_unverified"),
    _case("other_unverified_string", lambda a: assertion(a, iss=ISS_A, email=f"{EMAIL_MARK}@allowed.com", email_verified="true"), "email_unverified"),
    _case("other_sub_number", lambda a: assertion(a, iss=ISS_A, sub=123, email_verified=True), "bad_sub"),
    _case("other_sub_list", lambda a: assertion(a, iss=ISS_A, sub=[SUB_MARK], email_verified=True), "bad_sub"),
    _case("other_sub_empty", lambda a: assertion(a, iss=ISS_A, sub="", email_verified=True), "bad_sub"),
]


@pytest.mark.parametrize("name,build,cls,kw", CASES)
async def test_refusal_is_generic_invalid_grant(c, stub, name, build, cls, kw):
    token = build(c.app)
    with capture_agent_sdk_logs() as records:
        r = await post(c, form(token))
    assert r.status_code == 400, (name, r.text)
    body = r.json()
    assert body["error"] == "invalid_grant"
    assert body["error_description"] == "assertion is invalid"
    texts = [record_text(x) for x in records]
    assert any(cls in t for t in texts), (cls, texts)
    for marker in (token, SUB_MARK, EMAIL_MARK, GOOD_EMAIL, "evil.example"):
        assert not any(marker in t for t in texts), marker
        assert marker not in r.text
    assert "evil.example" not in stub.hosts()


async def test_replayed_jti(c):
    token = assertion(c.app)
    assert (await post(c, form(token))).status_code == 200
    with capture_agent_sdk_logs() as records:
        r = await post(c, form(token))
    assert r.status_code == 400 and r.json()["error"] == "invalid_grant"
    assert any("replay" in record_text(x) for x in records)
    assert not any(token in record_text(x) for x in records)


async def test_jti_scoped_to_issuer(c):
    jti = uuid.uuid4().hex
    assert (await post(c, form(assertion(c.app, jti=jti)))).status_code == 200
    other = assertion(c.app, iss=ISS_A, jti=jti, email_verified=True)
    assert (await post(c, form(other))).status_code == 200


async def test_jti_store_full_refuses_and_keeps_live_jti(c):
    c.app.state.id_jag._jti = JtiReplayStore(max_entries=1)
    first = assertion(c.app)
    assert (await post(c, form(first))).status_code == 200
    with capture_agent_sdk_logs() as records:
        r = await post(c, form(assertion(c.app)))
    assert r.status_code == 400 and r.json()["error"] == "invalid_grant"
    assert any("store_full" in record_text(x) for x in records)
    assert (await post(c, form(first))).status_code == 400


def test_jti_store_bound_never_evicts():
    store = JtiReplayStore(max_entries=2)
    assert store.add("i", "a", 100) and store.add("i", "b", 100)
    assert not store.add("i", "c", 100)
    assert not store.add("i", "a", 100)
    assert not store.add("i", "b", 100)


async def test_discovery_fetched_once_and_keys_cached(c, stub):
    await post(c, form(assertion(c.app)))
    await post(c, form(assertion(c.app, alg="RS256")))
    paths = [str(r.url) for r in stub.requests]
    assert paths.count(f"{CLAUDE_ISS}/.well-known/openid-configuration") == 1
    assert paths.count(CLAUDE_JWKS) == 1


async def test_unknown_iss_makes_no_fetch(c, stub):
    await post(c, form(assertion(c.app, iss="https://nope.example")))
    assert stub.requests == []


# ── discovery / key host rules ──────────────────────────────────────────────

@pytest.mark.parametrize("jwks_uri", [
    "https://evilanthropic.com/jwks",
    "https://anthropic.com.evil.example/jwks",
    "https://identity.anthropic.com@evil.example/jwks",
    "https://anthropic.com/jwks",
    "https://idp.example.com/jwks",
    "http://keys.anthropic.com/jwks",
    "https://keys.anthropic.com:8443/jwks",
    "https://user@keys.anthropic.com/jwks",
    "https://keys.anthropic.com./jwks",
    "",
])
async def test_claude_issuer_key_host_rule(c, stub, jwks_uri):
    stub.jwks_uri_override[CLAUDE_ISS] = jwks_uri
    r = await post(c, form(assertion(c.app)))
    assert r.status_code == 400 and r.json()["error"] == "invalid_grant"
    assert all(not str(x.url).endswith("/jwks") for x in stub.requests)


async def test_claude_issuer_nested_anthropic_subdomain_ok(c, stub):
    stub.jwks_uri_override[CLAUDE_ISS] = "https://a.b.anthropic.com/jwks"
    handler = stub.handler

    def h(request):
        if str(request.url) == "https://a.b.anthropic.com/jwks":
            return httpx.Response(200, json=KEYSET)
        return handler(request)

    c.app.state.id_jag._transport = httpx.MockTransport(h)
    assert (await post(c, form(assertion(c.app)))).status_code == 200


@pytest.mark.parametrize("jwks_uri", [
    "https://keys.anthropic.com/jwks",
    "https://other.example.com/jwks",
])
async def test_non_claude_issuer_keys_only_on_issuer_host(c, stub, jwks_uri):
    stub.jwks_uri_override[ISS_A] = jwks_uri
    r = await post(c, form(assertion(c.app, iss=ISS_A, email_verified=True)))
    assert r.status_code == 400
    assert all(x.url.host == "idp.example.com" for x in stub.requests)


async def test_discovery_issuer_mismatch_refused(c, stub):
    stub.issuer_override[CLAUDE_ISS] = CLAUDE_ISS + "/x"
    r = await post(c, form(assertion(c.app)))
    assert r.status_code == 400


async def test_forced_refetch_once_on_unknown_kid(c, stub):
    await post(c, form(assertion(c.app)))
    n = len(stub.requests)
    await post(c, form(assertion(c.app, headers={"kid": "nope"})))
    await post(c, form(assertion(c.app, headers={"kid": "nope2"})))
    jwks_hits = [r for r in stub.requests if str(r.url) == CLAUDE_JWKS]
    assert len(jwks_hits) == 2
    assert len(stub.requests) == n + 1


# ── client authentication and target ────────────────────────────────────────

async def test_secret_with_default_client_is_invalid_client(c):
    token = assertion(c.app)
    with capture_agent_sdk_logs() as records:
        r = await post(c, form(token, client_secret=SECRET_MARK))
    assert r.status_code == 401 and r.json()["error"] == "invalid_client"
    texts = [record_text(x) for x in records]
    assert any("invalid_client" in t for t in texts)
    for marker in (token, SECRET_MARK, SUB_MARK):
        assert not any(marker in t for t in texts)
        assert marker not in r.text


async def test_basic_id_differs_from_form_is_invalid_client(c):
    token = assertion(c.app)
    basic = base64.b64encode(f"other-{SECRET_MARK}:{SECRET_MARK}".encode()).decode()
    with capture_agent_sdk_logs() as records:
        r = await post(c, form(token), {"Authorization": f"Basic {basic}"})
    assert r.status_code == 401 and r.json()["error"] == "invalid_client"
    texts = [record_text(x) for x in records]
    assert any("invalid_client" in t for t in texts)
    assert not any(SECRET_MARK in t or token in t for t in texts)
    assert SECRET_MARK not in r.text


async def test_unlisted_client_is_invalid_grant(c):
    token = assertion(c.app, client_id="unlisted-client-MARK")
    with capture_agent_sdk_logs() as records:
        r = await post(c, form(token, client_id="unlisted-client-MARK"))
    assert r.status_code == 400 and r.json()["error"] == "invalid_grant"
    texts = [record_text(x) for x in records]
    assert any("client_not_allowed" in t for t in texts)
    assert not any("unlisted-client-MARK" in t or token in t for t in texts)
    assert "unlisted-client-MARK" not in r.text


async def test_no_client_id_is_invalid_grant(c):
    r = await post(c, form(assertion(c.app), client_id=DEL))
    assert r.status_code == 400 and r.json()["error"] == "invalid_grant"


async def test_bad_resource_is_invalid_target(c):
    token = assertion(c.app)
    with capture_agent_sdk_logs() as records:
        r = await post(c, form(token, resource="https://evil-MARK.example/"))
    assert r.status_code == 400 and r.json()["error"] == "invalid_target"
    texts = [record_text(x) for x in records]
    assert any("invalid_target" in t for t in texts)
    assert not any("evil-MARK" in t or token in t for t in texts)
    assert "evil-MARK" not in r.text


async def test_missing_assertion(c):
    with capture_agent_sdk_logs() as records:
        r = await post(c, form(DEL))
    assert r.status_code == 400
    assert r.json()["error"] in ("invalid_request", "invalid_grant")
    assert any("missing_assertion" in record_text(x) for x in records)


# ── non-Claude identity and keys ────────────────────────────────────────────

async def test_non_claude_issuer_identity(c):
    r = await post(c, form(assertion(c.app, iss=ISS_A, sub="u-1", email_verified=True)))
    assert r.status_code == 200, r.text
    ident = c.app.state.oauth.verify(r.json()["access_token"])
    assert ident.user == f"{ISS_A}#u-1"
    assert ident.label == GOOD_EMAIL
    assert ident.roles is None and ident.groups is None


async def test_user_keys_never_collide(c):
    combos = [
        (ISS_A, "x"), (ISS_B, "x"), (ISS_A, "#x"), (ISS_A, "claude:bob@allowed.com"),
        (ISS_B, "claude:bob@allowed.com"), (ISS_A, "/sub#x"), (ISS_B, "x#y"), (ISS_A, "sub#x"),
    ]
    keys = []
    for iss, sub in combos:
        r = await post(c, form(assertion(c.app, iss=iss, sub=sub, email_verified=True)))
        assert r.status_code == 200, (iss, sub, r.text)
        user = c.app.state.oauth.verify(r.json()["access_token"]).user
        assert user == f"{iss}#{sub}"
        assert user.split("#", 1) == [iss, sub]
        assert not user.startswith("claude:")
        keys.append(user)
    r = await post(c, form(assertion(c.app)))
    claude_user = c.app.state.oauth.verify(r.json()["access_token"]).user
    assert claude_user == "claude:bob@allowed.com"
    assert len(set(keys + [claude_user])) == len(keys) + 1


async def test_claude_email_case_and_mixed_case_admitted(c):
    r = await post(c, form(assertion(c.app, email="X@ALLOWED.COM")))
    assert r.status_code == 200
    assert c.app.state.oauth.verify(r.json()["access_token"]).user == "claude:x@allowed.com"


def test_email_domain_allowed_unit():
    doms = frozenset({"allowed.com"})
    assert email_domain_allowed("X@ALLOWED.COM", doms)
    assert email_domain_allowed("a@b@allowed.com", doms)
    for bad in ("x@evilallowed.com", "x@allowed.com.evil.example", "x@sub.allowed.com",
                "allowed.com", "", "x@"):
        assert not email_domain_allowed(bad, doms)


# ── allow-all opt-out ───────────────────────────────────────────────────────

async def test_allow_all_admits_without_email(tmp_path, stub):
    app = _build(_settings(
        tmp_path, AGENT_SDK_OAUTH_ASSERTION_EMAIL_DOMAINS=[],
        AGENT_SDK_OAUTH_ASSERTION_ALLOW_ALL_EMAIL_DOMAINS=True,
    ))
    app.state.id_jag._transport = httpx.MockTransport(stub.handler)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as cl:
            r = await post(cl, form(assertion(app, iss=ISS_A, email=DEL, sub="s9")))
            assert r.status_code == 200, r.text
            assert app.state.oauth.verify(r.json()["access_token"]).user == f"{ISS_A}#s9"
            r = await post(cl, form(assertion(app, email="z@anything.example")))
            assert r.status_code == 200
    app.state.credential_store.close()
    gc.collect()


# ── boot ────────────────────────────────────────────────────────────────────

def test_boot_requires_domains_or_opt_out(tmp_path):
    with pytest.raises(ValueError) as exc:
        _build(_settings(tmp_path, AGENT_SDK_OAUTH_ASSERTION_EMAIL_DOMAINS=[]))
    msg = str(exc.value)
    assert "AGENT_SDK_OAUTH_ASSERTION_EMAIL_DOMAINS" in msg
    assert "AGENT_SDK_OAUTH_ASSERTION_ALLOW_ALL_EMAIL_DOMAINS" in msg
    assert CLAUDE_ISS not in msg


def test_boot_allow_all_warns_and_domains_do_not(tmp_path):
    with capture_agent_sdk_logs() as records:
        app = _build(_settings(
            tmp_path / "a", AGENT_SDK_OAUTH_ASSERTION_EMAIL_DOMAINS=[],
            AGENT_SDK_OAUTH_ASSERTION_ALLOW_ALL_EMAIL_DOMAINS=True,
        ))
    app.state.credential_store.close()
    warns = [r for r in records if r.levelno == logging.WARNING and "ALLOW_ALL_EMAIL_DOMAINS" in record_text(r)]
    assert len(warns) == 1
    with capture_agent_sdk_logs() as records:
        app = _build(_settings(tmp_path / "b"))
    app.state.credential_store.close()
    assert not any("ALLOW_ALL_EMAIL_DOMAINS" in record_text(r) for r in records)
    gc.collect()


def test_boot_warns_when_assertion_on_without_idp(tmp_path):
    """Ruling 7313399763: the Claude client id is refused at /oauth/authorize
    without IdP sign-in, so boot says so once; with IdP sign-in on it is quiet."""
    from tests.test_gh152_idp_authorize_flow import idp_settings

    def warns(records):
        return [
            r for r in records
            if r.levelno == logging.WARNING and "AGENT_SDK_OAUTH_IDP is not oidc" in record_text(r)
        ]

    with capture_agent_sdk_logs() as records:
        app = _build(_settings(tmp_path / "a"))
    app.state.credential_store.close()
    hits = warns(records)
    assert len(hits) == 1
    assert "unauthorized_client" in record_text(hits[0])
    with capture_agent_sdk_logs() as records:
        app = _build(idp_settings(
            tmp_path / "b",
            AGENT_SDK_OAUTH_ASSERTION_ISSUERS=[CLAUDE_ISS],
            AGENT_SDK_OAUTH_ASSERTION_EMAIL_DOMAINS=[DOMAIN],
        ))
    app.state.credential_store.close()
    assert warns(records) == []
    gc.collect()


@pytest.mark.parametrize("bad", ["http://idp.example.com/x", "https://idp.example.com/x?a=1", "https://idp.example.com/x#f", "not a url"])
def test_boot_issuer_errors_name_assertion_setting(tmp_path, bad):
    with pytest.raises(ValueError) as exc:
        _build(_settings(tmp_path, AGENT_SDK_OAUTH_ASSERTION_ISSUERS=[bad]))
    msg = str(exc.value)
    assert "AGENT_SDK_OAUTH_ASSERTION_ISSUERS" in msg
    assert "AGENT_SDK_OAUTH_IDP_ISSUER" not in msg
    assert bad not in msg


def test_boot_without_pyjwt_names_setting_and_extra(tmp_path, monkeypatch):
    real = builtins.__import__

    def fake(name, *a, **k):
        if name == "jwt" or name.startswith("jwt."):
            raise ImportError("blocked")
        return real(name, *a, **k)

    monkeypatch.delitem(__import__("sys").modules, "jwt", raising=False)
    monkeypatch.setattr(builtins, "__import__", fake)
    with pytest.raises(ValueError) as exc:
        _build(_settings(tmp_path))
    monkeypatch.undo()
    msg = str(exc.value)
    assert "AGENT_SDK_OAUTH_ASSERTION_ISSUERS" in msg
    assert "agent-sdk[oauth-assertion]" in msg


def test_pyproject_has_extra():
    import tomllib
    from pathlib import Path

    data = tomllib.loads((Path(__file__).parents[1] / "pyproject.toml").read_text())
    extras = data["project"]["optional-dependencies"]
    assert extras["oauth-assertion"] == extras["oidc"] == ["PyJWT[crypto]>=2.8"]


def test_assertion_independent_of_idp(tmp_path):
    app = _build(_settings(tmp_path))
    assert app.state.idp_rp is None
    assert app.state.id_jag is not None
    app.state.credential_store.close()
    gc.collect()


# ── IdP sign-in key separation ──────────────────────────────────────────────

IDP_ISS = "https://sso.example.com/o"


@pytest.mark.parametrize("sub,ok", [
    ("claude:bob@allowed.com", False), ("claude:", False), ("a#b", False), ("#", False),
    ("plain-user", True), ("Claude:upper", True),
])
async def test_idp_sign_in_refuses_reserved_user_ids(sub, ok):
    now = int(time.time())
    jwk = _jwk(jwt.algorithms.RSAAlgorithm, RSA_KEY, "rsa1", "RS256")

    def handler(request):
        p = request.url.path
        if p.endswith("openid-configuration"):
            return httpx.Response(200, json={
                "issuer": IDP_ISS, "authorization_endpoint": "https://sso.example.com/a",
                "token_endpoint": "https://sso.example.com/t", "jwks_uri": "https://sso.example.com/k",
            })
        return httpx.Response(200, json={"keys": [jwk]})

    rp = OidcRelyingParty(
        OidcConfig(IDP_ISS, "cid", None, None, None, "https://a.example/cb"),
        lambda: "s", httpx.MockTransport(handler),
    )
    token = jwt.encode(
        {"iss": IDP_ISS, "aud": "cid", "sub": sub, "iat": now, "exp": now + 300, "nonce": "n"},
        RSA_KEY, algorithm="RS256", headers={"kid": "rsa1"},
    )
    with capture_agent_sdk_logs() as records:
        if ok:
            res = await rp.validate_id_token_claims(token, "n")
            assert res.user == sub
        else:
            with pytest.raises(IdpDenied):
                await rp.validate_id_token_claims(token, "n")
            assert any("reserved" in record_text(x) for x in records)
            assert not any(sub in record_text(x) for x in records)
