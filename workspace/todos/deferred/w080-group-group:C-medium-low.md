# w080 — unit:group:C — deferred medium/low findings

- Resolved 2026-12-03 by hand after the wave: GH-301 reverted (ruling https://github.com/wailuen/a2a-sdk/issues/301#issuecomment-7381217021, not reachable), so every GH-301 item here is moot. GH-302 option b applied (ruling https://github.com/wailuen/a2a-sdk/issues/302#issuecomment-7381217594): skipped-family tokens not listed as access-only, row expiry checked even with a readable cap, null-cap and row-expiry tests added, earliest_created null noted in CHANGELOG, client eviction uses _as_time. GH-303: verify hashes once, KeyError on reorder returns None, on-loop note in verify and resolve_identity docstrings, failed-revoke and race tests added. Docs: duplicate audience bullet merged (hard 401 kept), GH-304 ruling cited in DESIGN.md and ADR a003. Full suite 5973 passed, mypy clean.

- Wave: w080
- Scope: unit:group:C
- Date: 2026-12-03

Non-blocking — these did not block w080's archive. Address opportunistically or fold into a future wave.

## RT-001 (medium) — `agent_sdk/auth/oauth_tokens.py:1000`

GH-303 adds the first access in OAuthTokenStore.verify that raises when the key is missing (move_to_end raises KeyError, while the earlier get and pop(..., None) do not), and it makes every successful verify mutate the unlocked OrderedDict. The exported public helper agent_sdk.auth.resolve_identity (agent_sdk/auth/middleware.py:125, re-exported in agent_sdk/auth/__init__.py) calls runtime.oauth.verify synchronously, and its docstring tells async callers to run it through asyncio.to_thread. A downstream agent that follows that docstring runs verify on a worker thread. There, a revoke, refresh-family revoke or expiry prune on the event loop that pops the same hash between the get at line 991 and line 1000 makes verify raise KeyError on the bearer path (a 500, not a clean None). Event-loop scans of the map (the list comprehensions at ~844, ~862, ~964 and _prune_access at ~1067) can also hit 'OrderedDict mutated during iteration' when a threaded verify reorders the map mid-scan. The expiry pop at ~995 already mutated, so this hazard is wider now, not new. Every in-repo call site (middleware _resolve_identity line 149, admin and oauth routes) runs on the event loop, so no in-repo path is affected today. No test covers verify running off the loop.

Merged duplicate: RT-003 (medium, same file and line, same race). Its extra detail: a reproduction confirmed that move_to_end during items() iteration raises `RuntimeError: OrderedDict mutated during iteration`, and _prune_access runs on every mint.

- Quote: `        self._access.move_to_end(_hash(token))`
- Fix: In verify, compute token_hash = _hash(token) once and reuse it for the get, the expiry pop and the reorder. Wrap the reorder so a concurrent removal fails closed: try: self._access.move_to_end(token_hash) except KeyError: return None. Then pick one thread rule and write it down: either guard every _access/_codes mutation and iteration with one threading.Lock held by OAuthTokenStore, or state in the OAuthTokenStore and resolve_identity docstrings (and the module docstring) that the OAuth store must be called only on the event loop thread, and change resolve_identity so its to_thread advice covers only api_keys.verify. Add a test that removes the hash between lookup and reorder (for example a dict subclass or monkeypatched get) and asserts verify returns None and does not raise. If the lock route is taken, also add a test that calls verify from a thread while another thread mints.
- Codify: An unlocked OrderedDict reorder (move_to_end) on a bearer-check path must tolerate a concurrent removal, and the store's thread rule must agree with any public helper that tells callers to use asyncio.to_thread. Turning a read path into a mutating path on a shared OrderedDict needs a check of every thread a public caller may run it in.
- SDK candidate: yes
