---
id: LRN-608
title: Result wrapper hides DeferredResult from detection
category: sdk
severity: high
source: redteam
date: 2026-11-30
---

## What happened
When a ToolResult wrapped a DeferredResult (directly or inside a Reusable), the wait-for-handle check was skipped. The wrapper was peeled only after resolve_deferred_result ran. MCP tools/call returned isError:false with the text "DeferredResult(handle=<coroutine ...>)", the coroutine was never awaited, and the work never ran.

## Root cause
A new result wrapper was peeled after, not before, the deferred-detection sites (registry.py invoke_any, loop.py).

## Check
In agent_sdk/agent/reuse.py confirm ToolResult.__post_init__ raises TypeError for a DeferredResult value, or that peeling precedes every deferred check. Run MCP and A2A tests asserting "DeferredResult(" never reaches the wire or messages.

## Prevention
When planning a new result wrapper, list every deferred-detection site (grep DeferredResult in agent_sdk/agent/). Refuse the bad nesting or peel before each site.
