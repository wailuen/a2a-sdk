---
id: LRN-626
title: Binding or schema change shipped under open HUMAN GATE
category: security
severity: high
source: redteam
date: 2026-12-01
---

## What happened
GH-294 added a per-connection key (`Identity.connection`, `|#connection:` binding, refresh-row `connection` field) with no ruling on issue #294. CHANGELOG, DESIGN.md, docs/security.md and ADR-003 all said "PENDING DEVELOPER RULING".

## Root cause
The wave treated its own docs as approval for an SI-5 binding and persisted-schema change that the AC gated on a developer ruling.

## Check
`grep -rn "PENDING DEVELOPER RULING" CHANGELOG.md DESIGN.md docs/ workspace/adr/` must return nothing at release. Each gated feature must cite an `issues/<n>#issuecomment-` URL.

## Prevention
When planning an AC marked HUMAN GATE that changes an identity binding or persisted schema, ensure the wave stops until a ruling URL is recorded, or builds the AC's fallback only. Never write "pending ruling" into shipped docs.
