---
id: LRN-623
title: State-unchanged test passes vacuously, one route mutated
category: testing
severity: high
source: redteam
date: 2026-12-01
---

## What happened
The SI-5 GH-295 AC needs a test that a refused request leaves the deny set unchanged, for GET 429 and POST 400. The test covered only POST 400. It checked ids that were never in the deny set, so `held` was [] before and after and the test could not fail. The mutation check also covered only POST.

## Root cause
The test never seeded the state it asserts on, and the mutation control did not run on every route the AC names.

## Check
In `tests/test_gh295_revive_after_checks.py`, confirm the deny set is seeded before the refused request, and the whole store is compared before and after for both `_refused_get` and `_refused_post`. Confirm a GET mutation test and a refused GET with `_MAX_GET_STREAMS` set to 0 exist.

## Prevention
When planning an SI-tagged "state unchanged" AC, require seeded state, a full-store snapshot compare, and one mutation test per named route (LRN-128, LRN-605).
