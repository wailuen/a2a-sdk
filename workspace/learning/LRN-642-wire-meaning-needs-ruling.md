---
id: LRN-642
title: Wire meaning change needs ruling
category: protocol
severity: high
source: redteam
date: 2026-12-03
---

## What happened
GH-301 changes what the existing `client_ids` field returns from the admin identities endpoint. The CHANGELOG bullet had no ruling URL, and no ruling existed anywhere. The release gate blocked on LRN-614.

## Root cause
A change to the meaning of an existing wire field was treated as a plain bug fix with no ruling.

## Check
Grep the [Unreleased] `### Changed` bullets for `issuecomment-`. For GH-301 expect `issues/301#issuecomment-`. Escalate to the user at the first failure, not after fix rounds.

## Prevention
When a todo changes what an existing response field holds, classify it as `### Changed`. Require its ruling comment id in the wave header before the wave runs.
