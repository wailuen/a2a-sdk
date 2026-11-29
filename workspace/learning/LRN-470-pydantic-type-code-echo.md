---
id: LRN-470
title: Unknown pydantic error type code echoed into tool error text
category: security
severity: medium
source: redteam
date: 2026-10-23
---

## What happened
safe_validation_message (agent_sdk/agent/loop.py) fell back to the bare pydantic error `type` code for any code it did not know. A validator raising `PydanticCustomError(f"leak_{x}", ...)` with a code built from input put that input into MCP isError text, A2A/AG-UI tool results and admin try-tool output (GH-230, verified on pydantic 2.13).

## Root cause
The fallback assumed every type code is a fixed pydantic identifier. Custom codes are author-chosen strings and can embed input.

## Check
Run tests/test_gh230_safe_value_error.py. Also read C-050 `_validation_phrase` in agent_sdk/agent/loop.py and `_BUILTIN_ERROR_CODES` in agent_sdk/agent/registry.py, and confirm an unknown code not listed in the tool's `input_error_types` falls to `_UNKNOWN_TYPE_PHRASE`, a built-in code renders only if it is in `_BUILTIN_ERROR_CODES`, a code listed in `input_error_types` renders its template text only when the error has no ctx and the text is brace-free and at most 200 chars, and both the SafeValueError hint and a listed code's template pass `safe_line_text` and an empty result falls back to the generic phrase.

## Prevention
When planning any text built from a pydantic error, render only allowlisted codes (LRN-044, LRN-216). Give authors a fixed-text channel (SafeValueError class `message`) and do not let raise-time text through, with one ruled exception: a custom code the tool lists in `input_error_types` may show its template only when the template is a string literal (the author owns this, the SDK cannot detect an interpolated one), the error has no ctx, and the text is brace-free, at most 200 chars and cleaned by `safe_line_text` (GH-286 ruling: https://github.com/wailuen/a2a-sdk/issues/286#issuecomment-7248176960).
