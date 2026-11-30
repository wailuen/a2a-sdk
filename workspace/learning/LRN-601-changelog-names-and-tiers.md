---
id: LRN-601
title: Changelog bullet omits new names and tier labels
category: sdk
severity: high
source: redteam
date: 2026-11-30
---

## What happened
The GH-290 bullet named only the env alias, not the new field `mcp_apps` or its tier. The GH-292 bullet gave no tier for `find_secret_field` and never named `SECRET_SCAN_MIN_LEN` (grep count 0). LRN-498 and LRN-592 failed.

## Root cause
The bullets were written from the user-facing behaviour, not from the diff's new public and module-level names.

## Check
Run `grep -c "SECRET_SCAN_MIN_LEN" CHANGELOG.md` and `grep -n "mcp_apps" CHANGELOG.md`. Confirm the count is above 0 and each bullet carries a stable or internal tier word.

## Prevention
When planning release notes, list every new settings field, module-level constant and app.state key from the diff and require each by name with a tier label (LRN-498, LRN-592).
