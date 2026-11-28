---
id: LRN-583
title: "Coerce on every surface" rule missed the A2UI translator
category: protocol
severity: high
source: redteam
date: 2026-11-28
---

## What happened
Wave w072 (GH-281): `to_jsonable_python` on `wire()` was applied to MCP, A2A DataPart, AG-UI frames and the loop fold, but not `agent_sdk/a2ui/translator.py`. Decimal values crashed only A2UI-capable clients.

## Root cause
Call sites were fixed from memory, not from a grep of every `.wire()` use.

## Check
`grep -rn "\.wire()" agent_sdk/` and confirm each hit, `agent_sdk/a2ui/translator.py` included, coerces. Test: `tests/test_gh281_wire_override.py` uses Decimal with A2UI on and off.

## Prevention
When planning a value rule "on every surface", list every `.wire()` call site by grep and pin each with a test using non-JSON-native values, A2UI on and off.
