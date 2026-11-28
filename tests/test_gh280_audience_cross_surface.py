"""GH-280: both PRM resources are interchangeable audiences on /mcp, /v1/*, /ag-ui/*.

Ruling: https://github.com/wailuen/a2a-sdk/issues/280#issuecomment-7232996065
(keeps ADR-003 D2 / GH-152). The kind-based surface assertion is the privilege
boundary; an audience outside the two-value set is a hard 401 everywhere.
"""

from __future__ import annotations

import httpx
import pytest

from agent_sdk.testing import reply

_INIT = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-06-18",
        "capabilities": {},
        "clientInfo": {"name": "t", "version": "1"},
    },
}
_AG_UI_BODY = {
    "threadId": "t1",
    "runId": "r1",
    "messages": [{"id": "m1", "role": "user", "content": "hello"}],
    "state": {},
    "tools": [],
    "context": [],
}


def _token(app, audience: str) -> str:
    store = app.state.oauth
    pair = store.mint_token_pair(client_id="c-aud", scope="", audience=audience)
    return pair["access_token"]


async def _call(app, surface: str, token: str) -> int:
    headers = {"Authorization": f"Bearer {token}"}
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as c:
        if surface == "mcp":
            r = await c.post(
                "/mcp",
                json=_INIT,
                headers={**headers, "Accept": "application/json, text/event-stream"},
            )
        elif surface == "a2a":
            r = await c.get("/v1/tasks", headers=headers)
        else:
            r = await c.post("/ag-ui/run", json=_AG_UI_BODY, headers=headers)
        return r.status_code


@pytest.mark.parametrize("surface", ["a2a", "ag-ui"])
async def test_mcp_resource_token_accepted_on_a2a_and_ag_ui(client, fake_model, surface):
    app = client.app
    fake_model.script(reply("ok"))
    token = _token(app, app.state.oauth.canonical_resource)
    assert app.state.oauth.canonical_resource.endswith("/mcp")
    assert await _call(app, surface, token) == 200


async def test_bare_origin_token_accepted_on_mcp(client):
    app = client.app
    token = _token(app, app.state.oauth.issuer)
    assert await _call(app, "mcp", token) == 200


@pytest.mark.parametrize("surface", ["mcp", "a2a", "ag-ui"])
async def test_audience_outside_set_rejected_everywhere(client, surface):
    app = client.app
    token = _token(app, "https://elsewhere.example/mcp")
    assert await _call(app, surface, token) == 401
