---
id: LRN-611
title: Each CHANGELOG GH bullet needs its own Files list
category: sdk
severity: high
source: redteam
date: 2026-11-30
---

## What happened
The GH-289 CHANGELOG bullet had no `Files:` list, though GH-289 changed registry.py, mcp.py, loop.py, agent_card.py, admin.py, console.js and app.py. The GH-291 and GH-293 bullets each had one.

## Root cause
In a multi-group wave, the writer assumed a later group's Files list covered the earlier group's files.

## Check
For each GH-N bullet in [Unreleased]: `grep -n "GH-289" CHANGELOG.md` and confirm the same bullet contains `Files:` naming every path in that issue's diff.

## Prevention
When planning a multi-group wave, add one CHANGELOG task per GH issue, each requiring its own `Files:` list taken from that issue's diff.
