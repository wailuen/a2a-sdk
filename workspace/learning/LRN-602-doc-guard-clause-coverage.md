---
id: LRN-602
title: Doc omits guard conditions of the code path
category: security
severity: high
source: redteam
date: 2026-11-30
---

## What happened
DESIGN.md line 437 said PUT /admin/api/credentials answers 409 for any new secret=True value. The code (admin.py:526) also needs type != url and length >= SECRET_SCAN_MIN_LEN (8). The paragraph also omitted the short-value skip warning, unscanned reserved namespaces, the read gate, and the single-replica limit.

## Root cause
The doc was checked against the headline behaviour, not clause by clause against each guard in the code.

## Check
Run `grep -n "answers 409" DESIGN.md` and confirm the clause names non-url, 8 or more characters, and the receiving-replica limit.

## Prevention
For "exactly as wide as the code" ACs, plan a checklist of every guard condition (type, length, gate, scope) in the code path and map each to a doc clause.
