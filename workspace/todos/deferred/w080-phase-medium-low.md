# w080 phase redteam: medium/low findings

- Resolved 2026-12-03 by hand after the wave: GH-301 reverted (ruling https://github.com/wailuen/a2a-sdk/issues/301#issuecomment-7381217021, not reachable), so every GH-301 item here is moot. GH-302 option b applied (ruling https://github.com/wailuen/a2a-sdk/issues/302#issuecomment-7381217594): skipped-family tokens not listed as access-only, row expiry checked even with a readable cap, null-cap and row-expiry tests added, earliest_created null noted in CHANGELOG, client eviction uses _as_time. GH-303: verify hashes once, KeyError on reorder returns None, on-loop note in verify and resolve_identity docstrings, failed-revoke and race tests added. Docs: duplicate audience bullet merged (hard 401 kept), GH-304 ruling cited in DESIGN.md and ADR a003. Full suite 5973 passed, mypy clean.

- Wave: w080
- Scope: phase
- Date: 2026-12-03

Non-blocking — these did not block w080's archive. Address opportunistically or fold into a future wave.

Findings accumulated across every phase redteam round, deduped by file + description. Where several rounds raised the same issue, the merged entry lists the original round IDs and keeps the highest severity.

---

## P-01 (medium) Browser user with an unreadable refresh row is listed as an assertion user

- Files: `agent_sdk/auth/oauth_tokens.py:911` (`refresh_users = set(users)`), `tests/test_gh302_identities_bad_time.py:53` (`store._access.clear()`)
- Raised as: RT-002 (oauth_tokens.py), RT-002/RT-003/RT-004/RT-006 (test seed), several rounds. sdkCandidate: true.
- Problem: GH-302 skips a refresh row whose `expires_at` or `family_expires_at` is unreadable. The user still holds a live in-process access token from the same family, so `list_identities` lists them through the GH-300 access-only branch as `access_only: true, families: 0`. That is the marker `docs/security.md` (line ~54-58, ~148) and DESIGN.md §5.5 define for an assertion-grant user. Probe on the real mint path confirmed: `{'user': 't1:badexp', 'client_ids': ['c1'], 'families': 0, 'access_only': True, ...}`. The GH-302 test only passes because `_seed` clears `store._access`, so no test pins this either way. The GH-302 CHANGELOG bullet ("skipped as not live") reads as if the user disappears. Revoke still works (`revoke_user_counts` deletes by user), so this is a display gap, not a security hole.
- Fix (needs a developer ruling on GH-302):
  - (a) Keep it: say so in the GH-302 CHANGELOG bullet, the `list_identities` docstring and `docs/security.md`, and add a test without `_access.clear()` pinning the access-only row; or
  - (b) Change it: collect the `family_id` of every user refresh row skipped for an unreadable or past expiry, and in the access loop do not create an access-only row for a token whose `rec.family_id` is in that set (drop it, or list with `access_only: false, families: 0`). Assertion tokens get a fresh family with no refresh row, so they still list as access-only. Add a test that keeps the access token, corrupts the cap, and asserts the user is not `access_only: true`.
  - Either way, remove `store._access.clear()` from `_seed` or keep it in only one test.

## P-02 (medium) GH-301 CHANGELOG describes a state production cannot reach

- File: `CHANGELOG.md:10` and `:18` (Changed bullet and Upgrade note)
- Raised as: RT-002 (two rounds). sdkCandidate: true.
- Problem: The text describes one user with both a browser sign-in and an assertion token. Only IdP consent stamps `user` on a refresh row (`agent_sdk/routes/oauth.py` ~937-943). `agent_sdk/auth/oidc.py:397` refuses IdP keys starting with `claude:` or containing `#`. Assertion users are always `claude:<email>` or `<iss>#<sub>` (`agent_sdk/auth/id_jag.py:324`). `docs/security.md:141` says the two never share a key. The merge only fires for pre-v0.32.0 rows or extra clients of the same IdP user, and results differ per replica since access tokens are per process. GH-301 tests build the state by hand with user "U".
- Fix: Needs a developer ruling on GH-301, because the wave AC requires the current wording. If the state is ruled unreachable, add a sentence to both lines: the merge applies only when a refresh-row user and an in-process access token share an exact user key; browser and assertion keys never match; merged `client_ids` can differ between replicas. Do not silently reword AC-mandated text.

## P-03 (medium) GH-301 test for "times stay refresh-driven" cannot fail

- File: `tests/test_gh301_identities_merge_clients.py:27` (`before = store.list_identities()[0]`)
- Raised as: RT-002, RT-003, RT-005 (medium), RT-005 (low). sdkCandidate: true.
- Problem: `before` is read after both mints, so the asserts at lines 34-35 compare `list_identities` with itself. B is minted after A and expires before A's family, so folding B's times in changes nothing. A mutation that folds `issued_at`/`expires_at` with min/max still passed all 4 tests.
- Fix: Snapshot `before` after minting A only. Mint B with `now=time.time() - 60` (earlier `issued_at`, still live) and assert `earliest_created` is unchanged. Mint B again with an `expires_at` past the family's refresh expiry (or a large access TTL) and assert `latest_expiry` is unchanged.

## P-04 (medium) Every successful `verify` now mutates `_access`; unsafe off the event loop

- Files: `agent_sdk/auth/oauth_tokens.py:1000` (`self._access.move_to_end(_hash(token))`), `:995`; `agent_sdk/auth/middleware.py:128` (`resolve_identity` docstring)
- Raised as: RT-003, RT-004 (medium), RT-005, RT-006 (low). sdkCandidate: true.
- Problem: GH-303 makes each successful verify reorder the unlocked `OrderedDict`. The exported `agent_sdk.auth.resolve_identity` calls `runtime.oauth.verify` and tells async callers to use `asyncio.to_thread`. A caller who does that can hit `RuntimeError: OrderedDict mutated during iteration` while the loop walks `_access` in `_prune_access`, `revoke_family`, `revoke_user_counts`, the pair_id sweep or `list_identities`. `move_to_end` can also raise `KeyError` if a concurrent pop removed the hash (a 500 on the bearer check). No in-repo caller runs verify off the loop; the expiry `pop` already had a smaller version of this. `verify` also hashes the token up to three times, and its docstring does not mention the reorder.
- Fix: Compute `token_hash = _hash(token)` once and reuse it. Wrap the reorder in `try/except KeyError: return None`. Then either guard `_access` (and `_codes`) with one `threading.Lock`, or make the loops walk `list(self._access.items())`, or change `resolve_identity` to run only `api_keys.verify` in a thread (mirror `_resolve_identity`) and say in the `OAuthTokenStore`/`resolve_identity` docstrings that the OAuth store must run on the event loop. Add a docstring line that a successful verify marks the token most recently used (GH-303). Add a CHANGELOG note if the contract changes, and a test that removes the hash between lookup and reorder.

## P-05 (medium) GH-303 revoke "does not reorder" tests cannot fail

- File: `tests/test_gh303_access_lru.py:66-68`
- Raised as: RT-003 (medium), RT-006 (low). sdkCandidate: true.
- Problem: The tests revoke tokens the caller owns, so the entry is popped and any reorder before the pop is invisible. The visible path is the silent no-op: `revoke_by_client_id` with a wrong client_id (reachable without bearer auth) and `revoke_by_value` by a non-owner. A stray `move_to_end` there would let an unauthenticated caller keep a token at the recent end. `test_expired_verify_removes_and_keeps_order` has the same blind spot.
- Fix: With the map at the cap, call `store.revoke_by_client_id(t[0], client_id="other")` and `store.revoke_by_value(t[0], caller=<other client>)` on the oldest entry, assert `list(store._access)` is unchanged, then mint one more and assert `t[0]` was evicted. For expiry, put the expired token first and assert the remaining order is unchanged.

## P-06 (medium) `list_identities` ignores a row's own `expires_at` when the cap is readable

- File: `agent_sdk/auth/oauth_tokens.py:889`
- Raised as: RT-003. sdkCandidate: true.
- Problem: With a readable future `family_expires_at`, a row whose `expires_at` is unreadable or past is still listed as live. `rotate_refresh` (~662-663) and `_refresh_rows` treat that row as dead. The GH-302 CHANGELOG line 14 ("A row with an unreadable expiry or family cap is skipped") is false for this case. The cap-first rule pre-dates the wave and matches the todo AC.
- Fix: Keep `latest_expiry` cap-driven, but add `row_expiry = _as_time(record.get("expires_at"))` and `continue` when it is None or `<= now`; add a test with a future numeric cap and a non-numeric `expires_at`. If the developer rules the current behaviour intended, narrow CHANGELOG line 14 to the no-cap case.

## P-07 (medium) Operator docs not updated for GH-301 `client_ids` merge

- Files: `docs/security.md:57-58`, `:148`; `DESIGN.md` ~457 (§5.5); `agent_sdk/auth/oauth_tokens.py:880` (`list_identities` docstring)
- Raised as: RT-004 (medium), RT-005, RT-008 (low). sdkCandidate: true.
- Problem: These still describe only refresh rows plus access-only users. None says a refresh row's `client_ids` now also includes clients of that user's live in-process access tokens, while `families`, `earliest_created` and `latest_expiry` stay refresh-only. GH-301 updated only CHANGELOG.
- Fix: Add one sentence to each place (exact user-key match, per process, GH-301). Add `docs/security.md` and `DESIGN.md` to the GH-301 bullet's Files list. Align with the P-02 ruling.

## P-08 (low) GH-302 CHANGELOG does not mention `earliest_created: null`

- File: `CHANGELOG.md:14`
- Raised as: RT-003, RT-004 (several rounds). sdkCandidate: true.
- Problem: A refresh-family row (`access_only: false`) can now return `earliest_created: null` when all its live rows have an unreadable `created_at`. Before, it was always a number (or the request failed). The bundled console's `fmtTime` shows a dash; external admin API callers are not told (LRN-628).
- Fix: Append: "For such a user, `earliest_created` is `null` when none of their live rows has a readable `created_at` (`access_only` stays false)." Optionally add an Upgrade notes line.

## P-09 (low) No test for a stored `family_expires_at: null`

- File: `tests/test_gh302_identities_bad_time.py:47`
- Raised as: RT-007. sdkCandidate: true.
- Problem: The GH-302 AC names the null-cap case (falls back to `expires_at`), but no test writes it.
- Fix: Overwrite a good row with `"family_expires_at": None` and a future `expires_at`; assert the user is listed with `latest_expiry` equal to that `expires_at`.

## P-10 (low) Duplicate audience bullets in `docs/security.md`

- File: `docs/security.md:33` and `:114`
- Raised as: RT-009. sdkCandidate: true.
- Problem: The new GH-304 bullet repeats the existing **Audience** bullet. Only line 114 says other audiences are a hard 401; only line 33 cites the rulings.
- Fix: Merge into line 33 (add the hard-401 sentence, keep both ruling citations) and make line 114 a pointer.

## P-11 (low, pre-existing) Client eviction crashes on a non-numeric `created_at`

- File: `agent_sdk/auth/oauth_tokens.py:388`
- Raised as: RT-010. sdkCandidate: true.
- Problem: Raw `float()` on a stored client's `created_at`. One bad record raises ValueError, so every dynamic client registration at capacity fails. Same class as GH-302.
- Fix: Use `_as_time(record.get("created_at"))`, treat None as 0.0 so the bad row is evicted first, and add a regression test at capacity.
