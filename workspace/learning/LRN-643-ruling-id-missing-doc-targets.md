---
id: LRN-643
title: Ruling id missing from doc targets
category: ops
severity: high
source: redteam
date: 2026-12-03
---

## What happened
The GH-303 ruling id 7370224138 appeared only in CHANGELOG.md. It was absent from docs/security.md, DESIGN.md and ADR a003, so the LRN-627 check failed. docs/security.md also never described the capped access-token map or least-recently-used eviction.

## Root cause
The wave cited the ruling in one place and did not carry it into each doc target that LRN-627 names.

## Check
`grep -c issuecomment-7370224138 docs/security.md DESIGN.md workspace/adr/a003-oauth-idp-sign-in.md` must be at least 1 for each file.

## Prevention
For every ruling id in the wave header, plan a citation in each doc target LRN-627 names. If a file is out of scope, record the narrowing in the wave file before the gate runs.
