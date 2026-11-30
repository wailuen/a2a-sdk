# w076 — GitHub issues 290, 292

Sourced from open issues on wailuen/a2a-sdk. Both items edit `agent_sdk/app.py`
near the page resolve / secret check, so run them in order: group:A (GH-292)
then group:B (GH-290).
Target: 0.30.0 (adds the AGENT_SDK_MCP_APPS setting).

GH-292 rulings (developer-approved 2026-11-30):
- Admin credential write whose value appears in a served page or the MCP
  instructions: refuse with 409, detail names namespace + field only, store unchanged.
- Boot match: fail the whole build_app (same fail-closed behaviour as today).
- Store values shorter than 8 characters are skipped with a warning naming
  namespace + field. The existing SecretStr settings / artifact_vars check is unchanged.
- Scan scope: declared CredentialField entries with secret=True only. Reserved
  namespaces (__api_keys__, __oauth_clients__, __oauth_refresh__, __meta__) and
  undeclared fields (e.g. msal_token_cache) are never scanned.
- Per-request X-Agent-Credentials values are out of scope; docs say so.
- Multi-replica shared store: a write is checked against the receiving replica's
  pages only. Accepted, since pages come from code.
- Ruling URL: https://github.com/wailuen/a2a-sdk/issues/292#issuecomment-7269614318

GH-290 rulings (developer-approved 2026-11-30):
- Operator setting only, AGENT_SDK_MCP_APPS=on|off, default on. No client-capability
  gate this release (deferred until a live Claude.ai initialize capture).
- off: MCP surface byte-identical to the same agent without ui= tools; boot
  checks on pages still run.
- Ruling URL: https://github.com/wailuen/a2a-sdk/issues/290#issuecomment-7269614792

---

- [ ] `GH-292` security: MCP Apps page and mcp_instructions secret check skips credential-store values ‖ group:A
  - Creates: (modifies `agent_sdk/app.py`, `agent_sdk/agent/ui_resource.py`, `agent_sdk/routes/admin.py`, `agent_sdk/common/redact.py`, `docs/security.md`, `DESIGN.md`, `CHANGELOG.md`; new tests under `tests/`)
  - Reads: `agent_sdk/credentials/store.py`, `agent_sdk/credentials/fields.py`, `agent_sdk/routes/mcp.py`, `workspace/todos/deferred/w073-phase-medium-low.md`
  - Severity: medium
  - Root cause: `secret_values` (`agent_sdk/app.py` ~L767) holds only SecretStr settings fields and SecretStr artifact_vars. The credential store is opened synchronously in build_app (~L701) before the check but its values are never added. Pages (`ResolvedUi.html_text`) and `mcp_instructions` are static, read once at boot. The admin `PUT /admin/api/credentials/{source}/{field}` (`agent_sdk/routes/admin.py` ~L509) stores values without checking served texts.
  - AC: One helper (e.g. `find_secret_field(text, secrets) -> str | None`) is used by both the mcp_instructions check and `resolve_ui`; the duplicate-loop item in `workspace/todos/deferred/w073-phase-medium-low.md` is closed.
  - AC: build_app adds store values for every registered source's declared `secret=True` fields, plus the reserved `_MODEL_FIELDS`, `_OAUTH_IDP_FIELDS` and `_BEDROCK_FIELDS` entries with `secret=True`, keyed `<namespace>/<field>`.
  - AC: `secret=False` fields, `type="url"` fields, reserved namespaces and undeclared fields are never scanned (test with a seeded `msal_token_cache`-style value and a url value in a page: boot succeeds).
  - AC: A seeded source secret in a ui page fails boot; the same value in mcp_instructions fails boot; a `__model__` API key in a page fails boot. The error names namespace + field only and never contains the value.
  - AC: Store values shorter than 8 characters are skipped with a warning naming namespace + field only; a 4-character value in a page does not fail boot.
  - AC: build_app stores the served texts (instructions plus every `ResolvedUi.html_text`) on app.state.
  - AC: `PUT /admin/api/credentials/{source}/{field}` on a `secret=True` field whose stripped value appears in a served text returns 409 with a detail naming namespace + field only; the store keeps its old value; the value is in neither the response nor the logs. A non-matching write still succeeds.
  - AC: `docs/security.md` (~L140), `DESIGN.md` (~L439) and `CHANGELOG.md` describe the scan exactly as wide as the code, including that writes are checked and X-Agent-Credentials values are not.
  - GH: https://github.com/wailuen/a2a-sdk/issues/292
  - Reuses: C-123  # The AC's 'one helper (find_secret_field)' is planned component C-123 secret_value_hits / find_secret_in_public_text, registered for agent_sdk/common/redact.py (today inline at agent_sdk/app.py ~L767-779 and agent_sdk/agent/ui_resource.py ~L203). Land it in agent_sdk/common/redact.py (added to the modified list) and use it from all three callers: mcp_instructions check, resolve_ui, and the new admin PUT check in agent_sdk/routes/admin.py. The C-123 registry row says 'no credential store read, SI-4', which the #292 ruling now overrides. Update the row to say the helper takes a pre-built {'<namespace>/<field>': value} map and never reads the store itself.
  - Reuses: not reused: list_items decrypts undeclared rows (for example msal_token_cache). Use list_fields to find declared names, then one get per declared secret=True, non-url field. build_app is synchronous, so no to_thread wrapper is needed there.
  - Reuses: C-125  # The todo edits resolve_ui and the ResolvedUi boot secret scan in agent_sdk/agent/ui_resource.py, which is registered component C-125. Update the C-125 description: the secret map is now keyed <namespace>/<field> and includes store values.
  - Reuses: C-134  # The AC 'value is in neither the response nor the logs' needs the planned C-134 agent_sdk logger marker-capture fixture (LRN-106, LRN-588). tests/_log_capture.py does not exist yet, so the todo must create it (or name the conftest fixture) and use a long unique sentinel value that the code really reads from the seeded store (LRN-269).
  - SI: SI-2  # The todo adds four new places that could leak a value: the boot ValueError, the short-value warning, the 409 detail, and the admin log line. All four name only '<namespace>/<field>' and never the value. The existing logger.info('credential set: ...') must not run on the 409 path. Tests must seed a long unique sentinel the code really reads from the store and assert it is absent from the exception text, the response body and every captured log record (LRN-269, LRN-588).
  - SI: SI-4  # build_app will now read credential plaintext straight from the store outside any adapter. Rule: the plaintext map stays a local inside build_app and is dropped after the scan. It is never put on app.state, settings or os.environ (LRN-081). Only the served texts go on app.state. The admin PUT check compares the incoming value against those served texts and never loads other stored secrets.
  - SI: SI-5  # AC: PUT /admin/api/credentials/{source}/{field} keeps dependencies=[Depends(require_admin)]. The 409 check runs only after admin auth and after _resolve_credential_field, so a caller without auth cannot use the 409 versus 200 answer to test whether a guessed value appears in a page.

