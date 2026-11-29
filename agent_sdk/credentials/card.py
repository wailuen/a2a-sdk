"""Discovery surfaces for per-call credential forwarding.

A client must learn that it MAY send the ``X-Agent-Credentials`` header and
what envelope to put in it. Two conformant channels (a2a-advisor pass):

- A2A: a non-auth ``AgentExtension`` in ``capabilities.extensions[]`` — the
  spec-sanctioned, machine-readable discovery path. NOT a ``securityScheme``:
  the vendor key is a per-tenant credential carried ON TOP of the agent's own
  bearer auth, not the thing that authenticates the agent.
- MCP: human-readable ``instructions`` on the ``initialize`` result. Callers
  of kind ``api_key`` (service keys included) and ``bootstrap`` get the full
  note: source and field names plus the ``X-Agent-Credentials`` header.
  Every other caller (``oauth`` callers such as Claude.ai connector users,
  who cannot set that header, an unbound identity, or any other kind) gets
  one fixed sentence with no header, source or field name
  (GH-286, https://github.com/wailuen/a2a-sdk/issues/286#issuecomment-7248176960).

The A2A extension always lists the fields; the MCP note lists them (and names
the header) only for ``api_key`` and ``bootstrap`` callers. Both still come from the SAME
registered-source field declarations. Only field NAMES are ever surfaced —
never values (secrets hygiene). When no source declares credentials, both
builders return ``None`` and neither surface mentions forwarding.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from ..models.a2a import AgentExtension
from .fields import CredentialField
from .forwarding import HEADER_NAME

EXTENSION_URI = "https://agent-sdk.dev/extensions/credential-forwarding/v1"

_CredFields = Mapping[str, Sequence[CredentialField]]


def credential_sources_map(credential_fields: _CredFields) -> dict[str, list[str]]:
    """``{source_name: [field_name, ...]}`` for sources that declare any
    credentials. Field names only — the resolver/store hold the values."""
    return {
        source: [f.name for f in fields]
        for source, fields in credential_fields.items()
        if fields
    }


_SHORT_NOTE = (
    "If a tool reports a configuration or authentication error, the credential "
    "is unavailable — ask the user to configure it rather than retrying."
)


def forwarding_instructions(
    credential_fields: _CredFields, *, restricted: bool
) -> str | None:
    """Human-readable ``initialize.instructions`` text, or None when no source
    declares credentials.

    Audience switch (GH-286): with ``restricted=True`` the text is one fixed
    sentence naming no source, field or header. With ``restricted=False`` it
    is the full note. ``restricted`` has no default, so every caller must
    choose; the MCP route passes
    ``restricted=False`` only for ``api_key`` (service keys included) and
    ``bootstrap`` callers.

    Phrased as AMBIENT operator context, not an action directive: Claude.ai
    injects this into MODEL context, and the model cannot set request headers.
    So it must not read as "send the header" (the model would try to relay an
    impossible action). The machine-readable envelope/encoding for a
    programmatic client lives in the AgentCard extension ``params`` instead.
    """
    sources = credential_sources_map(credential_fields)
    if not sources:
        return None
    if restricted:
        return _SHORT_NOTE
    catalogue = "; ".join(f"{name}: {', '.join(fields)}" for name, fields in sources.items())
    return (
        "This server uses vendor API credentials configured by the operator "
        f"(recognized sources and fields — {catalogue}). A calling client may "
        f"also forward them per request via the {HEADER_NAME} header; you do not "
        "set these yourself. If a tool reports a configuration or authentication "
        "error, the credential is unavailable — ask the user to configure it "
        "rather than retrying. Credential values are never logged or echoed."
    )


def credential_forwarding_extension(
    credential_fields: _CredFields,
) -> AgentExtension | None:
    """Machine-readable AgentCard extension, or None when no source declares
    credentials. ``required=False`` — a client that ignores it falls back to
    the store, which is exactly today's behavior."""
    sources = credential_sources_map(credential_fields)
    if not sources:
        return None
    return AgentExtension(
        uri=EXTENSION_URI,
        description=(
            f"Per-call vendor credentials forwarded via the {HEADER_NAME} header "
            "(base64-encoded JSON envelope). Optional; falls back to server-stored "
            "credentials when absent."
        ),
        required=False,
        params={
            "header": HEADER_NAME,
            "encoding": "base64(json)",
            "sources": sources,
            "schema": {
                "type": "object",
                "additionalProperties": {
                    "type": "object",
                    "additionalProperties": {"type": "string"},
                },
            },
        },
    )
