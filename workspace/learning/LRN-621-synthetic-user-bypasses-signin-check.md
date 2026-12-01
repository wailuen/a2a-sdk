---
id: LRN-621
title: Synthetic user id satisfies IdP sign-in check
category: security
severity: high
source: redteam
date: 2026-12-01
---

## What happened
Admin approval gave every static Claude client connection a `consent:<random>` user. This defeated the `no_user` guard in `rotate_refresh`, so refresh worked after the IdP was turned on, with no sign-in and no role check.

## Root cause
A per-owner separator was stored in the `user` field, which `user_ok` reads as "signed in at the IdP".

## Check
Run a test: admin-approve the Claude client with IdP off, rebuild with IdP on and a required role, rotate the refresh token, and confirm it is refused as `no_user`. Also `grep -n 'consent:' agent_sdk/routes/oauth.py agent_sdk/auth/oauth_tokens.py` and confirm no path lets that prefix pass `user_ok` or appear in `list_identities`.

## Prevention
When planning any synthetic id in a token record, keep it in a separate field. Ensure `user_ok` and `list_identities` ignore it, and the IdP sign-in refuses the same prefix.
