---
id: LRN-595
title: Skipped Reuses annotation left silent in the todo
category: protocol
severity: high
source: redteam
date: 2026-11-30
---

## What happened
A todo said "Reuses: C-052" (`CredentialStore.list_items`, one query per namespace). The code used `list_fields` plus one `store.get` per declared field, and nothing recorded why. On the Azure Table store that is one round trip per field, and it reads as a reuse mismatch.

## Root cause
The implementer deliberately deviated from the reuse note (to avoid decrypting undeclared rows) but did not update the todo or the docstring.

## Check
Run `grep -n list_items agent_sdk/app.py`. If it returns nothing, verify the active wave todo's Reuses line for that unit says "not reused" with a reason, and the helper docstring states why.

## Prevention
When planning or closing a unit, ensure any Reuses: C-NNN annotation the implementer skips is rewritten in the todo with the reason.
