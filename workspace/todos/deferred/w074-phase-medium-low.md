# w074 — phase redteam: deferred medium/low findings

> **Status 2026-11-29: every entry below was fixed in the post-wave fix rounds (fix agent, then a fresh redteam and a hand-fix round). Kept for history only; nothing here is open. Do not file or redo these.**


- Wave: w074
- Scope: phase
- Date: 2026-11-29

Non-blocking — these did not block w074's archive. Address opportunistically or fold into a future wave.

## Medium

### RT-001 — docs/protocols.md:239
- Quote: `  \`isError\` (\`The user's answer cannot be returned for this tool.\`): its`
- Issue: GH-287 AC (e) rewrite was applied to line 240 only. The leftover "its" on line 239 runs into line 240's "it declares `emits`", so the doc reads "for this tool.`): its it declares `emits`, so its result must be typed `structuredContent`". The sentence is broken.
- Fix: Drop the trailing "its" from line 239 so the text reads "...for this tool.`): it declares `emits`, so its result must be typed `structuredContent`, and user-typed content never becomes typed output...". Reflow the wrapped lines.
- Codify: When an AC rewrites a phrase that spans a wrapped line, replace the whole phrase across both lines and re-read the joined sentence.
- SDK candidate: yes

### RT-002 — agent_sdk/agent/loop.py:1827
- Quote: `                    ok, error = False, safe_validation_message(`
- Issue: The async-generator ToolInputValidationError site in run_loop (invoke_gen branch) now passes input_error_types, but no test covers it. tests/test_gh286_validator_messages.py registers only coroutine tools, so dropping `input_error_types=entry.decl.input_error_types` here still leaves every test green (LRN-560; AC (surfaces) says both run_loop sites cover A2A and AG-UI).
- Fix: Add an async-generator tool, e.g. `async def place_gen(inp: PlaceIn): yield ...`, with input_error_types={'location_xor'}. Add A2A and AG-UI tests over build_app() ASGI that assert MESSAGE is in the tool result, plus a no-allow-list twin that asserts the generic phrase.
- Codify: When a change threads a new argument through several call sites, each site needs a test that fails when that one site loses the argument.
- SDK candidate: yes

### RT-003 — tests/test_gh286_credential_note.py:129
- Quote: `def test_agent_card_extension_unchanged(app):`
- Issue: AC (others) and Test (6) require the A2A agent card credential extension to be unchanged. The test calls credential_forwarding_extension() directly with a hand-made field object and never fetches the served card. A change that made the card builder audience-aware, or dropped the extension from the card, would still pass (LRN-496, LRN-585).
- Fix: Register a real credentialed SourceAdapter on the app, GET /.well-known/agent-card.json over the ASGI transport, and assert the extension's params (header and sources) and description match the pre-change values. Keep the builder-level assert as a second check.
- SDK candidate: yes

## Low

### RT-004 — tests/test_gh286_validator_messages.py:344
- Quote: `    assert "bad input here" in text or "bad" in text`
- Issue: The disjunctive assert weakens the hostile-character test (LRN-560 bans guard-style disjunctions). The rendered text should be exactly "<root> — bad input here" once the bidi characters are dropped. Accepting any text containing "bad" would also pass if safe_line_text replaced the characters with something else.
- Fix: Assert the exact rendered fragment, e.g. `assert "<root> — bad input here" in text`, and keep the two absence asserts.
- SDK candidate: yes

### RT-005 — tests/test_gh286_validator_messages.py:229
- Quote: `    assert "value failed a validation rule" in text or GENERIC in text`
- Issue: The MCP no-allow-list test accepts either of two phrases. For an unlisted custom code `location_xor` the renderer must give exactly _UNKNOWN_TYPE_PHRASE. The A2A, AG-UI and admin twins already assert GENERIC only, so MCP is pinned less tightly than its siblings.
- Fix: Replace it with `assert GENERIC in text`, matching the other three per-surface tests.
- SDK candidate: yes

### RT-006 — agent_sdk/agent/registry.py:475
- Quote: `    input_error_types: frozenset[str] = frozenset()`
- Issue: The new ToolDecl field sits before emits_types, mcp_description and ui instead of at the end. Any positional ToolDecl construction now shifts those three fields. The SDK's own convention (auth/identity.py: "Trailing so positional callers keep working") appends new fields last.
- Fix: Move `input_error_types` after `ui` at the end of the ToolDecl field list.
- SDK candidate: yes

### RT-007 — agent_sdk/agent/registry.py:547
- Quote: `        error_types = _validate_input_error_types(input_error_types or ())`
- Issue: The `or ()` coercion lets any falsy non-set (`""`, `0`, `False`, `{}`) through as an empty allow-list. The type check in _validate_input_error_types never runs for those values, so `input_error_types=""` is accepted silently while `input_error_types="abc"` fails.
- Fix: Use `() if input_error_types is None else input_error_types` so every non-None value goes through the type check, and add `""` (a bare string) to the decoration-rejects test.
- SDK candidate: yes

### RT-008 — CHANGELOG.md:13
- Quote: `### Changed`
- Issue: The GH-286-B entry adds a new public keyword (`@tools.tool(input_error_types=...)`) and a new kw-only parameter on safe_validation_message, but it is filed under ### Changed. The wave header calls this a "new decorator option", and the GH-287 setting was filed under ### Added.
- Fix: Move the GH-286 input_error_types bullet under ### Added. Keep the credential-note bullet (a behaviour change) under ### Changed.
- SDK candidate: yes

### RT-009 — agent_sdk/agent/loop.py:1071
- Quote: `# Fixed human strings keyed by Pydantic error ``type`` code. SI-2: we never`
- Issue: The SI-2 comment above _VALIDATION_TYPE_PHRASES still opens with "we never interpolate e['msg']" and "only ever see loc plus a type-derived phrase", then adds "The one exception". AC (comments) names this split claim for rewording, but the absolute "never" still leads the comment. The routes/mcp.py:181 comment has a similar problem: it repeats "declares emits: the tool declares emits" and runs on as a comma splice.
- Fix: Reword to "SI-2: ``e['input']`` is never read; ``e['msg']`` is read only for an allow-listed, ctx-free, brace-free template (safe_line_text, 200-char cap) because otherwise it can embed the raw rejected value...". Also tidy mcp.py:181-183 into two sentences without the repeated clause.
- SDK candidate: yes

## Post-wave review round 2 (2026-11-29) — all fixed by hand
- RT-001 legacy `/mcp/messages` API-key full-note test added (`test_legacy_messages_api_key_gets_full_text`).
- RT-003 `agent_sdk/credentials/card.py` docstrings describe the allow-list; `_OAUTH_NOTE` renamed `_SHORT_NOTE`.
- RT-004 `forwarding_instructions(..., restricted)` has no default; a call without it raises `TypeError` (tested).
- RT-005 docs say "the SDK never adds the input value itself".
- RT-006 comments say "replaced by the generic phrase if over 200 chars", not "capped".

## Still open (pre-existing, not from w074)
- LRN-494's literal Check (one `### Fixed` heading) already failed before this wave.
- `agent_sdk/routes/mcp.py` `_finish_tool_result`: an `emits=` tool that returns None gets an empty success with no `structuredContent` while `outputSchema` is advertised (mcp-advisor medium). Deliberate today for cross-surface parity (RT-001/RT-002 comment there); revisit only by developer ruling.
