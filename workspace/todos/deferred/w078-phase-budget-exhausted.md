# w078 — phase redteam budget exhausted

- Wave: w078
- Scope: phase
- Date: 2026-12-01
- Rounds: 8
- Status: BLOCKED — 1 finding open

Resolved 2026-12-01: the developer ruled option (a) at https://github.com/wailuen/a2a-sdk/issues/294#issuecomment-7313399763. Refusal kept, per-connection key rejected, boot warning added with a test (tests/test_gh294_assertion_grant.py test_boot_warns_when_assertion_on_without_idp). The docstring, ADR a003, docs/security.md, CHANGELOG and AC 88 cite the ruling. Full suite 5914 passed, mypy clean.

**Instruction: Fix remaining findings, then re-run /wave w078**

## Remaining findings

### RT-001 — high — `agent_sdk/routes/oauth.py:596` (sdkCandidate: true)

Quote:

```
    w078 HUMAN GATE (per-connection key vs refusal) awaits a developer ruling
```

**Description.** [SDK] GH-294 AC 88 is not met and has no ruling. Issue #294 has only three comments (7273986382, 7279973002, 7294987897), checked with gh on 2026-12-01, and none of them rules on the per-connection key. The tree ships an interim refusal instead: `_static_client_refused` makes GET and POST /oauth/authorize answer `unauthorized_client` for the shared Claude client id when IdP sign-in is off. Nobody has ratified that refusal. `agent_sdk/auth/identity.py` is listed in Modifies but is unchanged, and `Identity.connection` was never built. The ADR addendum (workspace/adr/a003-oauth-idp-sign-in.md:342) and this docstring both say the refusal is "interim, not ratified". There is also a side effect the developer has not weighed. With the assertion grant on and IdP sign-in off, the server metadata now advertises `client_id_metadata_document_supported: true`, and the Claude id is pre-registered. A Claude.ai browser connect that picks the client metadata document (CIMD) route is then refused at /oauth/authorize. Before this change, that operator connected through dynamic client registration and an admin key. The wave file says this gate blocks release.

**Fix.** Do not change code in a fix round. Escalate to the developer for a ruling on issue #294:
- (a) approve the refusal and accept that the Claude client's browser flow needs IdP sign-in, including the side effect above; or
- (b) approve the per-connection key and build `Identity.connection`, the binding form, the `connection` keyword on mint_code and mint_token_pair, the refresh-row field and the revoke_by_value condition, each with tests.

Then replace the interim note in this docstring and in a003 line 342 with the ruling URL, and update the AC 88 STATUS line in workspace/todos/active/w078-gh-issues.md. If (a), drop `agent_sdk/auth/identity.py` from Modifies.

**Codify.** A HUMAN GATE that changes the SI-5 identity binding cannot be closed by an interim fail-closed state written in the wave. The wave must stop until a developer ruling URL is recorded on the issue.
