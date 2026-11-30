"""MCP Apps pages (GH-285): ``UiResource`` / ``UiCsp`` declarations, their
decoration-time validators, and the boot-time resolver.

A ``UiResource`` is declared on a Tier 1 tool (``@tools.tool(ui=...)``). A
``Path`` page is read once at boot and must be absolute (anchored by the
caller, never cwd-relative, like ``skills_dir``). All error text is fixed:
no HTML, no origin, no URI and no secret value is ever interpolated (SI-2).
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Sequence
from urllib.parse import urlsplit

from ..common.redact import find_secret_field

UI_HTML_MAX_BYTES = 1_048_576
UI_MIME_TYPE = "text/html;profile=mcp-app"
_URI_MAX_CHARS = 256
_CSP_MAX_ENTRIES = 20
_DOMAIN_RE = re.compile(r"[0-9a-f]{32}\.claudemcpcontent\.com")
_LABEL_RE = re.compile(r"[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?")
_PORT_RE = re.compile(r"[0-9]{1,5}")
_BAD_ORIGIN_CHARS = frozenset("*;,'\"\\")
_HTML_STARTS = ("<!doctype html", "<html")


@dataclass(frozen=True, slots=True)
class UiCsp:
    connect_domains: Sequence[str] = ()
    resource_domains: Sequence[str] = ()
    frame_domains: Sequence[str] = ()
    base_uri_domains: Sequence[str] = ()


@dataclass(frozen=True, slots=True)
class UiResource:
    uri: str
    html: Path | str
    csp: UiCsp = UiCsp()
    prefers_border: bool | None = None
    domain: str | None = None


@dataclass(frozen=True, slots=True)
class ResolvedUi:
    uri: str
    tool_name: str
    title: str | None
    description: str
    html_text: str
    csp: UiCsp
    prefers_border: bool | None
    domain: str | None


def _unsafe_char(c: str) -> bool:
    return c.isspace() or unicodedata.category(c).startswith("C")


def _valid_host(host: str, *, allow_port: bool) -> bool:
    name, sep, port = host.partition(":")
    if sep and not (allow_port and _PORT_RE.fullmatch(port) and 1 <= int(port) <= 65535):
        return False
    return bool(name) and name.isascii() and len(name) <= 253 and all(_LABEL_RE.fullmatch(p) for p in name.lower().split("."))


def _check_uri(uri: Any) -> None:
    ok = (
        isinstance(uri, str)
        and uri.startswith("ui://")
        and len(uri) <= _URI_MAX_CHARS
        and not any(_unsafe_char(c) for c in uri)
        and not any(c in uri for c in "%?#")
    )
    if ok:
        rest = uri[len("ui://"):]
        try:
            parts = urlsplit(uri)
        except ValueError:
            parts = None
        ok = parts is not None and (
            bool(parts.hostname)
            and "@" not in parts.netloc
            and parts.netloc == rest.split("/", 1)[0]
            and _valid_host(parts.netloc, allow_port=False)
            and ".." not in rest.split("/")
        )
    if not ok:
        raise ValueError(
            "ui uri must be ui://<host>[/path], at most 256 chars, with no whitespace, "
            "control chars, '..' segment, '%', query or fragment"
        )


def _check_origin(origin: Any, *, allow_wss: bool) -> str:
    err = ValueError(
        "ui csp origin must be a bare https origin (wss also in connect_domains) with a host, "
        "no userinfo, path, query, fragment, wildcard or separator"
    )
    if not isinstance(origin, str) or not origin:
        raise err
    if any(_unsafe_char(c) or c in _BAD_ORIGIN_CHARS for c in origin) or "?" in origin or "#" in origin:
        raise err
    try:
        parts = urlsplit(origin)
        parts.port  # noqa: B018 - validates the port
    except ValueError:
        raise err from None
    allowed = ("https", "wss") if allow_wss else ("https",)
    lowered = origin.lower()
    host = lowered[len(parts.scheme) + 3 :]
    if (
        parts.scheme not in allowed
        or not lowered.startswith(parts.scheme + "://")
        or parts.path != ""
        or not _valid_host(host, allow_port=True)
    ):
        raise err
    # Rebuilt from the parsed parts so equal origins dedupe: letter case,
    # ``:0443`` == ``:443``, and the default port 443 is dropped for https/wss.
    port = parts.port
    keep = port is not None and port != 443
    return f"{parts.scheme}://{parts.hostname}" + (f":{port}" if keep else "")


def _check_domains(values: Any, *, allow_wss: bool) -> tuple[str, ...]:
    if isinstance(values, (str, bytes)) or not isinstance(values, (list, tuple)):
        raise ValueError("ui csp domains must be a list or tuple of origin strings")
    out = tuple(dict.fromkeys(_check_origin(v, allow_wss=allow_wss) for v in values))
    if len(out) > _CSP_MAX_ENTRIES:
        raise ValueError("ui csp domain list holds at most 20 entries")
    return out


def validate_ui(ui: Any, *, tier: int) -> UiResource:
    """Decoration-time checks. Returns the declaration with its CSP lists normalised (lowercased,
    rebuilt from parsed parts, deduped); the URI is kept as written; raises ``ValueError`` with fixed text."""
    if not isinstance(ui, UiResource):
        raise ValueError("ui must be a UiResource")
    if tier != 1:
        raise ValueError("ui is only allowed on a tier 1 tool")
    _check_uri(ui.uri)
    if isinstance(ui.html, Path):
        if not ui.html.is_absolute():
            raise ValueError("ui html Path must be absolute")
    elif not isinstance(ui.html, str):
        raise ValueError("ui html must be an absolute Path or an inline HTML string")
    csp = ui.csp
    if not isinstance(csp, UiCsp):
        raise ValueError("ui csp must be a UiCsp")
    if ui.prefers_border is not None and not isinstance(ui.prefers_border, bool):
        raise ValueError("ui prefers_border must be a bool or None")
    if ui.domain is not None and not (isinstance(ui.domain, str) and _DOMAIN_RE.fullmatch(ui.domain)):
        raise ValueError("ui domain must be <32 lowercase hex chars>.claudemcpcontent.com")
    return UiResource(
        uri=ui.uri,
        html=ui.html,
        csp=UiCsp(
            connect_domains=_check_domains(csp.connect_domains, allow_wss=True),
            resource_domains=_check_domains(csp.resource_domains, allow_wss=False),
            frame_domains=_check_domains(csp.frame_domains, allow_wss=False),
            base_uri_domains=_check_domains(csp.base_uri_domains, allow_wss=False),
        ),
        prefers_border=ui.prefers_border,
        domain=ui.domain,
    )


def resolve_ui(
    tool_name: str,
    title: str | None,
    description: str,
    ui: UiResource,
    secrets: dict[str, str],
) -> ResolvedUi:
    """Boot-time: read and vet the page. ``secrets`` maps a name to a secret
    value: a settings / artifact_vars field name, or ``<namespace>/<field>``
    for a credential-store value. Built by ``build_app`` (SI-4)."""
    if isinstance(ui.html, Path):
        try:
            with ui.html.open("rb") as fh:
                raw = fh.read(UI_HTML_MAX_BYTES + 1)
        except OSError:
            raise ValueError(f"tool {tool_name!r} ui page file is missing or unreadable") from None
    else:
        try:
            raw = ui.html.encode("utf-8")
        except UnicodeEncodeError:
            raise ValueError(f"tool {tool_name!r} ui page is not valid UTF-8") from None
    if len(raw) > UI_HTML_MAX_BYTES:
        raise ValueError(f"tool {tool_name!r} ui page exceeds {UI_HTML_MAX_BYTES} bytes")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise ValueError(f"tool {tool_name!r} ui page is not valid UTF-8") from None
    text = text.removeprefix("\ufeff")
    if not text.strip():
        raise ValueError(f"tool {tool_name!r} ui page is empty")
    if not text.lstrip().lower().startswith(_HTML_STARTS):
        raise ValueError(f"tool {tool_name!r} ui page is not an HTML document")
    leaked = find_secret_field(text, secrets)
    if leaked is not None:
        raise ValueError(
            f"tool {tool_name!r} ui page contains the value of secret field {leaked!r}; "
            "remove it (the page is shown to every MCP client)"
        )
    return ResolvedUi(
        uri=ui.uri,
        tool_name=tool_name,
        title=title,
        description=description,
        html_text=text,
        csp=ui.csp,
        prefers_border=ui.prefers_border,
        domain=ui.domain,
    )


def ui_meta(res: ResolvedUi) -> dict[str, Any]:
    """The ``_meta.ui`` object shared by resources/list and resources/read."""
    ui: dict[str, Any] = {}
    csp = {
        key: list(values)
        for key, values in (
            ("connectDomains", res.csp.connect_domains),
            ("resourceDomains", res.csp.resource_domains),
            ("frameDomains", res.csp.frame_domains),
            ("baseUriDomains", res.csp.base_uri_domains),
        )
        if values
    }
    if csp:
        ui["csp"] = csp
    if res.prefers_border is not None:
        ui["prefersBorder"] = res.prefers_border
    if res.domain is not None:
        ui["domain"] = res.domain
    return {"ui": ui}
