---
id: LRN-612
title: Changed signatures and new names need Changed lines and tiers
category: sdk
severity: high
source: redteam
date: 2026-11-30
---

## What happened
[Unreleased] `### Changed` held only the GH-293 line. Changed signatures (invoke_any with_page_data, ToolRegistry default_visibility, ToolSet.tool visibility, Agent default_tool_visibility) had no line. New names (validate_visibility, BoundedStore, FullPolicy, PAGE_DATA_*, derive_subkey) had no stable/internal tier.

## Root cause
Changes were described in Added prose only; no one diffed public signatures and new module-level names against the CHANGELOG.

## Check
For each new module-level name and changed signature in the wave diff, `grep -n "<name>" CHANGELOG.md` must hit a line with `stable` or `internal`; changed signatures must hit under `### Changed`.

## Prevention
When planning, add a step that lists every new name and changed signature from the diff, each needing a Changed line naming its file and a tier label.
