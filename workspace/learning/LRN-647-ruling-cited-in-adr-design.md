---
id: LRN-647
title: Reaffirming ruling must be cited in ADR and DESIGN
category: protocol
severity: high
source: redteam
date: 2026-12-03
---

## What happened
The GH-304 ruling (comment 7370223649) reaffirmed the GH-280 audience decision. It was named in the wave header but absent from ADR a003 D2 and DESIGN.md:404, which still cited only GH-280. The GH-304 CHANGELOG bullet also omitted the GH-280 base ruling.

## Root cause
The todo named one doc to update, so the new ruling was cited there and not in the ADR and design text that state the same decision.

## Check
`grep -c 7370223649 workspace/adr/a003-oauth-idp-sign-in.md DESIGN.md` must be above 0 for each file. The CHANGELOG GH-304 bullet must cite both 7232996065 and 7370223649.

## Prevention
When a ruling reaffirms an ADR decision, list the ADR and DESIGN.md in the todo's Files, and cite the ruling URL in both and in the CHANGELOG bullet.
