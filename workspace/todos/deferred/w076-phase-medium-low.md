# w076 — phase redteam: medium/low findings

- Wave: w076
- Scope: phase
- Date: 2026-11-30
- Issues in wave: GH-290 (AGENT_SDK_MCP_APPS setting), GH-292 (credential-store secret scan)

Non-blocking — these did not block w076's archive. Address opportunistically or fold into a future wave.

Deduped by file + description across all phase redteam rounds. "Seen" counts how many rounds raised it.
All items are SDK candidates.

## Medium

### M1. Undecryptable store row now fails the whole boot, unnamed — `agent_sdk/app.py:509` (seen 5x)
Quote: `value = store.get(namespace, name)`
`_store_secret_values` decrypts every declared `secret=True` row whenever a `ui=` page or `mcp_instructions` exists. One corrupt blob or AAD mismatch raises `AgentError('credential store decryption failed')` with no field name. Boot fails, admin console included, so the operator cannot find or fix the row. Before GH-292 only that source's tool failed. Not in CHANGELOG or docs; no test.
Fix: catch `AgentError` around `store.get`; raise `ValueError` naming only `<namespace>/<field>` (fail closed), or skip with a warning naming it — pick one with a ruling. Document it in docs/security.md and CHANGELOG upgrade/breaking notes. Test: undecryptable blob for `vendor/api_key` next to a ui page; assert error names the field and holds no plaintext.

### M2. Decrypted secret map not cleared on the failure path — `agent_sdk/app.py:845` (seen 5x)
Quote: `del secret_values`
Deleted only on success. When `find_secret_field`/`resolve_ui` raises (the case the scan exists for), traceback frames (`_build_app` `secret_values`, `_store_secret_values` `found`/`value`, `resolve_ui` `secrets`) keep plaintext alive. Error reporters that capture frame locals (Sentry `include_local_variables`, rich `show_locals`) would ship it off-host. No in-tree code prints locals today, so not a live leak. Breaks the todo's SI-4 rule.
Fix: try/finally from the `secret_values` build through the `resolve_ui` loop, `secret_values.clear()` in finally; clear `found` on exception. Test: make `resolve_ui` raise on a seeded sentinel; assert sentinel absent from every `tb_frame.f_locals` in `exc.__traceback__`.
Codify: a boot-time map of decrypted secrets must be cleared in a finally block, because traceback frame locals keep it reachable.

### M3. Protocol reference wrong under AGENT_SDK_MCP_APPS=off — `docs/protocols.md:167` (seen 5x)
Quote: `- MCP Apps (GH-285): only when a Tier 1 tool declares \`ui=\`. \`initialize\``
Still says resources capability, `resources/*` and `tools/list` `_meta.ui` appear whenever a Tier 1 tool declares `ui=`. Under `off` none appear and all three methods are -32601. GH-290 CHANGELOG file list omits this file (LRN-197 / LRN-573 pattern).
Fix: "only when a Tier 1 tool declares `ui=` and `AGENT_SDK_MCP_APPS` is `on` (the default). Under `off`, or with no page, all three methods are -32601, `initialize` has no `resources` capability and `tools/list` carries no `_meta.ui`." Cite https://github.com/wailuen/a2a-sdk/issues/290#issuecomment-7269614792; add docs/protocols.md to the GH-290 CHANGELOG file list.

### M4. Vacuous "corrupt undeclared row" test — `tests/test_gh292_store_secret_scan.py:251/264` (seen 5x)
Quote: `def test_corrupt_undeclared_row_does_not_fail_boot_without_served_text(tmp_path):`
`toolsets=[]` and no `mcp_instructions`, so the gate at app.py:812 skips the scan. Patched `list_items` never runs, nothing is corrupted, `assert original is not None` is always true. Reverting to `list_items` (decrypting undeclared rows such as `msal_token_cache`) fails no test.
Fix: give the agent a ui page (`_tools(_page('ok'))`); write an undecryptable blob for `vendor/undeclared` (or `vendor/msal_token_cache`) straight into the sqlite table; keep `list_items` patched to raise; seed a declared `api_key`; assert boot succeeds; record `store.get` field names and assert the undeclared one is never read. Drop the trivial assert.

