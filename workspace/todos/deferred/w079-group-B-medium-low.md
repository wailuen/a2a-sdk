# w079 — group B deferred medium/low findings

- Wave: w079
- Scope: unit:B
- Date: 2026-12-02

Non-blocking — these did not block w079's archive. Address opportunistically or fold into a future wave.

Findings were deduped by file + description across all redteam rounds. Where two rounds reported the same defect, the higher severity is kept and both fixes are merged. All are SDK candidates.

## 1. [medium] docs/security.md:47 — revoke scope wording wrong (refresh is store-wide)

- Quote: `  families on this replica only. It does not keep the user out: Claude.ai can`
- Rounds: RT-002 (round A), RT-001 (round B)
- Problem: The GH-300 revoke paragraph says revoke ends access tokens and refresh families "on this replica only". Refresh families live in the shared credential store (`revoke_user_counts` calls `self._store.delete(NS_OAUTH_REFRESH, ...)` and `revoke_family`), and DESIGN.md says "refresh is refused everywhere". Only in-memory access tokens are per replica. The CHANGELOG GH-300 Fixed bullet also says "Access tokens live per replica, so revoke on each replica", which an operator behind a load balancer cannot follow.
- Fix: Reword to: "Revoke deletes every refresh family for the user (refused on every replica) and drops the user's access tokens held by this replica. Other replicas keep honouring access tokens they hold until they expire (`AGENT_SDK_OAUTH_ACCESS_TTL_SECONDS`)." In CHANGELOG.md, replace "so revoke on each replica" with the same expiry statement.
- Codify: Revocation docs must separate shared-store state (refresh families, refused everywhere) from per-process state (in-memory access tokens), and must match DESIGN.md on that point. Do not put one scope word on both.

## 2. [medium] agent_sdk/auth/oauth_tokens.py:958 — revoke count includes expired access tokens

- Quote: `        dropped = {h for h, rec in self._access.items() if rec.user == user}`
- Rounds: RT-003 (medium), RT-003 (low)
- Problem: `revoke_user_counts` counts expired access records not yet pruned (`_prune_access` runs only on mint). Probe: token minted with now=1.0 for `u2` is hidden from `list_identities()`, yet `revoke_user_counts('u2')` returns (0, 1). The route and console toast report a revoked token for a user the list never showed.
- Fix: Pop all matching hashes (or call `self._prune_access()` first) but count only live ones, using the same `expires_at > _now()` filter as `list_identities`. Add to `test_revoke_user_counts_and_expired_not_listed`: `revoke_user_counts('u2') == (0, 0)` for a user with only an expired token.
- Codify: A count returned to operators must apply the same liveness filter as the list it pairs with.

## 3. [medium] tests/test_gh300_assertion_user_admin.py:93 — access-only aggregation untested past one token

- Quote: `async def test_revoke_user_counts_and_expired_not_listed(c):`
- Rounds: RT-004 (medium), RT-005 (low)
- Problem: No test gives one access-only user two tokens, so min `earliest_created`, max `latest_expiry`, the `client_ids` merge and a revoke count above 1 are never checked. The mixed case (refresh-family user who also holds an extra live access token) is untested too. The GET list call in `test_access_only_users_listed_and_revoked` sits outside `capture_agent_sdk_logs`, so only the DELETE path has the log-absence check.
- Fix: Add a test minting two `refresh=False` tokens for one user (client ids c1/c2, now T and T+10); assert one row with `client_ids == ['c1','c2']`, `earliest_created == T`, `latest_expiry ==` the later expiry, and `revoke_user_counts == (0, 2)`. Add a test minting a refresh pair plus an extra `refresh=False` token for the same user; assert one row with `access_only is False` and `families == 1`. Move the GET list call inside the `capture_agent_sdk_logs` block.

## 4. [low] agent_sdk/routes/admin.py:353 — `{user:path}` admits an empty user

- Quote: `@router.delete("/admin/api/oauth/identities/{user:path}", dependencies=[Depends(require_admin)])`
- Rounds: RT-005 (round A), RT-002 (round B)
- Problem: Starlette's path converter regex is `.*`. Probe: `DELETE /admin/api/oauth/identities/` with an admin key returns 200 `{"user":"","revoked":0,"access_tokens":0}` and writes a WARNING `oauth user revoked by admin user=` audit line. Before, `{user}` (`[^/]+`) never matched, so the call got 404/405. Auth is still enforced; noise, not a bypass.
- Fix: At the top of `revoke_oauth_identity`, raise `HTTPException(404)` when `user` (or `user.strip()`) is empty, before `revoke_user_counts` and the log line. Add a test that DELETE on the trailing-slash URL is not 200 and writes no "oauth user revoked by admin" record.
- Codify: Widening a route param to `{x:path}` also admits the empty string; the handler must reject it before side effects or audit logs.

## 5. [low] tests/test_gh300_assertion_user_admin.py:113 — SI-5 service-key check can silently skip

- Quote: `        _, svc = c.app.state.auth.api_keys.mint("svc", admin=False, service=True)` / `    except TypeError:`
- Rounds: RT-006 (round A), RT-004 (round B)
- Problem: The service-key mint sits in `try/except TypeError` and is appended only `if svc`. `ApiKeyStore.mint` already takes `service=` (`agent_sdk/auth/api_keys.py:90`), so the guard is dead code. A signature change would silently drop the SI-5 refusal check and the test would stay green. An SI test must fail closed.
- Fix: Remove the try/except and the `if svc:` guard. Mint the service key directly and always include it in `callers`.

## 6. [low] CHANGELOG.md:10 — GH-299 "Ruling:" cites bare issue URL

- Quote: `... Ruling: https://github.com/wailuen/a2a-sdk/issues/299. Issue: https://github.com/wailuen/a2a-sdk/issues/299. ...`
- Rounds: RT-007
- Problem: The GH-299 entry (written by group A, in group B's scoped file) cites the bare issue URL as the ruling. The developer-approved ruling in the wave file is https://github.com/wailuen/a2a-sdk/issues/299#issuecomment-7349898441 (LRN-357/LRN-436 citation rule).
- Fix: Change "Ruling: https://github.com/wailuen/a2a-sdk/issues/299." to "Ruling: https://github.com/wailuen/a2a-sdk/issues/299#issuecomment-7349898441."
