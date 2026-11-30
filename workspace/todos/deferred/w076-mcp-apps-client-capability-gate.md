# w076 deferred: MCP Apps client-capability gate

- Source: GH-290 (https://github.com/wailuen/a2a-sdk/issues/290)
- Status: deferred, pending a live Claude.ai `initialize` capture.
- Idea: serve `resources` and `_meta.ui` only to clients whose `initialize` declares MCP Apps support, instead of (or on top of) the AGENT_SDK_MCP_APPS operator setting.
- Why deferred: the exact capability key a real Claude.ai client sends is not known. Ruling: https://github.com/wailuen/a2a-sdk/issues/290#issuecomment-7269614792
- Revisit when: a live capture shows the client's capabilities block.
