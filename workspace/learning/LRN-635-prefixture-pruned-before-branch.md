---
id: LRN-635
title: Pre-expired fixture pruned before the branch under test
category: testing
severity: high
source: redteam
date: 2026-12-03
---

## What happened
`test_expired_verify_removes_and_keeps_order` in `tests/test_gh303_access_lru.py` minted a token already expired (now=1.0). The next mint's `_prune_access()` removed it before `before` was captured, so `verify()` returned None through the `record is None` branch. The GH-303 expired-verify AC had no real test.

## Root cause
The setup never reached the branch it names, and the mint path silently prunes pre-expired entries.

## Check
In `tests/test_gh303_access_lru.py`, grep for `assert _hash(expired) in before` ahead of the expired `verify(` call. Confirm the expired token is minted last, or the clock is advanced with `oauth_tokens._now` after all mints.

## Prevention
When planning a test for a branch, require an assertion that setup reached it (target key present before the call). Mint expiring fixtures last or advance the clock; never pre-expire before a later mint.
