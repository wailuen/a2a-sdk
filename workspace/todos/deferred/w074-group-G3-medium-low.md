# w074 — group G3 deferred findings (medium/low)

> **Status 2026-11-29: every entry below was fixed in the post-wave fix rounds (fix agent, then a fresh redteam and a hand-fix round). Kept for history only; nothing here is open. Do not file or redo these.**


- Wave: w074
- Scope: unit:G3
- Date: 2026-11-29

Non-blocking — these did not block w074's archive. Address opportunistically or fold into a future wave.

Findings are deduped by file + description across all redteam rounds. Where two rounds reported the same issue, the IDs are merged and the fuller fix is kept.

## Medium

### D1 (RT-001, RT-003 round 1) — generator branch of run_loop is untested for input_error_types
- File: `agent_sdk/agent/loop.py` ~1822-1832 (line 1831: `input_error_types=entry.decl.input_error_types,`)
- Issue: the `except ToolInputValidationError` after `entry.invoke_gen` passes input_error_types, but every tool in `tests/test_gh286_validator_messages.py` is a plain coroutine. Only the coroutine site (~1873-1886) is exercised on A2A and AG-UI. Dropping the keyword at the generator site passes the whole suite (LRN-560, LRN-585).
- Fix: register an async-generator tool (yields, then returns) with the PlaceIn model and `input_error_types={'location_xor'}`. Add A2A and AG-UI tests asserting MESSAGE in the tool result, plus a no-allow-list twin asserting the generic phrase.
- Codify: when a change threads a new argument through duplicated call sites (generator and coroutine branches of run_loop), add a test that drives each branch, not just one per surface.
- sdkCandidate: true

### D2 (RT-002, RT-004 round 1) — empty-after-cleaning template fallback is unpinned
- File: `agent_sdk/agent/loop.py` line 1292 (`return safe_line_text(msg) or None`); test gap in `tests/test_gh286_validator_messages.py`
- Issue: AC (render) and the LRN-470 Check require a listed template that cleans to empty to render the generic phrase. No test covers it. Removing `or None` would render `<root> — ` and nothing fails.
- Fix: add a test with an allow-listed PydanticCustomError whose template is only whitespace or bidi/format characters (for example `"‮⁦"`). Assert the rendered text ends with "input failed validation".
- Codify: every fallback branch an AC or LRN Check names needs its own test, even a one-token `or None`.
- sdkCandidate: true

### D3 (RT-003, RT-005 round 1) — SI-2 comments drift across sites
- File: `agent_sdk/agent/loop.py` ~1878-1880 (line 1879), plus `agent_sdk/routes/mcp.py` `_tool_failure`, `agent_sdk/routes/admin.py` ~619-621, `agent_sdk/agent/registry.py` ToolInputValidationError docstring, loop.py module comment, LRN-044 bullet
- Issue: AC (comments) requires every named SI-2 site to say the same thing. The loop.py call-site comment omits brace-free, literal-template, safe_line_text and the 200-char cap, and the line is over 100 chars. No site says "literal-template". admin.py never says the input is not read.
- Fix: use one sentence verbatim everywhere, wrapped to file width: `loc plus a type-derived phrase (SI-2); e['msg'] is read only for an allow-listed, ctx-free, brace-free, literal-template type, then cleaned by safe_line_text and capped at 200 chars; e['input'] is never read`.
- Codify: when an AC says N comment sites must say the same thing, copy one sentence verbatim to every site rather than paraphrasing.
- sdkCandidate: true

## Low

### D4 (RT-004 round 2) — module comment opens with a now-false claim
- File: `agent_sdk/agent/loop.py` line 1071
- Issue: the comment above `_VALIDATION_TYPE_PHRASES` opens "SI-2: we never interpolate e['msg'] or e['input']", then adds an exception four lines later.
- Fix: open with "SI-2: e['input'] is never read, and e['msg'] is read only in the one case below, because both can embed the raw rejected value ...". Keep the exception sentence.
- sdkCandidate: true

### D5 (RT-005, RT-007 round 1) — input_error_types type contract is loose
- File: `agent_sdk/agent/registry.py` lines 545-547 (`_validate_input_error_types(input_error_types or ())`)
- Issue: annotation and error text say set, but list and tuple are accepted. `or ()` lets falsy wrong types (`''`, `0`, `False`, `{}`) pass silently as empty, against AC (decorator).
- Fix: pass `() if input_error_types is None else input_error_types`. Pick one contract: widen annotation and text to Collection[str], or accept only set/frozenset. Add `''` and `{}` to `test_decoration_rejects_bad_codes`.
- sdkCandidate: true

### D6 (RT-006, both rounds) — loose assertions and invisible characters in tests
- File: `tests/test_gh286_validator_messages.py` lines 344, ~226-229, 76, 345
- Issue: `"bad input here" in text or "bad" in text` never pins the cleaned output. `"value failed a validation rule" in text or GENERIC in text` accepts either phrase where only GENERIC is correct. Lines 76 and 345 embed raw U+202E and U+2066.
- Fix: assert `text.endswith('<root> — bad input here')` at 344 and `GENERIC in text` alone at ~229. Write hostile characters as `‮` and `⁦` escapes.
- sdkCandidate: true

### D7 (RT-007 round 2) — docs misdescribe safe_line_text
- File: `docs/tools.md` line 271
- Issue: says control characters are dropped. They are collapsed to a space; only format and bidi characters are dropped.
- Fix: reword to "(control characters collapsed to a space, invisible format and bidi characters dropped)", matching the SafeValueError paragraph.
- sdkCandidate: true

### D8 (RT-008, both rounds) — CHANGELOG entry under the wrong heading
- File: `CHANGELOG.md` lines 13-14
- Issue: the GH-286 input_error_types entry adds new public keywords but sits under `### Changed`; GH-285/GH-287 additions sit under `### Added`. It omits the ruling URL that LRN-470 cites. The literal LRN-494 Check (one Fixed, one Changed) fails, though its intent (no duplicate heading) is met.
- Fix: move the entry to `### Added` and add https://github.com/wailuen/a2a-sdk/issues/286#issuecomment-7248176960. Keep the credential-note entry under `### Changed`. Optionally reword the LRN-494 Check to "at most one of each subheading".
- sdkCandidate: true
