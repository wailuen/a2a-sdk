# Security model

## Identities and surfaces

Every resolved identity is **kind-tagged**: `api_key` or `oauth`.

| Surface | Accepts |
|---|---|
| A2A, AG-UI | API key or OAuth token |
| `/mcp` | API key or OAuth token |
| `/admin/*`, key management | API key (admin) — `oauth` kind rejected |
| `/openapi.json`, `/docs`, `/redoc`, `/docs/oauth2-redirect` | dev-only: not mounted (404) unless `DEV_MODE=true`, which is refused for a non-local `PUBLIC_URL`. They list every route, so production never serves them |
| `/oauth/token` | unauthenticated by design (PKCE; clients registered as confidential must also present their `client_secret` via their registered method) |
| `/oauth/idp/callback`, `/oauth/idp/consent` | unauthenticated by design (single-use state, browser cookie, consent ticket; per-IP rate limited). Only active with `AGENT_SDK_OAUTH_IDP=oidc`. A documented SI-5 exception |
| `/oauth/revoke` | oauth callers for their **own** tokens only; without a Bearer, a public client by `client_id`, a confidential client with its secret |

**Confidential DCR (GH-222).** `/oauth/register` can issue a `client_secret` (`client_secret_post` or `client_secret_basic`) because some connectors, such as Microsoft 365 Copilot, expect one. Registration is open, so anyone can obtain a secret: it is a compatibility measure, not a trust boundary. Consent at `/oauth/authorize` (admin key or IdP sign-in) remains the real gate. Only the sha256 of the secret is stored; it is shown once and never logged. The Microsoft requirement comes from Microsoft documentation and has not yet been validated on a live tenant.

Task and interrupt access is identity-bound; a foreign id behaves exactly
like a missing one (404, never 403 — existence is not leaked). Admin keys
bypass for operations.

## API keys and bootstrap

Keys are stored hashed; the console shows prefixes only. Whenever the key
store holds **zero keys** at startup, a single-use bootstrap token
(15-minute TTL) is printed to stdout; the first `POST /admin/api/keys`
consumes it atomically. There is no open-until-first-key window.

## OAuth 2.1 (the `/mcp` AS)

- S256 PKCE only; dynamic client registration (RFC 7591).
- Token audience (GH-304): a token minted for either the issuer origin or
  `{issuer}/mcp` is accepted on `/mcp` and on the A2A and AG-UI surfaces; any
  other audience is a hard 401, never log-and-allow. This is on purpose. One sign-in then serves A2A and MCP on one server, and Claude.ai
  sometimes sends the bare origin as the `resource`. The trade-off is that a
  token is not bound to one surface, so this is looser than strict resource
  binding (RFC 8707). The privilege boundary is the kind of token and the
  surface check, not the audience. The per-surface discovery documents only
  guide clients. See ADR a003 D2 (`workspace/adr/a003-oauth-idp-sign-in.md`),
  the GH-304 ruling https://github.com/wailuen/a2a-sdk/issues/304#issuecomment-7370223649
  and the GH-280 ruling https://github.com/wailuen/a2a-sdk/issues/280#issuecomment-7232996065.
