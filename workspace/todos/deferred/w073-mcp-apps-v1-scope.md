# w073 — MCP Apps v1 scope: left out by ruling

Reason: developer ruling, https://github.com/wailuen/a2a-sdk/issues/285#issuecomment-7241414708 (2026-11-28). These are deliberate v1 omissions, not gaps. Redteam must not raise them as findings against w073.

- `_meta.ui.visibility` (app-only tools). A tool in `tools/list` is model-callable today; app-only would rely on host filtering. Follow-up issue if an agent needs it.
- `_meta.ui.permissions` (camera, microphone, geolocation, clipboardWrite). Spec default is deny.
- Several tools sharing one `ui://` page. v1 rejects duplicates at boot (one tool, one page).
- CSP wildcard origins (`https://*.example.com`). The spec allows them; the ruling forbids them. Apps list each host.
- Auto-computing `ui.domain` for Claude (first 32 hex of sha256 of the connector URL + `.claudemcpcontent.com`). The server cannot know the exact connector URL; v1 only passes through a validated value.
- Live Claude.ai render check (hosted web client over a custom connector). Developer follow-up after release, not a wave AC.

- Follow-up for the developer after release: wire a `ui=` page into the alphageo example tool (`examples/alphageo/src/tools/climate.py`, page at `examples/alphageo/src/ui/map.html`, path anchored with `Path(__file__).parent`). `examples/` is git-ignored, so this is not part of w073.
