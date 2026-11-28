---
id: LRN-584
title: Fix-round security trade-off beyond the ruling needs a recorded issue comment
category: ops
severity: medium
source: manual
date: 2026-11-28
---

## What happened
Wave w072 added trade-offs in fix rounds beyond the written ruling: the retired-sibling revoke (GH-282) and the access-token TTL floor (GH-283). Related: LRN-251.

## Root cause
Fix rounds widened scope with no step to record developer approval.

## Check
For each new trade-off in the wave's CHANGELOG entry, confirm an `issues/<n>#issuecomment` URL sign-off is cited in CHANGELOG or the ADR (`grep -n "issuecomment" CHANGELOG.md`).

## Prevention
When a fix round adds a security trade-off beyond the written ruling, stop and get the developer's sign-off, recorded as a GitHub issue comment before release.
