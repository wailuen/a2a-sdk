---
id: LRN-593
title: Write-path check state captured after a mode switch narrows it
category: security
severity: high
source: redteam
date: 2026-11-30
---

## What happened
`app.state.served_texts` was built after the `AGENT_SDK_MCP_APPS=off` branch emptied `ui_resources`, so it held only `mcp_instructions`. An admin PUT of a secret that appears in a ui page returned 200. The next `build_app` then failed boot because `resolve_ui` still scans pages under off.

## Root cause
The write-path check read state that a mode switch had already narrowed, while the boot check read the full state.

## Check
Verify that in agent_sdk/app.py the `served_texts` tuple is assigned from texts captured before the `settings.mcp_apps == "off"` reset. Verify a test sets AGENT_SDK_MCP_APPS=off and expects 409 on an admin PUT of a page secret.

## Prevention
When planning a runtime write check, ensure it compares against the same full text set the boot check scans, captured before any mode switch narrows what is served. A write accepted at runtime must never fail the next boot.