### M5. Vacuous SI-4 "map not on app.state" test — `tests/test_gh292_store_secret_scan.py:153/166` (seen 4x)
Quote: `assert not hasattr(app.state, "store_secrets")`
Checks an invented attribute nothing sets; no sentinel seeded; cannot fail.
Fix: seed a long sentinel into `vendor/api_key`, build with a ui page, walk `app.state._state` recursively (dict/tuple/list/str, skipping `credential_store`), assert absent; also absent from `os.environ` and `settings.model_dump()`.

### M6. Reserved-namespace / reserved-form coverage gap — `tests/test_gh292_store_secret_scan.py:127/140` (seen 5x)
Quote: `("__oauth__", "msal_token_cache"): "gh292-cache-value-123456",`
`__oauth__` is neither reserved nor a source, so it proves nothing; real `msal_token_cache` lives in the source namespace (contrib/obo/cache.py). Only `__model__` is tested: removing `_OAUTH_IDP_FIELDS` or `_BEDROCK_FIELDS` from `declared` fails no test; `secret=False` `__bedrock__/aws_access_key_id` skip untested.
Fix: use `('vendor','msal_token_cache')`; add long-value rows in `__api_keys__` and `__oauth_clients__` that appear in the page (boot succeeds); parametrise boot-fail tests for `__oauth_idp__/client_secret` and `__bedrock__/bearer_token`, `aws_secret_access_key`, `aws_session_token`; boot-succeeds case for `__bedrock__/aws_access_key_id`.

### M7. Admin 409 guard: only one branch tested — `agent_sdk/routes/admin.py:526` / `tests/test_gh292_store_secret_scan.py:165/178` (seen 4x)
Quote: `if field.secret and field.type != "url" and len(value) >= SECRET_SCAN_MIN_LEN:`
Only "vendor secret found in page" is tested. Untested: match only in `mcp_instructions` (409), value under 8 chars (200), `secret=False` `plain_id` (200), `type=url` (200), reserved `__model__/openai_api_key` (409). Inverting any condition fails no test.
Fix: parametrised PUT cases for each branch; stub `validate_credential_url` for the url case.

### M8. Boot-failure tests skip the log check (SI-2) — `tests/test_gh292_store_secret_scan.py:96-101` (seen 2x)
Quote: `assert SENTINEL not in str(exc.value)`
The three boot-failure tests (source secret in page, in instructions, `__model__` key in page) check only the exception text. SI-2 note (LRN-269, LRN-588, C-134) also requires the sentinel absent from every captured log record.
Fix: wrap each failing `build_app()` in `capture_agent_sdk_logs()`; assert `not any(SENTINEL in record_text(r) for r in records)` and that a known logging path is exercised.

### M9. Docs scan width drifts from code — `DESIGN.md:437` (§5.6) (seen 1x)
The 409 clause omits `type != 'url'` and the 8-char minimum. Missing: short-value skip with warning; undeclared keys and internal reserved namespaces never scanned; multi-replica ruling (write checked only against the receiving replica); page texts kept in `served_texts` under `AGENT_SDK_MCP_APPS=off`.
Fix: "when a new secret=True, non-url value of 8 or more characters appears in one of them (page texts are kept even under AGENT_SDK_MCP_APPS=off, so the next boot cannot fail)"; add the skip/never-scanned/replica sentences citing https://github.com/wailuen/a2a-sdk/issues/292#issuecomment-7269614318.

### M10. DESIGN.md §5.5 still says store values are not checked — `DESIGN.md:382` (seen 1x)
Quote: `(SI-6 guard; credential-store values are not checked, so keep them out of artifact vars)`
Contradicts code (app.py ~L812-818) and §5.6.
Fix: "(SI-6 guard), and the stored value (8 or more characters) of any declared secret=True, non-url credential field, keyed <namespace>/<field> (GH-292, see §5.6)"; point to tests/test_gh292_store_secret_scan.py.

