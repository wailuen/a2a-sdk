# SDK issue candidates — w077 (2026-11-30)

These critical/high findings from wave w077 are classified as
SDK-level. Status is re-checked against the final tree: fixed-in-wave candidates were
already fixed by this wave; run `/sdk-issue-scan` on the still-open ones to file them on
`wailuen/a2a-sdk`. One confirmation per filing — nothing is filed automatically.

## Candidate 1: The page-secrets holder is always filled with the full map of decrypted credential-store values, even when no tool declares ui= or when AGENT_SDK_MCP_APPS=off. Those secrets then stay in memory on app.state.page_secrets for the life of the process. Because the rebuild function is None in that case, a deleted or rotated secret is never dropped. This goes beyond the recorded SI-4 exception and contradicts DESIGN.md. Fix: seed the holder only when a ui= tool exists and MCP Apps is on; otherwise leave it empty. Add a test for the no-ui= case.
- Severity: high
- Component: security
- File: agent_sdk/app.py
- Status: fixed-in-wave
- Rationale: SDK internals (app boot, credential store handling) keep decrypted secrets in memory with no consumer. This is an SDK security defect, not agent code.

## Candidate 2: When a ToolResult wraps a DeferredResult (directly or inside a Reusable), the SDK unwraps the ToolResult only after the deferred check has run. The deferred handle is never awaited, so the tool's real work never runs. MCP tools/call returns isError:false with the text 'DeferredResult(handle=<coroutine ...>)', and the A2A model messages also hold that text. The loop's own deferred check (near loop.py:1828) misses this case too. Fix: refuse a DeferredResult/ToolResult value in ToolResult.__post_init__, or unwrap before every deferred check; add MCP and A2A tests.
- Severity: high
- Component: sdk/loop
- File: agent_sdk/agent/registry.py
- Status: fixed-in-wave (ToolResult.__post_init__ refuses a DeferredResult or ToolResult value, also inside a Reusable; tests/test_gh291_page_data.py::test_tool_result_refuses_deferred_value)
- Rationale: Bug in the SDK tool registry and agent loop (ToolResult/DeferredResult handling) that leaks internal text onto the MCP and A2A wire and silently drops tool work.

## Candidate 3: The regression test for LRN-428 (an owner at its session cap must never evict another caller's sessions) no longer proves anything. Since GH-293, a request with an evicted session id brings it back, and the test sends that request before it checks the session table. With eviction stubbed out to do nothing, the test still passes. Fix: check table membership for every foreign id before any request that can revive it. Also add a GH-293 case where the owner revives its own evicted id at the global cap.
- Severity: high
- Component: protocol/mcp
- File: tests/test_gh201_mcp_session_sharing.py
- Status: fixed-in-wave (membership asserted before any request; tests/test_gh201_mcp_session_sharing.py::test_reviving_owner_session_at_cap_never_evicts_other_identity added)
- Rationale: SDK test guarding MCP session eviction rules in agent_sdk/routes/mcp.py has become toothless, so an SDK protocol regression could ship unnoticed.

## Candidate 4: The GH-291 requirement asks for a test proving that a tool returning ToolResult gives the same output as a plain return on A2A, AG-UI, A2UI, admin Try and the commitments executor. Only A2A, AG-UI and admin Try are tested. No test covers an A2UI-negotiated request or a commitment fired for a ToolResult tool, and agent_sdk/contrib/commitments/executor.py was listed as changed but has no diff. Fix: add one parity test for A2UI and one for the commitments executor, and assert that 'ToolResult(' and the page marker never appear.
- Severity: high
- Component: sdk/loop
- File: tests/test_gh291_page_data.py
- Status: fixed-in-wave (tests/test_gh291_page_data.py::test_a2ui_output_identical_for_wrapper_and_plain and ::test_commitments_executor_identical_for_wrapper_and_plain)
- Rationale: Missing SDK test coverage for how the new ToolResult wrapper behaves on SDK surfaces (A2UI delivery and the contrib commitments executor). This is SDK code coverage, not agent code.

## Candidate 5: test_boot_warning_ui_tool_app_only fails when run on its own. It listens with the default pytest log capture around build_app(). When it is the first test to build an app, configure_logging() turns off log propagation for agent_sdk partway through, so the warning never reaches the capture. It passes only when an earlier test already set up logging. Fix: use capture_agent_sdk_logs from tests/_log_capture.py (or the sdk_caplog fixture) around build_app().
- Severity: critical
- Component: sdk/build
- File: tests/test_gh289_tool_visibility.py
- Status: fixed-in-wave
- Rationale: Order-dependent failure in the SDK's own test suite, caused by the SDK's boot-time logging setup. It breaks the SDK test gate when tests run alone or in a different order.
