# Plan — Azure Table Storage backends (0.4.0)

## Goal

Replace all three SQLite persistence stores with Azure Table Storage backends
so Azure Container Apps agents can run multiple replicas without losing
credential or operational state on restart. Azure Files mounts (currently
the broken workaround) are completely eliminated.

## Stores migrated

| Store | SQLite class | Azure class | ABC needed |
|-------|-------------|-------------|------------|
| CredentialStore | `EncryptedSqliteStore` | `AzureTableCredentialStore` | already exists (`CredentialStore`) |
| CommitmentStore | `CommitmentStore` (concrete) | `AzureTableCommitmentStore` | extract `CommitmentBackend` |
| SubscriptionStore | `SubscriptionStore` (concrete) | `AzureTableSubscriptionStore` | extract `SubscriptionBackend` |

## Wave summary

| Wave | File | Parallel group | Slices | Depends |
|------|------|---------------|--------|---------|
| W0 ✅ 2026-06-14 | w000-scaffold.md | sequential | 5 | — |
| W1 ✅ 2026-06-14 | w001-azure-credential-store.md | B (parallel with W2,W3) | 6 | W0 complete |
| W2 ✅ 2026-06-14 | w002-azure-commitment-store.md | C (parallel with W1,W3) | 6 | W0 complete |
| W3 ✅ 2026-06-14 | w003-azure-subscription-store.md | D (parallel with W1,W2) | 5 | W0 complete |
| W4 ✅ 2026-06-14 | w004-wire-migrate.md | sequential | 7 | W1+W2+W3 complete |
| W5 ✅ 2026-06-14 | w005-template-docs.md | E (parallel within) | 6 | W4 complete |

**Total:** 6 waves, 35 slices

---

# Plan — Protocol bug fixes (0.4.1)

## Goal

