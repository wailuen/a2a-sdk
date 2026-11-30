# w077 phase: deferred medium/low findings

- Wave: w077
- Scope: phase
- Date: 2026-11-30

Non-blocking — these did not block w077's archive. Address opportunistically or fold into a future wave.

Findings from every phase redteam round, deduped by file and description. Round IDs repeat across rounds, so each item lists its source IDs. Near-duplicates are merged into one item.

## P-1 (medium) MCP session revival runs before refusal checks

- Files: agent_sdk/routes/mcp.py:2133-2135 (GET), agent_sdk/routes/mcp.py:1995 (POST)
- Sources: RT-005 (medium), RT-006 (low), RT-002 (low), RT-005 (low, POST)
- Quote: `if _check_mcp_session(request.app, presented_session, _identity_key(identity)) is None:`
- Problem: GET /mcp revives a sealed session before the GH-143 global and per-identity stream caps. Revival runs `_evict_identity_lru`, which can remove a live sibling session of the same identity and fail its pending elicitations through `_remove_session` / `fail_session`. A GET then shed with 429 has already changed the session table. Probe: per-identity cap 2, sessions s1 (evicted), s2, s3; stream cap forced to 0; GET with s1 gives 429, then s1 is in the table and s2 is gone. POST does the same before the GH-273 version-mismatch 400 (mcp.py:2000): a lost sealed id with header 2025-11-25 against a 2025-06-18 session gives 400 but the id is re-registered. Breaks the DESIGN.md:381 rule that the shed path admits before it mutates. Before GH-293 the GET check was read-only; the early-exit path already peeks.
- Fix: mcp_get: `_check_mcp_session(..., touch=False, peek=True)` for the 404 decision, run both stream admissions, then call without peek just before the StreamingResponse. mcp_post: peek, run the GH-273 check against the peeked version, then revive. Tests: a shed GET (429) and a GH-273 400 leave the sibling in the table and do not put the presented id back in `_sessions(app)`.
- Codify: a request that can still be refused (429, 400) must only peek at a sealed session; revival evicts siblings and must come after every refusal check.
- SDK candidate: yes

## P-2 (medium) Component registry not updated for GH-293 / GH-291

- File: workspace/components/README.md:27, :47, :128, :131
- Source: RT-006 (medium)
- Problem: Unmet GH-293 AC ("/implement moves C-024 from partial to present"). C-024 still says "store planned" and names BoundedTtlSingleUseStore; the landed class is `BoundedStore` with no pop or burn-on-mismatch. C-054 `_check_mcp_session` still says planned, and its text (>64-char 400 check, DELETE and /messages use) does not match the landed helper. C-135 and C-138 point at credentials/fields.py, but the code is `build_secret_values` / `PageSecrets` in agent_sdk/app.py.
- Fix: C-024 "present (store subset: BoundedStore; no pop or burn-on-mismatch, LRN-595)". C-054 present, "POST and GET only; unseal and revive; length check stays inline". Repoint C-135/C-138 to agent_sdk/app.py with the import-cycle reason. Register `peel_tool_result`.
- SDK candidate: yes

## P-3 (medium) App-only helper tools cannot send page_data (GH-289 x GH-291)

- Files: agent_sdk/routes/mcp.py:1326; docs/tools.md:173; docs/tools.md:230
- Sources: RT-007 (medium), RT-007 (low), RT-003 (low)
- Quote: `if app is None or entry.decl.ui is None or app.state.settings.mcp_apps == "off":`
- Problem: GH-289 adds app-only tools the page calls through the host bridge; the docs example `refresh_rows` (`visibility={"app"}`) has no `ui=`. GH-291 drops page_data for any tool without `ui=`. So the main page-to-tool round trip cannot carry page_data. Probe: `_attach_page_data(entry ui=None, page_data={'rows':[1]})` logs "page data dropped" and attaches no `_meta`. Matches the GH-291 AC literally; neither ruling considered app-only callers, and the docs do not say so.
- Fix: Ask on GH-291 (or GH-289) whether page_data should be delivered for a Tier 1 tool whose effective visibility includes "app" when the agent has a ui= tool. If yes: condition becomes `entry.decl.ui is None and not (entry.visibility and 'app' in entry.visibility)`, scan with the same holder, add a test. If no (or until ruled): in docs/tools.md, under the ToolResult paragraph and under the `refresh_rows` example, say app-only helpers without ui= cannot carry page_data (dropped with a warning) and must return data in the value or structuredContent (use `emits=`).
- SDK candidate: yes

## P-4 (medium) GH-289 boot checks read raw visibility, not the effective value

- File: agent_sdk/app.py:913
- Source: RT-003 (medium), carried from unit:group:B RT-001
- Quote: `if vis_entry.decl.ui is not None and vis_entry.decl.visibility == frozenset(`
- Problem: Checks read `decl.visibility` and only test `has_ui_tool`. `Agent(default_tool_visibility={"app"})` with a ui= tool that sets no visibility boots with no error or warning. Every Tier 1 tool becomes app-only: the model gets zero Tier 1 tools, the card has zero skills, no page can open.
- Fix: Warn on `vis_entry.decl.ui is not None and vis_entry.app_only`. Compute `has_model_ui_tool = any(e.decl.ui is not None and not e.app_only for e in registry.tier1())` and raise the fixed-text boot error when app-only tools exist but it is False. Test with `default_tool_visibility={'app'}` plus a ui= tool with no visibility. If "own visibility" is meant literally, record that on GH-289 and document the trap in docs/tools.md.
- Codify: a boot check on an opt-in default must read the effective value (ToolEntry.visibility), not the raw declaration.
- SDK candidate: yes

