# w073 — unit:G1 — non-blocking findings (medium/low)

- Wave: w073
- Scope: unit:G1
- Date: 2026-11-28

Non-blocking — these did not block w073's archive. Address opportunistically or fold into a future wave.

Findings came from every redteam round. Repeats across rounds (same file and same issue, different RT ids) are merged into one entry. The RT ids from each round are listed per entry.

## Medium

### M1. Domain regex lets a trailing newline through
- File: `agent_sdk/agent/ui_resource.py` (~L22 `_DOMAIN_RE`, ~L132-133 check)
- Round ids: RT-002 (all rounds)
- Issue: `_DOMAIN_RE` ends in `$` and is checked with `.match`. Python `$` also matches before a final `\n`. `'a'*32 + '.claudemcpcontent.com\n'` is accepted (checked live) and the newline goes out in `_meta.ui.domain` on resources/list and resources/read. The AC asks for a full match.
- Fix: use `_DOMAIN_RE.fullmatch(...)` or anchor with `\Z`. Do the same for `_HOST_RE`. Add a trailing-newline case to `test_bad_domain_rejected`.
- Codify: in Python, validate whole strings with `re.fullmatch` or `\Z`. A bare `$` lets a trailing newline through.

### M2. URI control-char rule misses C1 and format characters
- File: `agent_sdk/agent/ui_resource.py` (~L58 `_unsafe_char`)
- Round ids: RT-003 (all rounds)
- Issue: only C0, DEL and `isspace()` are rejected. `ui://a/\x80`, `ui://app/v\x9biew` (U+009B, read by terminals as a control sequence start), U+202E (direction override) and U+200B (zero-width space) all pass. They reach the boot log line `mcp ui resource registered uri=%s` and the tools/list `_meta`. This allows log spoofing and lookalike URIs. The AC says "no whitespace or control chars".
- Fix: reject `unicodedata.category(c)` in `Cc`/`Cf` (or any `C*`) as well as `isspace()`, or limit `ui://` URIs to printable ASCII 0x21-0x7E. Add `\x80`, `\x9b`, U+202E and U+200B cases to `test_bad_uri_rejected`.
- Codify: a "no control characters" rule must cover Unicode Cc and Cf, not only ord<32.

### M3. URI host check accepts URIs with no host
- File: `agent_sdk/agent/ui_resource.py` (~L71)
- Round ids: RT-004 (round 1)
- Issue: the check only tests that the text before the first `/` is non-empty. `ui://:80/x` and `ui://@/x` pass, and `urlsplit` gives `hostname=None` for both. The AC requires a non-empty host.
- Fix: parse with `urlsplit`, require a truthy `hostname`, no userinfo (`@`) and no empty port. Or match the authority against a strict host pattern. Add both cases to `test_bad_uri_rejected`.

### M4. resources/list description ignores `mcp_description`
- File: `agent_sdk/app.py` (~L789 `ui_entry.description`)
- Round ids: RT-007 (round 1), RT-005 (round 2), RT-001 (round 3)
- Issue: tools/list uses `decl.mcp_description` when set (GH-207). resources/list uses the loop docstring. A probe showed tools/list='MCP-FACING' and resources/list='LOOP-ONLY internal instructions'. Loop-only text leaks to MCP clients.
- Fix: pass `ui_entry.decl.mcp_description or ui_entry.description` to `resolve_ui`. Add a wire test with both set and assert resources/list matches tools/list.
- Codify: every MCP-facing text field taken from a tool must use the same `mcp_description or description` choice as tools/list.

### M5. "Error never echoes the HTML" test can never fail
- File: `tests/test_gh285_ui_resource_boot.py` (~L282-286 `assert "hello" not in str(exc.value)`)
- Round ids: RT-005 (round 1), RT-004 (rounds 2, 3)
- Issue: no parametrized bad page contains `hello`, so the check guards nothing (LRN-560 class). The test also matches only on `my_tool`, so no rejection class is pinned. Deleting the empty check would still pass, because empty and blank pages fall through to the non-HTML check.
- Fix: put a unique marker in each page with content (for example `<!doctype html>MARKER-285` plus padding for oversize, `MARKER-285 just text`, `<div>MARKER-285</div>`) and assert the marker is absent from the error. Also match the class-specific error text per case (missing, empty, exceeds, not valid UTF-8, not an HTML document).
- Codify: a leak test must assert absence of a marker that is actually present in the input it feeds.

