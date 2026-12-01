# w078 — unit:D — deferred medium/low findings

- Wave: w078
- Scope: unit:D
- Date: 2026-12-01

Non-blocking — these did not block w078's archive. Address opportunistically or fold into a future wave.

Findings are deduped by file + description. Where two redteam rounds reported the same defect, they are merged and both IDs are listed.

## M-1 (medium) — `tests/test_gh298_card_app_only_emits.py:53,67` — no test drives app-only through the Agent default visibility [SDK] (RT-001, RT-002)

Quote: `def _agent(tmp_path: Path, ts: ToolSet) -> Agent:`

Every app-only tool in the file sets `visibility={"app"}` on the tool itself, so the tests cannot tell the effective visibility (`ToolEntry.app_only`) from the raw `ToolDecl.visibility`. In-process mutation, file untouched: `card_emits` patched in `agent_sdk.routes.agent_card` and `agent_sdk.app` to filter on `e.decl.visibility != frozenset({"app"})` passes all 5 tests. That is the same raw-versus-effective bug GH-296 fixed in this wave.

Fix: let `_agent` accept `default_tool_visibility`. Add a test with `Agent(default_tool_visibility={"app"})` and a Tier 1 emitter that sets no visibility of its own (the `ui=` page tool can set `visibility={"model","app"}` to stay callable). Assert `a2ui_enabled` is False, no A2UI extension, and `application/a2ui+json` not in `defaultOutputModes`. Add a mixed case where a tool-level `visibility={"model"}` emitter keeps its catalog under the `{"app"}` default.

Codify: any filter on tool visibility needs a test that sets the value only through `Agent(default_tool_visibility=...)`, or a raw-decl regression passes unnoticed.

sdkCandidate: true

## M-2 (medium) — `tests/test_gh298_card_app_only_emits.py:127` — Tier 2 emits coverage unproven [SDK] (RT-002)

Quote: `    @ts.tool(tier=2, name="tier2_tool", emits=_NormalCard)`

The first AC says the emits set covers Tier 1 and Tier 2 tools that are not app-only. The only Tier 2 emitter emits `_NormalCard`, the same catalog as Tier 1 `normal_tool`, so dropping Tier 2 changes nothing on the card. In-process mutation, file untouched: `card_emits` built from `registry.tier1()` passes all 5 tests. A future change copying the skills filter (`registry.tier1() if not e.app_only`, agent_card.py:213) into `card_emits` would silently drop a composite tool's A2UI catalog and turn A2UI off for a Tier-2-only emitter.

Fix: give the Tier 2 tool its own ContentModel with a separate catalog_id (e.g. `urn:test-gh298-tier2:v1`), register and clean it up in the fixture, and assert the exact catalog list includes it. Add a case where the Tier 2 tool is the only emitter and assert `a2ui_enabled` is True.

Codify: when an AC names two tiers, the fixture must give each tier its own observable output (separate catalog), or one tier's coverage is unproven.

sdkCandidate: true

## M-3 (medium) — `DESIGN.md:256`, `docs/protocols.md:326`, `docs/content-types.md:89` — card catalog / A2UI gate docs not updated for GH-298 [SDK] (RT-003, both rounds)

Quote (docs/content-types.md:89): `advertises every catalog id in the A2UI extension `params.supportedCatalogIds`, so`

Spec and docs still say the A2UI catalogs and the on/off gate come from every registered tool's emits. After GH-298, app-only tools are excluded, and an agent whose only emitter is app-only has A2UI off. Stale sentences:
- DESIGN.md:256: "`supportedCatalogIds` is built from the catalogs of the registered tools' `emits` types ... an agent with no emitting tools leaves the A2UI extension ... off the card".
- docs/protocols.md:326: "left off the card when no registered tool emits an A2UI type, GH-249".
- docs/content-types.md:89: "advertises every catalog id".
- DESIGN.md:435 (GH-289 visibility bullet) says only that app-only tools are "left out of the card" (skills list); nothing about catalogs, output modes or `a2ui_enabled`.

Stable-core card wire behaviour changed without the design doc. An agent author would expect an app-only emitter to turn A2UI on.

Fix: update all three sentences to say the catalogs, the `application/a2ui+json` output mode and `app.state.a2ui_enabled` come from Tier 1 and Tier 2 tools that are not app-only (GH-298, `card_emits`). Add the same note to DESIGN.md:435 and docs/tools.md:242, with a cross-reference. Edit DESIGN.md in place: group E also has uncommitted edits in that file. Add the files to the GH-298 todo's Modifies list and the CHANGELOG Files line.

Codify: a fix that changes what feeds a card or protocol gate must update every DESIGN/docs sentence that describes that input, found by grepping the field name (`supportedCatalogIds`, `a2ui_enabled`).

sdkCandidate: true

## L-1 (low) — `tests/test_gh298_card_app_only_emits.py:140` — app-only structuredContent and `_validate_emits` not exercised [SDK] (RT-004)

Quote: `async def test_app_only_tool_still_in_mcp_tools_list(tmp_path: Path) -> None:`

The AC says `_validate_emits` and MCP structuredContent/outputSchema still cover every tool, but the test only checks outputSchema in tools/list. Nothing calls the app-only tool to check structuredContent, and nothing proves `_validate_emits` still rejects a bad emits type on an app-only tool.

Fix: add a tools/call on `app_tool` asserting `result.structuredContent` is present, and a boot test where an app-only tool emits an unregistered ContentModel and `build_app()` raises ValueError.

sdkCandidate: true

## L-2 (low) — `tests/test_gh298_card_app_only_emits.py:133` — "byte-identical to v0.31.0" check is not a v0.31.0 baseline [SDK] (RT-004)

Quote: `        legacy = [m for e in app.state.registry.all() for m in e.decl.emits_types]`

The reference card is built by the current `build_agent_card` with an unfiltered emits list. It only proves `card_emits` equals the old flattening when nothing is app-only. Any other change to `build_agent_card` in this wave would change both sides equally and still pass.

Fix: rename and redescribe the test (e.g. `test_no_visibility_emits_match_unfiltered`) so it does not claim v0.31.0 identity, or compare against a fixed expected dict or hash from v0.31.0 (`git show c081dff:agent_sdk/routes/agent_card.py`). If a golden hash is added, declare it in the todo (LRN-458).

sdkCandidate: true

## L-3 (low) — `tests/test_gh298_card_app_only_emits.py:67` — unused `normal_visibility` parameter [SDK] (RT-006)

Quote: `def _toolset(*, app: bool, normal: bool, normal_visibility: Any = None) -> ToolSet:`

No test passes `normal_visibility`, so it is dead code and hints at a missing case: a normal tool with `visibility={"model","app"}` must still feed the card.

Fix: remove the parameter, or add a test with `normal_visibility={"model","app"}` asserting `CAT_NORMAL` is still advertised.

sdkCandidate: true

## L-4 (low) — `agent_sdk/routes/agent_card.py:162` — `build_agent_card` docstring drift [SDK] (RT-005)

Quote: `    from the registered tools' ``emits`` types (GH-188). With no catalog to`

The docstring still says catalog IDs come from the registered tools' emits types. Since GH-298, app-only tools are excluded via `card_emits()`.

Fix: change to "from the emits types of tools A2A and AG-UI can run (`card_emits()`; app-only tools excluded, GH-298)".

sdkCandidate: true
