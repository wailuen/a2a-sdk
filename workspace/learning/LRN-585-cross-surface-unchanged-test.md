---
id: LRN-585
title: Cross-surface "unchanged" test asserts only one surface
category: testing
severity: high
source: redteam
date: 2026-11-28
---

## What happened
The GH-285 wire test `test_card_and_agui_unaffected` (since split into `test_card_unaffected` and `test_agui_stream_unaffected`) claims the A2A card and AG-UI output are unchanged by a UI tool. It only fetched and compared the agent card. No AG-UI run was made, so a UI tool leaking into AG-UI output would still pass.

## Root cause
The test name listed two surfaces but the body asserted on one. The AC "unchanged" was met for the first surface only.

## Check
Verify that `tests/test_gh285_mcp_resources.py::test_agui_stream_unaffected` (and `test_card_unaffected` for the card part) POSTs to `/ag-ui/run` on both apps (UI tool and no UI) and asserts equal normalised SSE streams: `grep -n "ag-ui/run" tests/test_gh285_mcp_resources.py` must match.

## Prevention
When planning a cross-surface "unchanged" AC, list one comparison per surface (card, AG-UI, A2A stream) as separate assertions. Name each test after what it asserts.
