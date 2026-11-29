# w075 — group G1 deferred findings (medium/low)

> **Status 2026-11-29: every entry below was fixed in the post-wave fix round. Kept for history only; nothing here is open.**

- Wave: w075
- Scope: unit:G1
- Date: 2026-11-29

Non-blocking — these did not block w075's archive. Address opportunistically or fold into a future wave.

Findings were collected across every redteam round. Rounds reused RT-IDs, so the same ID can mean
different findings. Near-identical findings from different rounds are merged into one item and list
all source IDs. All items are sdkCandidate: true.

## Code and design

### D1 (medium) — Stored roles/groups row size has no total cap
- File: agent_sdk/auth/oauth_tokens.py:532 (`refresh_record["roles"] = sorted(roles)`)
- Source: RT-001
- Problem: 256 entries x 256 chars per claim, with json.dumps escaping non-ASCII to 6 bytes per
  char, lets one refresh row pass 100K chars after base64 encryption. Azure Table string properties
  cap at about 32K chars (AzureTableStore.set writes one 'Value' property; limit not checked in
  repo). consume_code pops the code first and oauth_token has no handler around mint_token_pair, so
  a failed write burns the sign-in and returns 500 every attempt. Rotation fails the same way. The
  in-memory _AccessToken table (10,000 entries) has no total-size bound.
- Fix: add a serialized JSON size cap per claim (e.g. 8 KiB); over it, store None (fail closed).
  Test the largest allowed sets stay under the backend limit. Document in DESIGN.md and
  docs/security.md.
- Codify: per-entry and per-value caps on persisted claim sets must also bound total serialized row
  size under the smallest supported credential-store backend limit.

### D2 (medium) — Revocation lag for roles/groups not documented
- File: docs/security.md:108 (Roles and groups (GH-288) bullet)
- Source: RT-002
- Problem: roles/groups are fixed at sign-in and kept through refresh. A role removed in the IdP
  keeps passing the G2 require_role=/require_group= gate for the whole family, up to
  AGENT_SDK_OAUTH_IDP_SESSION_HOURS (default 30 days), unless the operator revokes the user. Neither
  this bullet nor the DESIGN.md GH-288 bullet says so. 'Removal lag' covers people, not roles.
- Fix: add one sentence here and in the DESIGN.md Identity.roles bullet: fixed at sign-in, a removed
  role works until the family expires or DELETE /admin/api/oauth/identities/{user}; lower
  SESSION_HOURS for faster cut-off.
- Codify: when a credential's authorization data is frozen at issue time, the security docs must
  state the revocation lag for that data as well as for the identity.

### D3 (medium) — claim_set / stored_claim_set not registered as a component
- File: agent_sdk/auth/identity.py:16 and :27
- Source: RT-006 (round A), RT-005 (round B)
- Problem: new shared fail-closed readers used in oauth_tokens.py (3 sites) and oidc.py; GH-288-B
  builds on them. Not in workspace/components/README.md; C-023 mentions only
  validate_id_token_claims (Dimension 8).
- Fix: register a C-NNN entry (or extend C-023) for claim_set / stored_claim_set /
  CLAIM_MAX_ENTRIES / CLAIM_MAX_VALUE. Contract: drop over-long values, never cut them; a list over
  256 entries is None; any malformed stored field is None; every reader of a persisted roles/groups
  field must use stored_claim_set. Point C-023 at it.

### D4 (medium) — CHANGELOG G1 entry misses new public names and tiers
- File: CHANGELOG.md:13 (GH-288 entry)
- Source: RT-007 (round A), RT-004 (round B), RT-003 (round C)
- Problem: no line or tier for `IdpSignIn` (oidc.py), `claim_set`, `stored_claim_set`,
  `CLAIM_MAX_ENTRIES`, `CLAIM_MAX_VALUE` (identity.py, the module behind the stable Identity
  export), new ConsentTicket fields, or the keyword-only `roles=`/`groups=` on
  `IdpFlowStore.put_consent`, `OAuthTokenStore.mint_code`, `mint_token_pair`.
  `validate_id_token_claims()` has no tier. Two fields and a method share one line. No ruling URL on
  G1 (G2 has one). LRN-202/LRN-383/LRN-526.
- Fix: either underscore-prefix the helpers (`_claim_set`, `_stored_claim_set`, `_CLAIM_MAX_*`,
  mark IdpSignIn internal), or add one `### Added` line per name with tier (internal; oidc.py and
  oauth_tokens.py are not in DESIGN §4.0 stable list). Add
  https://github.com/wailuen/a2a-sdk/issues/288#issuecomment-7251541276 to the G1 CHANGELOG entry,
  its DESIGN.md bullet and its docs/security.md bullet.
- Codify: every new non-underscore module-level name in a module that backs a stable export needs a
  CHANGELOG line with its tier, or an underscore prefix.

### D5 (medium) — ADR a003 D5 and C-023 row not amended
- File: workspace/adr/a003-oauth-idp-sign-in.md:115 (D5 — Identity shape)
- Source: RT-003 (round B), RT-011 (round C)
- Problem: Accepted ADR D5 still defines Identity as `user` + `label`; step 3 reads
  `mint_code(..., user=..., label=...)`. No mention of roles/groups persisted via consent ticket,
  auth code, access and refresh records, caps, overage as None, or fail-closed stored read. The
  C-023 table row (workspace/components/README.md line 26) was also not updated though the todo
  listed it.
- Fix: add a D5 note citing the GH-288 ruling (issuecomment-7251541276) covering fields, storage
  path, caps, fixed at sign-in, None when unknown, fail-closed read. Update the step-3 mint_code
  line and the C-023 row text.

