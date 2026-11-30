# SDK issue candidates — w076 (2026-11-30)

These critical/high findings from wave w076 are classified as
SDK-level. Status is re-checked against the final tree: fixed-in-wave candidates were
already fixed by this wave; run `/sdk-issue-scan` on the still-open ones to file them on
`wailuen/a2a-sdk`. One confirmation per filing — nothing is filed automatically.

## Candidate 1: When AGENT_SDK_MCP_APPS=off, app.state.served_texts is built after ui_resources is emptied, so it holds only mcp_instructions. The admin PUT check then accepts a secret that is inside a ui page. resolve_ui still scans pages under off, so the next build_app fails and the agent cannot boot. Capture page texts before the off reset.
- Severity: high
- Component: security
- File: agent_sdk/app.py
- Status: fixed-in-wave (checked_texts captured before the off reset; tests/test_gh292_store_secret_scan.py::test_admin_put_409_under_apps_off_and_reboot_succeeds)
- Rationale: Core SDK boot and admin route logic (agent_sdk/app.py, routes/admin.py). One accepted admin write can make every later restart fail.

## Candidate 2: build_app always calls _store_secret_values, and list_items decrypts every row, including undeclared ones such as msal_token_cache. One row that cannot be decrypted fails boot with a generic error, even for agents that serve no page and no instructions. Only read declared fields, and only when there is served text to check.
- Severity: high
- Component: sdk/credentials
- File: agent_sdk/app.py
- Status: fixed-in-wave
- Rationale: Credential store read path in SDK boot. A backward-compat break that turns unrelated store rows into boot failures.

## Candidate 3: The GH-157 bullet in DESIGN.md section 5.5 still says the mcp_instructions check does not cover credential-store values. Since GH-292 it does. DESIGN.md now contradicts itself between line 382 and line 437.
- Severity: high
- Component: security
- File: DESIGN.md
- Status: fixed-in-wave
- Rationale: SDK design doc that describes a security boot check is wrong about what the check covers.

## Candidate 4: The MCP Apps pages section of docs/security.md lists only SecretStr settings and artifact_vars for the page scan. The new GH-292 paragraph in the same file says stored credential values are scanned too. The file gives two different answers.
- Severity: high
- Component: security
- File: docs/security.md
- Status: fixed-in-wave
- Rationale: Public SDK security docs misstate how wide the page secret scan is.

## Candidate 5: The DESIGN.md boot-check paragraph says the admin PUT answers 409 for any new secret=True value. The code also requires a non-url type and 8 or more characters. The paragraph also leaves out the short-value warning, the never-scanned namespaces and undeclared keys, the gate on reading the store, the off-mode behavior, and the per-replica limit.
- Severity: high
- Component: security
- File: DESIGN.md
- Status: fixed-in-wave
- Rationale: SDK design doc for a security check is wider than the code in some clauses and silent on others.

## Candidate 6: The three boot-failure tests check only the exception text for the sentinel secret. None captures agent_sdk log records. A change that logs the secret value would still pass. Wrap each build_app call in capture_agent_sdk_logs and check the records too.
- Severity: high
- Component: security
- File: tests/test_gh292_store_secret_scan.py
- Status: fixed-in-wave (boot-failure tests wrap build_app in capture_agent_sdk_logs)
- Rationale: SDK security regression test does not guard against secret leaks into logs, which the SI-2 rule requires.
