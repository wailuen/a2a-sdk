"""GH-305: the assertion grant skips the IdP required role/group check, so boot refuses
that combination unless the operator opts in. Ruling:
https://github.com/wailuen/a2a-sdk/issues/305#issuecomment-7400790920"""

from __future__ import annotations

import gc
import logging

import pytest

from agent_sdk import BaseAgentSettings
from agent_sdk.example.agent import make_agent
from agent_sdk.testing import FakeModelClient
from tests._log_capture import capture_agent_sdk_logs, record_text
from tests.test_gh152_idp_authorize_flow import idp_settings

CLAUDE_ISS = "https://identity.anthropic.com/issuers/abc123"
ISSUER_MARK = "https://issuermark-4417.example.com/tenant"
GROUP_MARK = "GROUPMARK-5521"
ROLE_MARK = "ROLEMARK-8830"
DOMAIN = "allowed.com"
OPT_IN = "AGENT_SDK_OAUTH_ASSERTION_BYPASS_IDP_REQUIRED_CLAIMS"
ASSERT = {
    "AGENT_SDK_OAUTH_ASSERTION_ISSUERS": [ISSUER_MARK],
    "AGENT_SDK_OAUTH_ASSERTION_EMAIL_DOMAINS": [DOMAIN],
}
MARKERS = (GROUP_MARK, ROLE_MARK, ISSUER_MARK)


def _build(settings):
    return make_agent(settings, model_client=FakeModelClient()).build_app()


def _plain(tmp_path, **extra):
    return BaseAgentSettings(
        DEV_MODE=True, DATA_DIR=str(tmp_path / "data"), AGENT_NAME="test-agent", **extra
    )


def _bypass_warns(records):
    return [
        r for r in records
        if r.levelno == logging.WARNING and "without the required role/group check" in record_text(r)
    ]


def _any_new(records):
    return [
        r for r in records
        if OPT_IN in record_text(r) or "required role/group" in record_text(r)
    ]


def _boot(settings):
    with capture_agent_sdk_logs() as records:
        app = _build(settings)
    app.state.credential_store.close()
    gc.collect()
    return records


@pytest.mark.parametrize(
    "gate", [{"AGENT_SDK_OAUTH_IDP_REQUIRED_GROUP": GROUP_MARK}, {"AGENT_SDK_OAUTH_IDP_REQUIRED_ROLE": ROLE_MARK}]
)
def test_refuses_assertion_with_required_claim(tmp_path, gate):
    with pytest.raises(ValueError) as exc:
        _build(idp_settings(tmp_path, **ASSERT, **gate))
    msg = str(exc.value)
    assert "AGENT_SDK_OAUTH_ASSERTION_ISSUERS" in msg
    assert "AGENT_SDK_OAUTH_IDP_REQUIRED_ROLE" in msg
    assert "AGENT_SDK_OAUTH_IDP_REQUIRED_GROUP" in msg
    assert OPT_IN in msg
    assert "not checked" in msg
    assert not any(m in msg for m in MARKERS)


def test_refusal_does_not_leak_markers_in_logs(tmp_path):
    with capture_agent_sdk_logs() as records:
        with pytest.raises(ValueError):
            _build(idp_settings(
                tmp_path, **ASSERT,
                AGENT_SDK_OAUTH_IDP_REQUIRED_GROUP=GROUP_MARK,
                AGENT_SDK_OAUTH_IDP_REQUIRED_ROLE=ROLE_MARK,
            ))
    assert not any(m in record_text(r) for r in records for m in MARKERS)


def test_opt_in_boots_with_one_warning_and_no_leak(tmp_path):
    records = _boot(idp_settings(
        tmp_path, **ASSERT,
        AGENT_SDK_OAUTH_IDP_REQUIRED_GROUP=GROUP_MARK,
        AGENT_SDK_OAUTH_IDP_REQUIRED_ROLE=ROLE_MARK,
        **{OPT_IN: True},
    ))
    hits = _bypass_warns(records)
    assert len(hits) == 1
    assert "assertion" in record_text(hits[0]).lower()
    assert not any(m in record_text(r) for r in records for m in MARKERS)


def test_opt_in_without_assertion_refused(tmp_path):
    with pytest.raises(ValueError) as exc:
        _build(_plain(tmp_path, **{OPT_IN: True}))
    msg = str(exc.value)
    assert OPT_IN in msg
    assert "AGENT_SDK_OAUTH_ASSERTION_ISSUERS" in msg
    with pytest.raises(ValueError) as exc2:
        _build(idp_settings(
            tmp_path, AGENT_SDK_OAUTH_IDP_REQUIRED_GROUP=GROUP_MARK, **{OPT_IN: True}
        ))
    msg2 = str(exc2.value)
    assert OPT_IN in msg2
    assert "valid only with AGENT_SDK_OAUTH_ASSERTION_ISSUERS" in msg2
    assert not any(m in msg2 for m in MARKERS)


def test_opt_in_idp_off_boots_with_only_gh294_warning(tmp_path):
    records = _boot(_plain(tmp_path, **ASSERT, **{OPT_IN: True}))
    assert _any_new(records) == []
    assertion_warns = [
        r for r in records
        if r.levelno == logging.WARNING and "AGENT_SDK_OAUTH_ASSERTION_ISSUERS" in record_text(r)
    ]
    assert len(assertion_warns) == 1
    assert "AGENT_SDK_OAUTH_IDP is not oidc" in record_text(assertion_warns[0])


def test_opt_in_allow_all_without_required_claims_boots_quietly(tmp_path):
    records = _boot(idp_settings(tmp_path, **ASSERT, **{OPT_IN: True}))
    assert _any_new(records) == []


def test_unchanged_assertion_with_idp_off(tmp_path):
    records = _boot(_plain(tmp_path, **ASSERT))
    assert _any_new(records) == []


def test_unchanged_assertion_with_allow_all_and_no_required_claims(tmp_path):
    records = _boot(idp_settings(tmp_path, **ASSERT))
    assert _any_new(records) == []


def test_unchanged_required_group_without_assertion(tmp_path):
    records = _boot(idp_settings(tmp_path, AGENT_SDK_OAUTH_IDP_REQUIRED_GROUP=GROUP_MARK))
    assert _any_new(records) == []


def test_env_path_builds_through_settings(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_SDK_OAUTH_ASSERTION_BYPASS_IDP_REQUIRED_CLAIMS", "true")
    s = _plain(tmp_path, **ASSERT)
    assert s.oauth_assertion_bypass_idp_required_claims is True
    assert BaseAgentSettings.model_fields["oauth_assertion_bypass_idp_required_claims"].description


@pytest.mark.parametrize("opt_in", [False, True])
def test_idp_off_with_leftover_required_group_boots_quietly(tmp_path, opt_in):
    """The refusal applies only with AGENT_SDK_OAUTH_IDP=oidc (ruled scope)."""
    extra = {OPT_IN: True} if opt_in else {}
    records = _boot(_plain(
        tmp_path, **ASSERT, AGENT_SDK_OAUTH_IDP_REQUIRED_GROUP=GROUP_MARK, **extra
    ))
    assert _any_new(records) == []
