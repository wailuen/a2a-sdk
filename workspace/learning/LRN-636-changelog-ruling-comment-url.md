---
id: LRN-636
title: Changelog cites bare issue URL, not ruling comment URL
category: ops
severity: high
source: redteam
date: 2026-12-03
---

## What happened
The GH-303 CHANGELOG bullet said `Ruling: https://github.com/wailuen/a2a-sdk/issues/303.` The wave header names the comment `#issuecomment-7370224138`. `grep -c 7370224138 CHANGELOG.md` returned 0.

## Root cause
The bare issue URL was written in place of the exact comment URL from the wave header.

## Check
For each ruling comment id in the wave header, `grep -c issuecomment-<id> CHANGELOG.md` must be at least 1. Extends LRN-613 and LRN-627.

## Prevention
When planning a changelog AC, copy the full `issues/<N>#issuecomment-<id>` URL from the wave header into the todo. A bare issue URL never satisfies a ruling-URL AC.
