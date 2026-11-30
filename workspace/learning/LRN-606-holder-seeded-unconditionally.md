---
id: LRN-606
title: Secret holder seeded when its consumer cannot run
category: security
severity: high
source: redteam
date: 2026-11-30
---

## What happened
PageSecrets in agent_sdk/app.py was always seeded with the full boot secret map. An agent with mcp_instructions and no ui= tool kept decrypted credential-store values on app.state.page_secrets for the process life. Rotated or deleted secrets stayed in memory, and under AGENT_SDK_MCP_APPS=off the map was still kept.

## Root cause
The holder was seeded unconditionally instead of only when its one consumer (the ui= page_data scan) can run.

## Check
grep -n "PageSecrets(" agent_sdk/app.py and confirm the initial map is empty unless a ui= tool exists and mcp_apps == "on". Run a test: boot with mcp_instructions, a stored secret, no ui= tool; assert app.state.page_secrets.values() is empty.

## Prevention
When planning any holder of decrypted secrets, require it to be empty whenever its consumer cannot run, and add a no-consumer boot test (SI-4).
