"""GH-285: UiResource / UiCsp declaration checks, boot resolution, registry uniqueness."""

from __future__ import annotations

import gc
import json
from dataclasses import FrozenInstanceError
from pathlib import Path

import pytest
from pydantic import BaseModel, SecretStr

from agent_sdk import BaseAgentSettings, UiCsp, UiResource
from agent_sdk.agent.registry import ToolRegistry, ToolSet
from agent_sdk.agent.ui_resource import UI_HTML_MAX_BYTES, ResolvedUi
from agent_sdk.app import Agent
from agent_sdk.testing import FakeModelClient

HTML = "<!DOCTYPE html><html><body>hello page</body></html>"
GOOD_URI = "ui://app/view"


class In(BaseModel):
    x: str = ""


def _decorate(ui, *, tier: int = 1) -> ToolSet:
    ts = ToolSet()

    @ts.tool(tier=tier, ui=ui)
    async def my_tool(inp: In) -> str:
        """doc"""
        return "x"

    return ts


def _settings(tmp_path: Path, **kw) -> BaseAgentSettings:
    return BaseAgentSettings(
        DEV_MODE=True, DATA_DIR=str(tmp_path / "data"), AGENT_NAME="test-agent", **kw
    )


def _agent(tmp_path: Path, toolsets, settings=None, **kw) -> Agent:
    return Agent(
        settings=settings or _settings(tmp_path),
        model_client=FakeModelClient(),
        persona="p",
        toolsets=toolsets,
        **kw,
    )


def _boot(tmp_path: Path, ui, **kw):
    return _agent(tmp_path, [_decorate(ui)], **kw).build_app()


def _close(app) -> None:
    app.state.credential_store.close()
    gc.collect()


# --- types -----------------------------------------------------------------


def test_types_are_frozen_and_exported():
    csp = UiCsp()
    assert csp.connect_domains == () and csp.base_uri_domains == ()
    ui = UiResource(uri=GOOD_URI, html=HTML)
    assert ui.csp == UiCsp() and ui.prefers_border is None and ui.domain is None
    with pytest.raises(FrozenInstanceError):
        ui.uri = "ui://x/y"  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        csp.connect_domains = ()  # type: ignore[misc]


def test_origins_lowercased_and_deduped():
    ts = _decorate(
        UiResource(
            uri=GOOD_URI,
            html=HTML,
            csp=UiCsp(connect_domains=["https://API.example.com", "https://api.example.com", "wss://ws.example.com"]),
        )
    )
    assert ts.decls[0].ui.csp.connect_domains == ("https://api.example.com", "wss://ws.example.com")


# --- decorator rejections --------------------------------------------------


@pytest.mark.parametrize(
    "uri",
    [
        "http://app/view",
        "UI://app/view",
        "Ui://app/view",
        "ui:///view",
        "ui://app/../etc",
        "ui://../x",
        "ui://app/%2e%2e/x",
        "ui://app/view?x=1",
        "ui://app/view#frag",
        "ui://app/vi ew",
        "ui://app/vi\tew",
        "ui://app/vi\x00ew",
        "ui://" + "a" * 260,
        "",
        "ui://:80/x",
        "ui://@/x",
        "ui://user@host/x",
        "ui://-bad/x",
        "ui://host:80/x",
        "ui://app/\x80",
        "ui://app/v\x9biew",
        "ui://app/v\u202eiew",
        "ui://app/v\u200biew",
        "ui://app/view\n",
        "ui://app/" + "a" * 248,
        "ui://[x]/y",
        "ui://a\uff0fb/y",
        "ui://[/y",
        "ui://app:abc/y",
        "ui://\u212a/y",
    ],
)
def test_bad_uri_rejected(uri):
    with pytest.raises(ValueError, match="ui uri must be") as exc:
        _decorate(UiResource(uri=uri, html=HTML))
    assert "does not appear" not in str(exc.value) and "Invalid IPv6" not in str(exc.value)


def test_uri_at_256_chars_accepted():
    uri = "ui://app/" + "a" * (256 - len("ui://app/"))
    assert len(uri) == 256
    _decorate(UiResource(uri=uri, html=HTML))


def test_equal_csp_origins_dedupe_after_normalising():
    from agent_sdk.agent.ui_resource import validate_ui

    ui = validate_ui(
        UiResource(
            uri="ui://app/dedupe",
            html=HTML,
            csp=UiCsp(
                resource_domains=["https://A.com:0443", "https://a.com:443", "https://a.com"],
                connect_domains=["wss://a.com:443", "wss://a.com", "https://a.com:8443"],
            ),
        ),
        tier=1,
    )
    assert ui.csp.resource_domains == ("https://a.com",)
    assert ui.csp.connect_domains == ("wss://a.com", "https://a.com:8443")


