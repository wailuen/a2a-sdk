---
id: LRN-588
title: Redaction test never places the secret in the redacted position
category: testing
severity: high
source: redteam
date: 2026-11-29
---

## What happened
The dict-key loc test in tests/test_gh286_validator_messages.py never asserted `<key>`. Case one had loc `('by_key',)`, so the marker was never in loc. Case two was a built-in int_parsing error whose input held no MARKER, so `MARKER not in text2` was always true.

## Root cause
The secret was never put in the position being redacted, so absence proved nothing. Removing `_redact_loc` dict-key redaction would not fail the test.

## Check
Verify a test sends MARKER as a dict key inside a nested model (e.g. `dict[str, Inner]` raising an allow-listed code) and asserts `<key>` appears and MARKER does not. Run: `grep -n "<key>" tests/test_gh286_validator_messages.py`.

## Prevention
When planning redaction tests, require the secret at the exact redacted position, an assertion on the placeholder, and a mutation check that disabling the redaction fails the test.
