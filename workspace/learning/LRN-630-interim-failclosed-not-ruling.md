---
id: LRN-630
title: Interim fail-closed code does not close a gated AC
category: ops
severity: high
source: redteam
date: 2026-12-01
---

## What happened
After a fix round the GH-294 per-connection-key AC was still open. `Identity.connection` was not built and #294 had no ruling on the key or on the interim refusal. The live Claude.ai auto-connect test was also outstanding.

## Root cause
Code that fails closed was treated as if it satisfied an AC that waits on a developer ruling. Fix rounds cannot supply a ruling.

## Check
Before tagging: the wave file's HUMAN GATE lines each cite an `issuecomment-` URL, and the wave's live test is recorded as run.

## Prevention
When planning a release, ensure open HUMAN GATE ACs and live-test steps block the tag. Fix rounds escalate to the developer and never build or ratify gated designs themselves.
