# w078 — unit:E — deferred medium/low findings

- Wave: w078
- Scope: unit:E
- Date: 2026-12-01

Non-blocking — these did not block w078's archive. Address opportunistically or fold into a future wave.

Findings are deduped by file + description. Redteam IDs restart each round, so where several rounds reported the same defect they are merged and every round's ID is listed (r1..r5 = round order). Severity is the highest any round gave.

## M-1 (medium) — `docs/deployment.md:306` — documented list settings crash boot [SDK] (r1 RT-002, r2 RT-004, r3 RT-003, r4 RT-003, r5 RT-001)

Quote: `2. Set \`AGENT_SDK_OAUTH_ASSERTION_ISSUERS\` to the issuer URL Claude shows for your organization (for example \`https://identity.anthropic.com/issuers/<id>\`).`

`AGENT_SDK_OAUTH_ASSERTION_ISSUERS`, `_EMAIL_DOMAINS` and `_CLIENT_IDS` are `list[str]` pydantic-settings fields, so the environment value must be a JSON array. Following steps 2 and 3 literally (plain URL, plain domain) aborts boot with `SettingsError: error parsing value for field "oauth_assertion_issuers" from source "EnvSettingsSource"` (reproduced in several rounds). The error names the Python field, not the setting. Neither docs/deployment.md, docs/security.md nor the CHANGELOG shows the list format, and no test sets these through the environment.

Fix: show the JSON array form in deployment.md steps 2-3, security.md and the CHANGELOG, e.g. `AGENT_SDK_OAUTH_ASSERTION_ISSUERS='["https://identity.anthropic.com/issuers/<id>"]'`, same for `_EMAIL_DOMAINS` and `_CLIENT_IDS`. Optionally accept comma-separated values (`NoDecode` + `mode="before"` validator). Add a boot test that sets each setting through the environment exactly as documented.

Codify: a new list[str] setting must show its env format in setup docs and have a boot test that sets it through the environment in exactly the documented form.

sdkCandidate: true

## M-2 (medium) — `agent_sdk/routes/admin.py:353` / `docs/security.md:124` — assertion-grant users cannot be listed or revoked [SDK] (r1 RT-003, r4 RT-002, r5 RT-002)

Quote: `@router.delete("/admin/api/oauth/identities/{user}", dependencies=[Depends(require_admin)])`

(1) `list_identities()` reads only refresh records and this grant writes none, so these users never appear in GET /admin/api/oauth/identities. (2) The `{user}` path segment cannot carry `/`, so every non-Claude `<iss>#<sub>` key is unreachable even percent-encoded: DELETE returns 404 and the access token stays valid (verified). `claude:<email>` revoke works. (3) After a revoke, the next assertion mints a fresh token at once, since nothing records the revoke for this grant. docs/security.md ("revoking the user drops tokens held in this process") is false for non-Claude issuers and silent on (3). No test covers revoke for either key form.

Fix: change the route to `{user:path}` or take the user as a query/body field; make `list_identities()` also list live access-only tokens that carry a user (oauth_tokens.py); optionally a per-user deny entry checked in `_assertion_grant`. Until then, say in docs/security.md and DESIGN.md §5.5 that revoke only ends the current token and removing the issuer/domain (or the user at the issuer) is the real cut-off. Add tests revoking a `claude:` key and an `<iss>#<sub>` key through the admin API. Note admin.py is outside group E's Modifies, so scope it in a todo or file a follow-up issue.

Codify: an identity key containing '/' or '#' cannot be a FastAPI path segment; check every admin endpoint that takes an identity against every key format the SDK mints.

sdkCandidate: true

## M-3 (medium) — `agent_sdk/auth/id_jag.py:286` — no cap on assertion lifetime [SDK] (r1 RT-007, r2 RT-003, r3 RT-004, r4 RT-007, r5 RT-005)

Quote: `        if not self._jti.add(iss, jti, max(exp + _LEEWAY_SECONDS - now, 1.0)):`

