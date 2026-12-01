---
id: LRN-632
title: Interim fail-closed state does not close a HUMAN GATE
category: security
severity: high
source: redteam
date: 2026-12-01
---

## What happened
GH-294 AC 88 (per-connection key, SI-5 identity binding) is a HUMAN GATE with no ruling. The wave shipped an interim refusal (`unauthorized_client` on /oauth/authorize) and left `Identity.connection` unbuilt. The ADR-003 addendum still says "Interim, not ratified".

## Root cause
A fail-closed stopgap was treated as a way to proceed past a gate that needs a developer decision on identity binding.

## Check
Run `grep -rn "not ratified\|awaits a developer ruling" agent_sdk workspace/adr` and confirm no match. Confirm every HUMAN GATE in workspace/todos/active/*.md has a STATUS line citing a ruling URL.

## Prevention
When planning, a HUMAN GATE that touches identity binding must stop the wave. Interim states may not ship in a release. Require the ruling URL on the issue before implement starts.
