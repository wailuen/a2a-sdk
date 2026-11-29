---
id: LRN-586
title: URI host rule checks text before slash, not the host
category: sdk
severity: high
source: redteam
date: 2026-11-28
---

## What happened
`_check_uri` in `agent_sdk/agent/ui_resource.py` was meant to enforce a non-empty host for `ui://` URIs. It only tested that text exists before the first `/`, so `ui://:80/x` and `ui://@/x` passed.

## Root cause
The authority was never parsed. A bare port or userinfo-only string counted as a host.

## Check
Verify that `test_bad_uri_rejected` includes `ui://:80/x` and `ui://@/x`, and that `grep -n "urlsplit\|hostname" agent_sdk/agent/ui_resource.py` shows the authority is parsed.

## Prevention
When planning any "non-empty host" or authority rule, require parsing with `urlsplit` (or a strict regex) and checking the hostname itself, with no userinfo and no bare port. List edge inputs (`:80`, `@`) in the AC.
