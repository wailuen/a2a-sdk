"""GH-299: assertion list settings accept plain, comma-separated and JSON forms."""

from __future__ import annotations

import gc

import pytest
from pydantic_settings import SettingsError

from agent_sdk import BaseAgentSettings
from agent_sdk.example.agent import make_agent
from agent_sdk.testing import FakeModelClient
from tests._log_capture import capture_agent_sdk_logs, record_text

ISSUERS = "AGENT_SDK_OAUTH_ASSERTION_ISSUERS"
CLIENTS = "AGENT_SDK_OAUTH_ASSERTION_CLIENT_IDS"
DOMAINS = "AGENT_SDK_OAUTH_ASSERTION_EMAIL_DOMAINS"
ISS_A = "https://identity.anthropic.com/issuers/x"
ISS_B = "https://idp.example.com/tenant"
CLAUDE_CID = "https://claude.ai/oauth/mcp-oauth-client-metadata"
MARK = "LEAKMARK-4471"

FIELDS = {
    ISSUERS: "oauth_assertion_issuers",
    CLIENTS: "oauth_assertion_client_ids",
    DOMAINS: "oauth_assertion_email_domains",
}


def _settings(tmp_path, monkeypatch, **env):
    monkeypatch.chdir(tmp_path)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    return BaseAgentSettings(
        DEV_MODE=True, DATA_DIR=str(tmp_path / "data"), AGENT_NAME="test-agent"
    )


def _build(settings):
    app = make_agent(settings, model_client=FakeModelClient()).build_app()
    app.state.credential_store.close()
    gc.collect()
    return app


FORMS = [
    ("plain", "a", ["a"]),
    ("comma", " a , b ,, c, ", ["a", "b", "c"]),
    ("json", '["a", "b"]', ["a", "b"]),
    ("json_spaces", '  ["a"]', ["a"]),
]


@pytest.mark.parametrize("env_name", list(FIELDS))
@pytest.mark.parametrize("form,raw,expected", FORMS, ids=[f[0] for f in FORMS])
def test_forms_from_env(tmp_path, monkeypatch, env_name, form, raw, expected):
    s = _settings(tmp_path, monkeypatch, **{env_name: raw})
    assert getattr(s, FIELDS[env_name]) == expected


@pytest.mark.parametrize("env_name", list(FIELDS))
def test_forms_from_dotenv(tmp_path, monkeypatch, env_name):
    (tmp_path / ".env").write_text(f"{env_name}=a, b,\n")
    s = _settings(tmp_path, monkeypatch)
    assert getattr(s, FIELDS[env_name]) == ["a", "b"]


def test_empty_string_is_empty_list(tmp_path, monkeypatch):
    s = _settings(tmp_path, monkeypatch, **{CLIENTS: ""})
    assert s.oauth_assertion_client_ids == []
    s = _settings(tmp_path, monkeypatch, **{CLIENTS: " , ,"})
    assert s.oauth_assertion_client_ids == []


def test_defaults_unchanged(tmp_path, monkeypatch):
    s = _settings(tmp_path, monkeypatch)
    assert s.oauth_assertion_issuers == []
    assert s.oauth_assertion_client_ids == [CLAUDE_CID]
    assert s.oauth_assertion_email_domains == []


def test_init_kwargs_lists_still_work(tmp_path):
    s = BaseAgentSettings(
        DEV_MODE=True, DATA_DIR=str(tmp_path), AGENT_NAME="t", **{ISSUERS: [ISS_A]}
    )
    assert s.oauth_assertion_issuers == [ISS_A]


def test_cors_origins_still_needs_json(tmp_path, monkeypatch):
    with pytest.raises(SettingsError):
        _settings(tmp_path, monkeypatch, CORS_ORIGINS="https://a.example.com")
    s = _settings(tmp_path, monkeypatch, CORS_ORIGINS='["https://a.example.com"]')
    assert s.cors_origins == ["https://a.example.com"]


@pytest.mark.parametrize("env_name", list(FIELDS))
@pytest.mark.parametrize(
    "bad",
    [f'["{MARK}"', f"[{MARK}]", f'[1, "{MARK}"]', f'["{MARK}", NaN]' ],
)
def test_malformed_json_names_setting_not_value(tmp_path, monkeypatch, env_name, bad):
    with capture_agent_sdk_logs() as records:
        with pytest.raises(Exception) as exc:
            _settings(tmp_path, monkeypatch, **{env_name: bad})
        # Settings errors are raised before build_app logs, so the main check is
        # the exception text; the valid build below proves the capture sees records.
        text = str(exc.value) + repr(exc.value)
        assert env_name in text
        assert MARK not in text
        assert all(MARK not in record_text(r) for r in records)
        monkeypatch.delenv(env_name)
        _build(_settings(
            tmp_path, monkeypatch, **{ISSUERS: ISS_A, DOMAINS: "allowed.com"}
        ))
        assert records


def test_wiring_plain_issuer_refused_by_parse_idp_issuer(tmp_path, monkeypatch):
    s = _settings(tmp_path, monkeypatch, **{ISSUERS: "http://idp.example.com/x", DOMAINS: "a.com"})
    with pytest.raises(ValueError) as exc:
        _build(s)
    assert ISSUERS in str(exc.value)


@pytest.mark.parametrize("clients", ["", " , ,", "[]"])
def test_wiring_empty_client_ids_refused(tmp_path, monkeypatch, clients):
    s = _settings(tmp_path, monkeypatch, **{ISSUERS: ISS_A, DOMAINS: "a.com", CLIENTS: clients})
    assert s.oauth_assertion_client_ids == []
    with pytest.raises(ValueError) as exc:
        _build(s)
    assert CLIENTS in str(exc.value)


@pytest.mark.parametrize(
    "issuers,domains",
    [
        (ISS_A, "allowed.com"),
        (f"{ISS_A}, {ISS_B},", "allowed.com, other.com,"),
        (f'["{ISS_A}", "{ISS_B}"]', '["allowed.com"]'),
    ],
    ids=["plain", "comma", "json"],
)
def test_wiring_boot_accepts_each_form(tmp_path, monkeypatch, issuers, domains):
    s = _settings(tmp_path, monkeypatch, **{ISSUERS: issuers, DOMAINS: domains})
    app = _build(s)
    assert app.state.id_jag is not None


def test_wiring_domains_or_opt_out_still_required(tmp_path, monkeypatch):
    s = _settings(tmp_path, monkeypatch, **{ISSUERS: ISS_A, DOMAINS: " , "})
    assert s.oauth_assertion_email_domains == []
    with pytest.raises(ValueError) as exc:
        _build(s)
    assert DOMAINS in str(exc.value)


def test_pyproject_floor_for_nodecode():
    import tomllib
    from pathlib import Path

    data = tomllib.loads((Path(__file__).parents[1] / "pyproject.toml").read_text())
    assert "pydantic-settings>=2.7" in data["project"]["dependencies"]