No limit on `exp - iat` or `exp - now`. An assertion with exp 10^8 s ahead was accepted (200) and its jti held for years in the 10,000-entry refuse-when-full store. Enough of these block every later grant with `store_full`, and after a restart such an assertion can be replayed for its whole lifetime. Claude assertions expire within a minute, so a cap refuses no legitimate Claude traffic; RFC 7523 §3 allows rejecting far `exp`. Needs a trusted-issuer signature, hence not higher.

Fix: refuse with invalid_grant, failure class `lifetime`, when `exp - now` or `exp - iat` exceeds a fixed cap (5-10 minutes plus leeway). Document the cap in docs/security.md. Add a refusal test with the no-leak checks.

Codify: a single-use store sized by count must also bound per-entry lifetime.

sdkCandidate: true

## M-4 (medium) — `agent_sdk/auth/id_jag.py:189` — failed discovery/key fetch not remembered [SDK] (r1 RT-006, r2 RT-002)

Quote: `            if cached is None or _now() - cached.fetched_at >= _CACHE_TTL:`

While the issuer is down, every unauthenticated token request naming a configured `iss` starts a new outbound fetch (10 s timeout) before any signature check, under `state.lock` and the JwksCache lock, so requests queue. Probe: stub answering 503, 5 unsigned assertions, 5 outbound requests. Only the per-IP rate limit bounds it; one source can stall the grant for real users of that issuer. `JwksCache.key_for` in oidc.py has the same gap on first fetch.

Fix: remember the last failed fetch per issuer (discovery in `_IssuerState`, keys in `JwksCache`) and fail fast with `IdpUnavailable` / `key_fetch_failed` within a short back-off (e.g. 30 s) unless a stale copy can be served. Test: issuer answers 503, N assertions, at most 1 upstream request in the window.

sdkCandidate: true

## M-5 (medium) — `agent_sdk/routes/oauth.py:246` — CIMD support advertised when no CIMD client is registered [SDK] (r2 RT-008, r3 RT-002, r4 RT-005, r5 RT-004)

Quote: `        metadata["client_id_metadata_document_supported"] = True`

The flag is set whenever the verifier exists. The Claude CIMD client is pre-registered only when its id is in `AGENT_SDK_OAUTH_ASSERTION_CLIENT_IDS`; with a custom list, metadata promises CIMD while /oauth/authorize for the Claude CIMD id returns 400 (reproduced). Under MCP 2025-11-25 registration priority, any CIMD-capable client prefers its URL client_id over DCR once this flag is set, so turning the feature on breaks every CIMD client other than the pre-registered id.

Fix: advertise the flag only when at least one static CIMD client is registered (flag on app.state at boot, or `store.is_static_client(CLAUDE_CIMD_CLIENT_ID)`). Document in docs/security.md that only listed CIMD ids work. Add a metadata test with a custom client-id list that leaves out the Claude id.

Codify: never advertise an AS capability flag the server only partly implements; tie the flag to the state that serves it.

sdkCandidate: true

## M-6 (medium) — `tests/test_gh294_assertion_grant.py` — SI-2 no-leak coverage missing on several refusal branches [SDK] (r2 RT-005, r4 RT-004)

Quote: `    stub.issuer_override[CLAUDE_ISS] = CLAUDE_ISS + "/x"`

The SI-2 per-branch AC (C-134) needs a `capture_agent_sdk_logs` test per invalid_grant branch asserting the class line was logged and no assertion, sub, email, client id or token appears in any record or in `error_description`. Gaps: `key_fetch_failed` (discovery failure/issuer mismatch, key-host refusals assert status only), `store_full` (class only, no marker check), `replay` (token only), no-client_id branch (no log capture), `missing_assertion` (class only).

Fix: fold these into the parametrized SI-2 harness: class logged, `error_description == "assertion is invalid"`, no marker in logs or `r.text`. Include a stub returning 503 for discovery and separately for the key set.

sdkCandidate: true

## M-7 (medium) — `tests/test_gh152_oidc_rp.py:599` — jwks_uri host screening not proven end to end [SDK] (r2 RT-006)

Quote: `async def test_shared_fetch_checks_each_hosts_not_only_the_issuer(monkeypatch):`

The regression test calls `fetch_json` directly on two URLs. It never drives `OidcRelyingParty` or `IdJagVerifier` through discovery to a jwks_uri on another host, and every id_jag test passes a MockTransport, which makes `check_public_host` skip the DNS check. A later change that fetched keys by another path would pass all tests.

