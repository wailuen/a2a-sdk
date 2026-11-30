# w077 — deferred medium/low findings (unit:group:A)

- Wave: w077
- Scope: unit:group:A
- Date: 2026-11-30

Non-blocking — these did not block w077's archive. Address opportunistically or fold into a future wave.

Findings were deduped by file + description across all redteam rounds. Where two rounds raised the same point, both IDs are listed.

## Medium

### M1 (RT-003 r1, RT-001 r2) — CHANGELOG.md:14 — GH-293 entry cites only one ruling URL [sdkCandidate]
- Quote: `Ruling: https://github.com/wailuen/a2a-sdk/issues/293#issuecomment-7279971155. Files:`
- Issue: AC says the CHANGELOG entry must cite both ruling URLs. Only the sub-decision (7279971155) is cited. The original ruling (issuecomment-7272368167) and its addendum (issuecomment-7273524594) are missing from CHANGELOG.md, DESIGN.md, docs/, the routes/mcp.py module docstring ("Rulings:" line, L12-13) and the test module docstring.
- Fix: Add https://github.com/wailuen/a2a-sdk/issues/293#issuecomment-7272368167 and addendum https://github.com/wailuen/a2a-sdk/issues/293#issuecomment-7273524594 next to 7279971155 in the CHANGELOG GH-293 entry and the mcp.py docstring.
- Codify: A doc AC that says "cite both ruling URLs" is met only when a grep for each ruling's comment id finds it in the target file.

### M2 (RT-002 r1) — tests/test_gh201_mcp_session_sharing.py:155 — foreign-session survival test weakened
- Quote: `assert (await _list(other, theirs)).status_code == 200`
- Issue: If `initialize` with `presented=theirs` wrongly removed the foreign session, `_list(other, theirs)` would revive it and still return 200. The "never evicts it" guard (also line 152) no longer catches that regression.
- Fix: Before each `_list(other, theirs)`, `assert theirs in _sessions(client.app)`. Also assert `_deny_set(client.app).contains(theirs)` is False after the foreign-presenting initialize.

