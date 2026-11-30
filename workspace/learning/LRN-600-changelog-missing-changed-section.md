---
id: LRN-600
title: Breaking behaviour filed only under Fixed or Added
category: sdk
severity: high
source: redteam
date: 2026-11-30
---

## What happened
The [Unreleased] changelog had Added, Fixed and Upgrade notes but no Changed section. GH-292 adds a boot rejection and turns an admin PUT 200 into 409. GH-290 changes tools/list _meta.ui gating. LRN-506 failed.

## Root cause
Behaviour changes that can fail a run that passed before were treated as fixes, so no Migration line or ruling URL was written.

## Check
Run `sed -n '/\[Unreleased\]/,/^## \[0/p' CHANGELOG.md | grep -n "### Changed"` and confirm a match, each bullet with a `**Migration:**` line and a ruling URL.

## Prevention
When a wave adds a boot rejection or changes a wire status code, plan a "### Changed" bullet with Migration line and ruling URL (LRN-506, LRN-472).
