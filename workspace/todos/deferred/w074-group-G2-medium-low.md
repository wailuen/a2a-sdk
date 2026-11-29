# w074 — group G2 deferred medium/low findings

> **Status 2026-11-29: every entry below was fixed in the post-wave fix rounds (fix agent, then a fresh redteam and a hand-fix round). Kept for history only; nothing here is open. Do not file or redo these.**


- Wave: w074
- Scope: unit:G2
- Date: 2026-11-29

Non-blocking — these did not block w074's archive. Address opportunistically or fold into a future wave.

## RT-001[SDK] — medium — audience switch fails open

- File: `agent_sdk/routes/mcp.py:733`
- Quote: `            oauth_caller=caller is not None and caller.kind == "oauth",`
- Description: The audience switch fails open. The short, field-free note is chosen only when the identity kind is exactly "oauth". An unbound identity (current_identity() is None) or any kind added later gets the full note, which names the vendor sources, the field names and the X-Agent-Credentials header. The GH-286 ruling and SI-2 say OAuth-style callers must never see those names. All three _dispatch sites bind the identity today (mcp.py ~1526, ~1767, ~2136), so nothing leaks now. But a new transport, an in-process caller, or a new identity kind would silently get the full catalogue.
- Fix: Invert the predicate so the full note is the allow-listed case: pass the full note only when `caller is not None and caller.kind in ("api_key", "bootstrap")`, and the fixed sentence for every other case, None included. One way is to rename the parameter to `full_note: bool` or keep `oauth_caller=not (caller is not None and caller.kind in {"api_key", "bootstrap"})`. Add a test in tests/test_gh286_credential_note.py that calls _handle_initialize with no identity bound and with Identity(kind="other", ...) and asserts the short note. No existing test calls _handle_initialize unbound (grep tests), so nothing else needs to change.
- Codify: An audience switch that hides sensitive names must allow-list the callers who may see them, so an unbound or unknown identity gets the restricted text.
- SDK candidate: yes

## RT-002[SDK] — medium — full-text test compares against itself

- File: `tests/test_gh286_credential_note.py:71`
- Quote: `    full = forwarding_instructions(app.state.credential_fields)`
- Description: AC (others) requires that api_key, service and bootstrap callers get today's full text byte for byte. The tests at lines 71 and 82 build the expected value from the function being changed (forwarding_instructions), so the check refers to itself. If someone edits the full-note wording, every test still passes. No test in tests/ pins the literal full text: test_forwarding_integration.py only checks substrings. A scratch comparison against `git show HEAD:agent_sdk/credentials/card.py` confirms the landed code is identical today. The gap is only the missing regression guard (LRN-270 pattern).
- Fix: In tests/test_gh286_credential_note.py add a module constant with the exact pre-GH-286 full text for the fixture fields ("This server uses vendor API credentials configured by the operator (recognized sources and fields — vendorsrc: secret_field). A calling client may also forward them per request via the X-Agent-Credentials header; you do not set these yourself. If a tool reports a configuration or authentication error, the credential is unavailable — ask the user to configure it rather than retrying. Credential values are never logged or echoed."). In test_api_and_service_key_get_full_text and test_bootstrap_gets_full_text, also assert `full == FULL_LITERAL` while keeping the existing comparison the todo prescribes.
- Codify: A byte-for-byte unchanged acceptance criterion needs a literal expected value in the test, not the output of the function under change.
- SDK candidate: yes