@pytest.mark.parametrize(
    "origin",
    [
        "https://*.example.com",
        "https://example.com/path",
        "https://example.com/",
        "http://example.com",
        "https://example.com;evil",
        "https://example.com,https://b.com",
        "https://exa'mple.com",
        'https://exa"mple.com',
        "https://exa mple.com",
        "https://user@example.com",
        "https://example.com?x=1",
        "https://example.com#f",
        "https://",
        "example.com",
        "ftp://example.com",
        "wss://example.com",
    ],
)
def test_bad_csp_origin_rejected(origin):
    # "wss://example.com" is only valid in connect_domains, so it is a bad
    # resource_domains origin and is checked there; the rest fail anywhere.
    with pytest.raises(ValueError, match="csp origin"):
        _decorate(UiResource(uri=GOOD_URI, html=HTML, csp=UiCsp(resource_domains=[origin])))


@pytest.mark.parametrize(
    "origin",
    ["https://a..b", "https://a.-b.com", "https://a-.com", "https://a.com:0", "https://a.com:65536", "https://a.com:", "https://" + "a" * 64 + ".com", "https://a.com\n"],
)
def test_invalid_dns_csp_origin_rejected(origin):
    with pytest.raises(ValueError, match="ui csp origin"):
        _decorate(UiResource(uri=GOOD_URI, html=HTML, csp=UiCsp(connect_domains=[origin])))


@pytest.mark.parametrize("origin", ["https://a.com:1", "https://a.com:65535", "https://a-b.c1.example.com"])
def test_valid_csp_origin_accepted(origin):
    _decorate(UiResource(uri=GOOD_URI, html=HTML, csp=UiCsp(connect_domains=[origin])))


def test_csp_origin_control_chars_rejected():
    for bad in ("https://a.com\u200b", "https://a\x9b.com", "https://a.com\u202e"):
        with pytest.raises(ValueError, match="ui csp origin"):
            _decorate(UiResource(uri=GOOD_URI, html=HTML, csp=UiCsp(connect_domains=[bad])))


def test_wss_allowed_only_in_connect_domains():
    _decorate(UiResource(uri=GOOD_URI, html=HTML, csp=UiCsp(connect_domains=["wss://ws.example.com"])))
    for field in ("frame_domains", "base_uri_domains"):
        with pytest.raises(ValueError, match="csp origin"):
            _decorate(UiResource(uri=GOOD_URI, html=HTML, csp=UiCsp(**{field: ["wss://ws.example.com"]})))


def test_http_origin_rejected_in_connect_domains_too():
    with pytest.raises(ValueError, match="csp origin"):
        _decorate(UiResource(uri=GOOD_URI, html=HTML, csp=UiCsp(connect_domains=["http://example.com"])))


def test_21_origins_rejected_20_accepted():
    twenty = [f"https://h{i}.example.com" for i in range(20)]
    _decorate(UiResource(uri=GOOD_URI, html=HTML, csp=UiCsp(resource_domains=twenty)))
    with pytest.raises(ValueError, match="csp"):
        _decorate(
            UiResource(uri=GOOD_URI, html=HTML, csp=UiCsp(resource_domains=twenty + ["https://h20.example.com"]))
        )


def test_bare_string_csp_list_rejected():
    with pytest.raises(ValueError, match="csp"):
        _decorate(UiResource(uri=GOOD_URI, html=HTML, csp=UiCsp(connect_domains="https://a.example.com")))  # type: ignore[arg-type]


@pytest.mark.parametrize("domain", ["example.com", "ABC.claudemcpcontent.com", "0" * 31 + ".claudemcpcontent.com", "0" * 32 + ".claudemcpcontent.com.evil.com", "0" * 32 + "xclaudemcpcontent.com", "a" * 32 + ".claudemcpcontent.com\n"])
def test_bad_domain_rejected(domain):
    with pytest.raises(ValueError, match="ui domain"):
        _decorate(UiResource(uri=GOOD_URI, html=HTML, domain=domain))


def test_good_domain_and_border_accepted():
    ts = _decorate(UiResource(uri=GOOD_URI, html=HTML, domain="a" * 32 + ".claudemcpcontent.com", prefers_border=True))
    assert ts.decls[0].ui.prefers_border is True


