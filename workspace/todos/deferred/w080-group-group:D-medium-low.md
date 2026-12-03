# w080 — unit:group:D — deferred medium/low findings

- Resolved 2026-12-03 by hand after the wave: GH-301 reverted (ruling https://github.com/wailuen/a2a-sdk/issues/301#issuecomment-7381217021, not reachable), so every GH-301 item here is moot. GH-302 option b applied (ruling https://github.com/wailuen/a2a-sdk/issues/302#issuecomment-7381217594): skipped-family tokens not listed as access-only, row expiry checked even with a readable cap, null-cap and row-expiry tests added, earliest_created null noted in CHANGELOG, client eviction uses _as_time. GH-303: verify hashes once, KeyError on reorder returns None, on-loop note in verify and resolve_identity docstrings, failed-revoke and race tests added. Docs: duplicate audience bullet merged (hard 401 kept), GH-304 ruling cited in DESIGN.md and ADR a003. Full suite 5973 passed, mypy clean.

- Wave: w080
- Scope: unit:group:D
- Date: 2026-12-03

Non-blocking — these did not block w080's archive. Address opportunistically or fold into a future wave.

## RT-003 (medium) — `workspace/adr/a003-oauth-idp-sign-in.md:51`

[SDK] The literal LRN-627 Check fails. The GH-304 ruling id 7370223649 has 0 hits in DESIGN.md (the §5.5 audience paragraph at line 404) and in ADR a003 D2. It has hits only in CHANGELOG.md and docs/security.md. The ruling itself names only docs/security.md, and the todo narrowed the check to that file. So this is drift, not a ruling breach: a reader of the authoritative audience text (DESIGN.md §5.5, ADR D2) will not find the second reaffirmation. The GH-303 id 7370224138 also fails this literal check, but it belongs to group C and is off-topic for these docs, so it is not raised here.

- Quote: `Reaffirmed 2026-11-28, GH-280 (https://github.com/wailuen/a2a-sdk/issues/280#issuecomment-7232996065): both resources are interchangeable audiences on `/mcp`, `/v1/*` and `/ag-ui/*`; the per-surface PRM split is for discovery only; the kind-based surface assertion is the privilege boundary.`
- Fix: Add one clause after the GH-280 citation in ADR a003 D2 (line 51) and DESIGN.md line 404: `Reaffirmed again 2026-12-03, GH-304 (https://github.com/wailuen/a2a-sdk/issues/304#issuecomment-7370223649), documented in docs/security.md.` Then rerun `grep -c issuecomment-7370223649 DESIGN.md workspace/adr/a003-oauth-idp-sign-in.md`, which must be nonzero for each file. If the developer keeps the scope to docs/security.md, record that the LRN-627 Check is narrowed for this wave.
- Codify: When a ruling reaffirms an ADR decision, cite it next to the earlier ruling in the ADR and DESIGN.md, or record why the LRN-627 check is narrowed.
- SDK candidate: yes

## RT-004 (low) — `docs/security.md:33`

[SDK] The new GH-304 bullet repeats the existing `**Audience**` bullet at docs/security.md line 110 in the same `## OAuth 2.1` section: same two-value set, same bare-origin reason, same privilege-boundary claim. The two agree today, but they are two copies of one rule. The new bullet also leaves out the hard 401 for any other audience, which only line 110 states. A later edit to one copy will make the section contradict itself (LRN-599).

Related: RT-001 below reports the same duplication from the line 110 side. Fix both with one change.

- Quote: `- Token audience (GH-304): a token minted for either the issuer origin or`
- Fix: Merge the two. Either fold the GH-304 text (surfaces, trade-off, ruling links) into the line 110 `**Audience**` bullet and delete lines 33-42, or delete line 110's bullet and add `anything else is a hard 401` to the new bullet.
- SDK candidate: yes

## RT-001 (low) — `docs/security.md:110`

The new GH-304 'Token audience' bullet at docs/security.md:33 and the older '**Audience**' bullet at docs/security.md:110 sit in the same '## OAuth 2.1' section and both describe the two-value audience set and the RFC 8707 deviation. The section now has two sources of truth that can drift apart. Only line 110 says that any audience outside the set is a hard 401, and only line 33 cites the GH-304 and GH-280 rulings.

Related: same duplication as RT-004.

- Quote: `- **Audience**: accepted set is exactly `{PUBLIC_URL origin,`
- Fix: Shorten the line 110-114 bullet to a pointer that keeps the one fact found only there. For example: '- **Audience**: anything outside the two-value set (see Token audience above) is a hard 401.' Or move the hard-401 sentence into the line 33 bullet and delete lines 110-114. Do not change the line 33 bullet's ruling citations: the GH-304 AC grep for 7370223649 and 7232996065 must still find at least 1 of each.
- SDK candidate: yes
