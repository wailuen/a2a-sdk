---
id: LRN-615
title: CHANGELOG file list omits modified existing tests
category: testing
severity: high
source: redteam
date: 2026-11-30
---

## What happened
The LRN-596 check failed. `git status --porcelain -- agent_sdk tests` listed four modified existing tests (test_gh201_mcp_session_sharing, test_gh221_mcp_conformance, test_gh224_mcp_elicitation, test_public_api_exports). The `[Unreleased]` section of CHANGELOG.md named none of them; the GH-293 and GH-291 "Tests:" lists named only new files.

## Root cause
The CHANGELOG file list was built from the todo's "Creates" line, which covers new files only. Existing tests edited to fit the change were never added.

## Check
Run `git status --porcelain -- agent_sdk tests`. For each path, grep the `[Unreleased]` section of CHANGELOG.md for its basename and confirm at least one hit. Zero hits is a failure.

## Prevention
When planning or writing the CHANGELOG entry, build the "Tests:" list from `git status --porcelain -- tests`, including modified existing tests, never from the todo's Creates line alone.
