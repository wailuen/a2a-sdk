---
id: LRN-628
title: New refusal on existing path buried in Added bullet
category: ops
severity: high
source: redteam
date: 2026-12-01
---

## What happened
GH-294 made oidc.py refuse IdP sign-in for user ids starting `claude:` or containing `#`, even with the new grant off. It sat inside an Added bullet with no Migration line. GH-298 changed the agent card wire with no Upgrade note.

## Root cause
Behaviour changes for existing deployments were filed under a new opt-in feature. Extends LRN-614.

## Check
Read CHANGELOG `[Unreleased]`: every new refusal or wire change on an existing path has a `### Changed` bullet with `**Migration:**` and a matching `### Upgrade notes` entry.

## Prevention
When planning a CHANGELOG, ensure any new refusal or card/wire change for existing users is a Changed item with Migration and Upgrade note, even if it ships with an opt-in feature.
