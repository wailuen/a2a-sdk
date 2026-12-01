---
id: LRN-618
title: Changelog Added bullet omits new public symbols
category: protocol
severity: high
source: redteam
date: 2026-12-01
---

## What happened
The GH-294 [Unreleased] Added bullet named settings and files but none of the new public names: `id_jag.py` `__all__` symbols, new `oidc.py` module-level fetch API, `OAuthTokenStore(static_clients=...)`, `JWT_BEARER_GRANT`, `CLAUDE_CIMD_*`. LRN-379 and LRN-433 checks failed.

## Root cause
The changelog was written from the feature description, not from the diff of public surface.

## Check
Grep the [Unreleased] section of `CHANGELOG.md` for each name in the new module's `__all__`, each promoted helper, and each new constructor keyword. Confirm every one matches.

## Prevention
When a wave adds a module with `__all__`, promotes private helpers to module level, or adds constructor keywords, plan a changelog task that lists every such name and removed private helper.
