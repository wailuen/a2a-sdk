---
id: LRN-604
title: Security-labelled fail-closed checks still need Breaking entry
category: ops
severity: high
source: redteam
date: 2026-11-30
---

## What happened
GH-292 added a boot failure and a new 409 on `PUT /admin/api/credentials/{source}/{field}` that can trip existing agents. The CHANGELOG filed it under Changed/Upgrade notes with no Breaking changes heading, and described the scan wider than the code.

## Root cause
The security-fix label led the author to treat a breaking rejection as a plain change (repeats LRN-472, LRN-548, LRN-558).

## Check
grep -n "Breaking changes" CHANGELOG.md under [Unreleased]: confirm a bullet naming agent_sdk/app.py and agent_sdk/routes/admin.py, with `**Migration:**` and the issuecomment URL.

## Prevention
When planning a fail-closed boot check or new 4xx, add a Breaking changes todo with Migration, ruling URL and scope worded exactly as wide as the code, even for security fixes.
