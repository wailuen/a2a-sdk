---
id: LRN-605
title: Revive-on-request masks eviction in regression test
category: testing
severity: high
source: redteam
date: 2026-11-30
---

## What happened
The LRN-428 guard test_owner_at_cap_never_evicts_other_identity_at_global_cap stopped testing anything after GH-293. The `_list(other, sid) == 200` call revives a globally evicted id before the membership assert runs. Stubbing `_evict_identity_lru` to do nothing left the test green.

## Root cause
Once evicted ids can be revived, a 200 reply no longer proves the id was never evicted.

## Check
In tests/test_gh201_mcp_session_sharing.py, verify `sid in _sessions(client.app)` for every id in `theirs` runs before any request from the other identity. Stub `_evict_identity_lru` to a no-op and confirm the test fails.

## Prevention
When planning a test of "X was not evicted" for a store that can revive entries, assert table membership first, before any request that can revive. Require a mutation check (stub the guarded code, test must fail).