def test_relative_path_rejected_at_decoration():
    with pytest.raises(ValueError, match="absolute"):
        _decorate(UiResource(uri=GOOD_URI, html=Path("page.html")))


def test_ui_must_be_uiresource():
    for bad in ({"uri": GOOD_URI}, GOOD_URI, 5):
        with pytest.raises(ValueError, match="UiResource"):
            _decorate(bad)


def test_tier2_with_ui_rejected():
    with pytest.raises(ValueError, match="tier"):
        _decorate(UiResource(uri=GOOD_URI, html=HTML), tier=2)


def test_duplicate_uri_fails_registry():
    ts = ToolSet()
    for name in ("tool_a", "tool_b"):

        @ts.tool(tier=1, name=name, ui=UiResource(uri=GOOD_URI, html=HTML))
        async def fn(inp: In) -> str:
            """doc"""
            return "x"

    with pytest.raises(ValueError, match="same ui uri"):
        ToolRegistry([ts], {})


def test_distinct_uris_ok():
    ts = ToolSet()
    for i, name in enumerate(("tool_a", "tool_b")):

        @ts.tool(tier=1, name=name, ui=UiResource(uri=f"ui://app/v{i}", html=HTML))
        async def fn(inp: In) -> str:
            """doc"""
            return "x"

    assert len(ToolRegistry([ts], {}).entries) == 2


# --- boot ------------------------------------------------------------------


def test_inline_page_boots(tmp_path):
    app = _boot(tmp_path, UiResource(uri=GOOD_URI, html=HTML))
    try:
        (res,) = app.state.ui_resources.values()
        assert isinstance(res, ResolvedUi)
        assert app.state.ui_resources[GOOD_URI] is res
        assert res.html_text == HTML and res.tool_name == "my_tool"
        assert res.title == "My Tool" and res.description == "doc"
    finally:
        _close(app)


def test_path_page_boots(tmp_path):
    page = tmp_path / "page.html"
    page.write_text("  \n<HTML><body>x</body></HTML>", encoding="utf-8")
    app = _boot(tmp_path, UiResource(uri=GOOD_URI, html=page))
    try:
        assert app.state.ui_resources[GOOD_URI].html_text == page.read_text(encoding="utf-8")
    finally:
        _close(app)


def test_no_ui_tools_boot_empty_dict(tmp_path):
    ts = ToolSet()

    @ts.tool(tier=1)
    async def plain(inp: In) -> str:
        """doc"""
        return "x"

    app = _agent(tmp_path, [ts]).build_app()
    try:
        assert app.state.ui_resources == {}
    finally:
        _close(app)


def _write(tmp_path: Path, data: bytes) -> Path:
    p = tmp_path / "page.html"
    p.write_bytes(data)
    return p


MARK = "MARKER-285"


@pytest.mark.parametrize(
    ("make", "text"),
    [
        pytest.param(lambda tp: tp / "missing.html", "missing or unreadable", id="missing"),
        pytest.param(lambda tp: _write(tp, b""), "is empty", id="empty"),
        pytest.param(lambda tp: _write(tp, b"   \n  "), "is empty", id="blank"),
        pytest.param(
            lambda tp: _write(tp, b"<!doctype html>" + MARK.encode() + b"a" * UI_HTML_MAX_BYTES),
            "exceeds",
            id="oversize",
        ),
        pytest.param(
            lambda tp: _write(tp, b"<!doctype html><p>" + MARK.encode() + b"\xff\xfe</p>"),
            "not valid UTF-8",
            id="non-utf8",
        ),
        pytest.param(
            lambda tp: _write(tp, MARK.encode() + b" just text"), "not an HTML document", id="non-html"
        ),
        pytest.param(
            lambda tp: _write(tp, b"<div>" + MARK.encode() + b"</div>"),
            "not an HTML document",
            id="fragment",
        ),
    ],
)
def test_bad_page_fails_boot_naming_tool(tmp_path, make, text):
    with pytest.raises(ValueError, match="my_tool") as exc:
        _boot(tmp_path, UiResource(uri=GOOD_URI, html=make(tmp_path)))
    assert text in str(exc.value)
    assert MARK not in str(exc.value)


def test_bom_page_boots_and_is_served_without_bom(tmp_path):
    p = _write(tmp_path, "\ufeff<!doctype html><p>bom</p>".encode("utf-8"))
    app = _boot(tmp_path, UiResource(uri=GOOD_URI, html=p))
    try:
        assert app.state.ui_resources[GOOD_URI].html_text == "<!doctype html><p>bom</p>"
    finally:
        _close(app)