Fix: run `OidcRelyingParty.validate_id_token_claims` and `IdJagVerifier.verify` with `transport=None`; monkeypatch `oidc._resolve` so the issuer host is public and the jwks_uri host is 10.x; monkeypatch `httpx.AsyncClient` to serve discovery. Assert `IdpUnavailable` / `key_fetch_failed` and no request to the key host.

sdkCandidate: true

## M-8 (medium) — `agent_sdk/auth/id_jag.py:91` — duplicated, too-narrow control-character check [SDK] (r1 RT-004, r3 RT-006, r5 RT-006)

Quote: `    return any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in value)`

Byte-for-byte copy of `_has_control_char` in agent_sdk/routes/oauth.py:255. It refuses only C0 and DEL, so C1 (U+0085), U+2028/U+2029 and format/bidi characters (Cf, e.g. U+200B, U+202E) pass into the unsanitized `claude:<email>` user key. The C-007 AC says an email with a control character is refused; `sanitize_text` and ui_resource.py:62 / registry.py already treat all `C*` as control. Refusal tests cover only `\n`.

Fix: one shared helper in agent_sdk/common/redact.py refusing `unicodedata.category(c).startswith("C")` plus U+2028/U+2029; use it from oauth.py and id_jag.py. Add U+0085, U+2028, U+200B and U+202E email refusal cases.

Codify: control-character refusal on identity keys covers every Unicode C category and lives in one shared helper.

sdkCandidate: true

## L-1 (low) — `agent_sdk/app.py:796` — boot check misses PyJWT without cryptography [SDK] (r1 RT-005, r4 RT-006, r5 RT-008)

Quote: `            _import_jwt()`

The check (and `oidc.py:440` `return jwt`) only proves `jwt` imports. With plain `pip install PyJWT`, boot passes, then `PyJWKSet.from_dict` cannot load EC/RSA keys and every grant fails as `key_fetch_failed` with a log that blames the issuer (confirmed by forcing from_dict to fail). The AC wants a fixed boot error.

Fix: after `_import_jwt()` (in `_validate_assertion_settings`), require `jwt.algorithms.has_crypto`; when False raise the same fixed ValueError naming `AGENT_SDK_OAUTH_ASSERTION_ISSUERS` and `agent-sdk[oauth-assertion]`. Test by monkeypatching has_crypto to False.

sdkCandidate: true

## L-2 (low) — `agent_sdk/auth/oauth_tokens.py:255` — resource compare ignores host case and default port [SDK] (r1 RT-008, r2 RT-010)

Quote: `        candidate = resource.rstrip("/")`

The Claude EMA doc says compare `resource` ignoring trailing slash, host letter case and default port. `validate_audience` (called from oauth.py:1151, now also for jwt-bearer) strips only the slash, so `https://MCP.example.com/mcp` or `:443` gets `invalid_target`. Claude normally sends the PRM value verbatim, so risk is low.

Fix: on both sides lowercase scheme and host, drop default port, strip trailing slash; keep exact path. Add tests for an uppercase host and explicit `:443`.

sdkCandidate: true

## L-3 (low) — `agent_sdk/routes/oauth.py:1240` — unsupported grant_type text omits jwt-bearer [SDK] (r2 RT-007, r3 RT-005, r5 RT-003)

Quote: `        "grant_type must be authorization_code or refresh_token",`

With the grant on, the description still lists only two grants though metadata advertises jwt-bearer.

Fix: when `_id_jag(request)` is not None, name all three grants (or use a generic "grant_type is not supported"). Keep today's text when off so the byte-identical AC holds.

Codify: error text listing supported values must come from the same source as the advertised metadata.

sdkCandidate: true

## L-4 (low) — `tests/test_gh294_assertion_grant.py:542/631` — missing-assertion test accepts either error code [SDK] (r3 RT-007, r5 RT-009)

Quote: `    assert r.json()["error"] in ("invalid_request", "invalid_grant")`

The route returns invalid_request (oauth.py:1149), so a regression to invalid_grant would pass. No no-leak check either. docs/security.md says "Every failure is invalid_grant", which is wrong for this branch.

