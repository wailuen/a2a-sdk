# w077 deferred findings: unit:group:C (medium/low)

- Wave: w077
- Scope: unit:group:C
- Date: 2026-11-30

Non-blocking — these did not block w077's archive. Address opportunistically or fold into a future wave.

Findings are deduped by file + description across all redteam rounds. Where rounds reported the same issue, the entries are merged and the original IDs are listed.

## Medium

### 1. Nested / deferred ToolResult shapes leak the wrapper (agent/reuse.py:332, :348)
- Round IDs: RT-003 (x2), RT-009 (low)
- Quote: `    if isinstance(result, ToolResult):`
- peel_tool_result removes only one ToolResult layer and runs after deferred detection. (a) MCP: `ToolResult(DeferredResult(...), page_data=...)` passes resolve_deferred_result; the handle repr (pending Task, server file path) goes out as content text with isError false (GH-120 class). (b) loop.py checks DeferredResult (~L1890) before the peel (~L2007), so the same return is cached and folded unawaited. (c) `ToolResult(ToolResult(v, page_data=P), ...)` leaks the inner wrapper: admin Try returned `{'value': 'v', 'page_data': {...}}`, commitments get the object, A2A model text gets its repr, MCP drops inner page_data silently. (d) `Reusable(ToolResult(Reusable(x)), ...)` peels to `Reusable(Reusable(x))`; callers unwrap one layer only.
- Fix: ToolResult.__post_init__ raises TypeError (fixed text) when value is a ToolResult, a DeferredResult, or a Reusable wrapping either; reject or flatten double-Reusable. A DeferredResult must resolve to a ToolResult, not be wrapped by one. Tests for every shape on MCP and A2A.

### 2. Admin credential write: page-secret rebuild after commit (routes/admin.py:520, :551, :563)
- Round IDs: RT-005, RT-004, RT-002
- Quote: `    _rebuild_page_secrets(request)` / `        holder.rebuild()`
- Rebuild runs after store.set/delete commits, with no error handling. One undecryptable or unreachable row (LRN-594 mode, Azure Table transient) makes PUT/DELETE return 500 though the write landed. The audit log line is skipped. The holder keeps the old map: a new secret is not refused in page_data (fails open), a deleted one stays held. Probe confirmed. The rebuild is also synchronous store I/O on the event loop, one round trip per declared field, for every write including non-secret fields. Sibling handlers use asyncio.to_thread (GH-202).
- Fix: rebuild only for secret non-url fields; `await asyncio.to_thread(holder.rebuild)` in try/except. On failure, log fixed text naming no value, keep the 200 body, and either update the holder incrementally (set/pop `<namespace>/<field>`, honoring SECRET_SCAN_MIN_LEN, secret=True, non-url) or mark it failed so page_data is refused until a later rebuild succeeds. Test with a corrupt declared row.
- Codify: a post-commit side effect in an admin write must not turn a committed write into a 500, and a security cache it maintains must degrade fail-closed.

### 3. Missing regression tests for page_data / ToolResult (tests/test_gh291_page_data.py, agent/runner.py:1095)
- Round IDs: RT-004, RT-007, RT-001
- Quote: `    raw_result, _ = peel_tool_result(raw_result)`
- (a) Deadline for a DeferredResult resolving to ToolResult is untested (only the depth cap is). (b) The peel in runner._run_deferred_background (A2A/AG-UI long_running) has no test: a probe replacing it with identity leaked MARK into the A2A task and model messages and no test failed (LRN-219 pattern). Loop resume_handler peel is also untested. Reusable(ToolResult) and generator terminal-yield ToolResult are tested on MCP only. (c) No test that _meta is absent on a type-mismatch isError (BaseModel not in emits) or an interrupt result.
- Fix: A2A and AG-UI tests with a long_running tool returning `_chain(2, ToolResult(...))`, Reusable(ToolResult(...)) and a generator terminal-yield ToolResult; assert MARK absent from artifacts, model.calls and SSE frames, output byte-identical to a plain return, and `'ToolResult('` not in `repr(record.messages)`. MCP test where the deferred handle sleeps past the tool timeout and gives isError with no _meta. emits tool returning a wrong BaseModel inside ToolResult has no _meta. A2A resume_handler returning ToolResult folds to .value.
- Codify: every surface-specific peel/unwrap call site needs its own surface test; a mutation that removes the call must fail a test.

### 4. LRN-594 Check names a removed symbol (workspace/learning/LRN-594-boot-scan-decrypts-only-declared.md:17)
- Round IDs: RT-006, RT-009
- Quote: "Verify in agent_sdk/app.py that `_store_secret_values` is skipped when there are no served texts..."
- `_store_secret_values` was replaced by `build_secret_values`. The check now matches nothing and passes silently.
- Fix: update the Check (and line 11) to name `build_secret_values(..., include_store=...)` in agent_sdk/app.py (include_store gate on `mcp_instructions or has_ui_tool`, one store.get per field in `wanted`). Add that PageSecrets.rebuild must also read only declared fields.

