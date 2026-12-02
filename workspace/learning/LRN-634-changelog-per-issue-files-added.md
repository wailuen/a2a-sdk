---
id: LRN-634
title: Each GH changelog entry needs its own Files and Added lines
category: ops
severity: high
source: redteam
date: 2026-12-02
---

## What happened
The GH-300 entry in CHANGELOG [Unreleased] had no Files: list. It left out `oauth_tokens.py` and `console.js`, and had no `### Added` line for the new public `OAuthTokenStore.revoke_user_counts` or the new `access_only` / `access_tokens` admin wire fields. It also dropped parts of the ruling.

## Root cause
The sibling GH-299 entry already carried a Files: list, so the GH-300 entry was written without one.

## Check
Verify that every GH-NNN bullet in CHANGELOG.md [Unreleased] has its own `Files:` list. Run `grep -cF <file>` for each changed agent_sdk file and confirm it is not 0. Confirm each new public method or wire field has an `### Added` line.

## Prevention
When planning a changelog task, require one Files: list per GH entry, naming every changed file, plus an `### Added` line for each new public method or wire field. A sibling entry's list does not count.
