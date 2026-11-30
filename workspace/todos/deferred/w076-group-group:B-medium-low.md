# w076 — group:B deferred medium/low findings

- Wave: w076
- Scope: unit:group:B
- Date: 2026-11-30

Non-blocking — these did not block w076's archive. Address opportunistically or fold into a future wave.

## RT-001 (medium) — docs/protocols.md:167

- Quote: `- MCP Apps (GH-285): only when a Tier 1 tool declares \`ui=\`. \`initialize\``
- Description: The protocol reference still says the resources capability, the resources/* methods and the tools/list _meta.ui keys appear whenever a Tier 1 tool declares ui=. Under AGENT_SDK_MCP_APPS=off (GH-290) none of these appear and all three methods answer -32601, so this page now gives the wrong answer for the new mode. The todo's doc AC named only deployment.md, tools.md and DESIGN.md, so this file was missed.
- Fix: Change the bullet to: 'only when a Tier 1 tool declares `ui=` and `AGENT_SDK_MCP_APPS` is `on` (the default). Under `off`, or with no page, all three methods are -32601, `initialize` has no `resources` capability and `tools/list` carries no `_meta.ui`.' Cite the GH-290 ruling URL, and add docs/protocols.md to the CHANGELOG GH-290 file list.
- Codify: When a setting gates a protocol surface, grep every doc that describes that surface (docs/protocols.md as well as deployment/tools/DESIGN) and update each one in the same wave.
- SDK candidate: yes

## RT-002 (low) — agent_sdk/routes/mcp.py:67

- Quote: `only when a Tier 1 tool declares an MCP Apps page (\`\`ui=UiResource(...)\`\`,`
- Description: The routes/mcp.py module docstring still says resources/* exist and tools/list entries carry _meta whenever a Tier 1 tool declares a page. Since GH-290, both depend on app.state.ui_resources, which is empty under AGENT_SDK_MCP_APPS=off. DESIGN.md treats this docstring as the in-code mirror of section 5.5, so it now disagrees with DESIGN.md.
- Fix: Update the docstring: resources/* exist and tools/list adds _meta only for pages in app.state.ui_resources, which build_app leaves empty when AGENT_SDK_MCP_APPS=off (GH-290). Pages are still resolved and checked at boot.
- SDK candidate: yes

## RT-003 (low) — tests/test_gh290_mcp_apps_setting.py:90

- Quote: `    assert off_out == plain_out`
- Description: The AC asks for a test that initialize and tools/list are byte-identical under off. The test compares parsed dicts from McpClient, and dict equality ignores key order. It also runs only on POST /mcp. The legacy SSE test checks resources/* on POST /mcp/messages, but initialize capabilities and tools/list _meta are never checked there.
- Fix: Compare the raw JSON-RPC result bytes (resp.content, or json.dumps of the result without sort_keys) for the off agent and the no-ui agent. Add an SSE-path case that sends initialize and tools/list through POST /mcp/messages and checks the queued responses: no resources capability and no _meta.
- SDK candidate: yes

## RT-004 (low) — tests/test_gh290_mcp_apps_setting.py:160

- Quote: `async def test_off_with_strict_schema_mode(tmp_path):`
- Description: The strict-plus-off test uses input model `In` with a single `x: str = ""` field. It has no $defs, no Optional and no default null, so strict flattening changes nothing. The test only checks that _meta is absent. It would still pass if strict mode were ignored under off, so the AC 'strict plus off works together' is only nominally covered.
- Fix: Give the ui tool an input field such as `y: int | None = None`, a nested model, or an emits model, and assert that the listed inputSchema is the strict-flattened form (no anyOf with null, no $defs). Keep the no-_meta assertion.
- SDK candidate: yes

## RT-005 (low) — tests/test_gh290_mcp_apps_setting.py:134

- Quote: `    assert any("disabled" in t and URI in t for t in texts)`
- Description: The todo's SI-2 note says the off log line must hold URIs only: no HTML text and no CSP origin list. The page declares no CSP, so the 'no CSP origins' part is never checked. The test also asserts that at least one matching line exists, while the AC says exactly one line.
- Fix: Give the test page a UiCsp with a unique origin (for example https://csp-marker-290.example.com), assert that this origin is absent from every captured record, and assert exactly one record contains 'disabled'.
- SDK candidate: yes

## RT-006 (low) — tests/test_gh290_mcp_apps_setting.py:68

- Quote: `    from contextlib import asynccontextmanager  # noqa: F401`
- Description: There is dead code in the new test file. A noqa-suppressed unused import sits inside test_off_identical_to_no_ui, and the `app` parameter of `_snapshot(app, c)` at line 62 is never used.
- Fix: Delete the unused import, and drop the `app` parameter from `_snapshot` along with its argument at the call site.
- SDK candidate: yes
