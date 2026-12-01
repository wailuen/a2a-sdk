# w078 phase redteam: medium/low findings (deferred)

- Wave: w078
- Scope: phase
- Date: 2026-12-01

Non-blocking — these did not block w078's archive. Address opportunistically or fold into a future wave.

Findings are merged across all redteam rounds. Where several rounds reported the same file and problem, they appear once here, with the highest severity given. All are SDK candidates.

## Medium

### M-1 List settings for the assertion grant must be JSON arrays, but the docs show plain values
- Files: `agent_sdk/config.py:252` (also `docs/deployment.md:306`, steps 2-3; `docs/security.md`; CHANGELOG)
- Problem: `oauth_assertion_issuers`, `oauth_assertion_client_ids` and `oauth_assertion_email_domains` are `list[str]` pydantic-settings fields, so the environment value is parsed as JSON. If you follow the docs (`AGENT_SDK_OAUTH_ASSERTION_ISSUERS=https://identity.anthropic.com/issuers/x`, or `..._EMAIL_DOMAINS=a.com,b.com`), boot fails with `SettingsError: error parsing value for field "oauth_assertion_issuers"`. This was confirmed in several rounds. Every test passes Python lists, so the environment path is never tested. The same trap came up before for AGENT_SDK_TRUSTED_PROXIES (w060-group-G2). It was also deferred earlier as group-E M-1.
- Fix: Add `NoDecode` plus a `mode='before'` validator that splits on commas and strips each part. Or document the JSON-array form in docs/deployment.md, docs/security.md, DESIGN.md and the CHANGELOG. Add a boot test that sets all three settings through `os.environ` exactly as the docs show.

### M-2 `PageSecrets.rebuild_async` never settles when cancelled
- File: `agent_sdk/app.py:193` (`values = await asyncio.to_thread(build)`)
- Problem: `_gen` is raised before the await, and only `Exception` is caught. `CancelledError` (a client disconnect under the BaseHTTPMiddleware `request_id` middleware at app.py:1109, or shutdown) skips `_settle`. After that `scan_values()` returns None until the next admin credential write. Every `page_data` tool then answers "tool output unavailable" and nothing is logged. Reproduced.
- Fix: Settle on cancellation. Either shield the `to_thread` future and settle in a done-callback, or use `except BaseException: self._settle(gen, None, exc); raise`. Add a test that cancels a slow rebuild and checks that the holder recovers, or is marked failed with a log line.

### M-3 CIMD support is advertised more widely than it works
- File: `agent_sdk/routes/oauth.py:246` (`client_id_metadata_document_supported = True`)
- Problem: The flag is set whenever the assertion grant is on. But only the pre-registered Claude CIMD client id works, because the server fetches no CIMD documents. (a) If the operator drops `CLAUDE_CIMD_CLIENT_ID` from AGENT_SDK_OAUTH_ASSERTION_CLIENT_IDS (app.py:908), the flag is still set, and Claude's authorize returns 400. (b) Other CIMD-capable MCP clients, which used DCR (dynamic client registration) before, now send their URL client_id and get the "unknown client" page. (c) Plain Claude.ai connections move from DCR to the static client, where `mark_consented` does nothing. So with IdP off, every connection needs admin approval. None of this is documented.
- Fix: Advertise the flag only when `store.is_static_client(CLAUDE_CIMD_CLIENT_ID)` is true, and test the custom-list case. Document (b) and (c) in docs/security.md and docs/deployment.md. Raise the interop cost on #294 for a follow-up ruling on ruling item 1. Do not remove the flag in a fix round.

### M-4 Admins cannot list or fully revoke assertion-grant users
- Files: `agent_sdk/routes/admin.py:353`, `agent_sdk/auth/oauth_tokens.py:902`
- Problem: (1) The `{user}` path segment cannot hold a `/`, so an `<iss>#<sub>` key never reaches `revoke_user`. (2) `list_identities()` reads only refresh rows, and this grant writes none, so these users never appear in the admin list. (3) After a revoke, the next ID-JAG assertion mints a new token at once. docs/security.md says "revoking the user drops tokens held in this process" with no caveat. Deferred earlier as group-E M-2.
- Fix: Use `{user:path}`, or take the user from the body or a query parameter. Make `list_identities()` include live access-only tokens that carry a user. In docs/security.md and DESIGN.md §5.5, say that a revoke ends only the current token, and that the real cut-off is removing the issuer or domain, or the user at the issuer. Or file a follow-up for a per-user deny list. Add admin-API revoke tests for a `claude:` key and an `<iss>#<sub>` key.

