---
id: LRN-597
title: Stricter boot check shipped without ruling or upgrade note
category: ops
severity: high
source: redteam
date: 2026-11-30
---

## What happened
The GH-292 CHANGELOG entry had no ruling URL. It added a new 409 on admin credential PUT and a new boot failure for existing agents (fields default to secret=True), yet sat under Fixed with no Upgrade note. It also said "one `list_items` query per namespace" while the code uses `list_fields` plus `get`.

## Root cause
The entry was written from the plan, not from the code, and skipped the LRN-417/LRN-321 release rules.

## Check
Verify the CHANGELOG.md entry for each widened boot check or new rejection code has a "Ruling:" URL and an "### Upgrade notes" bullet. Run `grep -n list_items CHANGELOG.md agent_sdk/app.py` and confirm the entry matches the store API the code calls.

## Prevention
When planning a wave that widens a fail-closed boot check or adds an admin rejection, ensure the CHANGELOG gets a ruling URL, an Upgrade note, and the store API actually called.
