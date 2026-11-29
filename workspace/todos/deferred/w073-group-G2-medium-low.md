# w073 — unit:G2 deferred medium/low findings

- Wave: w073
- Scope: unit:G2
- Date: 2026-11-28

Non-blocking — these did not block w073's archive. Address opportunistically or fold into a future wave.

## RT-001 (medium) — docs/security.md:140

Quote: "- Credential scan: boot fails if the page contains the value of any secret settings field or `artifact_vars` value. The error names the field, never the value."

Issue: The docs say the boot scan catches any `artifact_vars` value. The code only scans SecretStr values: agent_sdk/app.py builds `secret_values` with `if isinstance(value, SecretStr)`. A plain-str artifact_vars value placed in a page is never checked and is served to every MCP client. DESIGN.md:439 ('any secret setting or `artifact_vars` value') and the CHANGELOG entry make the same overstated claim.

Fix: Reword docs/security.md:140 and DESIGN.md:439 to 'the value of any SecretStr settings field or SecretStr `artifact_vars` value', and make the CHANGELOG GH-285 entry say 'SecretStr `artifact_vars` value'. Do not widen the code: the AC limits the scan to SecretStr values.

Codify: Security docs must describe a scan exactly as wide as the code; an `isinstance(value, SecretStr)` filter must show up as 'SecretStr' in the prose.

SDK candidate: yes

## RT-002 (low) — DESIGN.md:430

Quote: "**MCP Apps parity rule (GH-285; rulings https://github.com/wailuen/a2a-sdk/issues/285#issuecomment-7241368291 and https://github.com/wailuen/a2a-sdk/issues/285#issuecomment-7241414708).**"

Issue: The new parity block was inserted after the `---` rule at DESIGN.md:427 that closes §5.6, with two blank lines before it. It sits outside any numbered section, between §5.6 and §6. The AC asked for a new subsection inside §5.6 (~421).

Fix: Move the block (lines 430-439) above the `---` at line 427 so it is the last part of §5.6, and drop the extra blank line.

SDK candidate: yes

## RT-003 (low) — DESIGN.md:435

Quote: "- `tools/list` emits both keys, `_meta.ui.resourceUri` and the legacy `_meta.ui/resourceUri`, with the same value."

Issue: `_meta.ui/resourceUri` reads as a path under `_meta.ui`. The code emits a top-level `_meta` key named "ui/resourceUri" (routes/mcp.py `tool["_meta"] = {"ui": {...}, "ui/resourceUri": uri}`). docs/protocols.md and docs/tools.md use the correct `_meta["ui/resourceUri"]` form, so DESIGN disagrees with them.

Fix: Write it as `_meta["ui/resourceUri"]` to match docs/protocols.md and docs/tools.md.

SDK candidate: yes

## RT-004 (low) — DESIGN.md:387

Quote: "Without a page, capabilities are `tools`/`prompts` only and the `resources/*` methods are -32601."

Issue: The todo AC says the Methods paragraph must no longer say capabilities are `tools`/`prompts` only. The edit adds that exact claim instead. The claim is also loose: `prompts` is advertised only under `mcp_skills="prompts"`, so without a page the capabilities are `tools`, plus `prompts` only in that mode.

Fix: Replace it with: 'Without a page, `resources` is not advertised and the `resources/*` methods are -32601 (`prompts` appears only under `mcp_skills="prompts"`, see below).'

SDK candidate: yes

## RT-005 (low) — docs/tools.md:140

Quote: "- `html` is an absolute `Path` (anchor it with `Path(__file__).parent`) or an inline string."

Issue: The `ui=` guide covers `uri`, `html` and `csp` only. The public `UiResource` fields `prefers_border` and `domain`, and the required `domain` format (`<32 lowercase hex>.claudemcpcontent.com`), appear in no docs page. The only place they are described is the CHANGELOG. The boot limits (1 MiB, must start with `<!doctype html` or `<html`) are not linked from this page either.

Fix: Add bullets to docs/tools.md: `prefers_border` (bool or None, sent as `_meta.ui.prefersBorder`), `domain` (must match `<32 lowercase hex>.claudemcpcontent.com`, sent as `_meta.ui.domain`), and a pointer to docs/security.md for the page boot checks.

SDK candidate: yes