### M-5 No cap on how long an assertion can live
- File: `agent_sdk/auth/id_jag.py:286` (line 291 in a later round)
- Problem: Nothing limits `exp - iat` or `exp - now`. Each jti is held until exp + 60 s in a single 10,000-entry store that refuses new entries when full. Long-lived assertions can fill it, and then every grant fails with `store_full`. After a restart, such an assertion can be replayed for its whole lifetime. Claude assertions expire within minutes, so a cap refuses no real traffic. Deferred earlier as group-E M-3.
- Fix: Before the jti add, refuse with invalid_grant (reason `lifetime`) when the lifetime is over a fixed cap, such as 300 to 600 s plus leeway. Add a test with exp a year ahead and one at the cap. Document the cap in docs/security.md.

### M-6 Refused MCP requests still refresh the session in the LRU table
- File: `agent_sdk/routes/mcp.py:2025` (POST peek; GET peek at about line 2168)
- Problem: The GH-295 acceptance check says a refused request leaves `_sessions(app)` unchanged. Both peeks run with the default `touch=True`. So an in-table session that is then refused (400 version mismatch, or GET 429) gets a new last-seen time and moves to the end of the LRU order. That changes which sibling the per-identity cap evicts next. The tests cover only ids that are not in the table.
- Fix: Peek with `touch=False` in `mcp_post` and `mcp_get`. In `_commit_revived_session`, refresh last-seen and call `move_to_end` for an id already in the table. Add a test that a live session given a 400 has the same (last_seen, order) before and after.

