# w073 — phase redteam: medium/low findings (deferred)

- Wave: w073
- Scope: phase
- Date: 2026-11-28

Non-blocking — these did not block w073's archive. Address opportunistically or fold into a future wave.

Findings are deduped by file + description across every redteam round. All are SDK candidates.

## Medium

### RT-001 — `agent_sdk/agent/ui_resource.py:59`
`return c.isspace() or ord(c) < 32 or ord(c) == 127`
- Issue: URI control-character rule only rejects C0, DEL and whitespace. validate_ui accepts `ui://a/v\x9biew` (C1 CSI), U+202E and U+200B. AC says "no whitespace or control chars". These reach the boot log line `mcp ui resource registered uri=%s` and tools/list `_meta` (log spoofing, lookalike URIs).
- Fix: reject any char whose `unicodedata.category` starts with `C` (Cc, Cf, Co, Cn), or limit ui:// URIs to printable ASCII 0x21-0x7E. Add `\x80`, `\x9b`, U+202E, U+200B cases to `test_bad_uri_rejected`.
- Codify: a "no control characters" rule must cover Unicode Cc and Cf, not only ord < 32.

### RT-002 — `agent_sdk/agent/ui_resource.py:22`
`_DOMAIN_RE = re.compile(r"^[0-9a-f]{32}\.claudemcpcontent\.com$")`
- Issue: `$` with `.match()` lets a trailing newline pass; `'a'*32 + '.claudemcpcontent.com\n'` is accepted and sent in `_meta.ui.domain` on resources/list and resources/read.
- Fix: use `fullmatch` or `\Z`; same for `_HOST_RE` and `_HOSTNAME_RE`. Add a trailing-newline case to `test_bad_domain_rejected`.
- Codify: validate whole strings with `re.fullmatch` or `\Z`; bare `$` lets a trailing newline through.

### RT-003 — `agent_sdk/app.py:789`
`ui_entry.description,`
- Issue: resources/list sends the loop docstring as resource description; tools/list uses `decl.mcp_description or description` (GH-207). Loop-only text leaks to MCP clients.
- Fix: pass `ui_entry.decl.mcp_description or ui_entry.description` to `resolve_ui`. Add a wire test with both set asserting resources/list description equals tools/list description.
- Codify: every MCP-facing text field from a tool must use the same `mcp_description or description` choice as tools/list.

### RT-004 — `tests/test_gh285_ui_resource_boot.py:286`
`assert "hello" not in str(exc.value)`
- Issue: can never fail; no bad page contains "hello" (LRN-560 class). Test only matches `my_tool`, so no rejection class is pinned; deleting the empty-page check still passes.
- Fix: put a unique marker (e.g. `MARKER-285`) in each page with content and assert it is absent from the error. Match the error text per class (missing, empty, exceeds, not valid UTF-8, not an HTML document).
- Codify: a leak test must check for a marker actually present in its input.

### RT-005 — `tests/test_gh285_ui_resource_boot.py:364`
`assert [sorted(t) for t in out["tools"]] == [`
- Issue: AC says tools/list for an agent with no ui tools is byte-for-byte unchanged; test compares only key names and absence of `_meta`.
- Fix: compare full `json.dumps(out)` against a pinned value or snapshot (GH-207 byte-identical pattern).
- Codify: "byte-for-byte unchanged" needs a full serialized comparison, not a key-set check.

### RT-006 — `docs/security.md:140`
`- Credential scan: boot fails if the page contains the value of any secret settings field or `artifact_vars` value. ...`
- Issue: code builds secret_values with `isinstance(value, SecretStr)`; plain str artifact_vars values are not scanned. DESIGN.md:439 and the CHANGELOG GH-285 entry overstate the same way.
- Fix: reword all three to "the value of any SecretStr settings field or SecretStr `artifact_vars` value". Do not widen the code (AC limits scan to SecretStr).
- Codify: security docs must describe a scan exactly as wide as the code.

## Low

### RT-007 — `agent_sdk/agent/ui_resource.py:23`
`_HOST_RE` accepts invalid DNS names and port 0 (`https://a..b`, `https://a.com:0`). Browsers drop such CSP sources silently.
- Fix: check each label against `^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$`; require port 1..65535.

### RT-008 — `agent_sdk/agent/ui_resource.py:177`
`if not text.lstrip().lower().startswith(_HTML_STARTS):` — `lstrip()` keeps U+FEFF; a page with a BOM fails with "ui page is not an HTML document".
- Fix: strip one leading U+FEFF before check and serving (or decode `utf-8-sig`), or reject with its own message. Add a BOM test.

