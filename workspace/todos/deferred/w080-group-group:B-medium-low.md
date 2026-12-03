# w080 — unit:group:B — deferred medium/low findings

- Resolved 2026-12-03 by hand after the wave: GH-301 reverted (ruling https://github.com/wailuen/a2a-sdk/issues/301#issuecomment-7381217021, not reachable), so every GH-301 item here is moot. GH-302 option b applied (ruling https://github.com/wailuen/a2a-sdk/issues/302#issuecomment-7381217594): skipped-family tokens not listed as access-only, row expiry checked even with a readable cap, null-cap and row-expiry tests added, earliest_created null noted in CHANGELOG, client eviction uses _as_time. GH-303: verify hashes once, KeyError on reorder returns None, on-loop note in verify and resolve_identity docstrings, failed-revoke and race tests added. Docs: duplicate audience bullet merged (hard 401 kept), GH-304 ruling cited in DESIGN.md and ADR a003. Full suite 5973 passed, mypy clean.

- Wave: w080
- Scope: unit:group:B
- Date: 2026-12-03

Non-blocking — these did not block w080's archive. Address opportunistically or fold into a future wave.

## RT-001 (medium) — `CHANGELOG.md:10`

Quote:

> - GH-301: `GET /admin/api/oauth/identities` (`OAuthTokenStore.list_identities`) now merges the client ids of a user's live access tokens into the row of a user who has a refresh family. ... a user with a browser sign-in and a Claude.ai assertion token lists both clients. ...

Description: The GH-301 bullet presents "a user with a browser sign-in and a Claude.ai assertion token" as a normal case, but the SDK makes that case impossible for rows created since v0.32.0. Only IdP consent writes a `user` onto a code and so onto a refresh row (`agent_sdk/routes/oauth.py:937`; the other `mint_code` sites at :754 and :1019 pass no user). `agent_sdk/auth/oidc.py:397` refuses any IdP user key that starts with `claude:` or contains `#`. Every assertion user is `claude:<email>` or `<iss>#<sub>` (`agent_sdk/auth/id_jag.py:324`). `docs/security.md:142` says "the two paths never share a key". So the bullet contradicts the security doc, and an operator would expect a merged row that never appears: the two sign-ins show as two separate rows. In practice the merge fires only when (a) a refresh row predates the v0.32.0 key refusal, or (b) one of the user's access tokens is still live in this process after its own family row was removed from the shared store, for example by a revoke on another replica. In both cases the merged `client_ids` depend on which replica answers, because access tokens live in memory per process (GH-162). The bullet says none of this. The code meets the todo AC.

Fix: Keep the todo-mandated wording, including the Upgrade notes line 18, and add to the line-10 bullet: (1) a browser sign-in and an assertion grant never share a user key (see `docs/security.md` Identity, `oidc.py` reserved_user_id), so they still list as two rows, and the merge only adds clients from live in-process access tokens whose user key equals a refresh-row user (pre-v0.32.0 rows, or a family revoked on another replica while this process still holds its access token); (2) access tokens are per replica, so merged `client_ids` can differ between replicas.

Codify: A CHANGELOG bullet must not describe a cross-path scenario without first checking that the SDK's key-separation rules (`oidc.py` reserved_user_id, `docs/security.md` Identity) allow it.

SDK candidate: yes

## RT-002 (medium) — `tests/test_gh301_identities_merge_clients.py:27`

Quote:

> `    before = store.list_identities()[0]`

Description: The AC says `latest_expiry` and `earliest_created` stay driven by refresh families, but the test cannot catch a breach. `before` is captured after both mints, so lines 34-35 compare `list_identities()` with itself through the route. B is also minted after A with a shorter access TTL, so a wrong implementation that folded the access token's `issued_at` into `min()` or its `expires_at` into `max()` would leave both values unchanged and still pass.

Fix: Take `before = store.list_identities()[0]` after minting A and before minting B. Mint B with `now=time.time() - 5` (or a few seconds before A's `created_at`, still live), so its `issued_at` is earlier than A's `created_at`. Then assert the route row's `earliest_created` and `latest_expiry` equal the pre-B snapshot. A merged `issued_at` would then lower `earliest_created` and fail the test.

Codify: An "unchanged" assertion must compare against a snapshot taken before the change, using inputs that would move the value if the code were wrong.

SDK candidate: yes

## RT-003 (low) — `agent_sdk/auth/oauth_tokens.py:880`

Quote:

> `        """Per-user summaries of live refresh families, plus users holding only`

Description: The `list_identities` docstring still describes only refresh-family rows plus access-only users. It does not say that a refresh row's `client_ids` now also include the clients of that user's live in-process access tokens (GH-301), or that `families`, `earliest_created` and `latest_expiry` still come from refresh families only.

Fix: Extend the docstring with one sentence: for a user with a live refresh family, `client_ids` also includes the clients of that user's live access tokens held in this process (exact user-key match, GH-301); `families`, `earliest_created` and `latest_expiry` stay refresh-only.

SDK candidate: yes
