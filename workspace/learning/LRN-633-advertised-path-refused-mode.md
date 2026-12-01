---
id: LRN-633
title: Metadata advertises a registration path a mode refuses
category: protocol
severity: high
source: protocol-audit
date: 2026-12-01
---

## What happened
With AGENT_SDK_OAUTH_ASSERTION_ISSUERS set, AS metadata advertises `client_id_metadata_document_supported: true` and pre-registers the Claude client id. With AGENT_SDK_OAUTH_IDP off, /oauth/authorize refuses that id with `unauthorized_client`. A client that prefers CIMD over DCR may never fall back to /oauth/register.

## Root cause
The advertisement flag was gated on one setting, while the refusal depends on another. No mode combination was checked.

## Check
Run `grep -n "client_id_metadata_document_supported" agent_sdk/routes/oauth.py`. Confirm a test covers ASSERTION_ISSUERS set with IdP off, and that boot warns or refuses in that combination.

## Prevention
When planning a flag that advertises a registration path in AS metadata, list every deployment mode where that path is refused. Add a boot-time check for each, and a live connector probe per mode before release.
