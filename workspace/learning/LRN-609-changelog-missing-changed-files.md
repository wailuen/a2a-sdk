---
id: LRN-609
title: CHANGELOG bullet omits changed files and helpers
category: ops
severity: high
source: redteam
date: 2026-11-30
---

## What happened
The GH-291 bullet in CHANGELOG.md [Unreleased] described only the public export. It never named loop.py, registry.py, runner.py, admin.py or __init__.py, nor the new helpers peel_tool_result and PageSecrets. The LRN-433 and LRN-379 checks failed.

## Root cause
The headline covered the public API only, so changed basenames and new helpers were left out.

## Check
For each agent_sdk basename in `git diff --name-only`, run grep -c "<basename>" CHANGELOG.md and confirm it is above 0. Run tests/test_learning_index.py.

## Prevention
When planning a GH item, add a CHANGELOG task that names every changed agent_sdk basename and every new helper in that item's bullet, using a Files: list.
