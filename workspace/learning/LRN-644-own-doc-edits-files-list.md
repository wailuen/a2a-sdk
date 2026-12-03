---
id: LRN-644
title: Own doc edits missing from Files
category: ops
severity: high
source: redteam
date: 2026-12-03
---

## What happened
GH-303 edited DESIGN.md, ADR a003 and docs/security.md. None were on its todo's modifies line, and its CHANGELOG `Files:` list named only oauth_tokens.py. Only the GH-304 bullet named docs/security.md, and a sibling list does not count. LRN-443 and LRN-322 failed.

## Root cause
Doc edits made for one issue were attributed to a sibling docs bullet.

## Check
Run `git diff --name-only -- agent_sdk docs DESIGN.md workspace/adr` and confirm each path appears in the `Files:` list of the issue's own bullet under [Unreleased].

## Prevention
When a code todo edits docs or ADRs for its own issue, list them on its modifies line and in its own CHANGELOG `Files:` list.
