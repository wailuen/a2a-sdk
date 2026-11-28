# Deferred from w072 G1 redteam round 3

wave: w072
scope: group
group: G1
date: 2026-11-28

Non-blocking. Address in a future wave.

## Findings

### RT-303b
- severity: medium
- file: agent_sdk/auth/oauth_tokens.py:917 (`_refresh_rows`, `self._store.list_items(NS_OAUTH_REFRESH)`); same call in `_all_refresh_records` (oauth_tokens.py:752). Root: `list_items` in agent_sdk/credentials/encrypted_sqlite.py:137, agent_sdk/credentials/azure_table.py:255 and agent_sdk/credentials/store.py:58 decrypts every row in one comprehension.
- failure scenario: one refresh row in NS_OAUTH_REFRESH cannot be decrypted (key rotated without re-encrypting, a partial write, or a bit flip). `list_items` raises AgentError for the whole namespace, so every `rotate_refresh` fails for all users (each connector refresh returns an error until the row is removed by hand), and `revoke_family`, `revoke_user` and `list_identities` fail too.
- suggested fix: add a per-row tolerant read at the store layer, for example `list_items(namespace, *, skip_undecryptable=True)` or a `list_items_tolerant()` that returns the decryptable rows plus the field names that failed, implemented in every CredentialStore backend. `_refresh_rows` then deletes the failed fields as malformed (it already does this for rows that are not JSON or have a non-numeric `expires_at`). Add a test per backend.
- note: pre-existing, not a regression. w072 G1 round 3 fixed the non-numeric `expires_at` case in `_refresh_rows`; the undecryptable case needs this store-level change and is out of G1 scope.

### RT-403
- severity: low
- file: agent_sdk/auth/oauth_tokens.py:766 (`list_identities`, `float(record.get("family_expires_at") or record.get("expires_at") or 0.0)`); same pattern at oauth_tokens.py:782 (`float(record.get("created_at") or 0.0)`).
- failure scenario: one live refresh row with a user has a non-numeric `family_expires_at`, `expires_at` or `created_at` (for example `"soon"` or `[1]`). `float()` raises, so the admin identity list (GET on the admin OAuth identities view) returns an error for every user until the row is removed by hand. A NaN value does not raise but is silently skipped or poisons `latest_expiry`. Refresh itself is not affected.
- suggested fix: read each value with `_as_time()`; skip a row whose expiry is None (malformed) and treat a None `created_at` as unknown (leave `earliest_created` unchanged). Add a test with one malformed row next to one good row and assert the good user is still listed.
- note: pre-existing, not worsened by w072. Admin list only.

### RT-404
- severity: low
- file: agent_sdk/auth/oauth_tokens.py:534-581 (`rotate_refresh`, rotated branch). Only `stray` rows check their own `expires_at` (oauth_tokens.py:535); a normal rotation tombstone does not.
- failure scenario: a normal tombstone (rotated, not stray) passes its `expires_at` but no other rotation has run the bulk prune yet. A replay of that token is treated as reuse and revokes the whole family. If any other user's rotation had pruned the row first, the same replay is refused as unknown and nothing is revoked. The outcome depends on unrelated traffic. Window: only after the tombstone's own expiry (refresh TTL or family cap), so the family is usually already dead or near its end.
- suggested fix: in the rotated branch, check `_as_time(record.get("expires_at"))` for every tombstone, not only strays: expired or unreadable means delete the row and refuse with no revoke, the same as the RT-301 stray rule. Add a parametrized test (pruned_first False/True) like `test_expired_retired_sibling_refused_without_revoking`.
- note: pre-existing, not worsened by w072. The RT-301 fix in w072 round 3 applied this rule to retired siblings only.


## Release-gate Leg 3 (v0.28.0 static stack check, 2026-11-28) — mediums acknowledged, not fixed

- MCP-1 (new with GH-281): `outputSchema` comes from `emits.model_json_schema()` but `structuredContent` now comes from a `wire()` override (`agent_sdk/routes/mcp.py`, `agent_sdk/agent/registry.py` `_member_schema`); `_restore_required_nulls` re-adds dropped required keys as null. Mitigation shipped: docs/content-types.md says overrides must stay inside the field schema. Follow-up: a test validating `wire()` output against `output_schema()` for overriding classes, optionally a call-time check returning isError.
- MCP-2: same as RT-303b above (one undecryptable refresh row fails every refresh via list_items). Pre-existing store-level gap.
- A2A-1 (pre-existing): `data_type` / `tool_name` content-type discriminator in DataPart/Artifact metadata is not declared as an AgentExtension on the card (`agent_sdk/routes/agent_card.py`). Needs a ruling: declare an extension or record `x-sdk.emits` as the declaration.
- A2A-2 (pre-existing): `agent_sdk/testing/chat.py` ChatDriver posts to a fixed `/v1/message:send` on its base URL instead of the card `url` / `additionalInterfaces`. Test driver only.
- A2UI-1 (pre-existing, by design): console renderer `agent_sdk/console/static/a2ui.js` paints only the root component (no ChildList expansion); third-party trees fall back to text.
- A2UI-4 (low, new with GH-281): `validate_a2ui_wire` skips the structural check for Standard-catalog types on the assumption `_Wire.wire()` is always Pydantic-validated; with wire() overrides honoured that comment is stale (reachable only via an unregistered subclass of a Standard type). Key the check on `type(payload).wire is not _Wire.wire`.
