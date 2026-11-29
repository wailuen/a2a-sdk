---
id: LRN-592
title: New public names and signature changes need own CHANGELOG lines
category: ops
severity: high
source: redteam
date: 2026-11-29
---

## What happened
New names ToolAccessDenied, TOOL_ACCESS_REFUSAL, enforce_tool_access, tool_access_reason (agent/registry.py) and ElicitationReply (routes/mcp_elicitation.py) had no `### Added` line with a tier. invoke_any can now raise ToolAccessDenied, and PendingTable.resolve gained a required `identity` argument, mentioned only in passing.

## Root cause
Names in internal modules were treated as covered by another bullet's prose.

## Check
For each new module-level name and changed signature in `git diff`, grep CHANGELOG.md `[Unreleased]` for the name and confirm a line with `stable` or `internal`. Changed signatures need a `### Changed` line.

## Prevention
When planning, list every new public name and changed signature per todo, and require a CHANGELOG line with a tier for each, even in internal modules.