Fix: assert exactly `invalid_request`, status 400 and the fixed description; add the marker no-leak check; reword docs/security.md (missing assertion is invalid_request, verification failures are invalid_grant).

Codify: refusal tests pin one exact error code.

sdkCandidate: true

## L-5 (low) — `tests/test_gh294_assertion_grant.py:258` — success path has no no-leak check [SDK] (r3 RT-008)

Quote: `async def test_success_access_only(c, alg):`

The success path (logs `oauth token issued grant=jwt-bearer`) and the replay test's first call run without `capture_agent_sdk_logs`, so the AC "no secret, assertion or token value in any log record" is unproven there.

Fix: wrap the success POST in `capture_agent_sdk_logs`; assert the `grant=jwt-bearer` line was logged and the assertion, access_token, SUB_MARK and email are absent.

Codify: no-leak AC coverage includes the success branch.

sdkCandidate: true

## L-6 (low) — `agent_sdk/routes/oauth.py:1234` — disabled path adds a WARNING line; CHANGELOG category [SDK] (r3 RT-009)

Quote: `logger.warning("oauth assertion grant refused: disabled")`

With the feature off (default), any unauthenticated jwt-bearer POST now writes a WARNING v0.30.0 did not, bounded only by the per-IP rate limit; this breaks the "off: byte-identical to v0.30.0" intent. Separately, CHANGELOG lists the new IdP sign-in refusal of `claude:` / `#` user ids (a behaviour change) under Added, not Changed.

Fix: log the disabled case at DEBUG or not at all. Move the sign-in refusal to a Changed entry in CHANGELOG [Unreleased].

Codify: an off-by-default feature adds no new log output an unauthenticated caller can trigger on its disabled path.

sdkCandidate: true

## L-7 (low) — `agent_sdk/auth/id_jag.py:319` — Unicode lower() can merge distinct emails into one key [SDK] (r4 RT-008)

Quote: `            return IdJagIdentity(f"claude:{valid_email.lower()}", label)`

`str.lower()` folds some non-ASCII code points to ASCII: `'Kate@allowed.com'.lower() == 'kate@allowed.com'` (Kelvin sign, verified). Two different asserted emails can share one `claude:` key and owner binding.

Fix: refuse (`email_invalid`) a non-ASCII email (`not email.isascii()`) before building the key. Add a Kelvin-sign test.

sdkCandidate: true

## L-8 (low) — `agent_sdk/auth/id_jag.py:168` — same-host jwks_uri check ignores port [SDK] (r5 RT-007)

Quote: `        if host is not None and host == _host_of(issuer):`

`_host_of` drops the port, so for a Claude issuer `https://identity.anthropic.com:8443/keys` is accepted before `_anthropic_host` (which requires the default port) runs. docs/security.md says ports are refused for Claude key hosts.

Fix: compare scheme, host and port (`urlsplit(...).port or 443`), or run `_anthropic_host` first for Claude issuers. Add a non-default-port test.

sdkCandidate: true

## L-9 (low) — `agent_sdk/auth/id_jag.py:310` — asserts guard the admission path [SDK] (r2 RT-011)

Quote: `            assert valid_email is not None`

Lines 310 and 318 use `assert`, dropped under `python -O`. Correct today, but a later edit could let a None email reach `email_domain_allowed` or the key and raise AttributeError instead of invalid_grant.

Fix: replace both with `if valid_email is None: raise IdJagDenied("email_missing")`.

sdkCandidate: true

## L-10 (low) — `agent_sdk/auth/oidc.py:5` — SI-1 exception scope not recorded for assertion fetches [SDK] (r2 RT-009)

Quote: `sanctioned SI-1 exception from ADR-003 D8. Every error message is a fixed`

The outbound httpx client sanctioned by ADR-003 D8 for IdP sign-in now also serves ID-JAG discovery and key fetches. Neither the module docstring nor the GH-294 addendum (workspace/adr/a003-oauth-idp-sign-in.md:339) says so.

Fix: add one line to the ADR-003 addendum that D8 covers assertion discovery/key fetches through shared `oidc.fetch`; name both callers in the oidc.py docstring.

sdkCandidate: true
