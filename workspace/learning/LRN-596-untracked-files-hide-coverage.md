---
id: LRN-596
title: Coverage checks using git diff miss untracked files
category: testing
severity: high
source: redteam
date: 2026-11-30
---

## What happened
The new shared helper tests/_log_capture.py was untracked, so `git diff --name-only` hid it. It was named in neither the GH-292 nor the GH-290 CHANGELOG entry, which broke the LRN-413/LRN-433 file coverage check.

## Root cause
The wave-close file-to-CHANGELOG coverage check listed changed paths with `git diff`, which skips new untracked files.

## Check
Run `git status --porcelain -- agent_sdk tests` and verify every listed path, including untracked ones, appears by name in an [Unreleased] CHANGELOG.md entry. Run `grep -n _log_capture CHANGELOG.md` and confirm a match.

## Prevention
When planning a wave-close coverage check, ensure it enumerates paths with `git status --porcelain`, never `git diff --name-only`.
