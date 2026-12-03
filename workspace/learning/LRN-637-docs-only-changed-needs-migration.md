---
id: LRN-637
title: Docs-only Changed bullet still needs bold Migration line
category: ops
severity: high
source: redteam
date: 2026-12-03
---

## What happened
The GH-304 bullet under `### Changed` in [Unreleased] (docs only, "No code change") had no `**Migration:**` line. The repo writes it in bold 62 times, so grep checks miss this bullet.

## Root cause
A docs-only change was assumed to need no migration text (extends LRN-614).

## Check
Every bullet under `### Changed` in [Unreleased] of CHANGELOG.md must contain the literal `**Migration:**`, docs-only ones included (for example `**Migration:** none (docs only)`).

## Prevention
When planning a changelog entry under Changed, put `**Migration:** none (...)` in the todo's AC text for docs-only items too, and write it in bold.