### M11. "Caught only by the write check" is false — `docs/security.md:158-159` (seen 2x)
Quote: `are not checked. A secret added to the store while the app runs is caught only` / `by the write check, not at the next page read.`
False for `python -m agent_sdk migrate-store` (`dst_cred.set`, __main__.py:360), direct store writes, and writes on another replica. Those are caught only at next boot, which then fails. Also implies the store is always read at boot.
Fix: "A secret written while the app runs is checked only when it goes through PUT /admin/api/credentials, and only against the texts of the replica that receives the write. Writes made directly to the store, by the CLI, or on another replica are not checked until the next boot, which then fails. The store is read only when mcp_instructions or at least one ui= page exists."

### M12. MCP Apps page scan bullet incomplete — `docs/security.md:174` (seen 1x)
The "MCP Apps pages" bullet limited the scan to SecretStr settings and `artifact_vars` and did not mention `off` mode. (A later round shows the store sentence was added; see L7.)
Fix: confirm the store-value sentence is present; add "Under AGENT_SDK_MCP_APPS=off pages are still read and checked at boot but are never served (GH-290)."

### M13. CHANGELOG GH-292 entry not exact — `CHANGELOG.md:13` (seen 1x)
Says "one `list_items` query per namespace"; code uses `list_fields` plus one get per declared field. Omits the gate (store read only with instructions or a page), no ruling URL, no upgrade note.
Fix: "(list_fields, then one get per declared secret=True, non-url field, so undeclared rows are never decrypted; keyed `<namespace>/<field>`; skipped when there are no mcp_instructions and no ui= page)". Append ruling https://github.com/wailuen/a2a-sdk/issues/292#issuecomment-7269614318. Ensure an Upgrade notes bullet exists (see L8).

### M14. No store-secret-under-off test — `tests/test_gh290_mcp_apps_setting.py:156` (seen 1x)
Only the SecretStr `artifact_var` case proves boot still fails under `off`. A change skipping the store read when pages are disabled passes every test.
Fix: seed `vendor/api_key=SENTINEL`, build with `AGENT_SDK_MCP_APPS=off` and a ui page containing it; assert `ValueError` naming `vendor/api_key`, not containing SENTINEL.

### M15. Duplicate log-capture helper — `tests/_log_capture.py:11` (seen 4x)
Quote: `def capture_agent_sdk_logs() -> Iterator[list[logging.LogRecord]]:`
Near copy of conftest `sdk_caplog` `_capture` (tests/conftest.py:119-155); only difference is fixed DEBUG level. test_gh292 uses both. C-134 marked present without noting overlap; `sdk_caplog` unregistered.
Fix: lift `_capture` to module level in tests/_log_capture.py; make fixture and `capture_agent_sdk_logs` thin wrappers (`'agent_sdk', logging.DEBUG`), or keep only `record_text`. Update the C-134 row.

### M16. Hand-rolled JSON-RPC against the Reuses note — `tests/test_gh290_mcp_apps_setting.py:117` (seen 3x)
Quote: `r = await _raw(transport, token, _rpc(method, params))`
Reuses C-056/C-126 says not to hand-roll; `McpClient.list_resources()`/`read_resource()` exist (agent_sdk/testing/mcp.py:157-169) (LRN-344).
Fix: authed POST /mcp leg uses `McpClient` under `pytest.raises(McpError)` with code -32601. Keep `_raw` only for 401, `/mcp/messages`, and `resources/templates/list`. Add `list_resource_templates()` to McpClient (C-126) or record why not.

### M17. "Byte-identical" test compares dicts, POST /mcp only — `tests/test_gh290_mcp_apps_setting.py:90` (seen 3x; one round rated low)
Quote: `assert off_out == plain_out`
Dict equality ignores key order; `list_tools` returns only the tools array. Legacy POST /mcp/messages never checks `initialize` capabilities or `tools/list` `_meta` under off.
Fix: compare raw response bodies for off vs no-ui agent; add SSE case sending `initialize` and `tools/list` via `/mcp/messages`.

## Low