Fix 5 protocol conformance bugs surfaced by downstream agents after the 0.4.0 release (GH issues #4–#8). All 5 are independent file-level changes; they can be implemented in a single parallel wave.

## Issues

| Issue | Severity | Component | Root cause summary |
|-------|----------|-----------|-------------------|
| #4 | High | `routes/mcp.py` | `Mcp-Protocol-Version` response header on `initialize` returns default (`2025-03-26`), not the negotiated version from the body |
| #5 | Medium | `routes/agent_card.py` | `x-agui.customEvents` is a flat `string[]`; `valueSchema` missing |
| #6 | High | `agent/runner.py` | `ContentModel` artifacts emit only `TextPart`; `DataPart` never emitted unless A2UI extension activated by client (A2A §D3 violation) |
| #7 | Medium | `auth/middleware.py` | `resource_metadata` in `WWW-Authenticate` only set for `/mcp`; all other 401s return bare `Bearer realm="agent"` |
| #8 | Medium | `common/cors.py` | `Access-Control-Expose-Headers` absent from OPTIONS 204 preflight; blocks browser OAuth discovery |

## Wave summary

| Wave | File | Parallel group | Slices | Depends |
|------|------|----------------|--------|---------|
| W6 ✅ 2026-06-14 | w006-protocol-bugfixes.md | F (all parallel) | 5 | — |
| W15 [x] ✅ 2026-06-17 | w015-gh-issues.md | A+B | 4 | — |
| W16 [x] ✅ 2026-06-17 | w016-gh-issues.md | A+B+C | 7 | — |
| W17 [x] ✅ 2026-06-17 | w017-gh-issues.md | G | 2 | — |
| W18 [x] ✅ 2026-06-18 | w018-gh-issues.md | G | 1 | — |
| W19 [x] ✅ 2026-06-18 (GH-66 carved → W19b, closed 2026-06-18) | w019-gh-issues.md | G | 6 | — |
| W19b [x] ✅ 2026-06-18 GH-66 --from-github gitignore gap | w019b-gh66-reopened.md | G | 1 | — |
| W20 [x] ✅ 2026-06-18 | w020-gh-issues.md | G | 4 | — |
| W20b [x] ✅ 2026-06-20 | w020b-workflow-hardening.md | G | 3 | W20 |
| W22 [x] ✅ 2026-06-20 | w022-gh-issues.md | G | 5 | — |
| W23 [x] ✅ 2026-06-20 (GH-78/79/81/83/84) | w023-gh-issues.md | G | 5 | — |
| W24 [x] ✅ 2026-06-21 (GH-86) | w024-gh-issues.md | G | 1 | — |
| W25 [x] ✅ 2026-06-21 (GH-87, GH-88, GH-89) | w025-gh-issues.md | G+H | 3 | — |
| W26 [x] ✅ 2026-06-22 (GH-90, GH-91) | w026-gh-issues.md | G | 2 | — |
| W27 [x] ✅ 2026-06-24 (GH-92, GH-93) | w027-gh-issues.md | G | 2 | — |
| W28 [x] ✅ 2026-06-24 (GH-94) | w028-gh-issues.md | G | 1 | — |
| W29 [x] ✅ 2026-07-10 (GH-95–GH-101) | w029-gh-issues.md | G | 7 | — |
| W30 [x] ✅ 2026-07-11 (GH-104, GH-105) | w030-gh-issues.md | G | 2 | — |
| W31 [x] ✅ 2026-07-11 (AGUI-1, AGUI-2, AGUI-3) | w031-ag-ui-wire-fidelity.md | G | 2 | — |
| W32 [x] ✅ 2026-07-14 (GH-110–GH-114) | w032-gh-issues.md | G | 5 | — |
| W33 [x] ✅ 2026-07-14 (GH-115–GH-117) | w033-gh-issues.md | G | 3 | — |
| W34 [x] ✅ 2026-07-14 (GH-119–GH-121; RT-001/RT-002 group-G budget-exhausted findings fixed) | w034-gh-issues.md | G | 4 | — |
| W35 [x] ✅ 2026-07-19 (GH-118, GH-122; target 0.5.42) | w035-gh-issues.md | G | 2 | — |
| W36 [x] ✅ 2026-07-24 (GH-123 AUTH_SURFACE reconciliation; landed on main v0.5.44, commit 376f6cc) | completed/w036-gh-issues.md | G | 1 | — |
| W39 [x] ✅ 2026-08-16 (GH-129–GH-139; renamed from W36 per RT-004 — the original id collided with the completed W36 row above, whose archive `mv` would have overwritten it) | completed/w039-gh-issues.md | G | 8 | — |
| W59 [x] ✅ 2026-10-23 (GH-204B, GH-208–GH-211, GH-213, GH-215–GH-221 partial/whole; archived by hand — wave gate blocked only on template PR #2 merge, which pairs with the 0.18.0 release) | completed/w059-gh-issues.md | G | 13 | — |
| W60 [x] ✅ 2026-10-23 (GH-218 docs, GH-219 parts 1/2/4, GH-221 parts 4–6, GH-222, GH-223; archived by hand — wave gate blocked only on template PR #2 merge, which pairs with the 0.18.0 release) | completed/w060-gh-issues.md | G | 5 | — |
| W61 [x] ✅ 2026-10-23 (GH-225 multi-type emits, GH-228 scope-scan hardening; archived by hand after a release-gate MCP fix for LRN-469) | completed/w061-gh-issues.md | G | 2 | — |
| W62 [x] ✅ 2026-10-24 (GH-205 mcp_skills, GH-206 strict schema mode, GH-207 mcp_description, GH-212 id-safe text, GH-214 no deleteSurface, GH-229 acceptance args, GH-230 SafeValueError, GH-231 API docs gated; archived by hand after G1 budget stop) | completed/w062-gh-issues.md | G | 8 | — |
| W63 [x] ✅ 2026-10-24 (GH-233 acceptance-api.js parse fix + workflow parse test, GH-234 AG-UI test client; archived by hand) | completed/w063-gh-issues.md | G | 2 | — |
| W64 [x] ✅ 2026-10-24 (GH-235 ingress depth cap + AG-UI resume, GH-236 load_skill, GH-237 test clients, GH-238/239 console, GH-240 A2A catalog negotiation, GH-241 safe errors, GH-242 test fixes; archived by hand) | completed/w064-gh-issues.md | G | 8 | — |
| W65 [x] ✅ 2026-10-24 (GH-243/244 console, GH-245 test clients, GH-246 MCP body cap + id checks, GH-247 AG-UI resume validation, GH-248 A2A route, GH-249 A2UI gating, GH-250 core ingress + bidi safe text; archived by hand) | completed/w065-gh-issues.md | G | 8 | — |
| W66 [x] ✅ 2026-10-25 (GH-251 ingress, GH-252 docs/lock, GH-253 regression tests, GH-254/255 console, GH-256 test clients, GH-257 single A2UI gate, GH-258 catalog, GH-259 A2A route, GH-260 rate limit; /sdk-autoloop cycle 1, archived by hand) | completed/w066-gh-issues.md | G | 10 | — |
| W67 [x] ✅ 2026-10-25 (GH-261 A2UI per-request decision, GH-262 catalog wire rules, GH-263 console, GH-264 test helpers, GH-265 failed-bearer limiter, GH-266 error-code mapping, GH-267 cleanup; /sdk-autoloop cycle 2, archived by hand) | completed/w067-gh-issues.md | G | 7 | — |
| W68 [x] ✅ 2026-10-26 (GH-268 test helpers, GH-269 AG-UI text scrub + console caps, GH-270 A2UI reserved data_types + catalog, GH-271 A2A echo/mimeType/docs, GH-272 failed-bearer 429 challenge, GH-273 MCP session version, GH-274 example/tests/registry; /sdk-autoloop cycle 3, archived by hand) | completed/w068-gh-issues.md | G | 7 | — |
| W69 [x] ✅ 2026-10-30 (GH-275 enum/Literal errors name the allowed values; archived by hand) | completed/w069-gh-issues.md | G | 1 | — |
| W70 [x] ✅ 2026-11-01 (GH-224 MCP elicitation for ToolInterrupt: SSE answer mode, pending table, schema converter; archived by hand) | completed/w070-gh-issues.md | G | 1 | — |
| W71 [x] ✅ 2026-11-12 (GH-276 admin try binds identity + forwarded creds, GH-277 OAuth label never from client_name, GH-278 runner resume at archive, GH-279 frozen wave file + dangling-depends; archived by hand) | completed/w071-gh-issues.md | G | 4 | — |
| W72 [x] ✅ 2026-11-28 (GH-280 audience ruling documented + pinned, GH-281 wire() on every surface + JSON coercion, GH-282 refresh reuse grace window with sibling pairs, GH-283 access TTL setting 600-86400, GH-284 refresh refusal reason codes) | completed/w072-gh-issues.md | G | 5 | — |
| W73 [x] ✅ 2026-11-29 (GH-285 MCP Apps: ui= on tools, resources/list + resources/read + resources/templates/list, _meta.ui.resourceUri + legacy key, CSP on the resource; two post-wave fix rounds; archived by hand) | completed/w073-gh-issues.md | G | 2 | — |
| W74 [x] ✅ 2026-11-29 (GH-286 short credential note for every caller except api_key/bootstrap + allow-listed validator messages via input_error_types, GH-287 AGENT_SDK_MCP_OUTPUT_SCHEMA=full|omit; two post-wave fix rounds; archived by hand) | completed/w074-gh-issues.md | G | 3 | W73 |
| W75 [x] ✅ 2026-11-29 (GH-288 roles/groups kept on Identity per sign-in + per-tool require_role/require_group gate, refuse only, keys always refused; two post-wave fix rounds; archived by hand) | completed/w075-gh-issues.md | G | 2 | W74 |
| W76 [x] ✅ 2026-11-30 (GH-292 page + mcp_instructions secret scan covers declared secret=True credential-store fields, admin PUT 409 on a match, 8-char minimum; GH-290 AGENT_SDK_MCP_APPS=on|off, off byte-identical to no ui= tools, boot checks still run; archived by hand) | completed/w076-gh-issues.md | G | 2 | W75 |
| W77 [x] ✅ 2026-12-01 (GH-293 sealed MCP session ids: HMAC subkey of MASTER_KEY, revive after restart / idle / LRU eviction, deny set for replaced and DELETEd ids; GH-289 tool visibility model/app, app-only hidden from all models and the card, opt-in default; GH-291 ToolResult page_data as CallToolResult._meta["io.a2a-sdk/page"]; GH-294 held at plan review and moved to w078; archived by hand) | completed/w077-gh-issues.md | G | 3 | W76 |
| W78 [x] ✅ 2026-12-01 (GH-295 revive only after the 429/400 checks; GH-296 boot check reads the effective default visibility; GH-297 page-secret rebuild off the event loop and fail-closed; GH-298 app-only tools left out of card emits; GH-294 Claude.ai auto-connect jwt-bearer ID-JAG grant, off by default, shared Claude client refused at authorize without IdP sign-in per ruling issuecomment-7313399763, live Claude.ai test still owed; phase redteam hit 8 rounds on the unruled gate; archived by hand) | completed/w078-gh-issues.md | G | 5 | W77 |
| W79 [x] ✅ 2026-12-03 (GH-299 assertion list settings accept JSON, plain or comma-separated values, pydantic-settings>=2.7 for NoDecode; GH-300 admin identity list shows access-only assertion users, revoke route takes any user key and reports access tokens dropped, docs say revoke does not block reconnect; archived by hand) | completed/w079-gh-issues.md | G | 2 | W78 |
| W80 [x] ✅ 2026-12-03 (GH-302 identity list tolerates bad stored times and does not list a skipped browser row's tokens as access-only per ruling issuecomment-7381217594, client eviction reads created_at safely; GH-303 access-token map true LRU per ruling issuecomment-7370224138, verify race-safe, on-loop note in docstrings; GH-304 audience equivalence documented per ruling issuecomment-7370223649; GH-301 reverted, not reachable per ruling issuecomment-7381217021; phase redteam hit 8 rounds on the unruled GH-301 wire change; fixes and archive by hand) | completed/w080-gh-issues.md | G | 4 | W79 |
| W81 [x] ✅ 2026-12-04 (GH-305 assertion grant with IdP required role/group refuses boot unless AGENT_SDK_OAUTH_ASSERTION_BYPASS_IDP_REQUIRED_CLAIMS=true, per ruling issuecomment-7400790920; 5 unit-redteam medium/low fixed by hand; archive by hand) | completed/w081-gh-issues.md | G | 1 | W80 |

## Dependency graph

```
W0 (scaffold)
 ├─▶ W1 (credential store) ─┐
 ├─▶ W2 (commitment store)  ├─▶ W4 (wire + migrate CLI) ─▶ W5 (docs)
 └─▶ W3 (subscription store)┘
```

## Security invariants covered

| SI | Scope |
|----|-------|
| SI-4 | AzureTableCredentialStore.get() never exposes plaintext in exceptions or logs |
| SI-6 | AZURE_STORAGE_CONNECTION_STRING treated as `SecretStr`; never logged; .env.example marks it secret |
| Encryption | AES-256-GCM envelope preserved end-to-end; plaintext never written to Table Storage |
| MASTER_KEY | Same min-32-char requirement enforced in Azure path as SQLite path |

## Optional dependency

`pyproject.toml` `[azure]` extra: `azure-data-tables>=12.5`, `azure-identity>=1.15`.
Clear `ImportError` at module load if Azure backend configured but packages absent.

## Auto-detection logic (app.py)

```
AZURE_STORAGE_CONNECTION_STRING set → AzureTableCredentialStore(connection_string=...)
AZURE_STORAGE_ACCOUNT_NAME set     → AzureTableCredentialStore(account_name=...) via DefaultAzureCredential
Neither                            → EncryptedSqliteStore (dev default, unchanged)
```

Same logic exposed as `create_commitment_backend(settings)` and
`create_subscription_backend(settings)` factory functions in contrib modules.

## New settings fields (BaseAgentSettings)

| Field | Alias | Type | Default |
|-------|-------|------|---------|
| `azure_storage_connection_string` | `AZURE_STORAGE_CONNECTION_STRING` | `SecretStr \| None` | `None` |
| `azure_storage_account_name` | `AZURE_STORAGE_ACCOUNT_NAME` | `str \| None` | `None` |
| `azure_storage_table_prefix` | `AZURE_STORAGE_TABLE_PREFIX` | `str` | `"agent"` |

## Migrate CLI

`python -m agent_sdk migrate-store [--data-dir ./data] [--dry-run] [--force]`

Implemented in `agent_sdk/__main__.py` as `_cmd_migrate_store()`.