### M3 (RT-002 r2) — tests/test_gh221_mcp_conformance.py:142 — expired non-sealed id test uses a foreign owner [sdkCandidate]
- Quote: `injected = _foreign_session(app)`
- Issue: The 404 would happen from owner mismatch even if non-sealed ids were wrongly revived. "Non-sealed and expired gives 404" is not proven for the caller's own owner.
- Fix: Inject a 32-char hex id owned by the caller (owner = `_identity_key` of the test identity, or copy rec[1] from the caller's real session), set last_seen to 0.0, GET it, assert 404 and that it is gone from `_sessions(app)`. Keep the foreign case as a second assertion if wanted.

### M4 (RT-004 r1) — agent_sdk/routes/mcp.py:1866 — no test that the stream heartbeat check does not revive
- Quote: `if _session_alive(_sessions(app), session_id, owner) is None:`
- Issue: AC says the heartbeat check does not revive. If someone later routes this through `_check_mcp_session`, an evicted/expired session would silently revive and keep a pending elicitation waiting. No test would fail.
- Fix: In tests/test_gh293_mcp_sealed_session.py, open an ELICIT answer stream with a short heartbeat, remove the session (`_remove_session`, or last_seen=0 with small SESSION_TTL_SECONDS). Assert the waiting call ends with the cancel isError and the id is NOT back in `_sessions(app)` before any further client request.

### M5 (RT-005 r1, RT-003 r2) — tests/test_gh293_mcp_sealed_session.py:338, 518 — denied ids not compared byte-for-byte with unknown-id 404 [sdkCandidate]
- Quotes: `assert (await _list(client, a)).status_code == 404` (L338); `assert (await _list(client, sid)).status_code == 404` (L518)
- Issue: AC requires identical 404 body and headers for unknown, foreign, tampered, too-old and denied ids. Denied ids (DELETEd, and replaced at initialize) are only status-checked in test_replaced_id_is_404, test_deleted_id_is_404_live_and_after_restart and test_log_denied_reason. GET /mcp 404 variants (foreign, tampered, denied) are not compared with the GET unknown response.
- Fix: Fetch `unknown = await _list(client, "A" * 51)`. Assert `r.content == unknown.content` and `_stable(r) == _stable(unknown)` for the replaced and DELETEd ids (or add them to test_tampered_too_old_future_all_404_identically). Repeat the comparison for GET /mcp.

### M6 (RT-004 r2, RT-007 r1) — tests/test_gh293_mcp_sealed_session.py:511 — log reason asserts incomplete [sdkCandidate]
- Quote: `assert "mcp session not revived reason=" in text`
- Issue: Implied by the `reason=invalid` assert just before it, so it checks nothing. The `"A" * 51` request is never checked for `reason=malformed`. `expired` and `unsupported_version` are only tested on `_unseal_session_id` return values, not on a route log line.
- Fix: Replace with `assert "mcp session not revived reason=malformed" in text` for the `"A" * 51` request. Add capture_agent_sdk_logs checks: a too-old sealed id (issued_at = now - 8 days) logs `reason=expired`; a sealed id with version 2024-01-01 logs `reason=unsupported_version`. Run each through `_assert_clean`.

### M7 (RT-006 r1) — workspace/components/README.md:47 — component registry drifted (C-054, C-024)
- Quote: `| C-054 | _check_mcp_session (Mcp-Session-Id >64 chars -> 400; unknown/expired/other-owner -> 404; one helper for mcp_post/mcp_get/mcp_delete/messages) | agent_sdk/routes/mcp.py | planned |`
- Issue: `_check_mcp_session` exists but C-054 says planned, and the row is wrong: no >64-char check (still inline in POST, GET, DELETE), DELETE does not use it, expired sealed ids are revived. C-024 (line 27) says "store planned", but `agent_sdk/common/bounded_store.py` `BoundedStore` landed under a different name than `BoundedTtlSingleUseStore`.
- Fix: Mark C-054 present and rewrite to match (POST and GET only, unseal and revive, no length check). Mark C-024 "present (store subset: BoundedStore, no pop or burn-on-mismatch)" and record the subset deviation per LRN-595.

## Low

### L1 (RT-009 r1, RT-006 r2) — agent_sdk/routes/mcp.py:1980 — stale session lifecycle comment in mcp_post [sdkCandidate]
- Quote: `# Session lifecycle: an unknown/expired Mcp-Session-Id is a 404 — except`
- Fix: "# Session lifecycle: an unknown, foreign, tampered, denied or too-old Mcp-Session-Id is a 404 (an expired or restart-lost sealed id is revived for its owner, GH-293), except for initialize itself."

### L2 (RT-010 r1, RT-007 r2) — agent_sdk/routes/mcp.py:390 — stale `_session_elicitation` docstring [sdkCandidate]
- Quote: `(GH-224). Written only at the initialize insert; read with ``.get(sid,`
- Issue: `_revive_session` now also writes `sessions.elicitation[session_id] = sealed.elicitation`.
- Fix: "Written at the initialize insert and at a GH-293 revival (`_revive_session`, from the signed flag)."

### L3 (RT-008 r1) — agent_sdk/routes/mcp.py:1905 — stale version-echo comment
- Quote: `# unknown, expired or other-owner id gets the newest, SI-5). touch=False:`
- Fix: "an unknown, other-owner, tampered or denied id gets the newest; an owned sealed id the table lost echoes its signed version without being registered (peek, GH-293)".

### L4 (RT-013 r1) — agent_sdk/routes/mcp.py:452 — owner silently truncated before HMAC binding
- Quote: `owner_bytes = owner.encode()[:0xFFFF]`
- Issue: Two identity keys sharing the first 64 KiB get the same tag, so one could revive the other's id. Unlikely given claim length caps, but a silent cut in an auth binding fails open.
- Fix: Bind `hashlib.sha256(owner.encode()).digest()` (with its 2-byte length), or refuse to seal/unseal when `len(owner.encode()) > 0xFFFF` and take the invalid path.

### L5 (RT-011 r1) — DESIGN.md:73 — MCP session state dropped from the per-process list
- Issue: The session table, GH-293 deny set and GH-224 pending elicitation table are still per-process (docs/deployment.md and agent_sdk/config.py say so). On a second replica, a DELETEd id would be revived because that replica's deny set is empty.
- Fix: "... OAuth server state (...) and the MCP session table, deny set and pending elicitations are also per-process (sealed session ids survive a restart, GH-293) ..."

### L6 (RT-005 r2) — DESIGN.md:383 — stale "404 unknown/expired/foreign" [sdkCandidate]
- Quote: `Session checks (404 unknown/expired/foreign) run first`
- Fix: "Session checks (404 for unknown, foreign, tampered, denied or too-old ids; an expired or restart-lost sealed id is revived for its owner, GH-293) run first".

### L7 (RT-012 r1) — docs/protocols.md:214 — spec deviation not labelled
- Quote: `by \`DELETE\` or replaced by a new \`initialize\` is denied (404) until a restart.`
- Issue: MCP 2025-06-18 Transports, Session Management: after termination the server MUST answer that id with 404. The ruled design re-accepts a DELETEd id after a restart or deny-set overflow. Behaviour is ruled; only the label is missing.
- Fix: Prefix with "Deviation (GH-293, ruling issuecomment-7279971155):", cite the MCP 2025-06-18 Session Management MUST, and note that deny-set overflow has the same effect.

### L8 (RT-008 r2) — tests/test_gh293_mcp_sealed_session.py:277 — different MASTER_KEY case not tested end to end [sdkCandidate]
- Quote: `c2.app.state.mcp_session_key = derive_subkey("z" * 40, INFO)  # type: ignore[attr-defined]`
- Issue: Overwrites the key after build, so settings.MASTER_KEY through `_resolve_master_key` to the session key is not exercised on the 404 path.
- Fix: Build c2 with `_running(tmp_path / "other", master="z" * 40)`, mint a new token there, and seal the c1 id's owner case by hand (or assert at unseal level with c2's real key). Or keep the swap and add a comment that test_same_master_key_same_session_key covers the build wiring.
