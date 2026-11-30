# w076 — unit:group:A — non-blocking findings (medium/low)

- Wave: w076
- Scope: unit:group:A
- Date: 2026-11-30

Non-blocking — these did not block w076's archive. Address opportunistically or fold into a future wave.

Findings accumulated across every redteam round, deduped by file + description (near-identical findings from different rounds are merged; original round IDs listed).

## Medium

### M1. Upgrade risk: default secret=True widens boot failure, no migration note
- File: agent_sdk/credentials/fields.py:18 (`secret: bool = True`); CHANGELOG.md:13; docs/security.md
- Rounds: RT-002 (r1), RT-003 (r3)
- Issue: every field not marked secret=False (tenant_id, client_id, account names, regions like `us-east-1`) is now scanned at boot. If such a value (8+ chars) appears in a ui page or mcp_instructions, an existing agent fails build_app on upgrade with no code change. GH-292 is filed under "Fixed" with no warning, and the boot error does not hint at secret=False.
- Fix: add a `**Migration:**` line to the CHANGELOG GH-292 entry and mirror it in docs/security.md (mark non-secret fields secret=False or remove the value from the text). Optionally add a value-free hint to the boot error for store keys: "if this field is not a secret, declare it secret=False".
- Codify: widening a boot-time fail-closed check to values governed by a default-True flag is a behaviour change for existing agents and needs an explicit upgrade note.

### M2. CHANGELOG says "one list_items query per namespace"; code uses list_fields + get per field; no ruling URL
- File: CHANGELOG.md:13; agent_sdk/app.py:506-507
- Rounds: RT-002 (r3), RT-001 (r4)
- Issue: wording is wrong and implies undeclared rows (msal_token_cache) are decrypted at boot. Sibling ruled entries (GH-286/287/288/290) cite a ruling URL; this one does not.
- Fix: replace with "(list_fields then one get per declared secret=True, non-url field, so undeclared rows are never decrypted; keyed `<namespace>/<field>`)". Add "Ruling: https://github.com/wailuen/a2a-sdk/issues/292#issuecomment-7269614318".

### M3. Docs describe the scan wider/narrower than the code
- Files: DESIGN.md:437; docs/security.md:146, 158-159; CHANGELOG.md:13
- Rounds: RT-004 (r2), RT-007 (r3), RT-003 (r4), RT-006 (r4, low)
- Issue:
  - DESIGN.md 409 clause says "a new secret=True value"; code (admin.py:526) also requires type != "url" and len >= SECRET_SCAN_MIN_LEN (8).
  - DESIGN.md omits the short-value skip warning, that undeclared keys and internal reserved namespaces are never scanned, and that page texts are kept in served_texts even under AGENT_SDK_MCP_APPS=off.
  - docs/security.md "A secret added to the store while the app runs is caught only by the write check" is wrong for CLI migration (`dst_cred.set` in __main__.py), direct store writes, and other replicas. The #292 ruling (write checked only against the receiving replica's pages) is documented nowhere.
  - docs/security.md and CHANGELOG say build_app reads the store at boot; code skips the read when there are no mcp_instructions and no ui= page (app.py:810), so short-value warnings never fire then.
- Fix: DESIGN.md: "409 when a new secret=True, non-url value of 8 or more characters appears in one of them (page texts are kept even under AGENT_SDK_MCP_APPS=off)"; add short-value skip with warning naming `<namespace>/<field>`; add that undeclared keys and internal reserved namespaces are never scanned. docs/security.md: "A secret written while the app runs is checked only when it goes through PUT /admin/api/credentials, and only against the pages of the replica that receives the write. Writes made directly to the store, by the CLI, or on another replica are not checked until the next boot, which then fails." Add the same multi-replica note to DESIGN.md §5.6. In docs/security.md and CHANGELOG, add that the store is read only when mcp_instructions or at least one ui= page exists.

### M4. Undecryptable declared row fails boot with no field name
- File: agent_sdk/app.py:507 (`value = store.get(namespace, name)`)
- Rounds: RT-004 (r3)
- Issue: a corrupt blob or AAD mismatch raises AgentError("credential store decryption failed") without naming the row. Boot fails, admin console is down, operator cannot find the bad field. Before, it failed only when that source's tool ran.
- Fix: wrap store.get in try/except AgentError in _store_secret_values; raise ValueError naming `<namespace>/<field>` only (fail closed), or skip with a warning naming it. Add a test seeding an undecryptable declared row next to a page; assert the error names the field and holds no plaintext.