### L1. 409 wording wrong under off; short admin writes not warned — `agent_sdk/routes/admin.py:530-533` (seen 4x)
Quote: `detail=f"value of {key} appears in a served page or instructions; "`
Under off, `served_texts` still holds page HTML (correct, so next boot cannot fail) but the detail and log say "served page". Docs (deployment.md says "Nothing is served") never say the write check covers unserved pages. Admin writes under 8 chars skip silently while boot warns.
Fix: "value of {key} appears in a ui= page or the MCP instructions; remove it there first" and matching log text; rename `served_texts` to `checked_texts` or document it; add a line to DESIGN.md §5.6 and docs/security.md; optionally warn on short `secret=True` writes.

### L2. Admin write check fails open — `agent_sdk/routes/admin.py:528` (seen 2x)
Quote: `for text in getattr(request.app.state, "served_texts", ()):`
A hand-built app mounting the admin router (supported via `_declared_fields` fallback) has no `served_texts`; every write passes silently.
Fix: read `request.app.state.served_texts` directly (500 fixed text) or log a one-time warning; document the build_app dependency.

### L3. Boot scan imports private route tables — `agent_sdk/app.py:495` (seen 5x)
Quote: `from .routes.admin import _BEDROCK_FIELDS, _MODEL_FIELDS, _OAUTH_IDP_FIELDS`
Layering inversion; a rename in routes/admin.py silently changes scan scope.
Fix: public `RESERVED_FORM_FIELDS` next to `NS_MODEL`/`NS_OAUTH_IDP`/`NS_BEDROCK` in agent_sdk/credentials/; import at module top in both files.

### L4. Module docstring stale after GH-290 — `agent_sdk/routes/mcp.py:67` (seen 5x)
Quote: `only when a Tier 1 tool declares an MCP Apps page (``ui=UiResource(...)``,`
`resources/*` and `tools/list` `_meta` now key on `app.state.ui_resources`, empty under off. `_handle_tools_list` docstring also silent.
Fix: update both docstrings; pages still resolved and checked at boot.

### L5. Redundant tuple splat — `agent_sdk/app.py:1058` (seen 4x)
Quote: `app.state.served_texts = (`
Fix: `app.state.served_texts = checked_texts`.

### L6. Strict-plus-off test is a no-op — `tests/test_gh290_mcp_apps_setting.py:160` (seen 4x)
Quote: `async def test_off_with_strict_schema_mode(tmp_path):`
Single `x: str = ""` field; flattening changes nothing.
Fix: add `y: int | None = None` or a nested model; assert strict-flattened inputSchema (no anyOf null, no $defs) plus no `_meta`.

### L7. Error-naming rule stated twice — `docs/security.md:174` (seen 1x)
Fix: drop the trailing "The error names the field, never the value." or merge.

### L8. GH-292 described three times in [Unreleased] — `CHANGELOG.md:20` (seen 1x)
Changed L13, Fixed L17, Upgrade notes L20 overlap.
Fix: full text under Fixed, migration under Upgrade notes; drop Changed or make it a pointer.

### L9. Off log-line test misses CSP and "exactly one" — `tests/test_gh290_mcp_apps_setting.py:134` (seen 2x)
Quote: `assert any("disabled" in t and URI in t for t in texts)`
Fix: page with a `UiCsp` unique origin; assert origin absent from all records; assert exactly one record contains "disabled".

### L10. Dead code in GH-290 test — `tests/test_gh290_mcp_apps_setting.py:68` (seen 3x)
Quote: `from contextlib import asynccontextmanager  # noqa: F401`
Unused import; unused `app` parameter of `_snapshot`.
Fix: delete the import; drop the parameter and its call-site argument.

### L11. /provision has no 409 guidance — `harness/skills/provision/SKILL.md:252` (seen 1x)
Quote: ``Confirm the response returns `{"set": true}`. Never log the value.``
Fix: on 409 the detail names `<namespace>/<field>`; remove the value from the ui page or `mcp_instructions` (or mark the field `secret=False`), then retry. Mirror to template/.claude/skills/provision/SKILL.md and the `__model__`/`__bedrock__` seeding steps.
