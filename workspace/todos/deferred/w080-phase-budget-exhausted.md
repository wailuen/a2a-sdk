# w080 phase redteam budget exhausted

- Resolved 2026-12-03 by hand after the wave: GH-301 reverted (ruling https://github.com/wailuen/a2a-sdk/issues/301#issuecomment-7381217021, not reachable), so every GH-301 item here is moot. GH-302 option b applied (ruling https://github.com/wailuen/a2a-sdk/issues/302#issuecomment-7381217594): skipped-family tokens not listed as access-only, row expiry checked even with a readable cap, null-cap and row-expiry tests added, earliest_created null noted in CHANGELOG, client eviction uses _as_time. GH-303: verify hashes once, KeyError on reorder returns None, on-loop note in verify and resolve_identity docstrings, failed-revoke and race tests added. Docs: duplicate audience bullet merged (hard 401 kept), GH-304 ruling cited in DESIGN.md and ADR a003. Full suite 5973 passed, mypy clean.

- Wave: w080
- Scope: phase
- Date: 2026-12-03
- Rounds: 8

**Instruction:** Fix remaining findings, then re-run /wave w080

## Remaining findings

### RT-001 (high) `CHANGELOG.md:10`

Problem: [SDK] LRN-614 check fails. The GH-301 bullet sits under `### Changed` (it changes what the existing `client_ids` wire field holds) but has no `issues/<N>#issuecomment-` ruling URL (`sed -n 10p CHANGELOG.md | grep -c issuecomment-` is 0). `gh issue view 301 --comments` shows no comments, so this wire-semantics change landed with no recorded developer ruling. The wave header lists rulings only for GH-303 and GH-304.

Fix: Do not invent a URL. Ask the developer to post a ruling comment on https://github.com/wailuen/a2a-sdk/issues/301 approving the client_ids merge (and ideally addressing RT-002), then append `Ruling: https://github.com/wailuen/a2a-sdk/issues/301#issuecomment-<id>.` to line 10 and cite it in DESIGN.md §5.5 identity-list text. If the developer rules that a bug fix to a wire field needs no ruling, record that narrowing of LRN-614 in the wave file instead.

Codify: A wave that changes what an existing wire field holds needs a developer ruling comment on the GH issue before the wave runs, because LRN-614 requires every Changed bullet to cite one.

SDK candidate: true

### RT-002 (medium) `CHANGELOG.md:18`

Quote: `- GH-301: client_ids in GET /admin/api/oauth/identities may now list more than one client for a user who has both a browser sign-in and an assertion token.`

Problem: [SDK] The GH-301 Upgrade note (line 18) and Changed bullet (line 10) describe a user with both a browser sign-in and an assertion token sharing one row. The SDK makes that impossible for current rows: only IdP consent stamps a `user` on a code/refresh row (`agent_sdk/routes/oauth.py:937`; the mint_code calls at :754 and :1019 pass no user), `agent_sdk/auth/oidc.py:397` refuses IdP user keys starting with `claude:` or containing `#`, and every assertion user is `claude:<email>` or `<iss>#<sub>`. `docs/security.md` (Identity bullet) says the two paths never share a key. The merge only fires for pre-v0.32.0 rows or a process still holding an access token for a user whose family row matches. Results also differ per replica since access tokens are per process.

Fix: Reword lines 10 and 18: a browser sign-in and an assertion grant never share a user key and still list as two rows; the merge adds clients from live in-process access tokens whose user key exactly equals a refresh-row user (for example pre-v0.32.0 rows or extra clients of the same IdP user), and merged `client_ids` can differ between replicas.

SDK candidate: true

### RT-003 (medium) `agent_sdk/auth/oauth_tokens.py:889`

Quote: `expiry = _as_time(record.get("expires_at") if raw_cap is None else raw_cap)`

Problem: [SDK] When a row has a readable future `family_expires_at`, `list_identities` never reads the row's own `expires_at`, so a row whose `expires_at` is unreadable or past is listed as a live family. `rotate_refresh` (lines ~662-663: `expiry = _as_time(record.get("expires_at"))`, `if expiry is None or expiry <= now` then delete and refuse) and `_refresh_rows` treat that same row as dead. The GH-302 CHANGELOG bullet (line 14) claims "A row with an unreadable expiry or family cap is skipped as not live", which is false here. The cap-first rule pre-dates the wave and matches the todo AC verbatim, but the docs now overstate it.

Fix: Keep the cap rule and keep `latest_expiry` cap-driven, but add `row_expiry = _as_time(record.get("expires_at"))` and `continue` when `row_expiry is None or row_expiry <= now`, so liveness matches `rotate_refresh`/`_refresh_rows`. Add a test with a future numeric cap and a non-numeric `expires_at` asserting the row is not listed. If the developer rules the current behaviour intended, narrow the CHANGELOG line 14 sentence to the no-cap case.

SDK candidate: true

### RT-004 (medium) `agent_sdk/auth/oauth_tokens.py:1000`

Quote: `self._access.move_to_end(_hash(token))`

Problem: [SDK] GH-303 turns every successful `verify` into a mutation of the unlocked `_access` OrderedDict and adds the first raising access on that path (`move_to_end` raises KeyError if the hash vanished). The exported `agent_sdk.auth.resolve_identity` (`agent_sdk/auth/middleware.py:125`, re-exported in `agent_sdk/auth/__init__.py`) calls `runtime.oauth.verify` synchronously and its docstring tells async callers to use `asyncio.to_thread`. A downstream caller that follows it runs `verify` off the event loop, where a concurrent pop (revoke, `revoke_family`, `_prune_access` on every mint) can turn the bearer check into a KeyError (500), and event-loop scans of `_access` can hit "OrderedDict mutated during iteration". All in-repo callers run on the loop, so no in-repo path is affected today. `verify` also hashes the token three times.

Fix: Compute `token_hash = _hash(token)` once in `verify` and reuse it; wrap the reorder as `try: self._access.move_to_end(token_hash) except KeyError: return None`. Then either guard `_access`/`_codes` with one `threading.Lock`, or state in the `OAuthTokenStore` and `resolve_identity` docstrings that the OAuth store must be called on the event-loop thread and limit the to_thread advice to `api_keys.verify`. Add a test that removes the hash between lookup and reorder and asserts `verify` returns None.

SDK candidate: true

### RT-005 (medium) `tests/test_gh301_identities_merge_clients.py:27`

Quote: `before = store.list_identities()[0]`

Problem: [SDK] The GH-301 AC says `latest_expiry` and `earliest_created` stay driven by refresh families, but `before` is captured after both mints, and B is minted after A with a 1h access TTL against A's longer family expiry. An implementation that folded B's `issued_at` into the min or its `expires_at` into the max would leave both values unchanged and pass. The test cannot catch the AC breach it claims to guard.

Fix: Snapshot `before` after minting A and before minting B; mint B with `now=time.time() - 5` (still live, `issued_at` earlier than A's `created_at`), then assert the route row's `earliest_created` and `latest_expiry` equal the pre-B snapshot.

SDK candidate: true

### RT-006 (low) `tests/test_gh302_identities_bad_time.py:53`

Quote: `store._access.clear()`

Problem: [SDK] Cross-group interaction (GH-302 x GH-300) hidden by the fixture: each seeded user also got a live in-memory access token from `mint_token_pair`, and `_seed` clears `_access`. Without that clear, the bad-`expires_at` and bad-`family_expires_at` users would be listed through the access-only path as `access_only: true, families: 0`, so in production a user whose refresh row is malformed shows as an assertion-style user. The "lists neither bad row" assertion holds only because the map was wiped, and this behaviour is neither tested nor documented.

Fix: Add a test that keeps the access tokens and asserts the intended outcome (listed as `access_only: true`, or not listed), and state that outcome in the GH-302 CHANGELOG bullet or `docs/security.md` revoke text.

SDK candidate: true

### RT-007 (low) `tests/test_gh302_identities_bad_time.py:47`

Quote: `def set_cap(r):`

Problem: [SDK] The GH-302 AC names the stored `"family_expires_at": null` case (falls back to `expires_at`, same as line ~606), but no test writes a null cap. A future change from `raw_cap is None` to a truthiness check, or a fallback from a bad cap to `expires_at`, is only caught for the bad-cap row.

Fix: Add a case that overwrites a good row with `"family_expires_at": None` and a future `expires_at`, and assert the user is listed with `latest_expiry` equal to that `expires_at`.

SDK candidate: true

### RT-008 (low) `agent_sdk/auth/oauth_tokens.py:880`

Quote: `"""Per-user summaries of live refresh families, plus users holding only`

Problem: [SDK] The `list_identities` docstring, DESIGN.md §5.5 operator-revocation text (line ~457) and the `docs/security.md` GH-300 revoke bullets still describe only refresh rows plus access-only users. None says a refresh row's `client_ids` now also include the clients of that user's live in-process access tokens (GH-301) while `families`, `earliest_created` and `latest_expiry` stay refresh-only.

Fix: Add one sentence to the docstring and to DESIGN.md §5.5: for a user with a live refresh family, `client_ids` also includes clients of that user's live access tokens held in this process (exact user-key match, GH-301); the other fields stay refresh-only.

SDK candidate: true

### RT-009 (low) `docs/security.md:33`

Quote: `- Token audience (GH-304): a token minted for either the issuer origin or`

Problem: [SDK] The new GH-304 bullet duplicates the existing `**Audience**` bullet at line 114 in the same `## OAuth 2.1` section (same two-value set, same bare-origin reason, same privilege-boundary claim). Only line 114 states that any other audience is a hard 401, and only line 33 cites the rulings, so the section now has two sources of truth that can drift.

Fix: Merge them: add "anything outside the two values is a hard 401" to the line 33 bullet and reduce line 114 to a pointer, keeping the 7370223649 and 7232996065 citations in line 33.

SDK candidate: true

### RT-010 (low) `agent_sdk/auth/oauth_tokens.py:388`

Quote: `evictable.append((float(record.get("created_at") or 0.0), cid))`

Problem: [SDK] Pre-existing, same class as GH-302 in the same file: the client-registration eviction pass calls raw `float()` on a stored client's `created_at`. One client record with a non-numeric `created_at` raises ValueError, so every dynamic client registration while the store is at capacity fails instead of evicting.

Fix: Use `_as_time(record.get("created_at"))` and treat None as 0.0 so the bad row is evicted first, matching the corrupt-row branch above; add a regression test at capacity with a non-numeric `created_at`.

SDK candidate: true
