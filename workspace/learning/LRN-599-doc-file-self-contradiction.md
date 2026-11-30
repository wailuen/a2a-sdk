---
id: LRN-599
title: Same doc file describes one scan two different ways
category: security
severity: high
source: redteam
date: 2026-11-30
---

## What happened
docs/security.md got a new GH-292 paragraph saying credential-store values are scanned. The "MCP Apps pages" section (line 174) still listed only SecretStr settings and artifact_vars.

## Root cause
The AC "docs describe the scan exactly as wide as the code" was checked against the new paragraph only, not the whole file.

## Check
Run `grep -n "Credential scan" docs/security.md` and confirm the bullet mentions credential-store values and the 8-character minimum.

## Prevention
When an AC says "exactly as wide as the code", plan a whole-file grep for every passage on that check, in every doc named by the AC, before sign-off.
