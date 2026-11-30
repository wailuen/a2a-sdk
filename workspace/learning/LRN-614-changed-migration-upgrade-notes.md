---
id: LRN-614
title: Changed bullets need Migration line, ruling URL, upgrade note
category: sdk
severity: high
source: redteam
date: 2026-11-30
---

## What happened
None of the three [Unreleased] Changed bullets had a `**Migration:**` line, and the GH-291 and GH-289 ones had no ruling URL. GH-293 (opaque session id, expired ids accepted, rotate-master-key ends sessions) and GH-289 (boot error, new -32602 under MCP_APPS=off) changed client-visible behaviour with no `### Upgrade notes`.

## Root cause
The ruling URL sat in the matching Added bullet, and opt-in changes were assumed to need no migration text.

## Check
In [Unreleased] of CHANGELOG.md, every bullet under `### Changed` must contain `**Migration:**` and an `issues/<N>#issuecomment-` URL. Client-visible wire changes must have an `### Upgrade notes` bullet.

## Prevention
When planning, give each Changed bullet its own Migration line (write "none, opt-in" if so) and ruling URL, plus an Upgrade notes bullet for any wire change.
