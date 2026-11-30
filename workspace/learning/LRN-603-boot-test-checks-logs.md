---
id: LRN-603
title: SI-2 boot-failure tests must also scan captured logs
category: testing
severity: high
source: redteam
date: 2026-11-30
---

## What happened
GH-292 boot-failure tests (source secret in page, in instructions, __model__ key in page) asserted only `str(exc.value)`. None wrapped `build_app()` in `capture_agent_sdk_logs()`, so a regression logging the matched value would pass.

## Root cause
The SI-2 rule (sentinel absent from exception AND all log records) was applied to the exception only.

## Check
In tests/test_gh292_store_secret_scan.py, every `pytest.raises` around `build_app()` sits inside `capture_agent_sdk_logs()` and asserts `records` is non-empty and `not any(SENTINEL in record_text(r) for r in records)`.

## Prevention
When planning a fail-closed secret check, require each failure test to assert the sentinel is absent from the exception text and from every captured agent_sdk log record.
