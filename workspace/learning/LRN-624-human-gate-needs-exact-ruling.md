---
id: LRN-624
title: HUMAN GATE shipped on neighbouring ruling
category: ops
severity: high
source: redteam
date: 2026-12-01
---

## What happened
The per-connection key for the shared Claude client shipped with no ruling. The wave AC (w078-gh-issues.md line 88) marks it HUMAN GATE. None of the three #294 comments mentions a connection key, a binding change or a refresh-row schema change. One comment covers only `email_verified` and the `claude:`/`#` refusal.

## Root cause
A ruling on a nearby point was treated as approval for a different change.

## Check
For each AC containing `HUMAN GATE` in `workspace/todos/active/*.md`, confirm a `#issuecomment-` URL on the issue names that exact change (grep the connection key terms in the comment text via `gh api`). Fail if none.

## Prevention
When planning or reviewing release, treat a HUMAN GATE as open until a comment URL names the exact item. Escalate to the developer before archive or tag.
