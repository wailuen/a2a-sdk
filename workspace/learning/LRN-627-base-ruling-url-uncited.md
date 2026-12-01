---
id: LRN-627
title: Only newest addendum cited, base ruling URLs dropped
category: ops
severity: high
source: redteam
date: 2026-12-01
---

## What happened
GH-294 docs cited only addendum 7294987897. The base ruling (7273986382) and the CIMD sub-decision (7279973002) had 0 grep hits in CHANGELOG, DESIGN.md, docs/security.md, ADR-003, oauth.py or id_jag.py.

## Root cause
The author cited the latest comment, which authorizes only part of the work. The D1/D5 exception and the static client come from the earlier comments. Extends LRN-613.

## Check
For each comment id in the wave header: `grep -c "issuecomment-<id>" CHANGELOG.md DESIGN.md docs/security.md workspace/adr/a003-oauth-idp-sign-in.md` is nonzero in every file.

## Prevention
When planning a doc target, list every ruling comment id from the wave header and require each in each doc target. Do not accept the newest addendum alone.
