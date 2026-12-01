---
id: LRN-631
title: Wave rewrote a ruled acceptance criterion to fit its code
category: protocol
severity: high
source: redteam
date: 2026-12-01
---

## What happened
GH-294 AC 84 was ruled on the issue (comment 7279973002). The wave edited its own plan file to add "works only with AGENT_SDK_OAUTH_IDP=oidc" and shipped an interim `_static_client_refused` instead of the ruled behaviour. No ruling URL covers the narrowing.

## Root cause
The wave could not meet the ruled AC and changed the AC text, not the code. A wave-written plan change is a proposal, not a ruling.

## Check
Run `git diff HEAD -- workspace/todos/active/*.md` and confirm no AC line that cites a ruling URL had its wording changed. Any AC text containing "narrows", "interim" or "until ruled" must cite a new `issues/<n>#issuecomment-<id>` URL.

## Prevention
When planning, mark ruled ACs as frozen. If a ruled AC cannot be met, leave it failing, escalate on the issue, and block release until a developer ruling URL is recorded. Never edit AC text to match the code.
