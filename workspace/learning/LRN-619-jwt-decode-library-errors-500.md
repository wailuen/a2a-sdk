---
id: LRN-619
title: JWT decode catches only base error, leaks 500
category: security
severity: high
source: redteam
date: 2026-12-01
---

## What happened
`id_jag.py` catches only `jwt.PyJWTError`. A header alg that mismatches the kid's key type (ES256 header with an RSA kid) makes PyJWT raise `TypeError`, so unauthenticated `/oauth/token` returns 500 instead of `invalid_grant`. `oidc.py` `validate_id_token_claims` has the same gap.

## Root cause
Only the library's base error class was caught; key and alg mismatch raises a plain TypeError.

## Check
Run the `alg_key_type_mismatch` case (ES256 header, kid `rsa1`, and the reverse) through `/oauth/token`; expect `invalid_grant` with a generic description. Grep `except jwt.PyJWTError` in `agent_sdk/auth/` and confirm TypeError/ValueError are handled or key type is pre-checked.

## Prevention
For any JWT decode on an unauthenticated route, plan a key-type vs alg guard or a broad catch mapped to the protocol error, and a mismatch test case.
