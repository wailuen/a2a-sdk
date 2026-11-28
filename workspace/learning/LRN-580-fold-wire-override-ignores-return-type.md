---
id: LRN-580
title: Fold rule "class overrides wire()" must also check wire()'s return type
category: protocol
severity: high
source: redteam
date: 2026-11-28
---

## What happened
Wave w072 (GH-281): the loop fold used `wire()` whenever a class overrode it. `MarketBriefing.wire()` returns a string, so the fold lost the structured sections and metadata caveats. Related: LRN-374, LRN-377.

## Root cause
The rule keyed on "overrides wire()" and assumed the override returns a dict.

## Check
`grep -n "wire()" agent_sdk/agent/loop.py` and confirm `fold_result_content` checks the returned value's type. Test: `tests/test_gh281_wire_override.py` has a string-returning `wire()` case that keeps sections and metadata.

## Prevention
When planning a fold or dispatch rule keyed on a `wire()` override, require it to check the kind of value returned (dict vs string) and add a test with a string-returning model.
