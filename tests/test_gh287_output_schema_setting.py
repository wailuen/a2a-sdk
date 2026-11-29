"""GH-287: AGENT_SDK_MCP_OUTPUT_SCHEMA=omit leaves outputSchema out of tools/list.

Ruling: https://github.com/wailuen/a2a-sdk/issues/287#issuecomment-7248177686
"""

from __future__ import annotations

import gc
import json
from typing import Any

import httpx
import pytest
from pydantic import BaseModel, ValidationError

from agent_sdk import BaseAgentSettings, UiResource
from agent_sdk.agent.registry import ToolSet
from agent_sdk.example.agent import make_agent
from agent_sdk.testing import FakeModelClient

from .test_mcp_conformance_w9 import _mcp_init

HTML = "<!doctype html><html><body>x</body></html>"
URI = "ui://gh287/view"


# Literal tools/list of the example agent as served before GH-287 (HEAD: agent_sdk/routes/mcp.py
# without the setting). The gh287_ui tool is added by the fixture and is checked separately.
PRE_GH287_TOOLS = json.loads(
    """
[
 {
  "annotations": {
   "destructiveHint": false,
   "openWorldHint": false,
   "readOnlyHint": true
  },
  "description": "Echo the input text back, reversed and as-is.",
  "inputSchema": {
   "additionalProperties": false,
   "properties": {
    "text": {
     "description": "Text to echo back",
     "type": "string"
    }
   },
   "required": [
    "text"
   ],
   "type": "object"
  },
  "name": "echo",
  "title": "Echo"
 },
 {
  "annotations": {
   "destructiveHint": false,
   "openWorldHint": false,
   "readOnlyHint": true
  },
  "description": "Produce a demonstration KPI card with fixed sample metrics.",
  "inputSchema": {
   "additionalProperties": false,
   "properties": {
    "title": {
     "description": "Title for the KPI card",
     "type": "string"
    }
   },
   "required": [
    "title"
   ],
   "type": "object"
  },
  "name": "demo_kpis",
  "outputSchema": {
   "$defs": {
    "KpiTrend": {
     "properties": {
      "delta": {
       "anyOf": [
        {
         "type": "number"
        },
        {
         "type": "null"
        }
       ],
       "default": null
      },
      "delta_pct": {
       "anyOf": [
        {
         "type": "number"
        },
        {
         "type": "null"
        }
       ],
       "default": null
      },
      "direction": {
       "enum": [
        "up",
        "down",
        "flat"
       ],
       "type": "string"
      },
      "period": {
       "anyOf": [
        {
         "type": "string"
        },
        {
         "type": "null"
        }
       ],
       "default": null
      }
     },
     "required": [
      "direction"
     ],
     "type": "object"
    },
    "MetricItem": {
     "properties": {
      "change_pct": {
       "anyOf": [
        {
         "type": "number"
        },
        {
         "type": "null"
        }
       ],
       "default": null
      },
      "label": {
       "type": "string"
      },
      "trend": {
       "anyOf": [
        {
         "enum": [
          "up",
          "down",
          "flat"
         ],
         "type": "string"
        },
        {
         "$ref": "#/$defs/KpiTrend"
        },
        {
         "type": "null"
        }
       ],
       "default": null
      },
      "unit": {
       "anyOf": [
        {
         "type": "string"
        },
        {
         "type": "null"
        }
       ],
       "default": null
      },
      "value": {
       "anyOf": [
        {
         "type": "number"
        },
        {
         "type": "integer"
        },
        {
         "type": "string"
        }
       ]
      }
     },
     "required": [
      "label",
      "value"
     ],
     "type": "object"
    }
   },
   "properties": {
    "metadata": {
     "anyOf": [
      {
       "additionalProperties": true,
       "type": "object"
      },
      {
       "type": "null"
      }
     ],
     "default": null
    },
    "metrics": {
     "items": {
      "$ref": "#/$defs/MetricItem"
     },
     "minItems": 1,
     "type": "array"
    },
    "title": {
     "anyOf": [
      {
       "type": "string"
      },
      {
       "type": "null"
      }
     ],
     "default": null
    }
   },
   "required": [
    "metrics"
   ],
   "type": "object"
  },
  "title": "Demo Kpis"
 }
]
"""
)


class In(BaseModel):
    title: str = "T"
    opt: str | None = None


