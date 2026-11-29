---
id: LRN-591
title: Access gate must run before argument rewriting on every surface
category: security
severity: high
source: redteam
date: 2026-11-29
---

## What happened
In agent_sdk/agent/loop.py, A2A and AG-UI ran the tool access check after reuse-field ($ref:/$raw:) resolution. A refused caller got a reuse error instead of "You do not have access to this tool.", while MCP (invoke_any) refused first. Refused calls also bumped reuse_reject_counts and emitted reuse_substitution audit events.

## Root cause
The gate sat below `if entry.decl.reuse_fields:` instead of right after `registry.get(tc.name)`.

## Check
Run an A2A test: gated tool with a ReuseKind field, key caller, `$ref:` token. Verify the result is exactly the refusal text and no reuse_substitution AuditEvent exists. grep `enforce_tool_access` in loop.py and confirm it precedes `reuse_fields`.

## Prevention
When planning any dispatch path, place the access gate first after tool lookup, ahead of reuse resolution and cache lookup, and test every surface for the same refusal text.
