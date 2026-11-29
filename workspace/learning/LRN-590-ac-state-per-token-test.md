---
id: LRN-590
title: Test every token state an AC names with that state's own token
category: testing
severity: high
source: redteam
date: 2026-11-29
---

## What happened
tests/test_gh288_identity_claims.py test 11 claims a rotated-out token gets an unchanged accept/refuse result. The "rotated" case only sent the successor token `nxt`; the rotated-out access token was never sent, so a wrong change in verify() would pass.

## Root cause
The test asserted on the token that replaced the named state, not on the named state's own token.

## Check
In tests/test_gh288_identity_claims.py, verify the rotated case asserts a status for `rotated["access_token"]` and sends the rotated-out refresh token to the refresh grant.

## Prevention
When planning tests for an AC listing token states (revoked, expired, rotated-out, legacy), require one assertion per named state using that state's own token, on every accept/refuse path.
