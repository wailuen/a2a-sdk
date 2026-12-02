# w079 — phase — deferred medium/low findings

- Wave: w079
- Scope: phase
- Date: 2026-12-02

Non-blocking — these did not block w079's archive. Address opportunistically or fold into a future wave.

## RT-001 (medium) — `docs/security.md:47`

[SDK] The GH-300 revoke paragraph says revoke ends access tokens AND refresh families 'on this replica only'. Refresh families live in the shared credential store: revoke_user_counts deletes NS_OAUTH_REFRESH rows and calls revoke_family, so refresh is refused on every replica. DESIGN.md:457 says 'refresh is refused everywhere'. Only in-memory access tokens are per replica. The doc contradicts DESIGN.md and understates what revoke does.

- Quote: `  families on this replica only. It does not keep the user out: Claude.ai can`
- Fix: Reword: 'Revoke deletes every refresh family for the user (refused on every replica) and drops the access tokens this replica holds for the user. Other replicas keep honouring their access tokens until they expire (AGENT_SDK_OAUTH_ACCESS_TTL_SECONDS).'
- Codify: Revocation docs must keep shared-store state (refresh families) apart from per-process state (in-memory access tokens), and must agree with DESIGN.md.
- SDK candidate: yes

## RT-002 (medium) — `CHANGELOG.md:15`

[SDK] The GH-300 Fixed entry tells operators to 'revoke on each replica'. An admin request behind a load balancer reaches one random replica, so the instruction cannot be carried out. It also contradicts the ruling and DESIGN.md, which say other replicas' access tokens simply expire.

- Quote: `Access tokens live per replica, so revoke on each replica.`
- Fix: Replace 'Access tokens live per replica, so revoke on each replica.' with 'Other replicas keep honouring access tokens they hold until they expire (AGENT_SDK_OAUTH_ACCESS_TTL_SECONDS); refresh is refused everywhere.'
- Codify: A CHANGELOG operator instruction must be something an operator can actually do through the documented deployment, not a step that needs per-replica addressing.
- SDK candidate: yes

## RT-003 (medium) — `CHANGELOG.md:14`

