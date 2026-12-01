---
id: LRN-629
title: HUMAN GATE fallback shipped without rejecting primary
category: protocol
severity: high
source: redteam
date: 2026-12-01
---

## What happened
GH-294 AC said "if the developer rejects it, use another separation". The wave shipped the fallback (`_static_client_refused`) with no ruling. identity.py stayed in Modifies but unchanged, and the Claude client's code flow now needs `AGENT_SDK_OAUTH_IDP=oidc`.

## Root cause
The wave read the fallback clause as permission to choose. A fallback applies only after a recorded rejection.

## Check
Each path in a wave's Modifies list appears in `git diff --stat`. Each HUMAN GATE AC has an `issuecomment-` URL in the wave file.

## Prevention
When planning a HUMAN GATE AC, ensure the wave stops until a ruling URL rejects or approves the primary design. Keep Modifies equal to what lands, and note any narrowing of an approved sub-decision.
