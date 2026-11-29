---
id: LRN-587
title: "Unchanged output" test never reaches the branch it guards
category: testing
severity: high
source: redteam
date: 2026-11-29
---

## What happened
`test_load_skill_unknown_argument_unchanged` (tests/test_gh286_validator_messages.py) used a fixture built without `mcp_skills="tool"`. `load_skill` was not registered, so the call returned JSON-RPC `-32602 tool not found`. It only asserted MARKER was absent, which also holds for that error.

## Root cause
The test never proved it reached the `safe_validation_message` load_skill branch, and it pinned no exact text.

## Check
In every test named `*_unchanged*`, verify it asserts `result["isError"] is True` (not a JSON-RPC `error`) and an exact text equality. Run: `grep -n "_unchanged" tests/test_gh286_validator_messages.py`.

## Prevention
When planning a "surface output is unchanged" test, require it to build an app that registers the surface (e.g. `mcp_skills="tool"` plus a non-empty skills_dir), assert the branch was reached, then pin the exact text.
