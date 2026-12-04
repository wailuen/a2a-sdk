# w081 — Group A deferred medium/low findings

- Wave: w081
- Scope: unit:A
- Date: 2026-12-04

Non-blocking — these did not block w081's archive. Address opportunistically or fold into a future wave.

## RT-001 (medium) — `tests/test_gh305_assertion_idp_gate.py:130`

Quote: `def test_unchanged_assertion_with_idp_off(tmp_path):`

[SDK] No test covers the `oauth_idp == "oidc"` part of the GH-305 refusal: every test that sets a required role or group builds through idp_settings(), which is always oidc. If someone drops `settings.oauth_idp == "oidc" and` from agent_sdk/app.py:796, the gate would refuse assertion + AGENT_SDK_OAUTH_IDP=none + a leftover required group (a config that boots today and is outside the ruling), and all 11 tests would still pass.

Fix: Add a test that changes only the test file: `_boot(_plain(tmp_path, **ASSERT, AGENT_SDK_OAUTH_IDP_REQUIRED_GROUP=GROUP_MARK))` boots with `_any_new(records) == []`, and the same with `**{OPT_IN: True}` also boots with `_any_new(records) == []`. This pins the ruled scope (IdP oidc only) and needs no code change.

Codify: A gate with several AND conditions needs one negative test per condition, or dropping a condition stays green.

SDK candidate: yes

## RT-002 (medium) — `workspace/adr/a003-oauth-idp-sign-in.md:349`

Quote: `- Off unless \`AGENT_SDK_OAUTH_ASSERTION_ISSUERS\` is set; independent of \`AGENT_SDK_OAUTH_IDP\`.`

[SDK] The ADR-003 GH-294 addendum still says the assertion grant is independent of AGENT_SDK_OAUTH_IDP. GH-305 makes boot depend on AGENT_SDK_OAUTH_IDP=oidc plus the required role or group, so the line now contradicts the code. The new GH-305 bullet at line 352 also leaves out the `AGENT_SDK_OAUTH_IDP=oidc` condition and sits after a stray blank line, outside the bullet list.

Fix: Reword line 349 to 'Off unless AGENT_SDK_OAUTH_ASSERTION_ISSUERS is set; it does not need AGENT_SDK_OAUTH_IDP, but see GH-305 for the boot check with IdP sign-in and a required role or group.' Remove the blank line before the GH-305 bullet and add 'with AGENT_SDK_OAUTH_IDP=oidc' to it so it matches docs/security.md.

SDK candidate: yes

## RT-003 (low) — `agent_sdk/app.py:809`

Quote: `"AGENT_SDK_OAUTH_ASSERTION_BYPASS_IDP_REQUIRED_CLAIMS is set: assertion-grant "`

[SDK] The opt-in WARNING ('assertion-grant users are admitted without the required role/group check') is logged before the email-domain check and the PyJWT import check. When either of those then fails boot, the log claims users are being admitted by an app that never started.

Fix: Move the opt-in logger.warning to the end of _validate_assertion_settings, after the PyJWT check. Leave the refusal where it is. This only changes order: same text, same single WARNING, same conditions, nothing new beyond the ruling.

SDK candidate: yes

## RT-004 (low) — `tests/test_gh305_assertion_idp_gate.py:108`

Quote: `with pytest.raises(ValueError):`

[SDK] The second case in test_opt_in_without_assertion_refused (IdP oidc + required group + opt-in, no issuers) only checks that some ValueError is raised. Any unrelated boot ValueError would pass it, so the test does not prove the GH-305 'valid only with AGENT_SDK_OAUTH_ASSERTION_ISSUERS' refusal fired in that config.

Fix: Bind it with `as exc2` and assert OPT_IN and 'AGENT_SDK_OAUTH_ASSERTION_ISSUERS' are in str(exc2.value), and that no marker (GROUP_MARK) is present.

SDK candidate: yes

## RT-005 (low) — `CHANGELOG.md:12`

Quote: `### Upgrade notes`

[SDK] The todo AC says the [Unreleased] entry copies the v0.30.0 shape exactly. v0.30.0 orders sections Breaking, Added, Changed, Fixed, Upgrade notes. The landed entry puts Upgrade notes second, right after Breaking. No test or LRN check enforces the order, so the content is complete but the shape differs.

Fix: Move the `### Upgrade notes` heading and its GH-305 bullet below `### Fixed`, matching v0.30.0.

SDK candidate: yes

Resolved 2026-12-04: all five fixed by hand before the w081 archive.
