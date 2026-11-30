---
id: LRN-613
title: Cite every ruling URL the AC names, in every target file
category: sdk
severity: high
source: redteam
date: 2026-11-30
---

## What happened
The GH-293 AC said "CHANGELOG entry cites both ruling URLs". Only the sub-decision comment was cited; the ruling and its addendum were missing from the CHANGELOG, the routes/mcp.py docstring and DESIGN.md. The Changed bullet that reverses the GH-221 expired-id 404 and deviates from MCP 2025-06-18 had no ruling URL or spec clause.

## Root cause
The writer cited one URL and did not grep for each comment id.

## Check
`grep -c "issuecomment-<id>" CHANGELOG.md agent_sdk/routes/mcp.py DESIGN.md` must be nonzero for every ruling comment id named in the AC.

## Prevention
When planning, turn "cite ruling URLs" into one grep per comment id and per target file. Require a ruling URL and spec clause on any contract-reversing Changed bullet.
