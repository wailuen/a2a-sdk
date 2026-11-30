"""GH-292: credential-store secrets are scanned against served pages and instructions."""

from __future__ import annotations

import gc
import logging
from pathlib import Path

import httpx
import pytest
from pydantic import BaseModel

from tests._log_capture import capture_agent_sdk_logs, record_text
from agent_sdk import BaseAgentSettings, UiResource
from agent_sdk.agent.registry import ToolSet
from agent_sdk.app import Agent
from agent_sdk.common.redact import find_secret_field
from agent_sdk.credentials.fields import CredentialField
from agent_sdk.sources import SourceAdapter
from agent_sdk.testing import FakeModelClient

SENTINEL = "gh292-sentinel-7f3a9c2e51b84d06"
OTHER = "gh292-other-value-0b6d1e8a47c3"


class In(BaseModel):
    x: str = ""


class VendorSource(SourceAdapter):
    source_name = "vendor"
    allowed_hosts = ["api.example.com"]

    async def health_check(self) -> None:
        return None


FIELDS = [
    CredentialField(name="api_key", label="API key"),
    CredentialField(name="plain_id", label="Plain", secret=False),
    CredentialField(name="base_url", label="Base URL", type="url"),
]


def _page(body: str) -> str:
    return f"<!DOCTYPE html><html><body>{body}</body></html>"


def _tools(html: str) -> ToolSet:
    ts = ToolSet()

    @ts.tool(tier=1, ui=UiResource(uri="ui://app/view", html=html))
    async def my_tool(inp: In) -> str:
        """doc"""
        return "x"

    return ts


def _settings(tmp_path: Path) -> BaseAgentSettings:
    return BaseAgentSettings(
        DEV_MODE=True, DATA_DIR=str(tmp_path / "data"), AGENT_NAME="test-agent"
    )


def _agent(tmp_path: Path, html: str, **kw) -> Agent:
    agent = Agent(
        settings=_settings(tmp_path),
        model_client=FakeModelClient(),
        persona="p",
        toolsets=[_tools(html)],
        **kw,
    )
    agent.register_source(VendorSource, credentials=FIELDS)
    return agent


def _seed(tmp_path: Path, items: dict[tuple[str, str], str]) -> None:
    store = _agent(tmp_path, _page("seed"))._build_credential_store()
    for (ns, field), value in items.items():
        store.set(ns, field, value)
    store.close()
    gc.collect()


def _close(app) -> None:
    app.state.credential_store.close()
    gc.collect()


def test_find_secret_field_returns_name_only():
    assert find_secret_field("a SECRETVALUE b", {"k": "SECRETVALUE"}) == "k"
    assert find_secret_field("nothing", {"k": "SECRETVALUE", "e": ""}) is None


def _assert_no_sentinel_logged(records) -> None:
    # SI-2: the boot failure must keep the value out of every log record, not
    # only the exception text. A short value in a second declared secret field
    # makes the short-value warning fire before the raise, so ``records`` is
    # never vacuously empty.
    assert records
    assert any("shorter than" in r.getMessage() for r in records)
    assert not any(SENTINEL in record_text(r) for r in records)


def test_source_secret_in_page_fails_boot(tmp_path):
    _seed(tmp_path, {("vendor", "api_key"): SENTINEL, ("__model__", "openai_api_key"): "abcd"})
    with capture_agent_sdk_logs() as records, pytest.raises(ValueError) as exc:
        _agent(tmp_path, _page(SENTINEL)).build_app()
    assert "vendor/api_key" in str(exc.value)
    assert SENTINEL not in str(exc.value)
    _assert_no_sentinel_logged(records)


def test_source_secret_in_instructions_fails_boot(tmp_path):
    _seed(tmp_path, {("vendor", "api_key"): SENTINEL, ("__model__", "openai_api_key"): "abcd"})
    with capture_agent_sdk_logs() as records, pytest.raises(ValueError) as exc:
        _agent(tmp_path, _page("ok"), mcp_instructions=f"use {SENTINEL}").build_app()
    assert "vendor/api_key" in str(exc.value)
    assert SENTINEL not in str(exc.value)
    _assert_no_sentinel_logged(records)


def test_model_key_in_page_fails_boot(tmp_path):
    _seed(tmp_path, {("__model__", "openai_api_key"): SENTINEL, ("vendor", "api_key"): "abcd"})
    with capture_agent_sdk_logs() as records, pytest.raises(ValueError) as exc:
        _agent(tmp_path, _page(SENTINEL)).build_app()
    assert "__model__/openai_api_key" in str(exc.value)
    assert SENTINEL not in str(exc.value)
    _assert_no_sentinel_logged(records)


def test_unscanned_values_do_not_fail_boot(tmp_path):
    _seed(
        tmp_path,
        {
            ("vendor", "plain_id"): SENTINEL,
            ("vendor", "base_url"): "https://api.example.com/gh292-url-value",
            ("vendor", "undeclared"): OTHER,
            ("__oauth__", "msal_token_cache"): "gh292-cache-value-123456",
        },
    )
    html = _page(
        f"{SENTINEL} https://api.example.com/gh292-url-value {OTHER} gh292-cache-value-123456"
    )
    app = _agent(tmp_path, html).build_app()
    _close(app)


