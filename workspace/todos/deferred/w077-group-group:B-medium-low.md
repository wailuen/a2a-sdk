# w077 — unit:group:B — deferred medium/low findings

- Wave: w077
- Scope: unit:group:B
- Date: 2026-11-30

Non-blocking — these did not block w077's archive. Address opportunistically or fold into a future wave.

## RT-001 (medium) — agent_sdk/app.py:913 — sdkCandidate

Quote: `if vis_entry.decl.ui is not None and vis_entry.decl.visibility == frozenset(`

The GH-289 boot checks miss a case. The warning reads the tool's own decl.visibility, not its effective visibility, and the error only asks whether any ui= tool exists (has_ui_tool), not whether a ui= tool can still be called by the model. Reproduced: Agent(default_tool_visibility={"app"}) with a ui= tool that sets no visibility of its own builds with no error and no warning. Every Tier 1 tool becomes app-only (page_tool, app_tool and plain_tool all report app_only=True), the model gets zero Tier 1 tools, the agent card has zero skills, and no page can ever open because nothing the model can call opens one. The ruling says "Warning when a ui= tool itself is {'app'} only", which is ambiguous between own and effective visibility. The code picked own and is silent on this setup.

Fix: Use the effective value: change the warning condition to `vis_entry.decl.ui is not None and vis_entry.app_only`. Also raise the boot error (fixed text naming the tool) when there are app-only tools but every ui= tool is itself app-only, i.e. compute `has_model_ui_tool = any(e.decl.ui is not None and not e.app_only for e in registry.tier1())` and use it in the error check. Add a test with default_tool_visibility={'app'} plus a ui= tool that sets no visibility. If the developer wants "own" kept literally, record that sub-decision on GH-289 and document the default={'app'} trap in docs/tools.md.

Codify: Boot checks for an opt-in default must read the effective value the default produces (ToolEntry.visibility), not the raw per-tool declaration, or the default bypasses the check.

## RT-002 (medium) — tests/test_gh289_tool_visibility.py:201 — sdkCandidate

Quote: `assert a.content == b.content`

The AC says an agent with no visibility gets a tools/list byte-identical to v0.30.0. test_no_visibility_tools_list_unchanged does not check this. It builds two agents from the current tree and compares their output to each other, so it can never fail on a regression that changes both. Only the `"_meta" not in` line has any force, and it checks one key, not the bytes.

Fix: Pin a literal expected body taken from v0.30.0 (for example `assert a.json()["result"] == {"tools": [{"name": "plain", "description": "d", "inputSchema": {...}}]}` or the exact bytes) and drop the self-comparison. Also cover a ui= tool with no visibility, so the `_meta` with only resourceUri plus the legacy key stays unchanged.

## RT-003 (low) — tests/test_gh289_tool_visibility.py:284 — sdkCandidate

Quote: `assert bodies[0] == bodies[1]`

test_off_legacy_messages_app_only_unknown only checks that the two queued frames are equal. It never checks that they are the -32602 "tool not found" error, so it would still pass if both calls failed for an unrelated reason such as a session or auth error. Confirmed that today the frames are the right -32602 body, so the behaviour is correct and the test is just weak. The `f if isinstance(f, dict) else f` expression on the line before does nothing, and the test patches the private `_identity_key` without monkeypatch.

Fix: Parse frame 0 and assert `error.code == -32602` and `error.message == "tool not found"`. Add a third call to a model-visible tool and assert it succeeds, so a broken session cannot pass silently. Remove the no-op ternary and use pytest's monkeypatch for `_identity_key`.

## RT-004 (low) — agent_sdk/routes/agent_card.py:166 — sdkCandidate

Quote: `emits = [m for e in registry.all() for m in e.decl.emits_types]`

App-only tools are left out of the card's skills and refused on A2A/AG-UI, but their `emits` types still feed the card's output modes and A2UI catalog here. The same happens at agent_sdk/app.py:1178. So the card can advertise output that A2A can never produce. Separately, the boot warning at app.py:784 still says an app-only tool with empty tags "will not be discoverable by tag in A2A catalogs", but that tool is never in the card at all.

Fix: Filter `if not e.app_only` when collecting emits_types for the card (agent_card.py:166) and in app.py:1178, and skip the empty-tags warning for app-only tools. Add a test where an app-only tool with `emits=` does not change the card's output modes.

## RT-005 (low) — agent_sdk/contrib/commitments/executor.py:126 — sdkCandidate

Quote: `entry = self._registry.get(commitment.tool)`

The commitments executor fires any registered tool by name, app-only included, and also under AGENT_SDK_MCP_APPS=off. If an integrator's scheduling tool passes a model-chosen tool name to CommitmentsSource.schedule, the model can still run an app-only tool indirectly, even though the loop refuses it as unknown. That contradicts docs/security.md, which says the SDK's own loop never runs one. GH-288 added a similar gate check here for require_role/require_group, but GH-289 did not. Low because the ruling makes visibility a host hint, not a server boundary.

Fix: In `_fire`, mark the commitment failed with "unknown_tool" when `getattr(entry, 'app_only', False)` is true (the duck-typed getattr pattern already used for the claim gate), or document in DESIGN.md §9 / docs/security.md that commitments ignore visibility.

## RT-006 (low) — DESIGN.md:423 — sdkCandidate

Quote: `Tier 1 tools appear on A2A + MCP; Tier 2 on A2A only. Card, \`tools/list\`, and console all render from the single ToolRegistry.`

The §5.6 opening rule still says all Tier 1 tools appear on A2A and MCP. That is no longer true: app-only Tier 1 tools are now hidden from the A2A card and the model loop, and dropped from MCP under AGENT_SDK_MCP_APPS=off. Only the later GH-289 bullet (line ~433) mentions the exception, so the headline rule is stale (the LRN-598 pattern).

Fix: Amend line 423 to say: "Tier 1 tools appear on A2A + MCP (except app-only tools, see the GH-289 visibility bullet below); Tier 2 on A2A only."
