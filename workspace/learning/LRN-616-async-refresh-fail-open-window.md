---
id: LRN-616
title: Off-loop security-map rebuild opens a fail-open window
category: security
severity: high
source: redteam
date: 2026-12-01
---

## What happened
`set_credential` commits `store.set`, then awaits `rebuild_async` (worker thread). Meanwhile `scan_values()` returns the old map with `_failed` False, so a concurrent `tools/call` carrying the new secret passes the scan with `_meta` attached.

## Root cause
Moving a synchronous refresh to `asyncio.to_thread` added an await between commit and settle, and a pending rebuild was treated as valid.

## Check
Run a test that holds the build on a `threading.Event`, calls `page_tool` in secret mode with the new value mid-flight, and asserts `isError` and no `_meta`. Grep `agent_sdk/app.py` for `_settled_gen` and confirm `scan_values()` returns None when `_gen != _settled_gen`.

## Prevention
When planning a sync-to-async change to a security map refresh, require a generation counter so a pending rebuild fails closed, plus a held-build test.