def _ui_toolset() -> ToolSet:
    ts = ToolSet()

    @ts.tool(tier=1, name="gh287_ui", ui=UiResource(uri=URI, html=HTML))
    async def gh287_ui(inp: In) -> str:
        """ui tool"""
        return "x"

    return ts


async def _run(tmp_path, **env: str) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    settings = BaseAgentSettings(DEV_MODE=True, DATA_DIR=str(tmp_path / "data"), AGENT_NAME="t", **env)
    agent = make_agent(settings, model_client=FakeModelClient([]))
    agent.toolsets = agent.toolsets + [_ui_toolset()]
    app = agent.build_app()
    try:
        async with app.router.lifespan_context(app):
            _, token = app.state.auth.api_keys.mint("test-admin", admin=True)
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://test",
                headers={"Authorization": f"Bearer {token}"},
            ) as c:
                h = await _mcp_init(c)
                r = await c.post("/mcp", json={"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}, headers=h)
                tools = r.json()["result"]["tools"]
                r = await c.post(
                    "/mcp",
                    json={
                        "jsonrpc": "2.0",
                        "id": 3,
                        "method": "tools/call",
                        "params": {"name": "demo_kpis", "arguments": {"title": "K"}},
                    },
                    headers=h,
                )
                return tools, r.json()["result"]
    finally:
        app.state.credential_store.close()
        gc.collect()


def _ser(x: Any) -> str:
    return json.dumps(x, sort_keys=True)


def test_default_is_full(tmp_path):
    assert BaseAgentSettings(DEV_MODE=True, DATA_DIR=str(tmp_path)).mcp_output_schema == "full"


async def test_default_tools_list_equals_explicit_full(tmp_path):
    unset, _ = await _run(tmp_path / "a")
    full, _ = await _run(tmp_path / "b", AGENT_SDK_MCP_OUTPUT_SCHEMA="full")
    assert _ser(unset) == _ser(full)
    assert any("outputSchema" in t for t in unset)
    assert [t for t in full if t["name"] != "gh287_ui"] == PRE_GH287_TOOLS


async def test_omit_drops_only_output_schema(tmp_path):
    full, _ = await _run(tmp_path / "a", AGENT_SDK_MCP_OUTPUT_SCHEMA="full")
    omit, _ = await _run(tmp_path / "b", AGENT_SDK_MCP_OUTPUT_SCHEMA="omit")
    assert len(full) == len(omit)
    assert not any("outputSchema" in t for t in omit)
    for f, o in zip(full, omit):
        assert _ser({k: v for k, v in f.items() if k != "outputSchema"}) == _ser(o)


async def test_tools_call_identical_in_both_modes(tmp_path):
    _, full = await _run(tmp_path / "a", AGENT_SDK_MCP_OUTPUT_SCHEMA="full")
    _, omit = await _run(tmp_path / "b", AGENT_SDK_MCP_OUTPUT_SCHEMA="omit")
    assert "structuredContent" in omit
    assert _ser(full) == _ser(omit)


def test_bad_value_fails_validation(tmp_path):
    with pytest.raises(ValidationError):
        BaseAgentSettings(DEV_MODE=True, DATA_DIR=str(tmp_path), AGENT_SDK_MCP_OUTPUT_SCHEMA="none")


async def test_omit_keeps_strict_input_schema(tmp_path):
    strict_full, _ = await _run(tmp_path / "a", AGENT_SDK_MCP_SCHEMA_MODE="strict", AGENT_SDK_MCP_OUTPUT_SCHEMA="full")
    strict_omit, _ = await _run(tmp_path / "b", AGENT_SDK_MCP_SCHEMA_MODE="strict", AGENT_SDK_MCP_OUTPUT_SCHEMA="omit")
    std_omit, _ = await _run(tmp_path / "c", AGENT_SDK_MCP_OUTPUT_SCHEMA="omit")
    assert [_ser(t["inputSchema"]) for t in strict_omit] == [_ser(t["inputSchema"]) for t in strict_full]
    assert [_ser(t["inputSchema"]) for t in strict_omit] != [_ser(t["inputSchema"]) for t in std_omit]


async def test_ui_tool_keeps_meta_under_omit(tmp_path):
    omit, _ = await _run(tmp_path, AGENT_SDK_MCP_OUTPUT_SCHEMA="omit")
    ui = next(t for t in omit if t["name"] == "gh287_ui")
    assert ui["_meta"] == {"ui": {"resourceUri": URI}, "ui/resourceUri": URI}