- Access tokens last `AGENT_SDK_OAUTH_ACCESS_TTL_SECONDS` (GH-283, default 3600,
  range 600-86400), clamped to the time left in the token family. The floor is
  600 because Claude.ai refreshes up to 5 minutes before expiry, so a lifetime
  of 300 seconds or less would force a refresh on nearly every call. A refresh
  with under 1 second of family left is refused (`invalid_grant`); `expires_in`
  is never 0. Sibling pairs from the reuse window use the same lifetime. A
  longer lifetime lengthens revocation lag: revoking drops access tokens only
  in the current process, so on other workers a revoked user's access token
  stays valid for up to this lifetime. Keep the 3600 default for Claude.ai
  connectors. Each process holds at most 10,000 access tokens. A successful
  check marks a token as most recently used, and at the cap the least recently
  used token is dropped, so an active assertion-grant user (who has no refresh
  token to fall back on) is not dropped before idle tokens (GH-303, ruling
  https://github.com/wailuen/a2a-sdk/issues/303#issuecomment-7370224138).
- Operator revoke (`DELETE /admin/api/oauth/identities/{user}`, GH-300): the
  list shows assertion-grant users as `access_only: true` (no refresh family).
  The route takes every user key, including `<iss>#<sub>` with `/` and `#`
  (URL-encode it). Revoke ends that user's current access tokens and refresh
  families on this replica only. It does not keep the user out: Claude.ai can
  mint a new access token right away with a new assertion. To keep someone out,
  remove their email domain from `AGENT_SDK_OAUTH_ASSERTION_EMAIL_DOMAINS`, or
  remove them at Claude or the IdP. Access tokens live per replica, so other
  replicas keep honouring theirs until they expire.
- Refresh tokens are single-use and rotate; reuse revokes the whole token
  family, with one bounded exception (GH-282, ruling https://github.com/wailuen/a2a-sdk/issues/282#issuecomment-7232997319).
  Claude.ai refreshes in parallel when an access token expires, so a repeat of
  a just-rotated refresh token by the same client within
  `AGENT_SDK_OAUTH_REFRESH_REUSE_WINDOW_SECONDS` (default 30, range 0-300)
  gets a fresh sibling pair in the same family, if the family is unexpired,
  the user requirement is met and fewer than 3 pairs have come from that
  token. The first pair is never replayed and tokens stay hash-only at rest.
  A later repeat, a fourth pair, or window `0` revokes the family. The
  `client_id` check runs first: another client presenting a rotated token is
  refused without revoking. The cap of 3 means 3 pairs in total per rotated
  token: the first successor plus 2 siblings. Cleanup: on every rotation, any
  sibling that was never redeemed is retired once its parent's window has
  passed and another sibling of that parent has been redeemed. Its access
  tokens are dropped and its row becomes an unredeemable marker that expires
  after 24 hours. Usable (unrotated) rows stay bounded; retired markers are
  bounded by that 24 hour lifetime, not kept for the full family cap. Theft rule: a real client keeps only one sibling. If a second
  sibling of the same parent is redeemed after the parent's window, or a
  retired sibling is presented, the family is revoked. After 24 hours an
  expired retired sibling is refused without a revoke (logged as
  `reason=retired_sibling_expired`, or `unknown` if a bulk prune removed it
  first). Each revoke cause logs its
  own `reason=` (`reuse`, `retired_sibling_presented`,
  `second_sibling_after_window`). Inside the window,
  concurrent redemptions of siblings stay allowed. Residual risk: a thief who
  replays inside the window and then redeems their sibling before the window
  ends, racing the real client, is not detected.
  **This is a default-behaviour change** (security): a stolen refresh token
  replayed within 30 s of the real client's refresh now yields a pair instead
  of a revoke. Set the window to `0` for the old behaviour.
- Every refused refresh grant writes one warning log line, so operators can tell
  why a connector lost its session (GH-284). The client still gets the same
  `invalid_grant`; the code is never sent to it. Lines carry the code and the
  first 8 characters of the client_id only, never a token, hash or family id.
  A refusal that leaves the family alone reads
  `oauth refresh refused reason=<code> revoked=no client_id=<8>...`; one that revokes the
  family reads `oauth refresh refused reason=<code> revoked=yes client_id=<8>...`. A
  grant served inside the reuse window logs the info line
  `oauth refresh reuse in grace window client_id=<8>...`.
  - refused: `unknown` (no such token, or its marker was pruned),
    `expired`, `family_cap` (the row's expiry was clamped to the session end and
    has passed), `client_mismatch` (token belongs to another client_id; nothing
    is revoked), `retired_sibling_expired` (a retired sibling older than 24 h).
  - revoked: `reuse` (repeat after the window, or window 0), `cap_exceeded`
    (a 4th presentation inside the window), `retired_sibling_presented`,
    `second_sibling_after_window`, `no_user` (sign-in required but the token has
    no user), `family_expired` (under 1 second of session left; the family is
    ending, so it is revoked rather than given a pair).
- **Audience**: see the token audience bullet at the top of this section
  (GH-304).

### Optional IdP sign-in (Entra ID / OIDC)

Off by default (`AGENT_SDK_OAUTH_IDP=none`). With `oidc`:

- `/oauth/authorize` sends the user to your IdP; the admin-key consent page is disabled. A consent page (client name, redirect host, signed-in user) follows sign-in, to block confused-deputy code theft through open client registration.
- The ID token is checked for signature (RS256 only), issuer, audience, expiry, nonce and, on Entra, tenant. Optional `AGENT_SDK_OAUTH_IDP_REQUIRED_ROLE` / `_REQUIRED_GROUP` add a claim check. Group overage is denied.
- Who may sign in is managed in Entra (enterprise application "Assignment required"), not in the SDK.
- Tokens carry `Identity.user` (`<tenant>:<object id>` on Entra). Tasks, rate limits and stream caps are per person.
- The client secret lives in the credential store under `__oauth_idp__` only.
- **Per-source flow limit:** each client IP (same derivation as the unauthenticated rate limit, so `AGENT_SDK_TRUSTED_PROXIES` applies; an IPv6 address counts as its /64) may hold at most 50 in-flight sign-ins in a 1,000-entry table. No source can push out another source's sign-ins. What a caller sees: (a) a source at its 50 limit replaces its own oldest sign-in, with no error; that oldest sign-in just stops working ("sign-in link is invalid or has expired"). (b) When the table is full, a source already holding sign-ins also replaces its own oldest; a source holding none is refused, and the client gets an `error=temporarily_unavailable` redirect (generic, nothing echoed but the client's own `state`). (c) Past the unauthenticated rate limit the caller gets the usual 429. Residual risk: about 20 IPs (or IPv6 /64s) holding 50 sign-ins each can keep the table full and block new sign-ins for the whole tenant until their sign-ins expire (10 minutes). The per-IP rate limit is the only bound on that.
- **Removal lag:** the SDK keeps no IdP token. A person removed in Entra keeps access until their token family expires, at most `AGENT_SDK_OAUTH_IDP_SESSION_HOURS` (default 720 hours, 30 days). Lower it for faster cut-off.
- **Roles and groups (GH-288):** the `roles` and `groups` claims from the ID token are kept on the signed-in identity (`Identity.roles`, `Identity.groups`) and never printed, logged or returned. A claim that is missing, not a list, over 256 entries, or a groups overage is recorded as unknown (`None`); a set over 8 KiB as JSON is recorded as unknown too; entries that are not strings or are over 256 characters are dropped. Sign-in checks (`AGENT_SDK_OAUTH_IDP_REQUIRED_ROLE` and `_REQUIRED_GROUP`) are unchanged. The values are stored with the token record, and a stored value that is malformed is read as unknown. Roles and groups are fixed at sign-in: a role removed in the IdP still passes the `require_role=` / `require_group=` gate until the token family expires (up to `AGENT_SDK_OAUTH_IDP_SESSION_HOURS`, default 720 hours) or the operator revokes the user (`DELETE /admin/api/oauth/identities/{user}`). A new sign-in mints a new token family with the new values; earlier families (for example on other devices) keep the values from their own sign-in until they expire or are revoked. To remove a role at once, revoke that user's sessions with the same `DELETE` call. A user whose roles or groups changed must reconnect the connector (sign in again) to pick up the new values; revoke their sessions to remove access at once. Lower `SESSION_HOURS` for a faster cut-off. Ruling: https://github.com/wailuen/a2a-sdk/issues/288#issuecomment-7251541276
- `AGENT_SDK_OAUTH_IDP_DISABLE_API_KEYS=true` rejects non-admin API keys on A2A, AG-UI and `/mcp`. Admin keys and service keys still work on those routes. A service key (`POST /admin/api/keys` with `service: true`, mutually exclusive with `admin`) is for automated runs: it is refused on `/admin/*`, key management and credentials, like a normal user key. The bootstrap token only mints admin keys. Admin keys open everything, so protect them.
- **Who may sign in (fail-closed):** the SDK cannot see whether an Entra tenant requires assignment ("Assignment required"), so without a claim check every member and guest of the tenant could sign in. Boot therefore refuses `oidc` for every issuer, Entra included, unless `AGENT_SDK_OAUTH_IDP_REQUIRED_ROLE` / `_REQUIRED_GROUP` is set, OR you set the explicit opt-out `AGENT_SDK_OAUTH_IDP_ALLOW_ALL_ISSUER_USERS=true`. The opt-out admits every account the issuer signs in and logs one WARNING at boot. It is valid only with `AGENT_SDK_OAUTH_IDP=oidc` (boot refuses it otherwise). The Microsoft personal-account tenant `9188040d-6c67-4c5b-b112-36a304b66dad` is still refused. Ruling: GH-161 (ADR a003 D14, supersedes the D13 Entra exemption).
- Cannot combine with `AGENT_SDK_OAUTH_ONE_TIME_CONSENT=true` (boot refuses).
- A user clicking Allow is recorded as `user_consented_at`, never as admin approval (`consented`). Switching sign-in back off with one-time consent on therefore never auto-approves a client that only a directory user allowed; the admin-key page is shown again.

### ID-JAG assertion grant (Claude.ai auto-connect, GH-294)

Off by default. Set `AGENT_SDK_OAUTH_ASSERTION_ISSUERS` (exact https issuer URLs; no query or fragment; a `#` is refused) to turn it on. The three list settings (`_ISSUERS`, `_CLIENT_IDS`, `_EMAIL_DOMAINS`) take a plain value, a comma-separated value (`a,b`) or a JSON list (`["a","b"]`); items are trimmed and empty items dropped, and a value starting with `[` that is not a JSON list of strings fails boot with a message that names the setting and not the value. An empty `_CLIENT_IDS` is refused at boot. It is independent of `AGENT_SDK_OAUTH_IDP`. Install `agent-sdk[oauth-assertion]` (PyJWT); boot fails with a fixed message if it is missing.

- `/oauth/token` accepts `grant_type=urn:ietf:params:oauth:grant-type:jwt-bearer` with an ID-JAG assertion (`typ` `oauth-id-jag+jwt`) plus `client_id` and `resource`. The answer is an access token with `expires_in` and no refresh token. AS metadata adds the grant and `client_id_metadata_document_supported: true`. There is no general client metadata document fetching: only the client ids in `AGENT_SDK_OAUTH_ASSERTION_CLIENT_IDS` (default `https://claude.ai/oauth/mcp-oauth-client-metadata`) are accepted, and the Claude id is pre-registered with the redirect `https://claude.ai/api/mcp/auth_callback` only.
- Client authentication is the same check the code and refresh grants use (`_authenticate_client`); its error is returned unchanged. A client id outside the list gets `invalid_grant`. A `resource` outside the accepted audiences gets `invalid_target`.
- The verifier checks, in order: `iss` equals a configured issuer exactly (before any fetch); discovery at `<iss>/.well-known/openid-configuration` returns the same `issuer` and an https `jwks_uri` on the issuer host (or on `*.anthropic.com` for an issuer that starts with `https://identity.anthropic.com/`; the bare apex, userinfo and ports are refused); keys only from that `jwks_uri` (`jku`, `jwk` and `x5u` headers are ignored; one forced refetch per minute on an unknown `kid`); `alg` ES256 or RS256; `typ`; `aud` equals this server's issuer; `client_id` claim equals the request `client_id`; `exp`, `iat` and `nbf` with 60 seconds of leeway; `sub` and `jti` non-empty strings; `jti` single use per `(iss, jti)` until `exp` + 60 seconds. Every failure is `invalid_grant` with a fixed description; logs carry the failure class only.
- Discovery and key fetches use the shared hardened fetch in `agent_sdk/auth/oidc.py`: https only, every host (including a `jwks_uri` host that differs from the issuer host) refused if it is or resolves to a non-public address, no redirects, timeout, size cap.
- **Who is admitted.** Every issuer needs an `email` in `AGENT_SDK_OAUTH_ASSERTION_EMAIL_DOMAINS` (exact match on the lowercased part after the last `@`; no suffix or subdomain match), or the explicit opt-out `AGENT_SDK_OAUTH_ASSERTION_ALLOW_ALL_EMAIL_DOMAINS=true` (logs a warning at boot). Enabling the grant with neither fails boot. For an issuer that is not a Claude issuer the `email_verified` claim must also be the boolean `true`.
- **Identity.** Claude issuers: user `claude:<lowercase email>`, label the email. Other issuers: user `<iss>#<sub>`. Because `#` is refused in an issuer, two different `(iss, sub)` pairs never give the same key and no such key starts with `claude:`. An IdP browser sign-in whose user id starts with `claude:` or contains `#` is refused, so the two paths never share a key on the same client. `roles` and `groups` are `None`: tools with `require_role=` or `require_group=` refuse these callers.
- **Claude client without IdP sign-in.** The Claude client id is shared by every Claude user, so with IdP sign-in off it has no user to keep one connection apart from another. `GET` and `POST /oauth/authorize` therefore refuse it (redirect with `error=unauthorized_client`, no code), even with a valid admin key or one-time consent. Its browser flow works only with `AGENT_SDK_OAUTH_IDP=oidc`, where each token carries the signed-in user. A shared `(oauth, client_id)` binding would let one Claude user see another's tasks, MCP sessions and stream slots. The identity binding and the refresh-row schema are unchanged. Boot logs a warning when `AGENT_SDK_OAUTH_ASSERTION_ISSUERS` is set and `AGENT_SDK_OAUTH_IDP` is not `oidc`. Claude.ai may then pick the Claude client id for its browser connect and be refused rather than fall back to dynamic registration; this is accepted (ruling https://github.com/wailuen/a2a-sdk/issues/294#issuecomment-7313399763).
- **Required role or group (GH-305).** The assertion grant does not check `AGENT_SDK_OAUTH_IDP_REQUIRED_ROLE` or `AGENT_SDK_OAUTH_IDP_REQUIRED_GROUP`: Claude assertions carry no role or group, so users are admitted on issuer, client id and email domain alone. With `AGENT_SDK_OAUTH_ASSERTION_ISSUERS` set, `AGENT_SDK_OAUTH_IDP=oidc` and a required role or group set, boot fails. Set `AGENT_SDK_OAUTH_ASSERTION_BYPASS_IDP_REQUIRED_CLAIMS=true` (default false) to accept it: assertion-grant users are then admitted without the role or group check, and boot logs one warning. The opt-in is valid only with `AGENT_SDK_OAUTH_ASSERTION_ISSUERS`; without it boot fails. Ruling: https://github.com/wailuen/a2a-sdk/issues/305#issuecomment-7400790920.
- **Revoke (GH-300).** Assertion-grant users appear in `GET /admin/api/oauth/identities` (`access_only: true`, `families: 0`) and can be revoked there. Revoke ends current access tokens only: Claude.ai can mint a new one right away with a new assertion. To keep someone out, remove their email domain from `AGENT_SDK_OAUTH_ASSERTION_EMAIL_DOMAINS`, or remove them at Claude or the IdP. Access tokens live per replica. Ruling: https://github.com/wailuen/a2a-sdk/issues/300#issuecomment-7349899276.
- **Limits.** The jti store is in memory (single replica; a restart forgets it, so a replay inside the assertion lifetime works after a restart). It holds 10,000 entries and refuses new grants when full; it never evicts a live jti. Access tokens from this grant are not tied to a refresh family: revoking the user drops tokens held in this process, and they expire on their own (`AGENT_SDK_OAUTH_ACCESS_TTL_SECONDS`). There is no express admin setup (`ema_issuer:manage`). The Entra path is untested. One live Claude.ai test is required before a release that changes this code.
- Decision record: ADR-003 addendum. Rulings: https://github.com/wailuen/a2a-sdk/issues/294#issuecomment-7273986382 (the grant), https://github.com/wailuen/a2a-sdk/issues/294#issuecomment-7279973002 (pre-registered Claude client), https://github.com/wailuen/a2a-sdk/issues/294#issuecomment-7294987897 (email_verified and IdP key separation).

## Tool visibility (`visibility=`, GH-289)
- `visibility` is a hint the MCP host enforces. The server cannot tell a call from a page from a call from the model: both use the same token. Model-only and app-only are host-enforced.
- `require_role=` / `require_group=` is the only server-side gate. Use it for anything that must not be called by the wrong party.
- The SDK's own model loop (A2A, AG-UI) never offers an app-only tool and refuses a model call that names one as an unknown tool. Under `AGENT_SDK_MCP_APPS=off`, MCP `tools/call` does the same.
- Ruling: https://github.com/wailuen/a2a-sdk/issues/289#issuecomment-7269615295; sub-decision https://github.com/wailuen/a2a-sdk/issues/289#issuecomment-7279971945

## Tool access gate (`require_role=` / `require_group=`)
- Set on `@tools.tool(...)`. Fail-closed: a call passes only for a signed-in user (`Identity.user` set) with known `roles` / `groups` that contain the required value. API keys (admin keys included), service keys, the bootstrap token, no identity, and `roles` / `groups` of `None` (unknown, groups overage) are always refused.
- One shared check runs inside `ToolEntry.invoke_any` (MCP `tools/call`, admin try) and once per tool call in the agent loop (A2A, AG-UI), before the result cache lookup, so a cached result is never handed to a caller who fails the check now.
- Resume re-check: a paused call is checked again against the caller who resumes. A2A and AG-UI use the identity re-bound by the resume request. MCP elicitation carries the reply POST's identity in the pending future, so a later sign-in with fewer roles is refused before `resume_handler` runs. A losing or ignored reply changes nothing.
- The commitments executor refuses a gated tool from its declaration alone, before `fire_auth` and without reading the ambient identity; the commitment is marked failed with `no_user`.
- The admin try console cannot run a gated tool: its callers are API keys, which are always refused. Admin keys open everything else, but not a gated tool.
- The refusal text is the fixed `You do not have access to this tool.`; logs name the tool and the reason class only (SI-2).
- Ruling: https://github.com/wailuen/a2a-sdk/issues/288#issuecomment-7251541276

## MCP credential note by caller

The MCP `initialize.instructions` credential note depends on the caller's identity kind (GH-286, ruling https://github.com/wailuen/a2a-sdk/issues/286#issuecomment-7248176960).

- `api_key` callers (service keys included) and `bootstrap` callers get the full note: source names, field names and the `X-Agent-Credentials` header.
- Every other caller (`oauth`, which includes Claude.ai connector users, an unbound identity or any other kind) gets one fixed sentence: "If a tool reports a configuration or authentication error, the credential is unavailable — ask the user to configure it rather than retrying." No source, field or header name appears.
- `POST /mcp` and legacy `/mcp/messages` choose the note from the same identity. With no credential fields there is no note for anyone. The agent's own `mcp_instructions` is always appended unchanged. The A2A agent card extension is unchanged.

## Credential store

AES-256-GCM under `MASTER_KEY` (≥32 chars, generated — the template and
`/new-agent` generate it; humans never invent it). KDF:
PBKDF2-HMAC-SHA256, ≥600k iterations, per-store salt. Namespaced
`{source}/{field}`; adapters can only resolve their own namespace.
Rotation: `python -m agent_sdk rotate-master-key` (offline only).

## Secrets hygiene (absolute)

No credential values, tokens, or user input values in error messages or
logs — ever. `AgentError` messages are generic by convention; the JSON log
formatter additionally redacts known secret patterns; upstream response
bodies never reach error text.

Served-text secret scan (GH-292): at `build_app()` the SDK reads the stored
values of every registered source's declared `secret=True` fields (not `type="url"`,
not `secret=False`) and of the reserved model, IdP sign-in and Bedrock secret
fields. It reads the store for this only when `mcp_instructions` is non-empty or
a Tier 1 tool declares `ui=`. Boot fails if any value of 8 or more characters
appears in `mcp_instructions` or in a tool's UI page; the error names
`<namespace>/<field>` only. Shorter values are skipped with a warning that names
`<namespace>/<field>` only. Undeclared keys in the store (token caches such as
`msal_token_cache`) and the internal namespaces `__api_keys__`,
`__oauth_clients__`, `__oauth_refresh__` and `__meta__` are never scanned. The
plaintext map stays local to `build_app()`; only the served texts are kept on
`app.state.served_texts`, page texts included even under `AGENT_SDK_MCP_APPS=off`.
`PUT /admin/api/credentials/{source}/{field}` checks after admin auth: when the
stripped value of a `secret=True`, non-url field is 8 or more characters and
appears in a served text, it answers 409 naming `<namespace>/<field>`, and the
stored value is unchanged. A shorter value is not checked and gets no warning.
With a store shared by several replicas, a write is checked only against the
served texts of the replica that receives it (ruling
https://github.com/wailuen/a2a-sdk/issues/292#issuecomment-7269614318). Values
sent per call in `X-Agent-Credentials` are not checked. A value written to the
store directly (not through the admin API) while the app runs is not checked
until the next boot.

The SDK strips the query string from every `/oauth/` path in uvicorn's access
log only (the IdP callback URL carries `code` and `state`). Reverse proxy and
ingress logs are not covered: scrub them there, or run uvicorn with
`--no-access-log`.

## MCP Apps pages (`ui=`)

A page is shown to every MCP client, so it is treated as public.

- CSP origins are `https` only (`wss` also in `connect_domains`). No wildcard, userinfo, path, query, fragment, `;`, `,`, quote or whitespace. At most 20 per list. Each host is listed in full.
- CSP is declared on the resource, not the tool.
- `build_app()` reads the page once and refuses to boot when it is missing, empty, not UTF-8, over 1 MiB, or not an HTML document. A leading UTF-8 byte-order mark is removed, and the page is served without it.
- The `ui://` URI needs a real host (no userinfo, no port) and no whitespace or control, format or other invisible Unicode characters. CSP hosts must be made of valid DNS labels (so `localhost` and an IPv4 address also pass); a port, if given, is 1 to 65535. Each origin is rebuilt from its parsed parts, so `https://A.com:0443`, `https://a.com:443` and `https://a.com` count as one (the default port 443 is dropped). Hosts must be plain ASCII.
- Credential scan: boot fails if the page contains the value of any SecretStr settings field or SecretStr `artifact_vars` value. Plain-string `artifact_vars` values are not scanned. It also fails if the page contains the stored value (8 or more characters) of any declared `secret=True`, non-url credential field of a registered source or of the reserved model, IdP and Bedrock forms; the error names `<namespace>/<field>` only. Shorter values are skipped with a warning. See "Served-text secret scan" above. The error names the field, never the value.
- `resources/read` for an unknown URI returns -32002 `resource not found` and never repeats the URI.
- `page_data` (GH-291): a `ui=` tool may return `ToolResult(value, page_data)`; the dict rides the result `_meta["io.a2a-sdk/page"]`. The page must treat `_meta` as untrusted input. Keeping it from the model is a host best practice, not a security boundary: any MCP client sees it. Never put a secret in it. The SDK refuses a `page_data` that contains a SecretStr settings value or a stored declared secret (same set as the page boot check, with the stored values held in memory and refreshed after each admin credential write), with fixed error text; logs carry the tool name only. Over 150,000 serialized characters across `content`, `structuredContent` and `_meta` is refused too. GH-297: the refresh after an admin credential write runs off the event loop and never fails the write. If it fails (the log line names the error class only), or the holder is missing, a tool that returns `page_data` gets an `isError` result with the fixed text `tool output unavailable` and no `_meta`, until a later rebuild succeeds.
- No new route. `resources/*` runs through the `/mcp` auth and session checks.

## Tool input errors

A rejected tool input is shown as the field path plus a fixed phrase chosen
by the error type. The SDK never adds the input value itself; an author who builds the template from input (an f-string) owns that risk. A tool may list a custom
error code in `input_error_types`; then its template text shows, but only if
the error has no context values, the template has no `{` or `}`, and it is at
most 200 characters (cleaned by `safe_line_text`). An allow-listed template
must be a string literal. The SDK cannot detect an interpolated one (an
f-string leaves no braces), so the tool author owns that risk.

## Rate limiting and proxies

Per-identity and unauthenticated limiters. Client IP derivation:
with `AGENT_SDK_TRUSTED_PROXIES` set, the rightmost untrusted hop of
`X-Forwarded-For`; with none set, the socket peer. `X-Forwarded-For` is
never trusted blindly. Behind a TLS gateway, also set uvicorn's
`FORWARDED_ALLOW_IPS` to the same range and never to `*`: see
[Deployment: Behind a TLS gateway](deployment.md#behind-a-tls-gateway-gh-218).

## DEV_MODE

Relaxes exactly three things: MASTER_KEY strength, the `PUBLIC_URL`
requirement, and secure-transport checks on OAuth endpoints. Nothing else.
`DEV_MODE=true` with a non-localhost `PUBLIC_URL` is a boot failure.

## Team-mounted routes

SDK auth is per-route dependencies, not global middleware. Routes you
mount after `build_app()` are **unauthenticated** until you add
`Depends(agent_sdk.auth.require_identity)`. The console self-check lists
mounted routes carrying no SDK auth dependency.
