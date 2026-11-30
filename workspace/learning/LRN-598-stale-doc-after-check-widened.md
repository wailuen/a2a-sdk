---
id: LRN-598
title: Older doc bullet contradicts a widened boot check
category: sdk
severity: high
source: redteam
date: 2026-11-30
---

## What happened
GH-292 made build_app scan credential-store values in mcp_instructions. The GH-157 bullet in DESIGN.md section 5.5 (line 382) still said store values are not checked, while line 437 said they are.

## Root cause
Only the paragraph named in the todo was updated. Older GH bullets describing the same check were not searched.

## Check
Run `grep -n "credential-store values are not checked" DESIGN.md docs/*.md` and confirm no match.

## Prevention
When planning a wave that widens a boot check, add a task to grep every doc for the check's name and old limits (including older GH bullets) and fix each hit.
