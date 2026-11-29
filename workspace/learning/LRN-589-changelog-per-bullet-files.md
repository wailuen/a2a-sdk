---
id: LRN-589
title: Each GH-N CHANGELOG bullet needs its own Files list
category: ops
severity: high
source: redteam
date: 2026-11-29
---

## What happened
The GH-288 CHANGELOG bullet named none of the agent_sdk files it changed (identity.py, oidc.py, oauth_tokens.py, routes/oauth.py) and no test file. A sibling todo's bullet in the same wave listed other files, so the gap was easy to miss.

## Root cause
The Files list was written once per wave, not once per GH-N bullet.

## Check
For every GH-N bullet under `## [Unreleased]` in CHANGELOG.md, verify it contains `Files:` with the full repo path of each agent_sdk/ file that todo changed (`git diff --name-only`) and a `Tests:` path.

## Prevention
When planning a wave, require every todo's CHANGELOG bullet to carry its own `Files:` and `Tests:` lists. A sibling todo's bullet does not cover another todo's files.