### 5. Component registry drift (workspace/components/README.md:128, :131)
- Round IDs: RT-007, RT-008, RT-005
- Quote: `| C-135 | declared_secret_values | agent_sdk/credentials/fields.py (or agent_sdk/common/redact.py beside C-123) | present |`
- C-135 and C-138 are marked present in credentials/fields.py, but neither symbol exists in agent_sdk/. The real code is build_secret_values + PageSecrets in agent_sdk/app.py (import-cycle deviation, LRN-595). peel_tool_result, PageSecrets and the PAGE_DATA_* limits are unregistered.
- Fix: repoint C-135/C-138 to agent_sdk/app.py with the import-cycle reason; list callers (routes/mcp.py _attach_page_data, routes/admin.py _rebuild_page_secrets). Register peel_tool_result (near C-016/C-017) with the rule that every new dispatch surface calls it before folding a result. Register PageSecrets.

### 6. ToolResult missing from the §4.0 stable-core list (DESIGN.md:143)
- Round IDs: RT-006, RT-004
- The ruling, the AC, DESIGN.md:434 and tests/test_public_api_exports.py treat ToolResult as stable core; §4.0 lists only Reusable/ReuseKind/DeferredResult.
- Fix: list `Reusable`/`ReuseKind`/`DeferredResult`/`ToolResult`; add `_meta["io.a2a-sdk/page"]` under wire shapes.

### 7. Size limit narrowed without a ruling (routes/mcp.py:1340)
- Round IDs: RT-003 (medium), RT-010 (low)
- Quote: `    if total > PAGE_DATA_MAX_CHARS:`
- Ruling (issue 291, comment 7269615796) sets one ~150,000-char limit across content + structuredContent + _meta. Code applies it only to results carrying page_data; DESIGN.md:434 records the narrowing with no ruling URL. Wave self-decision; needs ratification.
- Fix: post the narrowing on issue 291 for a ruling and cite the URL in DESIGN.md:434 and CHANGELOG. If the ruling covers all results, move the check into _finish_tool_result with a CHANGELOG behavior-change note.

## Low

### 8. Page-secret map is per replica (app.py:154, docs/security.md:136)
- Round IDs: RT-008, RT-005
- Rebuild only updates the replica that served the admin write. With a shared store, other replicas scan against stale values until restart. docs/security.md and docs/tools.md say values are "refreshed after each admin credential write" with no caveat; DESIGN records this limit for the 409 check only.
- Fix: get a ruling and document the limit in DESIGN.md §5.6, docs/security.md and docs/tools.md, or rebuild periodically / from a store change marker or short TTL.

### 9. Secret scan fails open when holder is missing (routes/mcp.py:1343)
- Round IDs: RT-011, RT-008
- Quote: `    holder = getattr(app.state, "page_secrets", None)`
- Fix: missing holder returns `_page_error(_PAGE_DATA_REFUSED)` and logs the tool name, or read `app.state.page_secrets` directly.

### 10. Fixed error texts not pinned (tests/test_gh291_page_data.py:547)
- Round IDs: RT-007(c), RT-006
- Quote: `    assert _text(over) != "v"`
- Size test asserts only `!= "v"`; secret tests never assert "tool output refused". structuredContent term of the size sum is never exercised.
- Fix: assert `== "tool output too large"` and `== "tool output refused"`; add a boundary case with an emits tool.

### 11. No-leak assertion checks an absent value (tests/test_gh291_page_data.py:525)
- Round ID: RT-007
- Quote: `@pytest.mark.parametrize("mode", ["list", "intkey", "nan", "surrogate"])`
- 'list' and 'intkey' payloads hold no MARK, so `_assert_clean(...)` proves nothing (LRN-588).
- Fix: use `page_data=[MARK]` and `{1: MARK}`.

### 12. invoke_any return type is Any (agent/registry.py:1120)
- Round ID: RT-009
- Fix: typing.overload on `with_page_data: Literal[False]` returning Any and `Literal[True]` returning `tuple[Any, dict[str, Any] | None]`.

### 13. Todo lists executor.py as modified but it has no diff (contrib/commitments/executor.py:1)
- Round ID: RT-010
- Behavior is correct (invoke_any strips ToolResult; test_commitments_executor_identical_for_wrapper_and_plain covers it).
- Fix: drop it from the Modifies list, or add a one-line docstring note that ToolResult is stripped to .value here.

All findings are marked sdkCandidate: true.