def test_exactly_max_bytes_boots(tmp_path):
    head = b"<!doctype html>"
    p = _write(tmp_path, head + b"a" * (UI_HTML_MAX_BYTES - len(head)))
    app = _boot(tmp_path, UiResource(uri=GOOD_URI, html=p))
    _close(app)


def test_inline_non_html_and_oversize_fail_boot(tmp_path):
    for bad in ("plain text", "", "<!doctype html>" + "a" * UI_HTML_MAX_BYTES):
        with pytest.raises(ValueError, match="my_tool"):
            _boot(tmp_path, UiResource(uri=GOOD_URI, html=bad))


SECRET = "s3cr3t-value-XYZ-123"


def test_settings_secret_in_page_fails_boot(tmp_path):
    class S(BaseAgentSettings):
        VENDOR_KEY: SecretStr = SecretStr("")

    settings = S(
        DEV_MODE=True, DATA_DIR=str(tmp_path / "data"), AGENT_NAME="test-agent", VENDOR_KEY=SECRET
    )
    page = f"<!doctype html><script>var k='{SECRET}'</script>"
    with pytest.raises(ValueError) as exc:
        _boot(tmp_path, UiResource(uri=GOOD_URI, html=page), settings=settings)
    text = str(exc.value)
    assert "my_tool" in text and "VENDOR_KEY" in text
    assert SECRET not in text and "<script>" not in text


def test_artifact_vars_secret_in_page_fails_boot(tmp_path):
    page = f"<!doctype html><p>{SECRET}</p>"
    agent = _agent(tmp_path, [_decorate(UiResource(uri=GOOD_URI, html=page))])
    agent.artifact_vars = {"api_token": SecretStr(SECRET)}
    with pytest.raises(ValueError) as exc:
        agent.build_app()
    text = str(exc.value)
    assert "my_tool" in text and "api_token" in text
    assert SECRET not in text and "<p>" not in text


def test_empty_secret_does_not_match(tmp_path):
    agent = _agent(tmp_path, [_decorate(UiResource(uri=GOOD_URI, html=HTML))])
    agent.artifact_vars = {"api_token": SecretStr("")}
    _close(agent.build_app())


def test_boot_logs_uri_never_body(tmp_path, caplog):
    import logging

    caplog.set_level(logging.DEBUG)
    app = _boot(tmp_path, UiResource(uri=GOOD_URI, html=HTML))
    try:
        text = "\n".join(r.getMessage() for r in caplog.records)
        assert GOOD_URI in text
        assert "hello page" not in text
    finally:
        _close(app)


def test_no_ui_tools_list_output_unchanged(tmp_path):
    from agent_sdk.routes.mcp import _handle_tools_list

    def build(sub: str, uis):
        ts = ToolSet()
        for name, ui in uis:

            @ts.tool(tier=1, name=name, ui=ui)
            async def fn(inp: In) -> str:
                """doc"""
                return "x"

        (tmp_path / sub).mkdir()
        return _agent(tmp_path / sub, [ts]).build_app()

    plain_app = build("a", [("plain", None)])
    other_app = build("b", [("plain", None), ("ui_one", UiResource(uri=GOOD_URI, html=HTML))])
    try:
        out = json.dumps(_handle_tools_list(plain_app, {}))
        assert out == (
            '{"tools": [{"name": "plain", "description": "doc", "inputSchema": '
            + json.dumps(_handle_tools_list(plain_app, {})["tools"][0]["inputSchema"])
            + ', "title": "Plain", "annotations": '
            + json.dumps(_handle_tools_list(plain_app, {})["tools"][0]["annotations"])
            + "}]}"
        )
        mixed = _handle_tools_list(other_app, {})["tools"]
        plain_in_mixed = next(t for t in mixed if t["name"] == "plain")
        assert json.dumps({"tools": [plain_in_mixed]}) == out
        assert "_meta" in next(t for t in mixed if t["name"] == "ui_one")
    finally:
        _close(plain_app)
        _close(other_app)


def test_cap_counts_entries_after_dedupe():
    twenty = [f"https://h{i}.example.com" for i in range(20)]
    dup = twenty + [twenty[0], twenty[0].upper(), "https://h1.example.com:443"]
    ts = _decorate(UiResource(uri=GOOD_URI, html=HTML, csp=UiCsp(resource_domains=dup)))
    assert len(ts.decls[0].ui.csp.resource_domains) == 20
