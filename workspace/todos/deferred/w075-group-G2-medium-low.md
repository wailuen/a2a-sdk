# w075 deferred findings: group G2 (medium/low)

> **Status 2026-11-29: every entry below was fixed in the post-wave fix round. Kept for history only; nothing here is open.**

- Wave: w075
- Scope: unit:G2
- Date: 2026-11-29

Non-blocking — these did not block w075's archive. Address opportunistically or fold into a future wave.

Findings are merged across all redteam rounds. Duplicates (same file and same issue) are folded into one entry. Original round IDs are kept.

## Medium

### D-01 (RT-001) Executor gate pre-check reads `entry.decl` without getattr
- File: `agent_sdk/contrib/commitments/executor.py:136`
- Quote: `getattr(entry.decl, "require_role", None) is not None`
- Issue: The registry is documented as duck-typed on `.get(name)` only. An entry with no `decl` now raises AttributeError out of `_fire`. This aborts `tick_once`. The claimed row and later rows in the batch stay `firing` until the reaper runs, and the next lease crashes again. Before GH-288 such an entry fired. The stub in `tests/test_rt004_catchall_frame_parity.py` (outside the todo's Modifies list) had to gain a `decl`. CHANGELOG does not mention the contract change.
- Fix: `decl = getattr(entry, "decl", None)`, then `getattr(decl, "require_role", None)` and `getattr(decl, "require_group", None)`. Revert the stub change, or keep it and add a test where a decl-less entry still fires.
- Codify: a new attribute read on a duck-typed contrib interface must use getattr on every hop, or the interface change must be listed in CHANGELOG.

### D-02 (RT-003 medium / RT-002 low) Executor `except ToolAccessDenied` branch is untested
- File: `agent_sdk/contrib/commitments/executor.py:162`
- Quote: `except ToolAccessDenied as denied:`
- Issue: The AC asks for this branch ahead of the generic AgentError branch. With a real ToolEntry it cannot be reached: the decl check returns for every gated tool, and an ungated tool never raises ToolAccessDenied. No test in `tests/test_gh288_tool_gate.py` reaches it, so deleting it fails nothing (LRN-560). If removed, a refusal would fall to `except Exception` and store the class name as the reason.
- Fix: Add a test with a stand-in entry whose decl has no gate fields and whose `invoke_any` raises `ToolAccessDenied('t', 'missing_role')`. Assert `mark_failed` gets `'missing_role'` and the warning log names only the tool and reason class. Or record the branch as dead against the AC and remove it.
- sdkCandidate: true

### D-03 (RT-004 medium) Shared access check is not a registered component
- File: `workspace/components/README.md`
- Issue: `tool_access_reason` / `enforce_tool_access` (`agent_sdk/agent/registry.py`) is called from four places: `ToolEntry.invoke_any`, the loop per-call check, the loop resume re-check and the MCP elicitation re-check. It is only mentioned in the C-010 prose (Dimension 8: unregistered reusable utility).
- Fix: Register a new C-NNN row for `tool_access_reason` / `enforce_tool_access` / `ToolAccessDenied` / `TOOL_ACCESS_REFUSAL`. List consumers (registry.py `invoke_any`, agent/loop.py, routes/mcp.py, executor.py). State the rule: any new tool-dispatch or resume site must call it, never re-implement it.
- sdkCandidate: true

## Low

### D-04 (RT-005 / RT-003 low) C-110 PendingTable description not updated for GH-288
- File: `workspace/components/README.md:341`
- Quote: `**C-110 PendingTable (present; sibling of C-024 store half)** (`agent_sdk/routes/mcp_elicitation.py`)`
- Issue: Still describes a plain asyncio.Future. Does not say `resolve()` takes the reply POST's Identity, or that the future resolves to `ElicitationReply(message, identity)` which the MCP resume re-check reads (LRN-411/LRN-543 envelope pattern). The plan lists C-110 under Reuses.
- Fix: Add: `resolve(request_id, owner, session_id, message, identity)` sets the future to `ElicitationReply(message, identity)`. The MCP resume re-check reads that identity, never the parked call's. Losing or ignored replies change nothing.
- sdkCandidate: true

### D-05 (RT-006) `ElicitationReply` missing from `__all__`
- File: `agent_sdk/routes/mcp_elicitation.py:29`
- Issue: New public type that PendingTable futures resolve to, used by routes/mcp.py. Sibling public types are listed.
- Fix: Add `"ElicitationReply"` to `__all__`.
- sdkCandidate: true

### D-06 (RT-007) Docs cite bare GH-288 issue URL, not the ruling comment
- File: `docs/security.md:120` (also `docs/tools.md:219`, `DESIGN.md:450`, `CHANGELOG.md:12`)
- Quote: `- Ruling: https://github.com/wailuen/a2a-sdk/issues/288`
- Issue: The wave records the ruling as `https://github.com/wailuen/a2a-sdk/issues/288#issuecomment-7251541276` (items 1-6). Readers cannot find the binding comment. GH-286 cites the comment URL.
- Fix: Use the `#issuecomment-7251541276` link in docs/security.md, docs/tools.md, DESIGN.md (Tool access gate and Identity.roles bullets) and both GH-288 CHANGELOG bullets.
- sdkCandidate: true

### D-07 (RT-008 first) Gate docs do not say admin keys are refused
- File: `docs/security.md:115`
- Issue: docs/security.md:109 and DESIGN.md say admin keys stay accepted and open everything. The new gate section does not say admin keys (api_key identities with no user) are refused. Readers may think admin keys bypass `require_role=`. Code and the admin try console refuse them.
- Fix: In docs/security.md and the DESIGN.md Tool access gate bullet: "API keys (admin keys included), service keys, the bootstrap token ... are always refused; the admin try console cannot run a gated tool."
- sdkCandidate: true

### D-08 (RT-004 low) Comment names a function that does not exist
- File: `agent_sdk/agent/registry.py:486`
- Quote: `# GH-288: per-tool access gate. None = ungated. See check_tool_access().`
- Fix: `See tool_access_reason() / enforce_tool_access().`

### D-09 (RT-005 low) `invoke_any` docstring omits the access check
- File: `agent_sdk/agent/registry.py:1069`
- Issue: `invoke_any` runs `enforce_tool_access` first and can raise ToolAccessDenied (not an AgentError). The docstring lists only AgentError, ToolInputValidationError and timeout.
- Fix: Add a paragraph: GH-288, the access check runs first against `current_identity()` and raises ToolAccessDenied (fixed text, reason class only) before any body or adapter work.

### D-10 (RT-006 low) Loop resume re-check is split across a flag and a no-op branch
- File: `agent_sdk/agent/loop.py:1971`
- Quote: `if resume_refused:`
- Issue: `resume_refused` flag, a repeated `if interrupted.resume_handler is not None` test, and an `if resume_refused: pass` / `elif` chain. Works, but easy to break later.
- Fix: One branch under `if interrupted.resume_handler is not None:`: compute `tool_access_reason(...)`; on refusal set `ok, error = False, TOOL_ACCESS_REFUSAL`; else run the handler try block. Keep the handler-less `else`.

### D-11 (RT-008 low) Decoration-time validation accepts invisible Unicode format characters
- File: `agent_sdk/agent/registry.py:521`
- Quote: `and not any(c.isspace() or ord(c) < 32 or 127 <= ord(c) < 160 for c in value)`
- Issue: Category Cf characters (U+200B, U+202E, others) pass. Such a `require_role=` can never match, so the tool is silently unreachable. Docs do not say matching is exact and case-sensitive (matters for Entra group GUIDs).
- Fix: Also reject `unicodedata.category(c) in {"Cc", "Cf", "Zl", "Zp"}`. Add a docs/tools.md line: match is exact and case-sensitive; copy group ids exactly as the token carries them.