[SDK] AC not met: the GH-299 Fixed entry must cite the ruling URL, but 'Ruling:' is the bare issue link, identical to 'Issue:'. The developer-approved ruling (https://github.com/wailuen/a2a-sdk/issues/299#issuecomment-7349898441) cannot be traced from the release notes (LRN-357/LRN-436 citation rule). Already listed in workspace/todos/deferred/w079-group-A-medium-low.md RT-001 and still unfixed.

- Quote: `Ruling: https://github.com/wailuen/a2a-sdk/issues/299. Issue: https://github.com/wailuen/a2a-sdk/issues/299.`
- Fix: Change 'Ruling: https://github.com/wailuen/a2a-sdk/issues/299.' to 'Ruling: https://github.com/wailuen/a2a-sdk/issues/299#issuecomment-7349898441.'
- Codify: A CHANGELOG 'Ruling:' link must be the ruling comment URL from the wave file, never the bare issue URL.
- SDK candidate: yes

## RT-004 (medium) — `docs/deployment.md:306`

[SDK] 'this and the two settings below' points at the wrong settings. The two settings below are AGENT_SDK_OAUTH_ASSERTION_EMAIL_DOMAINS (a list) and AGENT_SDK_OAUTH_ASSERTION_ALLOW_ALL_EMAIL_DOMAINS (a bool). AGENT_SDK_OAUTH_ASSERTION_CLIENT_IDS, the third list setting, is not named in this section. An operator may read the bool as taking a list. Still unfixed from deferred group-A RT-002.

- Quote: `A plain value, a comma-separated value (`a,b`) or a JSON list (`["a","b"]`) all work for this and the two settings below.`
- Fix: Name the settings: 'A plain value, a comma-separated value (`a,b`) or a JSON list (`["a","b"]`) all work for `AGENT_SDK_OAUTH_ASSERTION_ISSUERS`, `AGENT_SDK_OAUTH_ASSERTION_EMAIL_DOMAINS` and `AGENT_SDK_OAUTH_ASSERTION_CLIENT_IDS`.'
- Codify: Docs that say which settings accept a format must name them, not point at 'the settings below' when those include a different type.
- SDK candidate: yes

## RT-005 (medium) — `agent_sdk/auth/oauth_tokens.py:958`

[SDK] revoke_user_counts counts expired access records that _prune_access has not yet removed (pruning runs only on mint). list_identities filters by expires_at > now, so a user hidden from the list can still get 'access_tokens: N' from DELETE and the console toast. Probe in tests: a token minted with now=1.0 is not listed but revoke_user_counts returns (0, 1). The operator-facing count does not match the list it pairs with.

- Quote: `        dropped = {h for h, rec in self._access.items() if rec.user == user}`
- Fix: Pop every matching hash, but count only records with expires_at > _now() (the list_identities filter), or call self._prune_access() first. Add revoke_user_counts('u2') == (0, 0) to test_revoke_user_counts_and_expired_not_listed.
- Codify: A count returned to operators must apply the same liveness filter as the list it pairs with.
- SDK candidate: yes

## RT-006 (medium) — `tests/test_gh300_assertion_user_admin.py:93`

[SDK] Coverage gap in the new list_identities access-only branch: no test gives one access-only user two tokens, so the min earliest_created, max latest_expiry, client_ids merge and a revoke count above 1 are untested. The mixed case (refresh-family user who also holds an extra live access token; must stay one row with access_only false) is untested. The GET list call (line 51) and both grants run outside capture_agent_sdk_logs, so the SI-2 log-absence check covers only the DELETE path.

- Quote: `async def test_revoke_user_counts_and_expired_not_listed(c):`
- Fix: Add a test minting two refresh=False tokens for one user (client c1 at T, c2 at T+10) and assert one row with client_ids ['c1','c2'], earliest_created == T, the later expiry, and revoke_user_counts == (0, 2). Add a refresh pair plus an extra refresh=False token for one user and assert one row, access_only False, families 1. Move the grants and the GET inside the capture block.
- Codify: A new aggregation branch needs a multi-record test that checks each reduction (min, max, set merge, count), not one record per key.
- SDK candidate: yes

## RT-007 (low) — `agent_sdk/routes/admin.py:353`

[SDK] Starlette's path converter matches the empty string, so DELETE /admin/api/oauth/identities/ (trailing slash) now returns 200 and runs a revoke for user ''. Probe this session: with an admin key it returned {"user":"","revoked":0,"access_tokens":1} and dropped an access token minted with user=''. It also writes a WARNING audit line with an empty user. Before, {user} never matched and the call got 404/405. Admin auth still applies; no bypass.

- Quote: `@router.delete("/admin/api/oauth/identities/{user:path}", dependencies=[Depends(require_admin)])`
- Fix: At the top of revoke_oauth_identity, raise HTTPException(404) when not user.strip(), before revoke_user_counts, drop_user and the log line. Add a test that the trailing-slash DELETE is not 200 and logs no 'oauth user revoked by admin' record.
- SDK candidate: yes

## RT-008 (low) — `tests/test_gh300_assertion_user_admin.py:114`

[SDK] The SI-5 service-key refusal check is wrapped in try/except TypeError and only added 'if svc'. ApiKeyStore.mint already takes service= (agent_sdk/auth/api_keys.py:90), so the guard is dead. If the signature changes, the service-key check is silently dropped and the SI test stays green. SI checks must fail closed.

- Quote: `    except TypeError:`
- Fix: Remove the try/except and the 'if svc:' guard; mint the service key directly and always add it to callers.
- SDK candidate: yes

## RT-009 (low) — `tests/test_gh299_assertion_list_settings.py:62`

[SDK] AC says each setting accepts all three forms from the environment AND from .env. The .env test covers only the comma form. Plain and JSON from .env (python-dotenv handles brackets and quotes in unquoted values separately) have no test.

- Quote: `def test_forms_from_dotenv(tmp_path, monkeypatch, env_name):`
- Fix: Parametrize test_forms_from_dotenv over FORMS (plain, comma, json) for each of the three settings.
- SDK candidate: yes

## RT-010 (low) — `tests/test_gh299_assertion_list_settings.py:103`

[SDK] The malformed-JSON refusal test catches any Exception. The NoDecode plus before-validator path raises pydantic ValidationError; a regression back to the env-source SettingsError path (NoDecode dropped) or an unrelated error would still pass when the setting name appears in the text.

- Quote: `        with pytest.raises(Exception) as exc:`
- Fix: Use pytest.raises(pydantic.ValidationError).
- SDK candidate: yes

## RT-011 (low) — `pyproject.toml:16`

[SDK] pydantic-settings 2.7.0, the new floor, needs pydantic>=2.7.0. The declared pydantic>=2.6 floor can no longer be installed with the SDK's own dependencies, so it misstates the real lower bound (LRN-084 floor-accuracy spirit).

- Quote: `    "pydantic>=2.6",`
- Fix: Raise to "pydantic>=2.7", (lower bound only, DESIGN.md §10.3) and mention it in the GH-299 Upgrade notes line.
- SDK candidate: yes

## RT-012 (low) — `uv.lock:64`

[SDK] uv.lock still records pydantic-settings>=2.2 after pyproject.toml raised it to >=2.7. The lock was already stale (records agent-sdk 0.27.0); this change widens the drift, and `uv lock --check` reports it outdated.

- Quote: `    { name = "pydantic-settings", specifier = ">=2.2" },`
- Fix: Regenerate with `uv lock`, or remove uv.lock and record that it is not maintained.
- SDK candidate: yes

## RT-013 (low) — `workspace/adr/a003-oauth-idp-sign-in.md:308`

[SDK] ADR-003 still names the route as {user} (here and at line 147) and its assertion-grant addendum (~line 346) says nothing about access-only users in the identity list or that revoke does not keep an assertion user out. DESIGN.md and docs/security.md were updated; the ADR was not, so the decision record drifts from the landed route.

- Quote: `  Mitigation (GH-163): an admin can revoke a user at once from the console "Signed-in users" panel or `DELETE /admin/api/oauth/identities/{user}`. Refresh is refused on all workers; a live access token survives on other workers until it expires (per-process memory, GH-162).`
- Fix: Change both route mentions to `DELETE /admin/api/oauth/identities/{user:path}` and add one line to the addendum: assertion-grant users are listed (access_only) and revocable, but Claude.ai can mint a new token at once; to keep someone out remove their email domain or remove them at Claude or the IdP (ruling issues/300#issuecomment-7349899276).
- SDK candidate: yes

## RT-014 (low) — `agent_sdk/config.py:17`

[SDK] The local relative import sits between the third-party pydantic and pydantic_settings imports, breaking the stdlib / third-party / local grouping the module follows.

- Quote: `from .common.json_strict import loads_strict`
- Fix: Move it below `from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict`, after a blank line.
- SDK candidate: yes
