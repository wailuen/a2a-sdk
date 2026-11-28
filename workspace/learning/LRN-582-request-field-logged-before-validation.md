---
id: LRN-582
title: Request field logged before validation needs safe_error_text, not truncation
category: security
severity: high
source: redteam
date: 2026-11-28
---

## What happened
Wave w072 (GH-284): refusal log lines in the refresh path printed `client_id[:8]` straight from the /oauth/token form (unknown and client_mismatch paths). `%0A`, ESC or U+2028 in it forged log lines.

## Root cause
Truncation was treated as sanitisation. `sanitize_text` also does not strip U+2028/U+2029; `safe_error_text` strips C0/C1 and both.

## Check
`grep -n "safe_error_text" agent_sdk/routes/oauth.py` and confirm the refusal logs wrap `client_id`. Test: `tests/test_gh284_refresh_refusal_reasons.py`.

## Prevention
When planning a log line that prints any request field before it is matched to stored data, require `safe_error_text(value, max_len=N)` from `agent_sdk/common/redact.py` and a test with newline, ESC and U+2028.
