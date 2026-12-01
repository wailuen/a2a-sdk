---
id: LRN-622
title: Redteam fix changing binding or schema needs ruling
category: protocol
severity: high
source: redteam
date: 2026-12-01
---

## What happened
`agent_sdk/auth/identity.py` changed while the w078 plan listed it only under Reads. The change added a per-connection key (`Identity.connection`, a new binding form, a refresh-row field, an extra `revoke_by_value` condition). No AC or ruling covered it.

## Root cause
A redteam fix changed the SI-5 binding and the persisted token schema. It was signed off inside the wave only, and the file was never added to Modifies.

## Check
For every file in `git diff --name-only`, confirm it appears in a wave todo's Creates or Modifies (LRN-413). For any change to Identity binding or refresh-row fields, confirm a `github.com/.../issues/N#issuecomment-` URL naming it exists in the wave file.

## Prevention
When planning, if a fix may touch identity binding or persisted token schema, add the file to Modifies and an AC with a recorded developer ruling URL. Do not rely on a wave-internal sign-off.
