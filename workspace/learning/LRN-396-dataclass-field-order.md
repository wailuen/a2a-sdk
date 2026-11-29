---
id: LRN-396
title: New field inserted mid-dataclass shifts positional args
category: sdk
severity: high
source: redteam
date: 2026-10-15
---

## What happened
`Identity.service` was added between `admin` and `label`/`user` in the exported frozen dataclass. `Identity("api_key", sid, False, "my-label")` then set service="my-label", which is truthy, so require_identity let the key through even with idp_disable_api_keys on. CHANGELOG also did not list the new public field.

## Root cause
A privilege flag was inserted mid-dataclass instead of last or keyword-only.

## Check
The first six fields of `Identity` (kind, subject, admin, label, user, service) keep their order. Any newer field is appended after all existing ones (or is `kw_only=True`), with a safe default (`roles` and `groups` trail `service`). Run a test building Identity with the previous full positional list and assert the new fields keep their defaults: tests/test_gh288_identity_claims.py::test_positional_compat_and_frozen. Confirm CHANGELOG Added names each new field.

## Prevention
New fields on exported dataclasses in agent_sdk.auth go last or keyword-only, default safe, with a positional-compat test.
