---
id: LRN-594
title: Boot secret scan must not decrypt undeclared rows
category: sdk
severity: high
source: redteam
date: 2026-11-30
---

## What happened
`build_app` called `_store_secret_values` unconditionally. A scan using `list_items` decrypts every row in each namespace, including undeclared ones such as the obo `msal_token_cache`. One undecryptable row failed boot with a message naming no namespace or field, even for agents with no ui page and no instructions.

## Root cause
The scan read whole namespaces instead of only the declared fields it compares, and ran when there was nothing to compare against.

## Check
Verify in agent_sdk/app.py that `_store_secret_values` is skipped when there are no served texts, and that it calls `store.get` only for fields in `wanted`. Verify a test boots with a corrupt undeclared row and no pages.

## Prevention
When planning a boot-time scan of the credential store, ensure it decrypts only declared fields it compares, only when served text exists, and names namespace/field in any failure.
