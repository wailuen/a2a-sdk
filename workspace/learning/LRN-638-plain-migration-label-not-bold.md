---
id: LRN-638
title: Migration label written plain, not bold, in Changed bullet
category: ops
severity: high
source: redteam
date: 2026-12-03
---

## What happened
The GH-301 `### Changed` bullet carried `Migration: none`, not `**Migration:**`, and had no `issues/301#issuecomment-` ruling URL. The todo's AC text spelled the label without bold, and the author copied it.

## Root cause
The AC text drifted from the repo convention (extends LRN-614).

## Check
`grep -n "Migration:" CHANGELOG.md` for [Unreleased] must show no plain `Migration:` lacking `**` on either side. Each Changed bullet has its own `issuecomment-` URL.

## Prevention
When planning, write the label as `**Migration:**` in the AC. For a wire-content change with no ruling in the wave header, get a ruling comment at plan time.