- [ ] `GH-290` protocol/mcp: one ui= tool changes initialize and tools/list for every client; no client gate or off switch ‖ group:B
  - Creates: (modifies `agent_sdk/config.py`, `agent_sdk/app.py`, `agent_sdk/routes/mcp.py`, `docs/deployment.md`, `docs/tools.md`, `DESIGN.md`, `CHANGELOG.md`; new tests under `tests/`)
  - Reads: `workspace/todos/completed/w073-gh-issues.md`, `agent_sdk/routes/mcp.py`
  - Depends: GH-292 (same region of `agent_sdk/app.py`)
  - Severity: medium
  - Root cause: once any Tier 1 tool declares `ui=`, `initialize` advertises `capabilities.resources` and `resources/*` answer for every client, both keyed on `app.state.ui_resources` being non-empty (`agent_sdk/routes/mcp.py` ~L721). The `tools/list` `_meta.ui` / `_meta["ui/resourceUri"]` keys (~L956-958) are added from `entry.decl.ui` directly. No operator setting exists.
  - AC: `agent_sdk/config.py` adds `mcp_apps: Literal["on","off"]` with alias `AGENT_SDK_MCP_APPS`, default `"on"`, next to `mcp_output_schema`; any other value fails settings construction (test).
  - AC: `resolve_ui` still runs for every `ui=` tool regardless of the setting; under `off`, `app.state.ui_resources` is `{}` and one log line says pages are disabled (URIs only, no HTML).
  - AC: `tools/list` adds `_meta.ui` and `_meta["ui/resourceUri"]` only when the tool's page URI is in `app.state.ui_resources`, not on `decl.ui` alone.
  - AC: Test: under `off`, `initialize` and `tools/list` are byte-identical to the same agent with `ui=` removed; `resources/list`, `resources/read` and `resources/templates/list` return -32601.
  - AC: Test: under `off`, a broken page (missing file, or a secret value in the HTML) still fails boot with the same fixed text.
  - AC: Test: under `on` (default) the existing GH-285 tests pass unchanged; `AGENT_SDK_MCP_SCHEMA_MODE=strict` plus `off` works together.
  - AC: Test: `off` also applies to legacy SSE `POST /mcp/messages`.
  - AC: Docs: `docs/deployment.md` setting entry next to `AGENT_SDK_MCP_OUTPUT_SCHEMA`; `DESIGN.md` §5.6 (~L387) and `docs/tools.md` `ui=` section note the `off` behaviour; `CHANGELOG.md` Added entry; cite the #290 ruling URL.
  - AC: No client-capability gate is added; it is recorded under `workspace/todos/deferred/` as pending a live Claude.ai capture.
  - GH: https://github.com/wailuen/a2a-sdk/issues/290
  - Reuses: C-125  # The 'off' mode keys on app.state.ui_resources, which C-125's boot page loader fills, and resolve_ui must still run under off. Record the off-mode behaviour (pages resolved and checked, then app.state.ui_resources set to {}) in the C-125 description.
  - Reuses: C-056, C-126  # The byte-identical initialize/tools/list test and the -32601 resources/list, resources/read and resources/templates/list tests should drive the agent_sdk.testing.mcp McpTestClient (C-056 plus its C-126 resources extension). Do not hand-roll JSON-RPC posts.
  - SI: SI-5  # The todo edits MCP transport handling in agent_sdk/routes/mcp.py (initialize capabilities, resources/* dispatch, tools/list _meta, legacy SSE POST /mcp/messages). AC: under off, the -32601 answers for resources/* still come only after the existing auth on POST /mcp and /mcp/messages. The new gate must not add an early return that runs before identity is checked.
  - SI: SI-2  # The new 'pages are disabled' log line must hold URIs only. No HTML text, CSP origin list or setting value from page content is logged. Back it with a log-capture assertion (C-134).
  - Reuses: C-134  # Assert the off-mode 'pages are disabled' log line holds page URIs only (no HTML text, no CSP origins), using the tests/_log_capture.py fixture that GH-292 creates (GH-290 already depends on GH-292). Place a unique marker string in the page HTML so the no-leak assertion checks a value the code really read (LRN-269, LRN-588).
