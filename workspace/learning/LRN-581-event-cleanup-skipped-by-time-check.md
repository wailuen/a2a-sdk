---
id: LRN-581
title: Event-tied cleanup skipped by a time check leaves unbounded refresh tokens
category: security
severity: high
source: redteam
date: 2026-11-28
---

## What happened
Wave w072 (GH-282): inside the refresh reuse grace window, cleanup of unused sibling refresh tokens was skipped by a time check and nothing re-ran it. Live siblings piled up without limit. Marking a row "retired" did not delete it, so growth limits that ignored retired rows undercounted.

## Root cause
A cleanup the ruling ties to rotation ran only on a time-gated path, so no later event repeated it.

## Check
`grep -n "RETIRED_ROW_TTL_SECONDS" agent_sdk/auth/oauth_tokens.py` and confirm sibling cleanup runs in the single bulk pass on every rotation. Test: `tests/test_gh282_refresh_reuse_window.py`.

## Prevention
When planning a cleanup a ruling ties to an event, run it on every such event, never behind a time check unless something re-runs it. Count retired (inert) rows in size limits and give them a TTL.
