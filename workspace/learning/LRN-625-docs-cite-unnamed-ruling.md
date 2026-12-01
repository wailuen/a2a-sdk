---
id: LRN-625
title: Docs cite a ruling that does not cover the change
category: protocol
severity: high
source: redteam
date: 2026-12-01
---

## What happened
The per-connection key (`Identity.connection`, the `<client_id>|#connection:<key>` binding, the refresh-row `connection` field, the extra `revoke_by_value` condition) has no developer ruling. CHANGELOG, DESIGN.md section 5.5, docs/security.md and the ADR-003 addendum still present it as shipped under ruling 7294987897. That ruling covers only `email_verified` and IdP key separation.

## Root cause
A wave-authored change carrying an open HUMAN GATE was documented as ruled, citing an unrelated comment.

## Check
`grep -rn '7294987897' CHANGELOG.md DESIGN.md docs/ workspace/adr/` and confirm each hit sits beside text that comment actually covers, not the connection key.

## Prevention
When planning docs for a gated item, ensure every ruling citation names that item. Block archive and release until the ruling URL exists. Do not cite a neighbouring ruling.