def test_short_value_skipped_with_warning(tmp_path, sdk_caplog):
    _seed(tmp_path, {("vendor", "api_key"): "abcd"})
    with sdk_caplog("agent_sdk", logging.WARNING) as records:
        app = _agent(tmp_path, _page("has abcd inside")).build_app()
    _close(app)
    texts = [r.getMessage() for r in records]
    assert any("vendor/api_key" in t for t in texts)
    assert not any("abcd" in t.replace("vendor/api_key", "") for t in texts)


def test_served_texts_on_app_state(tmp_path):
    app = _agent(tmp_path, _page("hello"), mcp_instructions="be nice").build_app()
    _close(app)
    texts = app.state.served_texts
    assert "be nice" in texts
    assert any("hello" in t for t in texts)
    assert not hasattr(app.state, "store_secrets")


async def _admin_client(app):
    _, token = app.state.auth.api_keys.mint("t", admin=True)
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
        headers={"Authorization": f"Bearer {token}"},
    )


async def test_admin_put_value_in_served_page_is_409(tmp_path):
    app = _agent(tmp_path, _page(f"page shows {SENTINEL}")).build_app()
    try:
        async with app.router.lifespan_context(app):
            async with await _admin_client(app) as c:
                with capture_agent_sdk_logs() as records:
                    r = await c.put(
                        "/admin/api/credentials/vendor/api_key", json={"value": f"  {SENTINEL} "}
                    )
                assert r.status_code == 409
                assert "vendor/api_key" in r.json()["detail"]
                assert SENTINEL not in r.text
                assert records
                assert not any(SENTINEL in record_text(x) for x in records)
                assert not any("credential set" in x.getMessage() for x in records)
                assert app.state.credential_store.get("vendor", "api_key") is None
    finally:
        _close(app)


async def test_admin_put_409_keeps_old_value(tmp_path):
    app = _agent(tmp_path, _page(f"page shows {SENTINEL}")).build_app()
    try:
        async with app.router.lifespan_context(app):
            app.state.credential_store.set("vendor", "api_key", OTHER)
            async with await _admin_client(app) as c:
                r = await c.put("/admin/api/credentials/vendor/api_key", json={"value": SENTINEL})
                assert r.status_code == 409
                assert app.state.credential_store.get("vendor", "api_key") == OTHER
    finally:
        _close(app)


async def test_admin_put_non_matching_succeeds(tmp_path):
    app = _agent(tmp_path, _page("page")).build_app()
    try:
        async with app.router.lifespan_context(app):
            async with await _admin_client(app) as c:
                r = await c.put("/admin/api/credentials/vendor/api_key", json={"value": SENTINEL})
                assert r.status_code == 200
                assert app.state.credential_store.get("vendor", "api_key") == SENTINEL
    finally:
        _close(app)


async def test_admin_put_requires_auth_before_scan(tmp_path):
    app = _agent(tmp_path, _page(SENTINEL)).build_app()
    try:
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as c:
                r = await c.put("/admin/api/credentials/vendor/api_key", json={"value": SENTINEL})
                assert r.status_code in (401, 403)
    finally:
        _close(app)


async def test_admin_put_409_under_apps_off_and_reboot_succeeds(tmp_path):
    def make() -> Agent:
        agent = Agent(
            settings=BaseAgentSettings(
                DEV_MODE=True,
                DATA_DIR=str(tmp_path / "data"),
                AGENT_NAME="test-agent",
                AGENT_SDK_MCP_APPS="off",
            ),
            model_client=FakeModelClient(),
            persona="p",
            toolsets=[_tools(_page(f"page shows {SENTINEL}"))],
        )
        agent.register_source(VendorSource, credentials=FIELDS)
        return agent

    app = make().build_app()
    try:
        async with app.router.lifespan_context(app):
            async with await _admin_client(app) as c:
                r = await c.put("/admin/api/credentials/vendor/api_key", json={"value": SENTINEL})
                assert r.status_code == 409
                assert app.state.credential_store.get("vendor", "api_key") is None
    finally:
        _close(app)
    _close(make().build_app())


def test_corrupt_undeclared_row_does_not_fail_boot_without_served_text(tmp_path):
    _seed(tmp_path, {("vendor", "api_key"): SENTINEL, ("vendor", "undeclared"): OTHER})
    store = _agent(tmp_path, _page("seed"))._build_credential_store()
    original = store.list_items

    def boom(namespace):
        raise AssertionError("list_items must not decrypt undeclared rows")

    store.list_items = boom  # type: ignore[method-assign]
    agent = Agent(
        settings=_settings(tmp_path),
        model_client=FakeModelClient(),
        persona="p",
        toolsets=[],
    )
    agent.register_source(VendorSource, credentials=FIELDS)
    agent._build_credential_store = lambda: store  # type: ignore[method-assign]
    app = agent.build_app()
    _close(app)
    assert original is not None
