# w079 — GitHub issues 299–300

Sourced from open issues on wailuen/a2a-sdk. Both are v0.32.0 release-gate mediums on the GH-294 assertion grant.
They share `docs/security.md` and `CHANGELOG.md`, so they run in order: group:A (GH-299) → group:B (GH-300).
Target: 0.32.1.

Rulings (developer-approved):
- GH-299: https://github.com/wailuen/a2a-sdk/issues/299#issuecomment-7349898441 (accept JSON list, plain value and comma-separated value)
- GH-300: https://github.com/wailuen/a2a-sdk/issues/300#issuecomment-7349899276 (list access-only users and make revoke work for every user key; no block list; document how to keep someone out)

---
- [ ] `GH-299` sdk/config: GH-294 assertion list settings need JSON, docs show a bare URL that fails boot ‖ group:A
  - Creates: `tests/test_gh299_assertion_list_settings.py` (modifies `agent_sdk/config.py`, `docs/deployment.md`, `docs/security.md`, `DESIGN.md`, `template/.env.example`, `CHANGELOG.md`)
  - Reads: `tests/test_gh294_assertion_grant.py`, `tests/test_gh152_idp_settings_boot.py`
  - Severity: medium
  - Root cause: `oauth_assertion_issuers`, `oauth_assertion_client_ids` and `oauth_assertion_email_domains` (`agent_sdk/config.py` ~252-261) are `list[str]`, so pydantic-settings JSON-decodes the env value before any validator runs. A bare URL such as `AGENT_SDK_OAUTH_ASSERTION_ISSUERS=https://identity.anthropic.com/issuers/x` raises `SettingsError` at boot, while the docs (`docs/deployment.md` ~306-307, `docs/security.md` ~116) show bare values and `template/.env.example` lists none of the settings.
  - AC: each of the three settings accepts, from the environment and from `.env`: a JSON list (unchanged), a single plain value, and a comma-separated value. Items are whitespace-trimmed and empty items dropped. Use pydantic-settings `NoDecode` with a `mode="before"` validator on these three fields only; a string starting with `[` is parsed as JSON. No other setting changes how it parses (test that `CORS_ORIGINS` still needs JSON as before).
  - AC: a value that is a malformed JSON list (starts with `[` and does not parse to a list of strings) fails boot with a message that names the setting and does not echo the value.
  - AC: parsed results feed the existing GH-294 boot checks unchanged (`parse_idp_issuer` per issuer, empty client ids refused, domains-or-opt-out rule); tests cover plain, comma-separated (with spaces and a trailing comma) and JSON forms for each of the three settings, built through `BaseAgentSettings` with env vars set via `monkeypatch.setenv`.
  - AC: `docs/deployment.md`, `docs/security.md` and `DESIGN.md` §5.5 show both forms; `template/.env.example` lists the four assertion settings commented out with a plain-value example; CHANGELOG Fixed entry citing the ruling URL. Remove the JSON-only line from the 0.32.0 Upgrade notes only if it would now mislead (it stays true; keep it).
  - GH: https://github.com/wailuen/a2a-sdk/issues/299

- [ ] `GH-300` security: assertion-grant users are missing from the admin identity list and some cannot be revoked ‖ group:B
  - Depends: `GH-299`
  - Creates: `tests/test_gh300_assertion_user_admin.py` (modifies `agent_sdk/auth/oauth_tokens.py`, `agent_sdk/routes/admin.py`, `agent_sdk/console/static/console.js`, `docs/security.md`, `CHANGELOG.md`)
  - Reads: `tests/test_gh163_revoke_user.py`, `tests/test_gh294_assertion_grant.py`, `agent_sdk/auth/identity.py`
  - Severity: medium
  - Root cause: `OAuthTokenStore.list_identities` (`agent_sdk/auth/oauth_tokens.py` ~877-914) reads refresh rows only, and the GH-294 jwt-bearer grant mints access tokens with no refresh row, so those users never appear in `GET /admin/api/oauth/identities` or the console. The revoke route `DELETE /admin/api/oauth/identities/{user}` (`agent_sdk/routes/admin.py` ~353) uses a plain path parameter; a non-Claude user key `<iss>#<sub>` contains `/` (Starlette decodes `%2F` before routing), so it never matches. `revoke_user` (~916) already drops in-memory access tokens by user.
  - AC: `list_identities` also returns users that hold a live, unexpired in-memory access token and no live refresh family, each with `access_only: true`, `families: 0`, their client ids, earliest issue time and latest access expiry. Users with refresh families keep today's row shape plus `access_only: false`. No token values or hashes in any row. Users with neither are not listed.
  - AC: the revoke route matches every user key the SDK mints, including `<iss>#<sub>` with `/` and `#` (route `{user:path}`, console sends `encodeURIComponent(user)`). Revoking drops that user's live access tokens and refresh families; the response adds `access_tokens` (count dropped) next to `revoked` (families). The admin route stays `require_admin`; an unknown user returns zeros, not an error. Existing `tests/test_gh163_revoke_user.py` stays green.
  - AC: the console "Signed-in users" table shows access-only users (families shown as `access only`) and its toast counts both families and access tokens.
  - AC: tests through the real routes with the GH-294 test helpers: one Claude user (`claude:<email>`) and one non-Claude user (`<iss>#<sub>` where iss has a path) each appear in the list after a jwt-bearer grant, revoke by the route, then fail `verify`; a refresh-family user is still listed and revoked as before. No assertion, token or email in any log record beyond what the existing revoke log line prints (sanitized user).
  - AC: `docs/security.md` (assertion grant section and the revoke section) says revoke ends current access tokens only: Claude.ai can mint a new one right away with a new assertion, so to keep someone out remove their email domain from `AGENT_SDK_OAUTH_ASSERTION_EMAIL_DOMAINS` or remove them at Claude or the IdP; also note access tokens live per replica. CHANGELOG Fixed entry citing the ruling URL.
  - GH: https://github.com/wailuen/a2a-sdk/issues/300
