# w075 phase: deferred medium/low findings

> **Status 2026-11-29: every entry below was fixed in the post-wave fix round. Kept for history only; nothing here is open.**

- Wave: w075
- Scope: phase
- Date: 2026-11-29

Non-blocking — these did not block w075's archive. Address opportunistically or fold into a future wave.

## RT-001 (medium): workspace/components/README.md:26

Quote: `| C-023 | OidcRelyingParty + IdpFlowStore (opt-in upstream IdP sign-in) | agent_sdk/auth/oidc.py | present |`

Issue: GH-288-A Modifies asks for the C-023 "row and description" to be updated (flow state and consent ticket now carry roles/groups). Only the description paragraph (line 248) was changed. The registry table row still says only "opt-in upstream IdP sign-in".

Fix: Extend the C-023 table row text, e.g. `| C-023 | OidcRelyingParty + IdpFlowStore (opt-in upstream IdP sign-in; consent ticket carries verified roles/groups, GH-288) | agent_sdk/auth/oidc.py | present |`.

Codify: When a todo names a component's "row and description", update both the table row and the paragraph; a description-only edit leaves the index stale.

SDK candidate: yes

## RT-002 (medium): workspace/components/README.md:103

Quote: `| C-110 | PendingTable (per-session pending server requests: fail-on-removal Futures, refuse over cap; sibling of C-024 store half, not that store) | agent_sdk/routes/mcp_elicitation.py | present |`

Issue: GH-288-B Reuses C-110 and changes its contract: PendingTable.resolve now needs a positional Identity, and the Future resolves to an ElicitationReply(message, identity) envelope, not the raw message dict. Neither the C-110 row nor its description (line 341) mentions this. A future consumer reading the registry would call resolve with four arguments and expect a dict.

Fix: Update the C-110 row and description: resolve(request_id, owner, session_id, message, identity) sets the future to ElicitationReply(message, identity), and the MCP resume re-check reads that identity (GH-288).

Codify: A Reuses: C-NNN that changes a component's signature or return shape must update that component's registry row and description in the same todo.

SDK candidate: yes

## RT-003 (medium): agent_sdk/agent/registry.py:551

Quote: `def enforce_tool_access(decl: ToolDecl, identity: Identity | None) -> None:`

Issue: enforce_tool_access / tool_access_reason is a shared, fail-closed access-check helper. It is called directly from three places outside invoke_any: agent/loop.py call start, agent/loop.py resume, and routes/mcp.py elicitation resume. It is only mentioned inside C-010's text and is not registered as its own component (Dimension 8: unregistered reusable utility). A later surface could hand-roll its own role check instead of finding this one.

Fix: Register a new C-NNN row and description for enforce_tool_access/tool_access_reason (agent_sdk/agent/registry.py). List its call sites (invoke_any, loop.py call start and resume, mcp.py elicitation resume), the reason classes, and the rule that the identity is passed in explicitly (resume caller, never the parked call's).

Codify: A security helper called from more than one dispatch site gets its own component row, not a mention inside the component of one caller.

SDK candidate: yes

## RT-004 (low): docs/security.md:120

Issue: The ruling for this wave is the comment https://github.com/wailuen/a2a-sdk/issues/288#issuecomment-7251541276. GH-288-B AC (docs) says docs/security.md and DESIGN.md must cite "the ruling URL". docs/security.md:120, docs/tools.md:219, DESIGN.md:450 and CHANGELOG.md:12 all cite only the bare issue URL. No file contains "issuecomment-7251541276".

Fix: Replace the bare issue link with https://github.com/wailuen/a2a-sdk/issues/288#issuecomment-7251541276 in docs/security.md:120, docs/tools.md:219, DESIGN.md:450 and the CHANGELOG.md:12 GH-288 bullet.

SDK candidate: yes

## RT-005 (low): CHANGELOG.md:15

Issue: LRN-526 requires each new public name or argument to have its own Added line with a tier. These new names have none: IdpSignIn (agent_sdk/auth/oidc.py:384), claim_set, stored_claim_set, CLAIM_MAX_ENTRIES and CLAIM_MAX_VALUE (agent_sdk/auth/identity.py), the new roles=/groups= keywords on IdpFlowStore.put_consent, OAuthTokenStore.mint_code and OAuthTokenStore.mint_token_pair, and the ConsentTicket.roles/groups fields. The GH-288 Identity line mentions validate_id_token_claims() only.

Fix: Add one Added line, marked internal tier with its file path, for IdpSignIn, for claim_set/stored_claim_set/CLAIM_MAX_* (agent_sdk/auth/identity.py), and for the new roles/groups keywords on put_consent, mint_code and mint_token_pair and the fields on ConsentTicket.

SDK candidate: yes

## RT-006 (low): agent_sdk/agent/loop.py:1971

Quote: `if resume_refused:`

Issue: Code quality. The resume re-check sets a flag and then branches on "if resume_refused: pass / elif interrupted.resume_handler is not None:". It tests resume_handler twice and has an empty pass arm. Also, the new import `from ..auth.context import current_identity` (loop.py:80) sits between the .registry and .reuse relative imports and breaks the module's import grouping.

Fix: Fold the check into one branch: `if interrupted.resume_handler is not None: try: enforce_tool_access(...) except ToolAccessDenied: ok, error = False, TOOL_ACCESS_REFUSAL; else: <existing resume_handler try block>`. Move the auth.context import up next to the other ".." package imports.

SDK candidate: yes