### RT-009 — `DESIGN.md:430`
MCP Apps parity block sits after the `---` at DESIGN.md:427, outside §5.6 (AC asked for a subsection inside §5.6).
- Fix: move lines 430-439 above the `---` at 427; remove the extra blank line.

### RT-010 — `DESIGN.md:387`
Methods paragraph still says capabilities are `tools`/`prompts` only (no-page case), which the AC said to remove; also wrong, since `prompts` appears only under `mcp_skills='prompts'`.
- Fix: replace with: "Without a page, `resources` is not advertised and the `resources/*` methods are -32601 (`prompts` appears only under `mcp_skills="prompts"`, see below)."

### RT-011 — `DESIGN.md:435`
`_meta.ui/resourceUri` reads like a path under `_meta.ui`; code emits a top-level `_meta` key `ui/resourceUri`. docs/protocols.md and docs/tools.md use `_meta["ui/resourceUri"]`.
- Fix: write `_meta["ui/resourceUri"]`.

### RT-012 — `docs/tools.md:140`
ui= guide covers only uri, html, csp. `prefers_border` and `domain` (format `<32 lowercase hex>.claudemcpcontent.com`) are documented only in CHANGELOG; page boot limits (1 MiB, must start with `<!doctype html` or `<html`) not linked.
- Fix: add bullets for `prefers_border` (bool or None, sent as `_meta.ui.prefersBorder`) and `domain` (sent as `_meta.ui.domain`), plus a pointer to docs/security.md.

### RT-013 — `agent_sdk/testing/mcp.py:5`
Docstring lists only tools and prompts. docs/testing.md (~L76-79) omits `list_resources()`/`read_resource(uri)`. workspace/components/README.md: C-056 lacks new methods; C-070 says `_page` serves only tools/list and prompts/list.
- Fix: add paginated resources/list and resources/read (GH-285) to docstring and docs/testing.md; update C-056 and C-070.

### RT-014 — `tests/test_gh285_mcp_resources.py:109`
No test builds `mcp_skills='tool'` next to a UI tool, so "load_skill entry carries no _meta" is unguarded.
- Fix: add a case with `Agent(mcp_skills='tool', skills_dir=...)` plus a UI tool; assert the load_skill entry has no `_meta`.

### RT-015 — `agent_sdk/agent/ui_resource.py:180` (CLOSED by GH-292: `find_secret_field` in `agent_sdk/common/redact.py`, C-123)
`if secret and secret in text:` — SecretStr scan duplicated here and in the mcp_instructions check in agent_sdk/app.py (~L775-780); not in the component registry.
- Fix: extract one helper (e.g. `find_secret_field(text, secret_values) -> str | None`) used by both; register it as a component.

### RT-016 — `agent_sdk/routes/mcp.py:293`
-32002 constant cites no spec version/section.
- Fix: cite "MCP 2025-06-18 server/resources, Error Handling (-32002 Resource not found)".

### RT-017 — `agent_sdk/routes/mcp.py:134`
`from ..agent.ui_resource import UI_MIME_TYPE, ui_meta` sits between `..auth.identity` and `..auth.middleware`; in agent_sdk/agent/registry.py:33 `.ui_resource` precedes `.reuse`.
- Fix: move into the `..agent.*` group in mcp.py; put `.ui_resource` after `.reuse` in registry.py.

### RT-018 — `workspace/todos/plan.md:92`
W73 row count is 3; the wave file has 2 todos (GH-285-A, GH-285-C) after the routes todo merged into GH-285-A.
- Fix: change the count column to 2.

## Post-wave review (2026-11-29, fresh redteam after the fix round)

F1, F2, F3, F4 and F5 were fixed by hand before release (256-char URI limit test, `urlsplit` error wrapped in fixed text, `docs/testing.md` in the CHANGELOG file list, CSP origins rebuilt from parsed parts with `localhost`/IPv4 wording in docs, LRN-585 test name).

### F6 (low) — duplicated helpers, not yet merged
- `agent_sdk/agent/ui_resource.py::_check_origin` repeats `agent_sdk/routes/oauth.py::_validated_origin`; the secret-scan loop in `agent_sdk/app.py` is written twice (`mcp_instructions` and UI pages). Registry rows C-123 / C-124 are "planned".
- Fix: move both into `agent_sdk/common/` in a later wave and point C-123 / C-124 at them.
- Target: next wave that touches `routes/oauth.py` or `app.py` boot checks.

### Dead checks noted (no change)
- In `_check_uri`, the `"@"` test, the netloc-equality test and (in `_check_origin`) `parts.path != ""` are unreachable because `_valid_host` already rejects those inputs. Kept as defence in depth.
