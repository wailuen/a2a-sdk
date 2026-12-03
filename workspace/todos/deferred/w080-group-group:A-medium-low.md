# w080 — unit:group:A — deferred medium/low findings

- Resolved 2026-12-03 by hand after the wave: GH-301 reverted (ruling https://github.com/wailuen/a2a-sdk/issues/301#issuecomment-7381217021, not reachable), so every GH-301 item here is moot. GH-302 option b applied (ruling https://github.com/wailuen/a2a-sdk/issues/302#issuecomment-7381217594): skipped-family tokens not listed as access-only, row expiry checked even with a readable cap, null-cap and row-expiry tests added, earliest_created null noted in CHANGELOG, client eviction uses _as_time. GH-303: verify hashes once, KeyError on reorder returns None, on-loop note in verify and resolve_identity docstrings, failed-revoke and race tests added. Docs: duplicate audience bullet merged (hard 401 kept), GH-304 ruling cited in DESIGN.md and ADR a003. Full suite 5973 passed, mypy clean.

- Wave: w080
- Scope: unit:group:A
- Date: 2026-12-03

Non-blocking — these did not block w080's archive. Address opportunistically or fold into a future wave.

## RT-001 (medium) — `agent_sdk/auth/oauth_tokens.py:889`

[SDK] Older problem, still there after GH-302. When a refresh row has a family cap (`family_expires_at`), list_identities reads only the cap and ignores the row's own `expires_at`. A row with a good future cap and an unreadable or past `expires_at` is still listed as a live family. `rotate_refresh` (line 663) and the bulk pass `_refresh_rows` (line 1087) both treat that row as dead. A probe confirmed it: a cap of now+3600 with `expires_at`='MARK-bad' was listed, and `rotate_refresh` returned None. Rows stamped with a cap (sign-in on, `session_ttl` set) always carry one, so in that setup the GH-302 skip for an unreadable expiry never fires. The GH-302 CHANGELOG bullet (CHANGELOG.md line 14) says 'A row with an unreadable expiry or family cap is skipped as not live', and that is false for this case. The old code also preferred the cap, so this is not new. Line 889 matches the todo's second AC word for word. This finding goes beyond that AC.

- Quote: `            expiry = _as_time(record.get("expires_at") if raw_cap is None else raw_cap)`
- Fix: Keep the cap rule on line 889 and keep `latest_expiry` driven by the cap. Add a second check: `row_expiry = _as_time(record.get("expires_at"))`, and `continue` when `row_expiry is None or row_expiry <= now`. Liveness then matches `rotate_refresh` and `_refresh_rows`. This goes beyond the AC on purpose and does not contradict it. Add a test with a readable future cap and a non-numeric `expires_at`, and assert the row is not listed. Or, if the developer rules the current behaviour is intended, reword the GH-302 CHANGELOG sentence so it only claims the skip when no cap is stored.
- Codify: Liveness checks for refresh rows must match rotate_refresh and _refresh_rows, which require a readable, future expires_at even when a family cap exists.
- SDK candidate: yes

## RT-002 (low) — `tests/test_gh302_identities_bad_time.py`

[SDK] The GH-302 tests leave two parts of the expiry rule untested. First, a stored `"family_expires_at": null` must fall back to `expires_at`. The AC names this case outright. Second, a row with a readable cap and an unreadable `expires_at` (see RT-001). The test fixture mints rows with no `family_expires_at` key at all, so the cap-present path only runs in the bad-cap case. A future change that turns `raw_cap is None` into a truthiness check, or that falls back from a bad cap to `expires_at`, would only be caught for the bad-cap row.

- Fix: Add a case that overwrites a good row with `"family_expires_at": None` and a future `expires_at`, and assert the user is listed with `latest_expiry` equal to that `expires_at`. Add a case with a future numeric cap and a non-numeric `expires_at`, and assert the expected listing result once RT-001 is ruled.
- SDK candidate: yes

## RT-003 (low) — `CHANGELOG.md:15`

[SDK] This is the GH-303 bullet, in a file that is in scope. Its 'Ruling:' link is the bare issue URL. The wave header names the ruling as https://github.com/wailuen/a2a-sdk/issues/303#issuecomment-7370224138, and the GH-303 AC asks for 'the ruling URL'. The GH-304 bullet cites its comment URL, so the two bullets are inconsistent.

- Quote: `- GH-303: `OAuthTokenStore.verify` now moves a token to the most recent end of the access map after a successful check, so the cap evicts the least recently used token and not the oldest minted one. An active assertion-grant user, who has no refresh token to fall back on, is no longer dropped before idle tokens. A failed check (unknown, expired or wrong audience) and revoke never reorder the map. Ruling: https://github.com/wailuen/a2a-sdk/issues/303. Files: `agent_sdk/auth/oauth_tokens.py`. Tests: `tests/test_gh303_access_lru.py`.`
- Fix: Replace `Ruling: https://github.com/wailuen/a2a-sdk/issues/303.` with `Ruling: https://github.com/wailuen/a2a-sdk/issues/303#issuecomment-7370224138.`
- SDK candidate: yes

## RT-004 (low) — `agent_sdk/auth/oauth_tokens.py:388`

[SDK] Older problem of the same kind as GH-302, in the clients store rather than the refresh rows. The client-registration eviction pass calls a raw `float()` on a stored client's `created_at`. One client record with a non-numeric `created_at` raises ValueError. Every dynamic client registration made while the store is at capacity then fails with an unhandled error, where it should evict.

- Quote: `            evictable.append((float(record.get("created_at") or 0.0), cid))`
- Fix: Use `_as_time(record.get("created_at"))` and treat None as 0.0, so the bad row is evicted first. This matches how the corrupt-row branch above it appends `(0.0, cid)`. Add a regression test that stores a client with a non-numeric `created_at` at capacity and asserts registration succeeds and evicts that client.
- SDK candidate: yes
