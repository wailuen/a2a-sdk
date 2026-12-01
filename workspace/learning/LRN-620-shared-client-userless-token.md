---
id: LRN-620
title: Shared client_id mints userless tokens, merging identities
category: security
severity: high
source: redteam
date: 2026-12-01
---

## What happened
With `AGENT_SDK_OAUTH_IDP=none`, the pre-registered Claude client gives every admin-approved connection `user=None`, so `Identity.binding` is the same `('oauth', <client_id>)` for all. Tasks, rate limiting and admission are shared across unrelated Claude users. Two round trips gave identical bindings. Previously each connector got its own client_id via DCR.

## Root cause
A client_id shared by all users of a platform was allowed to mint tokens without a per-user key.

## Check
Run a test with two admin-approved round trips for a static client; assert different bindings and that one token cannot read the other's task.

## Prevention
When planning a pre-registered or CIMD client, require a per-consent user key, or refuse authorize unless an IdP binds a real user. Never mint userless tokens for a shared client_id.