### M-7 IdP sign-in refusal of reserved user ids is not flagged as a behaviour change
- File: `agent_sdk/auth/oidc.py:397`
- Problem: The ruled refusal (issues/294#issuecomment-7294987897) of a `sub` starting with `claude:` or containing `#` runs on every `AGENT_SDK_OAUTH_IDP=oidc` deployment, even when the assertion grant is off. Existing users with such ids are locked out after upgrade. The CHANGELOG mentions it only inside the GH-294 "Added" entry.
- Fix: Keep the behaviour. Add a `### Changed` entry under [Unreleased]. It should name the refusal, say it applies with or without the grant, and point to the `idp sign-in refused: reserved user id class` log line. Add the same note in docs/security.md under IdP sign-in.

### M-8 IdP role and group gates do not apply to assertion-grant callers, and the docs do not say so
- File: `docs/security.md:116`
- Problem: `AGENT_SDK_OAUTH_IDP_REQUIRED_ROLE` and `_REQUIRED_GROUP` are enforced only in `OidcRelyingParty` (oidc.py:406). Assertion callers skip them. The only gate for them is the email domain list. The docs say only "independent of AGENT_SDK_OAUTH_IDP".
- Fix: Add one sentence to docs/security.md and the ADR-003 addendum. Optionally log a boot warning when both an IdP role or group gate and assertion issuers are set.

### M-9 ADR and docs cite one ruling for the whole GH-294 design
- File: `workspace/adr/a003-oauth-idp-sign-in.md:324` (also the CHANGELOG Added entry and docs/security.md)
- Problem: All three cite comment 7294987897 for everything, including the admin-approved Claude per-connection key. That comment does not cover the connection key.
- Fix: Cite 7273986382 for the grant, 7279973002 for the static CIMD client, and 7294987897 for email_verified and the IdP key separation. Mark the connection key as pending until it has its own ruling URL (see RT-001).

### M-10 Missing no-leak log checks on some refusal branches
- File: `tests/test_gh294_assertion_grant.py:470` and `:643`, `:659`
- Problem: The SI-2 acceptance check (wave line 91 / AC 82) asks for a `capture_agent_sdk_logs` no-leak check on every invalid_grant, invalid_client, invalid_target and unsupported_grant_type branch. The replay test, `test_jti_store_full_refuses_and_keeps_live_jti` and `test_no_client_id_is_invalid_grant` check only the class or status. `test_missing_assertion` puts no marker in the input, never checks the response text, and accepts either `invalid_request` or `invalid_grant`.
- Fix: Wrap each in the capture. Put a marker in the refused input (LRN-588), and assert that the token, SUB_MARK, EMAIL_MARK and GOOD_EMAIL are absent from every record and from `r.text`. Reuse the marker loop from `test_refusal_is_generic_invalid_grant`. Pin `test_missing_assertion` to `invalid_request`.

## Low

### L-1 `_commit_revived_session` result is ignored
- File: `agent_sdk/routes/mcp.py:612` (calls at :2039 POST and :2211 GET)
- Problem: In `mcp_get`, `await _prune_get_streams` runs between the peek and the commit. If a DELETE denies the id in that gap, the commit logs "not revived", but GET still opens a 200 stream for a terminated, unregistered session. POST has the same unchecked result.
- Fix: Return the version or a bool. Answer the same static 404 "session not found" when it fails. Add a test that DELETEs during a stubbed `_prune_get_streams`.

### L-2 Unused sync `PageSecrets.rebuild()` duplicates the generation logic
- File: `agent_sdk/app.py:172`
- Problem: Only `tests/test_gh297_page_secret_rebuild.py:121` calls it. Production uses `rebuild_async`. The two can drift.
- Fix: Remove it and move the test to `rebuild_async`, or share one `_begin()` / `_settle()` body.

### L-3 Component registry rows are stale
- File: `workspace/components/README.md:140`
- Problem: C-147, C-148 and C-151 still say "planned", though they landed in `agent_sdk/auth/id_jag.py`. C-024 still says "store planned". C-142 names `effective_tool_visibility`, which does not exist. `card_emits` (`agent_sdk/routes/agent_card.py`) and `_commit_revived_session` are not registered (LRN-236).
- Fix: Mark them present. Point C-142 at `ToolEntry.visibility` and `ToolEntry.app_only`. Register the two helpers, or extend C-054.

### L-4 Non-Claude issuer key host check ignores the port
- File: `agent_sdk/auth/id_jag.py:168`
- Problem: A `jwks_uri` on the issuer host but on another port is accepted. The Claude rule refuses ports, and ruling item 9 allows nothing wider.
- Fix: Compare scheme, host and effective port. Add a test with a different port.

### L-5 `validate_audience` ignores only a trailing slash
- File: `agent_sdk/auth/oauth_tokens.py:263`
- Problem: The EMA rules also ignore host letter case and a default port. `https://MCP.example.com:443/mcp` gets invalid_target. The bug is older than this wave, but the new grant is bound to the EMA text.
- Fix: Lowercase the host and drop a default `:443` in the shared check. Add tests.

### L-6 Discovery-level test missing for a key host that differs from the issuer
- File: `tests/test_gh152_oidc_rp.py:599`
- Problem: The test calls `oidc.fetch_json` directly. It never drives `OidcRelyingParty` discovery to a second host.
- Fix: Add an RP-level test: the second host maps to a private IP, and verification fails with `IdpUnavailable` with no request to that host.

### L-7 A malformed `connection` field fails open
- File: `agent_sdk/auth/oauth_tokens.py:148`
- Problem: `_as_connection` turns a bad value into None, so rotation mints with the shared (kind, client_id) binding. Tasks and MCP sessions then become visible across connections.
- Fix: For a static client with a present but malformed `connection`, refuse rotation (for example `_revoked('malformed_connection', ...)`). Add a test.

### L-8 Token-issue log line cannot tell URL client ids apart
- File: `agent_sdk/routes/oauth.py:1178`
- Problem: `client_id[:8]` is always `https://`. The code-grant line has the same problem for the static Claude client.
- Fix: Log the host or a short hash through `safe_error_text`.

### L-9 Email check uses Unicode lowercasing
- File: `agent_sdk/auth/id_jag.py:93`
- Problem: `str.lower()` can fold non-ASCII letters to ASCII (the Kelvin sign K becomes `k`). A trusted issuer's email could then pass an ASCII domain entry or share a user key with another mailbox.
- Fix: Refuse non-ASCII emails with `email_invalid` in `IdJagVerifier._identity`. Add tests for a Kelvin-sign domain and a dotted capital I.

### L-10 Unsupported grant_type message omits jwt-bearer
- File: `agent_sdk/routes/oauth.py:1262`
- Problem: With the grant on, the message still says "authorization_code or refresh_token".
- Fix: Keep the old text when the grant is off. When `_id_jag(request)` is set, use a text that includes jwt-bearer, or a generic one.

### L-11 `typ` header matched exactly
- File: `agent_sdk/auth/id_jag.py:221`
- Problem: RFC 7515 allows `application/oauth-id-jag+jwt`, and media types ignore case. Both forms are refused with `bad_typ`.
- Fix: Lowercase the value and strip an optional `application/` prefix. Add tests for both forms.

### L-12 Claude CIMD client id is defined twice
- File: `agent_sdk/config.py:256` and `agent_sdk/app.py:70`
- Problem: If the two strings ever differ, the default config stops pre-registering the Claude client without any error.
- Fix: Define it once and import it in both places.

### L-13 Local `secrets` shadows the module import
- File: `agent_sdk/routes/mcp.py:1372`
- Problem: It hides `import secrets` (mcp.py:131) inside `_attach_page_data`. It is harmless today, but a later `secrets.token_*` call there would break.
- Fix: Rename it to `secret_map` and update the two `find_secret_field` calls.
