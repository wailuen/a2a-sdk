# w078 — deferred medium/low findings (unit:B)

- Wave: w078
- Scope: unit:B
- Date: 2026-12-01

Non-blocking — these did not block w078's archive. Address opportunistically or fold into a future wave.

Findings were deduped by file + description across all redteam rounds.

## Medium

### M1 (RT-001) — docs/tools.md:247 — boot-warning docs still name only the tool's own visibility [sdkCandidate]
- Quote: `  a \`ui=\` tool whose own visibility is \`{"app"}\`.`
- Issue: After GH-296 the boot warning fires on the tool's effective visibility (its own, else Agent default_tool_visibility), but the public docs still say it fires only when the tool's own visibility is {"app"}; an agent author reading this will not expect the warning from default_tool_visibility={"app"}.
- Fix: Change the line to: a `ui=` tool whose effective visibility (its own, else the `default_tool_visibility`) is `{"app"}`. Also name the default in the boot-error sentence on line 246.
- Codify: When a fix changes which inputs trigger a boot error or warning, update the docs/tools.md rule text in the same todo (add it to Modifies:).

## Low

### L1 (RT-002) — tests/test_gh296_default_visibility_boot.py:70 — boot-error assertion too loose [sdkCandidate]
- Quote: `    assert "ui" in str(exc.value)`
- Issue: The substring "ui" appears in many words (requires, build, guide), so a different ValueError raised earlier in build_app() that names page_tool would still pass this test.
- Fix: Assert on the specific message, for example `assert "is app-only but no Tier 1 tool declares ui=" in str(exc.value)`.

### L2 (RT-003) — workspace/components/README.md:135 — C-142 row names a symbol that does not exist [sdkCandidate]
- Quote: `| C-142 | effective_tool_visibility (tool visibility over Agent default_tool_visibility) | agent_sdk/agent/registry.py | present |`
- Issue: The C-142 registry row names a symbol, effective_tool_visibility, that does not exist anywhere in agent_sdk/. The GH-296 todo called out this drift explicitly, but the row was left stale, so the next planner will reference a missing symbol again.
- Fix: Rename the row's symbol to `ToolEntry.visibility` / `ToolEntry.app_only` (agent_sdk/agent/registry.py), effective visibility computed in ToolRegistry.__init__.