### D6 (low) — Claims read twice in sign-in
- File: agent_sdk/auth/oidc.py:373 (`names = claims.get("_claim_names")`)
- Source: RT-006 (round B)
- Problem: AC says roles, groups, _claim_names, hasgroups are read once. Code reads them in the
  required_role/required_group checks (lines 348-360) and again for stored sets (373-379). Same
  behaviour today, but a refactor could break the subset rule.
- Fix: read raw_roles, raw_groups, names, hasgroups into locals once after decode; use them for both.

### D7 (low) — LRN-396 Check clause is stale
- File: workspace/learning/LRN-396-dataclass-field-order.md:17
- Source: RT-009 (round B), RT-010 (round C)
- Problem: Check says `service` must be the last field or kw_only. roles/groups now trail it, so the
  literal check fails and will raise false highs on later redteams. Intent still holds.
- Fix: reword: the first six fields (kind, subject, admin, label, user, service) keep their order,
  new fields are appended after all existing ones (or kw_only) with defaults, and a test builds
  Identity with the previous full positional list. Point to
  tests/test_gh288_identity_claims.py::test_positional_compat_and_frozen. No code change.

## Tests (tests/test_gh288_identity_claims.py)

### T1 (medium) — Rotated-out token result on /mcp not tested (test 11)
- Line 383 (`nxt = oauth.rotate_refresh(rotated["refresh_token"], client_id="c1")`)
- Source: RT-002 (round A)
- Problem: only the successor access token is checked. The rotated-out access token, and tokens
  after a reuse-triggered family revoke, are never sent. SI-5 'rotated-out' AC has no test.
- Fix: assert `rotated["access_token"]` status (200 today, valid to expiry). Replay the old refresh
  token outside the grace window to revoke the family; assert old and successor access tokens get
  401. Repeat with a pair minted without roles/groups and compare.

### T2 (medium) — 'Denied sign-in stores nothing' is vacuous (test 12)
- Line 332 (`assert app.state.oauth._access == {}`); also lines 329-330
- Source: RT-003 (round A), RT-002 (round B), RT-005 (round C)
- Problem: `_access` is only written by mint_token_pair at /oauth/token, so it is empty after any
  callback. Consent tickets, `_codes` and NS_OAUTH_REFRESH rows are not checked.
  `assert agent_logs.records` (line 330) can pass on a record from `start()`. Line 329 checks ROLE_M
  but not GROUP_M in body and Location.
- Fix: assert the IdP consent-ticket table (`app.state.idp_flows._tickets` or actual attribute),
  `app.state.oauth._codes` and NS_OAUTH_REFRESH rows are empty after denial. Add a passing-callback
  twin showing `_tickets` holds one entry. Count records before the callback and assert growth (or
  the 'oauth idp sign-in denied' record). Add `GROUP_M not in r.text and GROUP_M not in
  r.headers["location"]`.

### T3 (low) — Per-flow log proof only partly met (test 8)
- Line 307 (`bad = await _refresh(ic, cid, "not-a-token")`); also line 298
- Source: RT-004 (round A), RT-004 (round C)
- Problem: sign-in and exchange are checked as one block. verify() logs nothing; the 'records grew'
  check after it is met by an unrelated bad refresh.
- Fix: assert growth after the IdP callback and after the code exchange separately. For verify(),
  drive an authenticated protected route (e.g. /mcp ping with the new token) and check markers, or
  drop that step's requirement with a note. Remove or label the stand-in bad refresh.

### T4 (low) — Non-list groups never asserted; subset check passes on empty set
- Lines 113 and 144
- Source: RT-005 (round A), RT-007 (round B), RT-007 (round C); groups part also in RT-008 (round B)
- Problem: `{"groups": {"a": 1}}` result checks only `.roles`. `r.roles <= {...}` passes if roles is
  an empty set (LRN-560).
- Fix: keep the result and assert `.roles is None` and `.groups is None`. Assert
  `r.roles == frozenset({"Agent.User", "x"})` and keep the subset check.

### T5 (low) — Malformed refresh rows not driven via the refresh grant (test 7)
- Line 237 (`nxt = store.rotate_refresh(p["refresh_token"], client_id="c1")`)
- Source: RT-008 (round B), RT-006 (round C)
- Problem: calls OAuthTokenStore.rotate_refresh directly, not POST /oauth/token over build_app
  (LRN-496). Checks 'is not None' instead of comparing to a legacy row. The grace-window sibling path
  (_mint_successor_pair on a malformed tombstone) is not covered.
- Fix: drive at least one malformed shape through POST /oauth/token grant_type=refresh_token on
  build_app over ASGITransport; assert 200 and status equal to a legacy row, and
  `verify(new_access).roles is None`. Add a grace-window repeat on a tombstone with malformed roles;
  assert the sibling's Identity.roles is None.

### T6 (low) — Frozen check catches any Exception (test 10)
- Line 174 (`with pytest.raises(Exception):`)
- Source: RT-008 (round C)
- Fix: use `pytest.raises(dataclasses.FrozenInstanceError)`.

### T7 (low) — Bootstrap identities not covered (test 6)
- Line 148 (`def test_other_identities_have_none(tmp_path):`)
- Source: RT-009 (round C)
- Problem: covers API, service and admin keys only. No path builds kind='bootstrap' Identity, so
  None holds by construction, but the test does not show or pin it.
- Fix: run the bootstrap flow (mint first admin key with the bootstrap token, verify it) and assert
  roles/groups are None, or note in the test that bootstrap only yields api_key identities.