### M6. "Byte-for-byte unchanged" tools/list test compares only key names
- File: `tests/test_gh285_ui_resource_boot.py` (~L360-364 `[sorted(t) for t in out["tools"]]`)
- Round ids: RT-006 (rounds 1, 2), RT-005 (round 3)
- Issue: the AC says tools/list for an agent with no ui tools is byte-for-byte unchanged. The test checks key sets and absence of `_meta`. A changed value, key order, new nested key or nextCursor change would pass.
- Fix: compare full `json.dumps(out)` against a pinned expected value, or against output built with `ToolDecl.ui` forced to None on the same app, or a checked-in golden snapshot. Follow the GH-207 "unset output is byte-identical" test pattern.
- Codify: an AC that says "byte-for-byte unchanged" needs a full serialized comparison, not a key-set check.

## Low

### L1. Testing API docs not updated for resources
- Files: `agent_sdk/testing/mcp.py` (L5 module docstring), `docs/testing.md` (~L76-79), `workspace/components/README.md` (C-056, C-070)
- Round ids: RT-008 (round 1), RT-009 (round 2), RT-006 (round 3)
- Issue: docstring and docs list only tools and prompts. The new `list_resources()` / `read_resource(uri)` are documented only in the CHANGELOG. C-070 still says "for both tools/list and prompts/list".
- Fix: add paginated `resources/list` and `resources/read` (GH-285) to the docstring. Update the docs/testing.md McpTestClient paragraph and the C-056 / C-070 rows (resources/list as a third `_page` caller).

### L2. Missing tests: load_skill has no `_meta`; initialize not gated on extensions
- File: `tests/test_gh285_mcp_resources.py` (~L107-109)
- Round ids: RT-009 (round 1), RT-007 (round 2)
- Issue: no case with `mcp_skills='tool'` next to a UI tool. No initialize test with and without `capabilities.extensions['io.modelcontextprotocol/ui']`.
- Fix: add `Agent(mcp_skills='tool', skills_dir=...)` plus a UI tool and assert the load_skill entry has no `_meta`. Add an initialize test showing capabilities and later tools/list are identical with and without the client extension capability.

### L3. CSP host regex accepts invalid DNS names
- File: `agent_sdk/agent/ui_resource.py` (~L23 `_HOST_RE`)
- Round ids: RT-010 (round 1), RT-008 (round 3)
- Issue: accepts empty labels (`https://a..b`), labels with a hyphen at the edge after a dot, and port 0 (`https://a.com:0`). Browsers drop such CSP sources, so the page breaks quietly instead of failing at decoration.
- Fix: check each dot-separated label against `^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$` and require a port, when present, in 1..65535.

### L4. Page with a UTF-8 BOM fails boot as "not an HTML document"
- File: `agent_sdk/agent/ui_resource.py` (~L176-177)
- Round ids: RT-008 (round 2), RT-007 (round 3)
- Issue: `str.lstrip()` does not remove U+FEFF, so a valid page saved with a byte-order mark (common on Windows editors) fails with a misleading message. Same for a page that starts with an HTML comment before the doctype.
- Fix: strip a leading U+FEFF before the check and before serving (or decode with `utf-8-sig`), or reject with its own fixed message. Add a BOM test.

### L5. Import order
- Files: `agent_sdk/routes/mcp.py` (L134), `agent_sdk/agent/registry.py` (L33)
- Round ids: RT-011 (round 1), RT-009 (round 2), RT-008 (round 3)
- Issue: `from ..agent.ui_resource import UI_MIME_TYPE, ui_meta` sits between `..auth.identity` and `..auth.middleware`. In registry.py `.ui_resource` comes before `.reuse`.
- Fix: move into sorted position (join the `..agent.*` group; place `.ui_resource` after `.reuse`).

### L6. -32002 spec citation lacks version and section
- File: `agent_sdk/routes/mcp.py` (~L293)
- Round ids: RT-009 (round 2)
- Issue: the comment cites no spec version or section, unlike the rest of the file.
- Fix: cite "MCP 2025-06-18 server/resources §Error Handling".
