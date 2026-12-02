# w079 — unit:A — deferred medium/low findings

- Wave: w079
- Scope: unit:A
- Date: 2026-12-02

Non-blocking — these did not block w079's archive. Address opportunistically or fold into a future wave.

## RT-001 (medium) — `CHANGELOG.md:10`

[SDK] The GH-299 CHANGELOG Fixed entry gives the bare issue link as its 'Ruling:' URL. The AC says it must cite the ruling URL, and the wave file names it as https://github.com/wailuen/a2a-sdk/issues/299#issuecomment-7349898441. As written, 'Ruling' and 'Issue' are the same link, so the developer-approved ruling (accept JSON list, plain value and comma-separated value) cannot be traced. The GH-300 entry on line 11 cites its comment URL correctly.

- Quote: `Ruling: https://github.com/wailuen/a2a-sdk/issues/299. Issue: https://github.com/wailuen/a2a-sdk/issues/299.`
- Fix: Replace 'Ruling: https://github.com/wailuen/a2a-sdk/issues/299.' with 'Ruling: https://github.com/wailuen/a2a-sdk/issues/299#issuecomment-7349898441.' and leave the Issue link as it is.
- Codify: A CHANGELOG 'Ruling:' link must be the ruling comment URL from the wave file, never the bare issue URL, or the approval cannot be traced.
- SDK candidate: yes

## RT-002 (medium) — `docs/deployment.md:306`

[SDK] Doc drift: 'this and the two settings below' points at the wrong settings. The only settings below in this section are AGENT_SDK_OAUTH_ASSERTION_EMAIL_DOMAINS (a list) and AGENT_SDK_OAUTH_ASSERTION_ALLOW_ALL_EMAIL_DOMAINS (a bool, which takes no list). AGENT_SDK_OAUTH_ASSERTION_CLIENT_IDS, the third list setting, is not mentioned anywhere in this section. An operator could read this as saying the bool takes a list, and would not learn that CLIENT_IDS accepts the three forms.

- Quote: `A plain value, a comma-separated value (`a,b`) or a JSON list (`["a","b"]`) all work for this and the two settings below.`
- Fix: Name the settings outright, for example: 'A plain value, a comma-separated value (`a,b`) or a JSON list (`["a","b"]`) all work for `AGENT_SDK_OAUTH_ASSERTION_ISSUERS`, `AGENT_SDK_OAUTH_ASSERTION_EMAIL_DOMAINS` and `AGENT_SDK_OAUTH_ASSERTION_CLIENT_IDS` (default: the Claude client id).'
- Codify: Docs that describe which settings accept a format must name them, not say 'the settings below', when the settings below include ones of a different type.
- SDK candidate: yes

## RT-003 (low) — `tests/test_gh299_assertion_list_settings.py`

[SDK] The AC says each of the three settings accepts all three forms (JSON list, plain value, comma-separated value) from the environment AND from `.env`. test_forms_from_dotenv covers only the comma form ('a, b,'). The plain and JSON forms read from `.env` have no test. JSON from `.env` takes a separate path (python-dotenv's unquoted-value handling of brackets and quotes). A manual check with pydantic-settings 2.14.1 and 2.7.0 shows both forms work today, so this is a coverage gap, not a bug.

- Fix: Parametrize test_forms_from_dotenv over the FORMS list (plain, comma, json), writing each raw value to `.env`, and assert the expected list for each of the three settings.

## RT-004 (low) — `tests/test_gh299_assertion_list_settings.py:103`

[SDK] The malformed-JSON refusal test catches any Exception. A malformed value for these fields now comes out of the before-validator as pydantic ValidationError. The CORS_ORIGINS path raises SettingsError instead. A broad catch hides which type is raised, so a regression to the env-source SettingsError path (for example NoDecode dropped) or an unrelated error would still pass whenever the setting name is present in the text.

- Quote: `with pytest.raises(Exception) as exc:`
- Fix: Use `pytest.raises(pydantic.ValidationError)`, the type the NoDecode plus mode='before' validator path raises, so a fallback to SettingsError fails the test.

## RT-005 (low) — `agent_sdk/config.py:17`

[SDK] The local relative import sits between the third-party `pydantic` and `pydantic_settings` imports. That breaks the stdlib, third-party, local grouping the rest of the module follows. No linter is configured, so nothing catches it.

- Quote: `from .common.json_strict import loads_strict`
- Fix: Move `from .common.json_strict import loads_strict` below `from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict`, separated by a blank line.

## RT-006 (low) — `uv.lock:64`

[SDK] uv.lock still records the old floor `pydantic-settings>=2.2` after pyproject.toml raised it to >=2.7 for GH-299. The lock has been stale since v0.27.0 (it still records agent-sdk version 0.27.0), so this is existing drift that this change makes wider. Any `uv sync --locked` or `uv lock --check` reports the lock as outdated.

- Quote: `{ name = "pydantic-settings", specifier = ">=2.2" },`
- Fix: Regenerate the lock with `uv lock`, or, if uv.lock is not maintained on purpose, record that and remove it from the repo so it cannot be mistaken for the dependency record.

## RT-007 (low) — `pyproject.toml:16`

[SDK] pydantic-settings 2.7.0, the new floor, requires `pydantic>=2.7.0` (checked through importlib.metadata.requires in a 2.7.0 venv). The declared `pydantic>=2.6` floor can no longer be installed with the SDK's own dependencies, so it misstates the real lower bound. The resolver handles it, so there is no runtime break.

- Quote: `"pydantic>=2.6",`
- Fix: Raise the floor to `"pydantic>=2.7",` to match what pydantic-settings>=2.7 requires (lower bound only, per DESIGN.md §10.3), and note it next to the GH-299 Upgrade notes line in CHANGELOG.