### M5. Plaintext secret map survives in traceback frames on the failure path
- File: agent_sdk/app.py:837/845 (`del secret_values`)
- Rounds: RT-007 (r1, low), RT-004 (r4, medium)
- Issue: `del` runs only on success. When find_secret_field / resolve_ui raises (the case the scan exists for), the traceback keeps the _build_app frame (and resolve_ui's `secrets` param) alive, now holding decrypted store plaintext. Error reporters capturing frame locals (Sentry include_local_variables, rich show_locals) would ship it off-host.
- Fix: wrap the scan block (from ~L809/812 through the resolve_ui loop) in try/finally with `secret_values.clear()`. Optionally clear `found` in _store_secret_values on exception. Add a test that makes resolve_ui raise and asserts the sentinel is absent from every `tb_frame.f_locals` in exc.__traceback__.
- Codify: a boot-time map of decrypted secrets must be cleared in a finally block, not only deleted on success, because traceback frame locals keep it reachable for error reporters.

### M6. Vacuous SI-4 test
- File: tests/test_gh292_store_secret_scan.py:153 (`assert not hasattr(app.state, "store_secrets")`)
- Rounds: RT-003 (r1)
- Issue: checks one invented attribute name nothing sets; store not seeded with a sentinel; cannot fail.
- Fix: seed a long sentinel into vendor/api_key, build the app, walk app.state._state recursively (dict/tuple/list/str); assert sentinel appears only inside app.state.credential_store. Also assert absent from os.environ and settings.model_dump().

### M7. Vacuous "corrupt undeclared row" test
- File: tests/test_gh292_store_secret_scan.py:251-264
- Rounds: RT-005 (r3), RT-002 (r4)
- Issue: test_corrupt_undeclared_row_does_not_fail_boot_without_served_text uses toolsets=[] and no mcp_instructions, so the app.py:810/812 gate skips the scan; the patched list_items never runs; no row is corrupted; `assert original is not None` is trivially true. Would pass if code reverted to list_items.
- Fix: give the agent a ui= page (`_tools(_page('ok'))`) or mcp_instructions so the scan runs. Write an undecryptable blob for vendor/undeclared directly into the sqlite table; keep list_items patched to raise; seed a declared api_key; assert boot succeeds. Optionally patch store.get to record field names and assert "undeclared" is not among them. Drop the trivial assert.

### M8. Boot-failure tests do not check logs for the sentinel (SI-2)
- File: tests/test_gh292_store_secret_scan.py:96 (and the instructions / __model__ boot-failure tests)
- Rounds: RT-005 (r1, part), RT-002 (r2), RT-006 (r3, part), RT-005 (r4)
- Issue: test_source_secret_in_page_fails_boot, test_source_secret_in_instructions_fails_boot and test_model_key_in_page_fails_boot check only str(exc.value). SI-2 requires the sentinel absent from every captured log record too (LRN-269, LRN-588, C-134).
- Fix: wrap each failing build_app() in `capture_agent_sdk_logs()` (or `sdk_caplog('agent_sdk', logging.DEBUG)`); assert `not any(SENTINEL in record_text(r) for r in records)` and that records is non-empty.

### M9. Reserved-namespace and reserved-form coverage gaps
- File: tests/test_gh292_store_secret_scan.py:127 and whole file
- Rounds: RT-004 (r1), RT-003 (r2, part), RT-006 (r2, low), RT-006 (r3, part), RT-008 (r4, low, part)
- Issue: the `("__oauth__", "msal_token_cache")` seed uses a namespace not in RESERVED_NAMESPACES (__api_keys__, __oauth_clients__, __oauth_refresh__, __meta__), not a registered source, and never read by SDK code, so it proves nothing. Real msal_token_cache lives in the source namespace (agent_sdk/contrib/obo/cache.py). Only __model__ is tested among reserved forms: removing _OAUTH_IDP_FIELDS or _BEDROCK_FIELDS from `declared` in app.py fails no test. secret=False __bedrock__/aws_access_key_id skip is untested.
- Fix: replace the __oauth__ row with ("vendor", "msal_token_cache"); add rows in __api_keys__ and __oauth_clients__ whose long values appear in the page (boot succeeds). Add parametrised boot tests for __oauth_idp__/client_secret and __bedrock__ bearer_token, aws_secret_access_key, aws_session_token (boot fails, error names the key), plus __bedrock__/aws_access_key_id (boot succeeds).

### M10. Admin 409 branch tested on one path only
- File: agent_sdk/routes/admin.py:526; tests/test_gh292_store_secret_scan.py
- Rounds: RT-005 (r1), RT-003 (r2, part), RT-008 (r4, low, part)
- Issue: only "vendor secret found in page" is tested. Untested: mcp_instructions-only match (409); value under 8 chars in page (200); secret=False plain_id in page (200); type=url base_url in page (200); reserved field __model__/openai_api_key match (409).
- Fix: add parametrised admin PUT cases for each (stub validate_credential_url for the url case; e.g. api_key="abcd" with "abcd" in page gets 200).

### M11. Duplicate log-capture helper
- File: tests/_log_capture.py:11 (`capture_agent_sdk_logs`); tests/conftest.py:119-155 (`sdk_caplog`)
- Rounds: RT-006 (r1), RT-005 (r2)
- Issue: near byte-identical copy of sdk_caplog (differs only in fixed DEBUG level). The new test file uses both (L137 and L165). C-134 registered as present without noting the overlap.
- Fix: lift sdk_caplog's _capture to module level and make capture_agent_sdk_logs a thin wrapper calling it with ("agent_sdk", logging.DEBUG), or drop the helper and keep only record_text. Update the C-134 registry row to name the single implementation.

## Low

### L1. app.py imports private reserved-field tables from a route module
- File: agent_sdk/app.py:493/495 (`from .routes.admin import _BEDROCK_FIELDS, _MODEL_FIELDS, _OAUTH_IDP_FIELDS`)
- Rounds: RT-008 (r1), RT-007 (r2), RT-008 (r3), RT-007 (r4)
- Issue: layering inversion; the boot security scan depends on private route internals. A rename or split in routes/admin.py silently changes scan scope.
- Fix: move them to public constants in agent_sdk/credentials/fields.py or store.py (next to NS_MODEL, NS_OAUTH_IDP, NS_BEDROCK), e.g. a RESERVED_FORM_FIELDS mapping, or a new agent_sdk/credentials/reserved.py. Import at module top in both admin.py and app.py.

### L2. Redundant tuple splat for served_texts
- File: agent_sdk/app.py:1054/1056 (`app.state.served_texts = (*checked_texts,)`)
- Rounds: RT-008 (r2), RT-009 (r3)
- Issue: checked_texts is already a tuple; three-line no-op copy.
- Fix: `app.state.served_texts = checked_texts`.

All findings are sdkCandidate: true.