## P-5 (medium) Page-secret rebuild after admin write can 500 and fail open

- File: agent_sdk/routes/admin.py:520
- Source: RT-004 (medium), carried from unit:group:C item 2
- Quote: `holder.rebuild()`
- Problem: Rebuild runs after store.set/delete commits, synchronously on the event loop, one store round trip per declared field, with no error handling. One undecryptable or unreachable row makes PUT/DELETE return 500 though the write landed, skips the audit log line, and leaves the old map. A new secret is then not refused in page_data, so the scan fails open.
- Fix: `await asyncio.to_thread(holder.rebuild)` inside try/except, only for secret non-url fields. On failure log fixed text naming no value, keep the 200 body, mark the holder failed so `_attach_page_data` refuses page_data until a rebuild succeeds. Test with a corrupt declared row.
- Codify: a post-commit side effect in an admin write must not turn a committed write into a 500, and a security cache it maintains must fail closed.
- SDK candidate: yes

## P-6 (medium) Harness MCP audit rule still demands 404 for expired session ids

- Files: harness/skills/mcp-check/SKILL.md:77; harness/agents/mcp-advisor.md:90-91; harness/reference/mcp-protocol.md:269; template/.claude/ mirrors of all three
- Source: RT-001 (medium)
- Problem: The rule says an expired Mcp-Session-Id gets 404. GH-293 now revives an expired, evicted or restart-lost sealed id for its owner (200). The protocol audit and every downstream /mcp-check or /agent-verify run will flag ruled behaviour as a violation (same kind of false positive as GH-124).
- Fix: Change the rule to: "404 for unknown, foreign, tampered, denied (DELETEd or replaced) or too-old ids; a server MAY revive an expired or restart-lost id for its own owner (agent-sdk GH-293, ruling https://github.com/wailuen/a2a-sdk/issues/293#issuecomment-7279971155)". Add the matching note next to "expired/terminated -> 404" in mcp-protocol.md:269. Make the same edits in template/.claude/skills/mcp-check/SKILL.md, template/.claude/agents/mcp-advisor.md, template/.claude/reference/mcp-protocol.md, then commit and push the nested template repo (LRN-314, LRN-271).
- Codify: when a wave changes a protocol status code on purpose, grep harness/ and template/.claude/ for the old rule and update both mirrors in the same wave.
- SDK candidate: yes

## P-7 (low) Nested Reusable(ToolResult(Reusable(x))) peels to a double wrapper

- File: agent_sdk/agent/reuse.py:348
- Source: RT-008 (low)
- Quote: `return replace(result, value=inner.value), inner.page_data`
- Problem: Peels to `Reusable(Reusable(x))` (probe confirmed). `ToolResult.__post_init__` refuses nested ToolResult and DeferredResult but not an inner Reusable. invoke_any and the loop fold each unwrap one layer, so A2A and AG-UI fold a `Reusable(...)` repr into model text and the resolved index. MCP unwraps twice and happens to work. Deferred C#1(d) is still open.
- Fix: In peel_tool_result, when `inner.value` is a Reusable return it (inner wins), or reject the shape with a fixed TypeError. Add A2A and MCP tests.
- SDK candidate: yes

## P-8 (low) Session seal tag fails on lone-surrogate owners

- File: agent_sdk/routes/mcp.py:452
- Source: RT-009 (low)
- Quote: `owner_bytes = owner.encode()[:0xFFFF]`
- Problem: Strict UTF-8 encode raises UnicodeEncodeError for an owner with a lone surrogate, so every initialize or revival for that caller is an unhandled 500. Probe: `_seal_session_id(key, 'oauth:c|\ud800', ...)` raises. Such an OIDC `sub` passes validate_id_token_claims. Same line silently truncates owners over 64 KiB (deferred L4).
- Fix: Bind `hashlib.sha256(owner.encode('utf-8', 'surrogatepass')).digest()` (32 bytes, no truncation), or take the "invalid" path when encoding fails. Test with a surrogate-bearing owner.
- SDK candidate: yes

## P-9 (low) Unreachable app-only tools not logged under MCP_APPS=off

- File: agent_sdk/app.py:925
- Source: RT-004 (low)
- Quote: `if settings.mcp_apps == "off":`
- Problem: With AGENT_SDK_MCP_APPS=off, an app-only tool next to a ui= tool is reachable nowhere (MCP omits it, model loop and card hide it), and the boot check passes. The only boot log names disabled page URIs, not the tools.
- Fix: In that branch, log one info line listing the now-unreachable app-only tool names (names only). Test with capture_agent_sdk_logs.
- SDK candidate: yes

## P-10 (low) Wrong term in deployment docs

- File: docs/deployment.md:231
- Source: RT-005 (low)
- Quote: `a key derived from \`MASTER_KEY\`, so after a deploy the same client id is accepted`
- Problem: It is the MCP session id that is accepted again after a deploy, not the OAuth client_id.
- Fix: Change "the same client id is accepted" to "the same session id (`Mcp-Session-Id`) is accepted".
- SDK candidate: yes
