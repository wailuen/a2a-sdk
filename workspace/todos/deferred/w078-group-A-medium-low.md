# w078 — deferred medium/low findings (unit:A)

- Wave: w078
- Scope: unit:A
- Date: 2026-12-01

Non-blocking — these did not block w078's archive. Address opportunistically or fold into a future wave.

Findings were deduped by file + description across all redteam rounds.

## Medium

### M1 (RT-001) — tests/test_gh295_revive_after_checks.py:97 — deny-set test passes whatever the refused request does [sdkCandidate]
- Quote: `held = [s for s in (scene.revivable, scene.sibling, scene.other) if deny.contains(s)]`
- Issue: The GH-295 AC asks for a test that the deny set is unchanged after both the GET 429 and the POST 400 refusals. test_refused_request_leaves_deny_set_unchanged covers only POST 400. It also checks only three ids that _scene never denies, so `held` is [] before and after, and the assertion passes whatever the refused request does to the deny set.
- Fix: Seed the deny set first: DELETE one owned session, or initialize with a presented id so it gets replaced. Snapshot the whole store (its entries and length) before the refused request, then assert it is equal afterwards. Do this for both the GET 429 case (via _refused_get) and the POST 400 case. Add a mutation control: stub _deny_session or _deny_set().add to fire during the peek, and confirm the test fails.

## Low

### L1 (RT-002) — agent_sdk/routes/mcp.py:612 — commit result ignored; GET can serve a just-terminated id [sdkCandidate]
- Quote: `def _commit_revived_session(app: Any, session_id: str, owner: str) -> None:`
- Issue: _commit_revived_session throws away the result of _revive_session(peek=False), and both routes go on serving the request even when the commit refused the id. In mcp_get there is an `await _prune_get_streams(streams)` between the peek and the commit. Today it never actually yields, because release() is a plain coroutine. If it ever does yield, a DELETE running at the same time can deny the id in that gap, and GET then opens a 200 stream for a terminated session. That breaks the MCP 2025-06-18 rule that a terminated id MUST get 404. Peek and register were one atomic step before GH-295.
- Fix: Return the revived version (or a bool) from _commit_revived_session. In mcp_get and mcp_post, answer the same static 404 'session not found' when the commit returns None. Or have the commit call _check_mcp_session(..., peek=False) again so the deny-set and expiry checks run in the same synchronous step as the registration.

### L2 (RT-003) — agent_sdk/routes/mcp.py:622 — peek defaults to False, the unsafe mode [sdkCandidate]
- Quote: `def _check_mcp_session(`
- Issue: After GH-295, every production caller of _check_mcp_session passes peek=True, but the default is still peek=False, which registers before any admission check (the GH-295 bug). A new caller that forgets the flag brings the bug back without notice. The docstrings of _check_mcp_session and _session_alive still say the resolver revives, without saying that callers must commit after their checks.
- Fix: Make peek a required keyword, or default it to True. Update both docstrings to say the resolver only peeks and that the route must call _commit_revived_session after its 429/400 checks (LRN-513: one shared resolver, so the call sites cannot drift).

### L3 (RT-004) — tests/test_gh295_revive_after_checks.py:120 — GET positive control leaks its task and checks too little [sdkCandidate]
- Quote: `task.cancel()`
- Issue: The GET positive control (test_get_passing_checks_revives_and_logs) cancels the streaming task and never awaits it, so the task can leak or trigger a 'Task was destroyed but it is pending' warning. It also never checks that the GET was accepted (no 404 or 429) or that the sibling was evicted by the per-identity cap. The POST positive control does check eviction.
- Fix: Use the existing _get helper (it returns None when the stream is accepted) and assert its result is None. Assert that scene.sibling is no longer in _sessions(app). Await the cancelled task inside contextlib.suppress(asyncio.CancelledError).

### L4 (RT-005) — tests/test_gh295_revive_after_checks.py:125 — mutation check covers POST 400 only [sdkCandidate]
- Quote: `async def test_mutation_early_register_is_caught(client: httpx.AsyncClient, monkeypatch) -> None:`
- Issue: The mutation check required by the SI-5 line (LRN-605) runs only for the POST 400 path. Nothing shows the GET 429 assertions fail when the commit moves back before the 429 checks. Only the per-identity GET 429 is tested; the global _MAX_GET_STREAMS 429, which also comes before the commit, is not.
- Fix: Add a GET version of the mutation test: force peek=False, run _refused_get, and assert after != before and the future is done. Add a refused-GET case that monkeypatches _MAX_GET_STREAMS to 0 and asserts the table, the deny set and the log are unchanged.

### L5 (RT-006) — agent_sdk/routes/mcp.py:2025 — refused requests still touch last-seen (pre-existing) [sdkCandidate]
- Quote: `live_version = _check_mcp_session(request.app, presented_session, owner, peek=True)`
- Issue: This predates GH-295. The POST and GET peeks still run with touch=True, so a request on a session already in the table that is then refused with 400 (version mismatch) or 429 refreshes that session's last-seen time and moves it to the end of the LRU order. That changes _sessions(app), which goes against the literal AC ('a refused request leaves _sessions(app) ... unchanged') and the GH-273 reason for touch=False ('a request rejected here must not refresh the session's last-seen'). It also shifts which sibling the per-identity cap evicts next.
- Fix: Peek with touch=False in both routes, and move the touch into the commit step (in _commit_revived_session, refresh last-seen and move_to_end when the id is already in the table), so it runs only after the 400/429 checks pass.
