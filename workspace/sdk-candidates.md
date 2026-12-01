# SDK issue candidates — w078 (2026-12-01)

These critical/high findings from wave w078 are classified as
SDK-level. Status is re-checked against the final tree: fixed-in-wave candidates were
already fixed by this wave; run `/sdk-issue-scan` on the still-open ones to file them on
`wailuen/a2a-sdk`. One confirmation per filing — nothing is filed automatically.

## Candidate 1: The page secret map rebuild now runs off the event loop. Between store.set and the end of the rebuild, scan_values() returned the old map, so a tool call carrying the just-written secret could pass the scan with _meta attached. This broke the GH-291 fail-closed rule. The working tree now has a _settled_gen field, which looks like the fix; confirm a pending rebuild counts as stale and a test holds the build mid-flight.
- Severity: high
- Component: security
- File: agent_sdk/app.py
- Status: fixed-in-wave
- Rationale: SDK internal: the page-secret scan in agent_sdk/app.py guards secret leaks on the MCP tool path. Lesson: an awaited off-loop refresh of a security map must fail closed until it settles.

## Candidate 2: The GH-298 test for an agent with no visibility set spot-checked a few agent card fields, not the byte-identical card the acceptance rule asks for. The working tree now compares JSON dumps against a reference, so this looks fixed. Confirm the reference uses the old emits expression and covers a Tier 2 emitter.
- Severity: high
- Component: protocol/a2a
- File: tests/test_gh298_card_app_only_emits.py
- Status: fixed-in-wave (tests/test_gh298_card_app_only_emits.py:142 compares the full card JSON)
- Rationale: SDK test of the agent card wire. Lesson: a byte-identical requirement needs a serialized comparison to a reference built the old way.

## Candidate 3: The ID-JAG assertion decode caught only PyJWTError. A header alg that does not match the key type of the named kid made PyJWT raise TypeError, so the unauthenticated /oauth/token route returned 500 instead of invalid_grant. The working tree now catches (PyJWTError, TypeError, ValueError) in id_jag.py. Check that oidc.py validate_id_token_claims got the same guard and that alg/key mismatch test cases exist.
- Severity: high
- Component: protocol/oauth
- File: agent_sdk/auth/id_jag.py
- Status: fixed-in-wave
- Rationale: SDK OAuth token route (agent_sdk/auth/id_jag.py, agent_sdk/auth/oidc.py). Lesson: a JWT decode on an unauthenticated route must map every library exception to the protocol error.

## Candidate 4: With IdP sign-in off, the pre-registered shared Claude client made every admin-approved authorization_code connection share one identity binding. Tasks, rate limits and admission were then shared across unrelated Claude users. The working tree now refuses that client at /oauth/authorize when IdP sign-in is off (_static_client_refused), which removes the shared binding but is not yet ruled on.
- Severity: high
- Component: security
- File: agent_sdk/app.py
- Status: resolved-by-ruling (https://github.com/wailuen/a2a-sdk/issues/294#issuecomment-7313399763: refusal ratified, per-connection key rejected, boot warning added in agent_sdk/app.py)
- Rationale: SDK identity binding for OAuth clients. Lesson: a client id shared by every user of a platform must never mint tokens with no user.

## Candidate 5: An earlier fix put a synthetic consent:<random> user on admin-approved Claude client tokens. That passed the no_user check in OAuthTokenStore.rotate_refresh, so tokens kept refreshing after IdP sign-in was switched on, bypassing the IdP role gate. The current tree no longer has the consent: prefix in oauth.py, so this looks superseded by the refusal. Keep the lesson.
- Severity: high
- Component: security
- File: agent_sdk/routes/oauth.py
- Status: fixed-in-wave
- Rationale: SDK OAuth token store and authorize route. Lesson: a synthetic user id used to separate owners must never satisfy a 'signed in at the IdP' check.

## Candidate 6: The GH-295 test that a refused MCP request leaves the deny set unchanged checked ids that were never denied, and only covered POST 400, not GET 429. The working tree now seeds the deny set and snapshots it, so this looks partly fixed. Confirm the GET 429 path and the global stream cap each have a mutation check.
- Severity: high
- Component: protocol/mcp
- File: tests/test_gh295_revive_after_checks.py
- Status: fixed-in-wave
- Rationale: SDK test for the MCP session route. Lesson: a 'state unchanged' test must seed the state so it can fail, and must cover every route the rule names.

## Candidate 7: GH-294 still has no developer ruling on how to separate connections of the shared Claude client. The code ships an interim refusal: with IdP sign-in off, GET and POST /oauth/authorize answer unauthorized_client for the Claude client id. Side effect: with the assertion grant on, the server also advertises client_id_metadata_document_supported, so a Claude.ai browser connect that picks that route is refused where it used to work through dynamic registration and an admin key. This blocks the v0.32.0 release until ruled.
- Severity: high
- Component: protocol/oauth
- File: agent_sdk/routes/oauth.py
- Status: resolved-by-ruling (https://github.com/wailuen/a2a-sdk/issues/294#issuecomment-7313399763: refusal ratified, per-connection key rejected, boot warning added in agent_sdk/app.py)
- Rationale: Open SDK design decision in the OAuth authorize route that changes the identity binding and connector behavior. Needs a ruling, not a code fix.

## Candidate 8: With AGENT_SDK_OAUTH_ASSERTION_ISSUERS set and IdP sign-in off, the server metadata says client_id_metadata_document_supported=true and pre-registers the Claude client id, but /oauth/authorize refuses that id. A Claude.ai connector that prefers the metadata document route may fail and never fall back to dynamic registration. Not yet probed live. Suggest a boot warning or refusal for this setting mix, plus a live Claude.ai add-connector test before release.
- Severity: high
- Component: protocol/mcp
- File: agent_sdk/routes/oauth.py
- Status: resolved-by-ruling (https://github.com/wailuen/a2a-sdk/issues/294#issuecomment-7313399763: refusal ratified, per-connection key rejected, boot warning added in agent_sdk/app.py)
- Rationale: MCP connector OAuth flow: a feature flag advertises a registration path that is refused in one deployment mode.
