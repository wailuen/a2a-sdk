---
id: LRN-610
title: Boot-time log assertions need capture_agent_sdk_logs
category: testing
severity: critical
source: redteam
date: 2026-11-30
---

## What happened
test_boot_warning_ui_tool_app_only used root caplog around build_app(). Run alone, it failed: the warning never reached caplog. It passed only when an earlier test had already configured logging.

## Root cause
The first build_app() calls configure_logging(), which sets agent_sdk propagate=False mid-test, so root caplog sees nothing.

## Check
Run each test that asserts a boot log alone: `pytest tests/test_gh289_tool_visibility.py::test_boot_warning_ui_tool_app_only`. Grep: `grep -n "caplog.at_level" tests/test_gh*.py` near build_app() must have no match.

## Prevention
When planning a test that asserts a log emitted during build_app(), specify `capture_agent_sdk_logs` (tests/_log_capture.py) or the `sdk_caplog` fixture, and require a run of the test in isolation.
