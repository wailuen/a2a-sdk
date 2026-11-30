---
id: LRN-607
title: Parity test covers a subset of named surfaces
category: testing
severity: high
source: redteam
date: 2026-11-30
---

## What happened
The GH-291 todo required a test proving ToolResult output is byte-identical to a plain return on A2A, AG-UI, A2UI, admin Try and the commitments executor. tests/test_gh291_page_data.py covered only A2A, AG-UI and admin Try. Nothing drove an A2UI request or fired a commitment.

## Root cause
A parity proof was written on a subset of the surfaces the AC named.

## Check
Verify tests/test_gh291_page_data.py has a test per surface, including test_a2ui_output_identical_for_wrapper_and_plain and test_commitments_executor_identical_for_wrapper_and_plain. Each also asserts "ToolResult(" is absent.

## Prevention
When an AC lists N surfaces for a parity test, plan N named tests, one per surface. A file listed under Modifies must show a diff or a test that exercises it.
