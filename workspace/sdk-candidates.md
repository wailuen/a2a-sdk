# SDK issue candidates — w075 (2026-11-29)

These critical/high findings from wave w075 are classified as
SDK-level. Status is re-checked against the final tree: fixed-in-wave candidates were
already fixed by this wave; run `/sdk-issue-scan` on the still-open ones to file them on
`wailuen/a2a-sdk`. One confirmation per filing — nothing is filed automatically.

## Candidate 1: On A2A and AG-UI the agent loop checks tool access only after it resolves reuse fields ($ref:/$raw:). A caller with no access to a gated tool gets the reuse error, not the fixed refusal 'You do not have access to this tool.'. MCP checks access first inside invoke_any, so the surfaces answer the same call differently. A refused call also still bumps reuse_reject_counts and can emit reuse_substitution audit events for a call that never ran. Fix: call enforce_tool_access right after registry.get(tc.name), before the reuse block, and add an A2A test that fails if the check moves back down.
- Severity: high
- Component: sdk/loop
- File: agent_sdk/agent/loop.py
- Status: still-open
- Rationale: SDK internals: the shared agent loop dispatch path in agent_sdk/agent/loop.py breaks the access-refusal ruling across protocol surfaces, which is a security and cross-surface parity bug in the SDK itself.

## Candidate 2: The SDK test for GH-288 is meant to show that a rotated-out token gets the same accept/refuse result through build_app() as before. The 'rotated' case only checks the new token nxt. It never sends the rotated-out access token or the rotated-out refresh token. A regression in verify() that wrongly accepts or refuses the old token would pass unnoticed. Fix: assert the old access token still returns 200, and that the old refresh token gets today's invalid_grant/reuse result.
- Severity: high
- Component: protocol/oauth
- File: tests/test_gh288_identity_claims.py
- Status: still-open
- Rationale: Coverage gap in the SDK's own OAuth token verification tests (token rotation via agent_sdk/auth/oauth_tokens.py and routes/oauth.py), not an agent-domain test and not wave process hygiene.
