"""Agent builder → FastAPI app factory (DESIGN.md §4.1).

Explicit registration, no import side effects: toolsets and sources are
collected on the ``Agent`` and resolved by ``build_app()``, where every
mis-wiring fails loudly at boot, never at call time.

``build_app()`` returns a plain FastAPI app; mounting team routes after
build is supported — but SDK auth is per-route dependencies, so team routes
are unauthenticated until they add ``Depends(agent_sdk.auth.require_identity)``.
"""

from __future__ import annotations

import asyncio
import inspect
import logging
import os
import types as _types
import typing as _typing
from asyncio import sleep as _asyncio_sleep
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from collections.abc import Mapping
from typing import Any, AsyncIterator, Callable, Literal
from urllib.parse import urlsplit

from fastapi import FastAPI
from pydantic import BaseModel, SecretStr

from .a2ui.translator import A2uiCapabilities
from .agent.bedrock import BedrockModelClient, require_bearer_auth_botocore
from .agent.loop import LOAD_SKILL_TOOL, LoopPolicies
from .agent.model_client import ModelClient
from .agent.registry import ToolRegistry, ToolSet, validate_visibility
from .agent.skills import SkillsRegistry
from .agent.ui_resource import ResolvedUi, resolve_ui
from .auth.api_keys import ApiKeyStore, BootstrapManager
from .auth.middleware import AuthRuntime
from .auth.oauth_tokens import OAuthTokenStore
from .common.cors import CorsMiddleware
from .common.limits import RateLimiter
from .common.redact import SECRET_SCAN_MIN_LEN, find_secret_field
from .config import BaseAgentSettings, parse_idp_issuer
from .credentials.fields import CredentialField
from .credentials.store import NS_BEDROCK, NS_MODEL, NS_OAUTH_IDP, CredentialStore, resolver_for_source, validate_namespace
from .credentials.crypto import derive_subkey
from .credentials.encrypted_sqlite import EncryptedSqliteStore
from .models.content_types import ContentModel, MarketBriefing, content_type_for
from .observability import configure_logging, request_id_middleware
from .observability.logging import configure_access_log_filter
from .routes.agent_card import build_agent_card, card_emits, compute_a2ui_enabled
from .sources import SourceAdapter
from .tasks.memory import InMemoryTaskStore
from .tasks.store import TaskStore

# Dev-mode only: a stable key so local data survives restarts without
# forcing MASTER_KEY ceremony. Production requires a real MASTER_KEY (§4.4).
_DEV_MASTER_KEY = "agent-sdk-dev-mode-master-key-do-not-use-in-production"

_MCP_SESSION_KEY_INFO = b"agent-sdk/mcp-session-id/v1"

_SWEEP_INTERVAL_SECONDS = 60.0

# Markers unique to the Azurite emulator shortcut (GH-129 / RT-010): a
# connection string matching any of these points at a local emulator, never
# production, so the DEV_MODE mismatch warning below would be a false alarm.
_AZURITE_MARKERS = ("UseDevelopmentStorage=true", "devstoreaccount1", "127.0.0.1:10002")

CLAUDE_CIMD_CLIENT_ID = "https://claude.ai/oauth/mcp-oauth-client-metadata"
CLAUDE_CIMD_REDIRECT_URI = "https://claude.ai/api/mcp/auth_callback"

logger = logging.getLogger(__name__)


def build_secret_values(
    settings: BaseModel,
    artifact_vars: Mapping[str, Any],
    sources: Mapping[Any, "_SourceRegistration"],
    store: CredentialStore,
    *,
    include_store: bool = True,
) -> dict[str, str]:
    """The boot secret map: ``SecretStr`` settings and artifact variables by
    name, plus (``include_store``) ``{"<namespace>/<field>": value}`` for every
    declared ``secret=True``, non-url credential field (registered sources plus
    the reserved model, IdP and Bedrock forms). Undeclared keys the store also
    holds (token caches, API-key hashes) are never scanned. Reads one ``get``
    per declared field rather than ``list_items`` per namespace, because
    ``list_items`` decrypts undeclared rows such as ``msal_token_cache``.
    Values shorter than ``SECRET_SCAN_MIN_LEN`` are skipped with a warning
    naming the field only.

    Used by the boot page/instructions check and, through ``PageSecrets``, by the
    call-time ``page_data`` scan (GH-291). Lives here, not in ``credentials/``,
    because it imports the admin field lists from ``routes/admin.py`` (an import
    cycle otherwise). The result is never handed to tools, adapters or the admin
    API (SI-4, SI-6)."""
    from .routes.admin import _BEDROCK_FIELDS, _MODEL_FIELDS, _OAUTH_IDP_FIELDS

    found: dict[str, str] = {
        name: value.get_secret_value()
        for name, value in [
            *((n, getattr(settings, n, None)) for n in type(settings).model_fields),
            *artifact_vars.items(),
        ]
        if isinstance(value, SecretStr)
    }
    if not include_store:
        return found
    declared: dict[str, list[CredentialField]] = {
        reg.adapter_cls.source_name: reg.credentials for reg in sources.values()
    }
    declared[NS_MODEL] = list(_MODEL_FIELDS)
    declared[NS_OAUTH_IDP] = list(_OAUTH_IDP_FIELDS)
    declared[NS_BEDROCK] = list(_BEDROCK_FIELDS)
    for namespace, fields in declared.items():
        wanted = {f.name for f in fields if f.secret and f.type != "url"}
        if not wanted:
            continue
        for name in sorted(wanted & set(store.list_fields(namespace))):
            value = store.get(namespace, name)
            if value is None:
                continue
            if len(value) < SECRET_SCAN_MIN_LEN:
                logger.warning(
                    "credential %s/%s is shorter than %d characters; "
                    "not checked against served pages",
                    namespace, name, SECRET_SCAN_MIN_LEN,
                )
                continue
            found[f"{namespace}/{name}"] = value
    return found


class PageSecrets:
    """Holds the secret map for the call-time ``page_data`` scan (GH-291).

    SI-4 exception, recorded: this keeps decrypted credential-store values in
    memory for the process lifetime. It is read only by the ``page_data`` scan in
    ``routes/mcp.py``, never handed to tools, adapters or the admin API, and
    filled only from declared secret fields through ``store.get``, with no new
    settings or environment read. ``repr``/``str`` show no value and nothing
    here is logged. ``rebuild`` re-reads the store; the admin credential writes
    call it so a changed or deleted secret is seen on the next call (SI-6)."""

    __slots__ = ("_build", "_values", "_failed", "_gen", "_settled_gen")

    def __init__(
        self, build: Callable[[], dict[str, str]] | None, initial: Mapping[str, str] | None = None
    ) -> None:
        self._build = build
        self._values: dict[str, str] = dict(initial or {})
        self._failed = False
        self._gen = 0
        self._settled_gen = 0

    def _settle(self, gen: int, values: dict[str, str] | None, exc: Exception | None) -> None:
        # GH-297: only the newest rebuild may change state, so a slow older one
        # can neither overwrite a newer map nor clear a newer failure.
        if gen != self._gen:
            return
        self._settled_gen = gen
        if exc is not None:
            self._failed = True
            logger.error("page secret rebuild failed error_type=%s", type(exc).__name__)
            return
        assert values is not None
        self._values = values
        self._failed = False

    def rebuild(self) -> None:
        if self._build is None:
            return
        self._gen += 1
        gen = self._gen
        try:
            values = self._build()
        except Exception as exc:
            self._settle(gen, None, exc)
        else:
            self._settle(gen, values, None)

    async def rebuild_async(self) -> None:
        """Rebuild off the event loop. Never raises: a failure marks the holder
        failed until a later rebuild succeeds (GH-297)."""
        build = self._build
        if build is None:
            return
        self._gen += 1
        gen = self._gen
        try:
            values = await asyncio.to_thread(build)
        except Exception as exc:
            self._settle(gen, None, exc)
        else:
            self._settle(gen, values, None)

    def values(self) -> Mapping[str, str]:
        return self._values

    def scan_values(self) -> Mapping[str, str] | None:
        """The map for the call-time scan, or None while a rebuild has failed or
        is still in flight (a pending rebuild counts as stale)."""
        if self._failed or self._gen != self._settled_gen:
            return None
        return self._values

    def __repr__(self) -> str:
        return f"PageSecrets(entries={len(self._values)})"

    __str__ = __repr__


class _A2AInternalErrorMiddleware:
    """Catch unhandled /v1/* exceptions inside ServerErrorMiddleware.

    ServerErrorMiddleware always re-raises after answering, so the server logs
    the full traceback and str(exc). This catches first, logs the type only
    (SI-2) and does not re-raise.
    """

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] != "http" or not str(scope.get("path", "")).startswith("/v1/"):
            await self.app(scope, receive, send)
            return
        started = False

        async def tracked_send(message: Any) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, receive, tracked_send)
        except Exception as exc:
            logger.error("a2a unhandled exception type=%s", type(exc).__name__)
            if started:
                return
            from starlette.responses import JSONResponse as _Json

            await _Json(
                status_code=500,
                content={"error": {"code": -32603, "message": "internal error"}},
            )(scope, receive, send)

_MCP_INSTRUCTIONS_MAX_CHARS = 4000


def _annotation_covers(ann: Any, members: tuple[type, ...]) -> bool:
    """GH-225: True when *ann* is a class every emits member subclasses, or a
    Union/``|`` whose non-None arms exactly cover *members* (or are each such a
    class)."""
    origin = _typing.get_origin(ann)
    if origin is None:
        if not inspect.isclass(ann):
            return False
        return all(issubclass(m, ann) for m in members)
    if origin is _typing.Union or origin is _types.UnionType:
        args = [a for a in _typing.get_args(ann) if a is not type(None)]
        if not args:
            return False
        if set(args) == set(members):
            return True
        return all(_annotation_covers(a, members) and _typing.get_origin(a) is None for a in args)
    return False


def _is_azurite_emulator_connection_string(value: str) -> bool:
    return any(marker in value for marker in _AZURITE_MARKERS)


@dataclass(slots=True)
class _SourceRegistration:
    adapter_cls: type[SourceAdapter]
    credentials: list[CredentialField] = field(default_factory=list)
    init_kwargs: dict[str, Any] = field(default_factory=dict)


class Agent:
    """Assembles settings + persona + skills + toolsets + sources into an app."""

    def __init__(
        self,
        *,
        settings: BaseAgentSettings,
        persona: str | None = None,
        artifacts_dir: Path | None = None,
        artifact_vars: dict[str, Any] | None = None,
        mcp_instructions: str | None = None,
        skills_dir: Path | None = None,
        exclude_from_catalog: list[str] | None = None,
        toolsets: list[ToolSet] | None = None,
        model_client: ModelClient | None = None,
        task_store: TaskStore | None = None,
        console_static_dir: Path | None = None,
        lifespan_extras: list[Callable[[FastAPI], Any]] | None = None,
        mcp_skills: Literal["tool", "prompts"] | None = None,
        default_tool_visibility: set[str] | frozenset[str] | None = None,
    ) -> None:
        """Assemble an agent from its parts.

        Args:
            settings: A ``BaseAgentSettings`` (or subclass) instance.
            persona: System-prompt string.  Exactly one of ``persona`` or
                ``artifacts_dir`` is required.
            artifacts_dir: Directory containing Jinja2 artifact files
                (``system.md``, …).  Mutually exclusive with ``persona``.
            artifact_vars: Extra variables rendered into artifact templates.
            mcp_instructions: Text sent to every MCP client model in
                ``initialize.instructions`` (GH-157), after the credential
                note. For ``persona=`` agents; ``artifacts_dir=`` agents use
                an ``mcp_instructions.md`` artifact instead, and setting both
                raises ``ValueError`` at build. Rendered once, stripped, max
                4000 characters. Shown to every MCP client model: put no
                secrets in it.
            skills_dir: Directory of ``SKILL.md`` files added to the system
                prompt's skill catalog.
            exclude_from_catalog: Names of skills (from ``skills_dir``) to
                omit from the advertised catalog text folded into the
                system prompt, while keeping them fully invocable —
                ``app.state.skills.load(name)`` (and the ``load_skill``
                tool) still succeeds for an excluded name; it is simply not
                listed. Validated at ``build_app()``: every name must
                correspond to a discoverable skill, else raises
                ``ValueError``.

                This is the recommended pattern for always-on/guardrail
                skills: inline the skill's content directly into
                ``persona``/``artifacts_dir`` so it is unconditionally
                present in the system prompt (never dependent on the model
                choosing to call ``load_skill``), and list that same
                skill's name here so its now-redundant catalog entry is
                suppressed rather than duplicating instructions the model
                already always sees.
            mcp_skills: Expose the ``skills_dir`` catalog to MCP clients
                (GH-205). ``None`` (default) leaves ``initialize`` and
                ``tools/list`` unchanged. ``"tool"`` lists the built-in
                ``load_skill`` tool on ``tools/list`` and serves it on
                ``tools/call``. ``"prompts"`` advertises
                ``capabilities.prompts`` and serves ``prompts/list`` and
                ``prompts/get`` (one user message holding the skill body).
                Both need ``skills_dir``. Skills in ``exclude_from_catalog``
                are never listed or fetchable over MCP. Anything else raises
                ``ValueError`` at build. When ``skills_dir`` is set,
                ``load_skill`` is a reserved tool name.
            default_tool_visibility: GH-289. ``{"model"}``, ``{"app"}`` or
                both: the MCP Apps visibility of every Tier 1 tool that sets
                none itself. A tool's own ``visibility=`` wins. ``None``
                (default) changes nothing. Validated here, fixed error text.
            toolsets: ``ToolSet`` instances whose tools are registered.
            model_client: Override the auto-configured ``ModelClient``
                (useful in tests and for non-Bedrock backends).
            task_store: Override the default ``InMemoryTaskStore``.
            console_static_dir: Agent-provided static assets that shadow the
                built-in console files (DESIGN.md §10.3).
            lifespan_extras: Additional ASGI lifespan context managers run
                inside the app's lifespan, after source adapters are
                initialised and before the sweeper task.  Each callable
                receives the ``FastAPI`` app and must return an async context
                manager (i.e. be decorated with ``@asynccontextmanager``).

                This is the **blessed pattern** for background tasks and
                long-lived resources that need ``app.state`` access at
                startup.  The SDK itself uses it for
                ``contrib.commitments.commitments_lifespan`` and
                ``contrib.webhooks.webhooks_renewal_lifespan``.

                Minimal example — a periodic heartbeat task::

                    from contextlib import asynccontextmanager
                    import asyncio
                    from fastapi import FastAPI

                    # Capture asyncio.sleep at import time so test patches
                    # of asyncio.sleep don't affect the background task.
                    _sleep = asyncio.sleep

                    @asynccontextmanager
                    async def heartbeat_lifespan(app: FastAPI):
                        async def _beat():
                            while True:
                                await _sleep(60)
                                print("alive")
                        task = asyncio.create_task(_beat())
                        try:
                            yield
                        finally:
                            task.cancel()

                    agent = Agent(
                        ...,
                        lifespan_extras=[heartbeat_lifespan],
                    )

                Use ``from agent_sdk.contrib import Scheduler`` for
                background jobs; see ``agent_sdk/contrib/scheduler.py``
                for usage.  Note: ``agent_sdk.scheduler`` is a stub that
                raises ``ImportError`` on import; use
                ``from agent_sdk.contrib import Scheduler`` instead.
        """
        if persona is None and artifacts_dir is None:
            raise ValueError("Agent requires either persona= or artifacts_dir=")
        if persona is not None and artifacts_dir is not None:
            raise ValueError(
                "Agent requires exactly one of persona= or artifacts_dir=, not both"
            )
        if persona is not None and not persona.strip():
            raise ValueError("Agent persona= must not be empty or whitespace-only")
        self.settings = settings
        self.persona = persona
        self.artifacts_dir = artifacts_dir
        self.artifact_vars = artifact_vars or {}
        self.mcp_instructions = mcp_instructions
        self.skills_dir = skills_dir
        self.mcp_skills = mcp_skills
        self.default_tool_visibility = (
            None
            if default_tool_visibility is None
            else validate_visibility(default_tool_visibility)
        )
        self.exclude_from_catalog = list(exclude_from_catalog or [])
        self.toolsets = list(toolsets or [])
        self._model_client = model_client
        self._task_store = task_store
        self.console_static_dir = console_static_dir
        self._lifespan_extras = list(lifespan_extras or [])
        self._sources: dict[type[SourceAdapter], _SourceRegistration] = {}
        self._sync_reply: Callable[[Any], str | None] | None = None

    def set_sync_reply(self, fn: Callable[[Any], str | None]) -> None:
        """Register a hook called before task creation in message/send.

        The hook receives the incoming Message object and returns a plain-text
        reply string or None. If a non-empty string is returned the route skips
        task creation and returns a bare Message immediately (A2A v0.3.0 §2
        quick-response pattern). If None is returned (or no hook is registered)
        the normal Task path is taken.
        """
        self._sync_reply = fn

    def register_source(
        self,
        adapter_cls: type[SourceAdapter],
        *,
        credentials: list[CredentialField] | None = None,
        init_kwargs: dict[str, Any] | None = None,
    ) -> None:
        """Once per class; ``source_name`` is read from the adapter class."""
        if adapter_cls in self._sources:
            raise ValueError(f"{adapter_cls.__name__} is already registered")
        if not adapter_cls.source_name:
            raise ValueError(f"{adapter_cls.__name__} must declare source_name")
        validate_namespace(adapter_cls.source_name)
        for reg in self._sources.values():
            if reg.adapter_cls.source_name == adapter_cls.source_name:
                raise ValueError(
                    f"duplicate source_name {adapter_cls.source_name!r} "
                    f"({reg.adapter_cls.__name__} vs {adapter_cls.__name__})"
                )
        self._sources[adapter_cls] = _SourceRegistration(
            adapter_cls=adapter_cls,
            credentials=list(credentials or []),
            init_kwargs=dict(init_kwargs or {}),
        )

    # ── build ──

    def _validate_emits(
        self,
        registry: ToolRegistry,
        allowed_components: list[str] | None = None,
    ) -> None:
        for entry in registry.all():
            emits = entry.decl.emits
            members = entry.decl.emits_types
            if not members:
                continue
            is_tuple = isinstance(emits, tuple)
            for member in members:
                if is_tuple and issubclass(member, MarketBriefing):
                    raise ValueError(
                        f"tool {entry.name!r}: MarketBriefing cannot be a member of "
                        "an emits tuple (its wire is a bare markdown string)"
                    )
                if issubclass(member, ContentModel):
                    if content_type_for(member.data_type) is not member:
                        raise ValueError(
                            f"tool {entry.name!r} emits {member.__name__}, which is not a "
                            "registered Profile/domain content type "
                            "(register_content_type it first)"
                        )
                    # SC-D2: check against allowed_components allowlist when set.
                    if allowed_components is not None and member.component not in allowed_components:
                        raise ValueError(
                            f"tool {entry.name!r} emits {member.__name__!r} (component "
                            f"{member.component!r}), which is not in the agent's "
                            f"a2ui_allowed_components list {allowed_components!r}"
                        )
                elif not (isinstance(member, type) and issubclass(member, BaseModel)):
                    raise ValueError(
                        f"tool {entry.name!r}: emits must be a ContentModel or pydantic "
                        "BaseModel subclass"
                    )
            if is_tuple:
                entry.output_schema()  # GH-225: surfaces a $defs collision at boot
            # ── SC-F1: enforce return annotation matches emits ────────────────
            # Resolve string annotations (from __future__ import annotations) using
            # inspect.get_annotations with eval=True so we get real types.
            fn = entry.decl.fn
            _annotation_resolved = True
            try:
                resolved = inspect.get_annotations(fn, eval_str=True)
            except Exception:
                resolved = getattr(fn, "__annotations__", {})
                _annotation_resolved = False
            ret = resolved.get("return")
            # Accept: no annotation (None), typing.Any, exact emits type, or a
            # superclass of emits.  Reject any other concrete type.
            #
            # RT-002: inspect.get_annotations collapses `-> None` and a missing
            # return annotation to the same Python None.  Check __annotations__
            # to distinguish: only skip when the key is genuinely absent.
            if ret is None:
                raw = getattr(fn, "__annotations__", {})
                if "return" not in raw:
                    continue  # unannotated — permitted
                # explicit `-> None` with a non-None emits is a clear mismatch;
                # fall through to the ValueError below
            # SI-4: if the annotation could not be eval'd (e.g. NameError for a
            # type imported only inside a fixture/closure), ret may be a raw
            # string.  We cannot validate it — log a warning and skip rather
            # than raising a false-positive ValueError that aborts build_app().
            if isinstance(ret, str):
                if _annotation_resolved:
                    logger.warning(
                        "_validate_emits: annotation for %r resolved to string %r"
                        " — skipping SC-F1 check",
                        fn.__name__,
                        ret,
                    )
                else:
                    logger.warning(
                        "_validate_emits: could not resolve annotation %r for %r"
                        " — skipping SC-F1 check",
                        ret,
                        fn.__name__,
                    )
                continue
            if ret is _typing.Any:
                continue  # -> Any — permitted
            if _annotation_covers(ret, members):
                continue  # superclass of every member, or Union covering them
            # Guard against generic non-Union origins (e.g. list[T], tuple[T],
            # set[T]) — SC-F1 false-positive fix (RT-SC-F1-LIST).
            #
            # GH-91: async-generator return annotations: the honest annotation
            # is AsyncIterator[T] or AsyncGenerator[T, None]; the yield type is
            # the first argument and follows the same rule as a coroutine's
            # return annotation.
            import collections.abc as _abc
            _origin = getattr(ret, "__origin__", None)
            if entry.decl.is_generator and _origin in (
                _abc.AsyncIterator,
                _abc.AsyncGenerator,
            ):
                _gen_args = _typing.get_args(ret)
                yield_type = _gen_args[0] if _gen_args else None
                if yield_type is None or yield_type is _typing.Any:
                    continue  # unannotated yield type or Any — permitted
                if _annotation_covers(yield_type, members):
                    continue
                raise ValueError(
                    f"tool {fn.__name__!r} async-generator return annotation {ret!r} "
                    f"yields {yield_type!r} but emits={emits!r} — "
                    f"the yield type must be a superclass of (or equal to) emits, "
                    f"or a Union covering every emits member"
                )
            raise ValueError(
                f"tool {fn.__name__!r} return annotation {ret!r} does not match "
                f"emits={emits!r}"
            )

    def _build_model_client(self, credential_store: CredentialStore) -> ModelClient:
        if self._model_client is not None:
            return self._model_client
        s = self.settings
        # OpenAI / Azure OpenAI backend: non-secret vars in .env; API key from store.
        if s.openai_model or s.azure_openai_endpoint:
            try:
                import openai as _openai_pkg  # noqa: F401
            except ModuleNotFoundError:
                raise ImportError(
                    "openai package is required for the OpenAI/Azure OpenAI backend — "
                    "install it with: pip install 'agent-sdk[openai]'"
                ) from None
            from .agent.openai_client import OpenAIModelClient

            api_key = (
                credential_store.get(NS_MODEL, "openai_api_key")
                or credential_store.get(NS_MODEL, "azure_openai_api_key")
            )
            return OpenAIModelClient(
                model=s.openai_model or "",
                api_key=api_key,  # None when not yet seeded — fails at first LLM call
                base_url=s.openai_base_url,
                azure_endpoint=s.azure_openai_endpoint,
                azure_api_version=s.azure_api_version,
                azure_deployment=s.azure_openai_deployment,
                reasoning_effort=s.openai_reasoning_effort,
                max_completion_tokens=s.openai_max_completion_tokens,
                max_retries=s.openai_max_retries,
                timeout=s.openai_timeout,
            )
        # Default: Bedrock (IAM — no API key)
        if not s.bedrock_model_arn:
            raise ValueError(
                "No model backend configured. Set BEDROCK_MODEL_ARN for Bedrock (IAM), "
                "or OPENAI_MODEL / AZURE_OPENAI_ENDPOINT for OpenAI "
                "(then seed the API key once via /admin → Model Backend)."
            )
        bearer_token = credential_store.get(NS_BEDROCK, "bearer_token")
        if bearer_token:
            # LRN-104 Layer 2: fail fast at startup with the upgrade
            # instruction rather than a generic 502 on the first real
            # converse() call (RT-004) — mirrors the `import openai` probe
            # above.
            require_bearer_auth_botocore()
        return BedrockModelClient(
            region=s.bedrock_region,
            model_arn=s.bedrock_model_arn,
            bearer_token=bearer_token,
            aws_access_key_id=credential_store.get(NS_BEDROCK, "aws_access_key_id"),
            aws_secret_access_key=credential_store.get(NS_BEDROCK, "aws_secret_access_key"),
            aws_session_token=credential_store.get(NS_BEDROCK, "aws_session_token"),
        )

    def _resolve_master_key(self) -> str:
        master = self.settings.master_key
        return master.get_secret_value() if master else _DEV_MASTER_KEY

    def _build_credential_store(self) -> CredentialStore:
        master_key = self._resolve_master_key()
        if self.settings.azure_storage_connection_string is not None:
            from .credentials.azure_table import AzureTableCredentialStore

            conn_str = self.settings.azure_storage_connection_string.get_secret_value()
            if self.settings.dev_mode and not _is_azurite_emulator_connection_string(conn_str):
                logger.warning(
                    "Credential store: AZURE_STORAGE_CONNECTION_STRING is set with "
                    "DEV_MODE=true. If this connection string points at a production "
                    "Azure Storage account, local/test runs will write real "
                    "credentials into it. For local development, use Azurite instead: "
                    "set AZURE_STORAGE_CONNECTION_STRING=UseDevelopmentStorage=true "
                    "and start Azurite (`azurite --silent --location /tmp/azurite`)."
                )
            return AzureTableCredentialStore(
                master_key,
                connection_string=conn_str,
                prefix=self.settings.azure_storage_table_prefix,
            )
        if self.settings.azure_storage_account_name is not None:
            from .credentials.azure_table import AzureTableCredentialStore

            if self.settings.dev_mode:
                logger.warning(
                    "Credential store: AZURE_STORAGE_ACCOUNT_NAME is set but "
                    "AZURE_STORAGE_CONNECTION_STRING is absent. In dev, this requires "
                    "`az login` (DefaultAzureCredential). Use Azurite instead: "
                    "set AZURE_STORAGE_CONNECTION_STRING=UseDevelopmentStorage=true "
                    "and start Azurite (`azurite --silent --location /tmp/azurite`)."
                )
            return AzureTableCredentialStore(
                master_key,
                account_name=self.settings.azure_storage_account_name,
                prefix=self.settings.azure_storage_table_prefix,
            )
        if not self.settings.dev_mode:
            logger.warning(
                "Credential store: falling back to local SQLite (%s/credentials.db). "
                "Set AZURE_STORAGE_CONNECTION_STRING (or AZURE_STORAGE_ACCOUNT_NAME) "
                "to use Azure Table Storage as the primary store. "
                "Run `python3 -m agent_sdk migrate-store` to lift existing credentials.",
                self.settings.data_dir,
            )
        db_path = Path(self.settings.data_dir) / "credentials.db"
        db_path.parent.mkdir(parents=True, exist_ok=True)
        return EncryptedSqliteStore(db_path, master_key)

    def _check_agent_name(self) -> None:
        name = self.settings.agent_name
        if not self.settings.is_placeholder_name:
            return
        is_blank = not name.strip()
        if is_blank:
            dev_msg = (
                "AGENT_NAME is empty or whitespace — set AGENT_NAME in the "
                "environment to a meaningful identifier before deploying"
            )
            exc_msg = (
                "AGENT_NAME is empty or whitespace. "
                "Set AGENT_NAME in the environment before running in production."
            )
        else:
            dev_msg = (
                "AGENT_NAME is unset or set to the reserved placeholder %r — set "
                "AGENT_NAME in the environment to a meaningful identifier before "
                "deploying (note: 'agent' is a reserved placeholder name; choose "
                "any other name)"
            )
            exc_msg = (
                f"AGENT_NAME is unset or set to the reserved placeholder {name!r}. "
                "Set AGENT_NAME in the environment before running in production. "
                "Note: 'agent' is a reserved placeholder name; choose any other name."
            )
        if self.settings.dev_mode:
            if is_blank:
                logger.warning(dev_msg)
            else:
                logger.warning(dev_msg, name)
        else:
            raise ValueError(exc_msg)

    def _validate_idp_settings(self) -> None:
        settings = self.settings
        if settings.oauth_idp == "none":
            if settings.oauth_idp_disable_api_keys:
                raise ValueError(
                    "AGENT_SDK_OAUTH_IDP_DISABLE_API_KEYS requires AGENT_SDK_OAUTH_IDP=oidc."
                )
            if settings.oauth_idp_allow_all_issuer_users:
                raise ValueError(
                    "AGENT_SDK_OAUTH_IDP_ALLOW_ALL_ISSUER_USERS requires AGENT_SDK_OAUTH_IDP=oidc."
                )
            return
        if not settings.oauth_idp_issuer:
            raise ValueError("AGENT_SDK_OAUTH_IDP=oidc requires AGENT_SDK_OAUTH_IDP_ISSUER.")
        if not settings.oauth_idp_client_id:
            raise ValueError("AGENT_SDK_OAUTH_IDP=oidc requires AGENT_SDK_OAUTH_IDP_CLIENT_ID.")
        parse_idp_issuer(settings.oauth_idp_issuer)
        if settings.oauth_idp_allow_all_issuer_users:
            logger.warning(
                "AGENT_SDK_OAUTH_IDP_ALLOW_ALL_ISSUER_USERS is set: every account at the "
                "configured issuer is admitted to sign in and approve consent."
            )
        elif not settings.oauth_idp_required_role and not settings.oauth_idp_required_group:
            raise ValueError(
                "AGENT_SDK_OAUTH_IDP=oidc without a role or group check lets every account "
                "the issuer signs in (for Entra, every member and guest unless the tenant "
                "admin requires assignment). Set AGENT_SDK_OAUTH_IDP_REQUIRED_ROLE or "
                "AGENT_SDK_OAUTH_IDP_REQUIRED_GROUP, or set "
                "AGENT_SDK_OAUTH_IDP_ALLOW_ALL_ISSUER_USERS=true to admit every account."
            )
        if settings.oauth_one_time_consent:
            raise ValueError(
                "AGENT_SDK_OAUTH_ONE_TIME_CONSENT cannot be combined with AGENT_SDK_OAUTH_IDP=oidc "
                "— IdP sign-in replaces admin-key consent. Unset one of them."
            )
        try:
            import jwt  # noqa: F401
        except ImportError:
            raise ValueError(
                "AGENT_SDK_OAUTH_IDP=oidc requires PyJWT: install agent-sdk[oidc]."
            ) from None
        if "AGENT_SDK_OAUTH_IDP_SURFACES" in os.environ:
            logger.warning(
                "AGENT_SDK_OAUTH_IDP_SURFACES is unsupported and ignored: IdP sign-in "
                "applies to every authorize flow."
            )

    def _validate_assertion_settings(self) -> None:
        settings = self.settings
        if not settings.oauth_assertion_issuers:
            if settings.oauth_assertion_bypass_idp_required_claims:
                raise ValueError(
                    "AGENT_SDK_OAUTH_ASSERTION_BYPASS_IDP_REQUIRED_CLAIMS is valid only "
                    "with AGENT_SDK_OAUTH_ASSERTION_ISSUERS."
                )
            return
        for issuer in settings.oauth_assertion_issuers:
            parse_idp_issuer(issuer, "AGENT_SDK_OAUTH_ASSERTION_ISSUERS")
        if not any(d.strip() for d in settings.oauth_assertion_client_ids):
            raise ValueError("AGENT_SDK_OAUTH_ASSERTION_CLIENT_IDS must not be empty.")
        if settings.oauth_idp != "oidc":
            # GH-294 ruling 7313399763: the shared Claude client id gets no code
            # without IdP sign-in; say so at boot instead of at first connect.
            logger.warning(
                "AGENT_SDK_OAUTH_ASSERTION_ISSUERS is set and AGENT_SDK_OAUTH_IDP is not oidc: "
                "/oauth/authorize refuses the Claude client id (unauthorized_client). "
                "Claude.ai auto-connect still works; its browser sign-in needs AGENT_SDK_OAUTH_IDP=oidc."
            )
        bypass_required_claims = settings.oauth_idp == "oidc" and bool(
            settings.oauth_idp_required_role or settings.oauth_idp_required_group
        )
        if bypass_required_claims:
            if not settings.oauth_assertion_bypass_idp_required_claims:
                raise ValueError(
                    "AGENT_SDK_OAUTH_ASSERTION_ISSUERS is set together with "
                    "AGENT_SDK_OAUTH_IDP_REQUIRED_ROLE or AGENT_SDK_OAUTH_IDP_REQUIRED_GROUP, "
                    "but assertion users are not checked against the required role or group. "
                    "Set AGENT_SDK_OAUTH_ASSERTION_BYPASS_IDP_REQUIRED_CLAIMS=true to accept "
                    "that, remove the required role and group, or unset "
                    "AGENT_SDK_OAUTH_ASSERTION_ISSUERS."
                )
        if settings.oauth_assertion_allow_all_email_domains:
            logger.warning(
                "AGENT_SDK_OAUTH_ASSERTION_ALLOW_ALL_EMAIL_DOMAINS is set: any account "
                "at a configured assertion issuer is admitted regardless of email domain."
            )
        elif not any(d.strip() for d in settings.oauth_assertion_email_domains):
            raise ValueError(
                "AGENT_SDK_OAUTH_ASSERTION_ISSUERS requires AGENT_SDK_OAUTH_ASSERTION_EMAIL_DOMAINS, "
                "or AGENT_SDK_OAUTH_ASSERTION_ALLOW_ALL_EMAIL_DOMAINS=true to admit every account."
            )
        from .auth.oidc import _import_jwt

        try:
            _import_jwt()
        except ImportError:
            raise ValueError(
                "AGENT_SDK_OAUTH_ASSERTION_ISSUERS requires PyJWT: install agent-sdk[oauth-assertion]."
            ) from None
        if bypass_required_claims:
            # Logged last so a later boot refusal never follows a claim that users are admitted.
            logger.warning(
                "AGENT_SDK_OAUTH_ASSERTION_BYPASS_IDP_REQUIRED_CLAIMS is set: assertion-grant "
                "users are admitted without the required role/group check."
            )

    def _warn_single_replica_required(self) -> None:
        s = self.settings
        shared = (
            s.azure_storage_connection_string is not None
            or s.azure_storage_account_name is not None
        )
        if shared:
            logger.warning(
                "A shared (Azure Table) store is configured. The OAuth server is "
                "always mounted and its state (IdP flows, consent tickets, auth codes, "
                "access tokens) and MCP sessions are per-process: serving /mcp or OAuth "
                "connectors requires exactly one replica (single replica required, "
                "GH-162; see docs/deployment.md)."
            )

    def _warn_idp_secret_missing(self, credential_store: CredentialStore) -> None:
        if self.settings.oauth_idp == "none":
            return
        if credential_store.get(NS_OAUTH_IDP, "client_secret") is None:
            logger.warning(
                "AGENT_SDK_OAUTH_IDP=oidc but no client_secret is stored; set it in "
                "/admin -> Credentials. Sign-in is unavailable until it exists."
            )

    def build_app(self) -> FastAPI:
        # A boot error after the credential store opens must not leave its
        # handle open. Close is best-effort and logs nothing about the store
        # (no path, no key material; SI-2, SI-6).
        opened: list[CredentialStore] = []
        try:
            return self._build_app(opened)
        except BaseException:
            for store in opened:
                try:
                    store.close()
                except Exception:
                    logger.warning("credential_store.close failed during failed boot")
            raise

    def _build_app(self, opened: list[CredentialStore]) -> FastAPI:
        settings = self.settings
        base_url = settings.resolved_base_url

        configure_logging()
        configure_access_log_filter()
        self._check_agent_name()

        registry = ToolRegistry(
            self.toolsets, dict(self._sources), self.default_tool_visibility
        )
        allowed_components = settings.a2ui_allowed_components
        self._validate_emits(registry, allowed_components=allowed_components)

        if not settings.agent_description.strip():
            logger.warning(
                "AGENT_DESCRIPTION is blank — the agent card falls back to the display name. "
                "Set AGENT_DESCRIPTION to say what this agent does.",
            )

        for entry in registry.all():
            if not entry.decl.tags:
                logger.warning(
                    "Skill '%s' has empty tags — it will not be discoverable by tag in A2A catalogs.",
                    entry.name,
                )

        self._warn_single_replica_required()
        self._validate_idp_settings()
        self._validate_assertion_settings()
        # GH-236 (SI-2): fixed-text boot checks run before any credential store opens.
        if self.mcp_skills not in (None, "tool", "prompts"):
            raise ValueError("mcp_skills must be None, 'tool' or 'prompts'")
        if self.mcp_skills is not None and self.skills_dir is None:
            raise ValueError(f"mcp_skills={self.mcp_skills!r} requires skills_dir")
        if self.skills_dir is not None and LOAD_SKILL_TOOL in registry.entries:
            raise ValueError(
                "'load_skill' is a reserved tool name when skills_dir is set"
            )
        skills = SkillsRegistry(self.skills_dir)
        if self.exclude_from_catalog:
            unknown = [n for n in self.exclude_from_catalog if n not in skills.skills]
            if unknown:
                raise ValueError(
                    "exclude_from_catalog references skill(s) not found in "
                    f"skills_dir: {', '.join(unknown)}"
                )
        credential_store = self._build_credential_store()
        opened.append(credential_store)
        self._warn_idp_secret_missing(credential_store)
        api_keys = ApiKeyStore(credential_store)
        bootstrap = BootstrapManager(api_keys)
        idp_on = settings.oauth_idp == "oidc"
        assertion_on = bool(settings.oauth_assertion_issuers)
        assertion_client_ids = frozenset(
            c.strip() for c in settings.oauth_assertion_client_ids if c.strip()
        )
        static_clients = (
            {
                CLAUDE_CIMD_CLIENT_ID: {
                    "client_id": CLAUDE_CIMD_CLIENT_ID,
                    "client_name": "Claude",
                    "redirect_uris": [CLAUDE_CIMD_REDIRECT_URI],
                    "token_endpoint_auth_method": "none",
                    "consented": False,
                }
            }
            if assertion_on and CLAUDE_CIMD_CLIENT_ID in assertion_client_ids
            else None
        )
        oauth_store = OAuthTokenStore(
            credential_store,
            issuer=base_url,
            canonical_resource=f"{base_url}/mcp",
            session_ttl_seconds=settings.oauth_idp_session_hours * 3600 if idp_on else None,
            require_user=idp_on,
            refresh_reuse_window_seconds=settings.oauth_refresh_reuse_window_seconds,
            access_ttl_seconds=settings.oauth_access_ttl_seconds,
            static_clients=static_clients,
        )
        auth = AuthRuntime(
            api_keys=api_keys,
            bootstrap=bootstrap,
            oauth=oauth_store,
            trusted_proxies=list(settings.trusted_proxies),
            prm_url=f"{base_url}/.well-known/oauth-protected-resource/mcp",
            bare_prm_url=f"{base_url}/.well-known/oauth-protected-resource",
            oauth_one_time_consent=settings.oauth_one_time_consent,
            idp_disable_api_keys=settings.oauth_idp_disable_api_keys,
            identity_limiter=RateLimiter(settings.rate_limit_per_minute),
            unauth_limiter=RateLimiter(settings.unauth_rate_limit_per_minute),
            bearer_limiter=RateLimiter(settings.unauth_rate_limit_per_minute),
        )

        task_store = self._task_store or InMemoryTaskStore(
            task_ttl=settings.task_ttl_seconds,
            interrupt_ttl=settings.interrupt_ttl_seconds,
            max_interrupted=settings.max_interrupted_tasks,
        )
        model_client = self._build_model_client(credential_store)
        policies = LoopPolicies(
            max_turns=settings.max_turns,
            deadline_seconds=float(settings.task_deadline_seconds),
            token_budget=settings.task_token_budget,
            max_output_tokens=settings.max_output_tokens,
            final_summary=settings.final_summary,
            final_summary_max_tokens=settings.final_summary_max_tokens,
        )

        if self.artifacts_dir is not None:
            from .agent.artifacts import ArtifactLoader
            loader = ArtifactLoader(self.artifacts_dir)
            render_vars = {
                "agent_name": settings.agent_name,
                "agent_version": settings.agent_version,
                **self.artifact_vars,
            }
            persona_str = loader.render("system", **render_vars)
            if "mcp_instructions" in loader.names:
                if self.mcp_instructions is not None:
                    raise ValueError(
                        "mcp_instructions= and an mcp_instructions artifact "
                        "are both set; use only one"
                    )
                mcp_instructions = loader.render("mcp_instructions", **render_vars)
            else:
                mcp_instructions = self.mcp_instructions or ""
        else:
            persona_str = self.persona  # type: ignore[assignment]
            mcp_instructions = self.mcp_instructions or ""
        mcp_instructions = mcp_instructions.strip()
        has_ui_tool = any(e.decl.ui is not None for e in registry.tier1())
        sources_snapshot = dict(self._sources)
        artifact_vars = dict(self.artifact_vars)

        def _build_secret_values(include_store: bool = True) -> dict[str, str]:
            return build_secret_values(
                settings, artifact_vars, sources_snapshot, credential_store,
                include_store=include_store,
            )

        secret_values = _build_secret_values(bool(mcp_instructions or has_ui_tool))
        leaked = find_secret_field(mcp_instructions, secret_values)
        if leaked is not None:
            raise ValueError(
                f"mcp_instructions contains the value of secret field {leaked!r}; "
                "remove it (the text is shown to every MCP client)"
            )
        ui_resources: dict[str, ResolvedUi] = {}
        for ui_entry in registry.tier1():
            ui_decl = ui_entry.decl.ui
            if ui_decl is None:
                continue
            ui_resources[ui_decl.uri] = resolve_ui(
                ui_entry.name,
                ui_entry.title,
                ui_entry.decl.mcp_description or ui_entry.description,
                ui_decl,
                secret_values,
            )
            if settings.mcp_apps == "on":
                logger.info("mcp ui resource registered uri=%s", ui_decl.uri)
        for vis_entry in registry.tier1():
            if vis_entry.app_only and not has_ui_tool:
                raise ValueError(
                    f"tool {vis_entry.name!r} is app-only but no Tier 1 tool "
                    "declares ui=; no page can call it"
                )
            if vis_entry.decl.ui is not None and vis_entry.app_only:
                logger.warning(
                    "tool %s declares ui= and is app-only; the model cannot "
                    "open its page",
                    vis_entry.name,
                )
        checked_texts = (
            mcp_instructions,
            *(res.html_text for res in ui_resources.values()),
        )
        if settings.mcp_apps == "off":
            if ui_resources:
                logger.info(
                    "mcp apps pages are disabled (AGENT_SDK_MCP_APPS=off) uris=%s",
                    sorted(ui_resources),
                )
            ui_resources = {}
        page_scan = has_ui_tool and settings.mcp_apps == "on"
        page_secrets = PageSecrets(
            _build_secret_values if page_scan else None,
            secret_values if page_scan else None,
        )
        del secret_values
        if len(mcp_instructions) > _MCP_INSTRUCTIONS_MAX_CHARS:
            raise ValueError(
                f"mcp_instructions is {len(mcp_instructions)} characters; "
                f"the limit is {_MCP_INSTRUCTIONS_MAX_CHARS}"
            )

        system_prompt = persona_str.strip()
        catalog = skills.catalog_text(exclude=self.exclude_from_catalog)
        if catalog:
            system_prompt = f"{system_prompt}\n\n{catalog}"

        from .a2ui.catalog import get_system_prompt_section

        a2ui_section = get_system_prompt_section(allowed_components)
        if a2ui_section:
            system_prompt = system_prompt + "\n\n" + a2ui_section

        sources = dict(self._sources)
        lifespan_extras = list(self._lifespan_extras)

        @asynccontextmanager
        async def lifespan(app: FastAPI) -> AsyncIterator[None]:
            bootstrap.arm_if_needed()
            adapters: dict[type[SourceAdapter], SourceAdapter] = {}
            for cls, reg in sources.items():
                resolver = resolver_for_source(credential_store, cls.source_name)
                adapter = cls(settings, resolver, **reg.init_kwargs)
                adapter._bind_credential_store(credential_store)
                adapters[cls] = adapter
            app.state.adapters = adapters

            async def _sweeper() -> None:
                while True:
                    await _asyncio_sleep(_SWEEP_INTERVAL_SECONDS)
                    task_store.sweep()

            sweep_task = asyncio.create_task(_sweeper())
            try:
                async with AsyncExitStack() as stack:
                    for extra in lifespan_extras:
                        await stack.enter_async_context(extra(app))
                    yield
            finally:
                sweep_task.cancel()
                try:
                    await sweep_task
                except asyncio.CancelledError:
                    pass
                # Cancel all live workers, close resume channels, and
                # sentinel-close SSE subscriber queues before adapters are
                # torn down (DESIGN.md §5.2 shutdown contract).
                task_store.close_all()
                for adapter in adapters.values():
                    try:
                        await adapter.aclose()
                    except Exception:
                        logger.warning("adapter.aclose failed", exc_info=True)
                shutdown = getattr(model_client, "shutdown", None)
                if callable(shutdown):
                    try:
                        shutdown()
                    except Exception:
                        logger.warning("model_client.shutdown failed", exc_info=True)
                try:
                    credential_store.close()
                except Exception:
                    logger.warning("credential_store.close failed", exc_info=True)

        app_title = settings.display_name
        app = FastAPI(
            title=app_title,
            version=settings.agent_version,
            lifespan=lifespan,
            docs_url="/docs" if settings.dev_mode else None,
            redoc_url="/redoc" if settings.dev_mode else None,
            openapi_url="/openapi.json" if settings.dev_mode else None,
        )
        app.middleware("http")(request_id_middleware)
        # RTGA-007: strip trailing slashes so the defense-in-depth origin guards
        # in MCP routes match the same normalized form that CorsMiddleware stores
        # internally.  Without this, CORS_ORIGINS=['https://app.example.com/']
        # would pass the middleware check but 403 the MCP route guards.
        # GH-119: also union in the deployment's own resolved_base_url so the
        # bundled console's same-origin requests aren't blocked by guard_origin()
        # on a non-claude.ai deployment that never explicitly listed itself in
        # CORS_ORIGINS. RT-001: browser Origin headers are always path-less
        # (scheme://host[:port], RFC 6454) — a path-prefixed PUBLIC_URL (e.g. a
        # reverse-proxy deployment at https://gw.example.com/agents/x) must
        # therefore union only its origin component, never the full URL with
        # its path, or the allow-list entry can never equal the real Origin.
        _own_url = urlsplit(settings.resolved_base_url)
        _cors_origins = {o.rstrip("/") for o in settings.cors_origins} | {"https://claude.ai"}
        # RT-003: only union the deployment's own origin when BOTH components are
        # present. A scheme-less DEV_MODE PUBLIC_URL (e.g. 'localhost:8080') makes
        # urlsplit yield scheme='localhost', netloc='' — f"{scheme}://{netloc}"
        # would then pollute the allow-list with a nonsense 'localhost://' entry
        # (empty PUBLIC_URL similarly yields '://'). A malformed base URL should
        # contribute nothing rather than a garbage origin.
        if _own_url.scheme and _own_url.netloc:
            _cors_origins = _cors_origins | {f"{_own_url.scheme}://{_own_url.netloc}"}
        app.add_middleware(_A2AInternalErrorMiddleware)
        app.add_middleware(CorsMiddleware, origins=_cors_origins)
        app.state.cors_origins = _cors_origins

        # A2A surface (/v1/*) speaks the spec error envelope, including for
        # auth failures. FastAPI's default emits {"detail": ...}; translate
        # all HTTP errors there to {"error": {code, message}} per A2A §5.1.
        # The HTTP status is authoritative; -32000 is the JSON-RPC
        # implementation-defined server-error slot, never colliding with
        # A2A's -3200x codes. Non-/v1/ paths fall through to FastAPI default.
        from fastapi.exception_handlers import (
            http_exception_handler,
            request_validation_exception_handler,
        )
        from fastapi.exceptions import RequestValidationError as _RequestValidationError
        from fastapi.responses import JSONResponse as _JSONResponse
        from starlette.exceptions import HTTPException as _StarletteHTTPException

        # 404 → -32601 (Method not found): application routes explicitly call
        # a2a_error(A2A_TASK_NOT_FOUND) when a task is missing, so a bare 404
        # HTTPException here is always an unknown-route dispatch miss, never a
        # task lookup miss. -32601 is the standard JSON-RPC code for exactly
        # that and is already used identically for MCP method-dispatch misses
        # (the `_METHOD_NOT_FOUND` fallback in routes/mcp.py `_dispatch`).
        # This supersedes the w021/RT-003 ruling
        # (2026-06-19), which left 404 unmapped so it fell through to the
        # generic -32603 default without considering -32601.
        # 405 → -32004 (UnsupportedOperation): "method not allowed" is
        # semantically an unsupported operation on that resource. The forward
        # A2A_HTTP_STATUS maps -32004 → 501 for capability-absent cases; the
        # asymmetry is intentional (HTTP method mismatch ≠ missing capability).
        # 429 → -32000: every /v1/* rate/admission rejection (the identity
        # rate limiter in auth/middleware.py, and RT-002's A2A stream
        # admission cap in routes/a2a.py) raises a bare
        # HTTPException(429, ...) and relies on this envelope, same as
        # 401/403 — "implementation-defined server error" fits a transport-
        # level rejection far better than the -32603 default below.
        _A2A_CODE: dict[int, int] = {
            401: -32000, 403: -32000, 429: -32000,
            404: -32601, 405: -32004, 415: -32005,
        }

        @app.exception_handler(_StarletteHTTPException)
        async def _a2a_auth_envelope(request: Any, exc: _StarletteHTTPException) -> Any:
            if request.url.path.startswith("/v1/"):
                code = _A2A_CODE.get(exc.status_code, -32603)
                return _JSONResponse(
                    status_code=exc.status_code,
                    content={"error": {"code": code, "message": str(exc.detail)}},
                    headers=getattr(exc, "headers", None) or None,
                )
            if exc.status_code == 429 and request.url.path.startswith("/oauth/"):
                from .routes.oauth import (
                    BROWSER_OAUTH_ROUTES,
                    RATE_LIMITED_PAGE_TEXT,
                    _error_page,
                )

                retry = getattr(exc, "headers", None) or {}
                if (request.method, request.url.path) in BROWSER_OAUTH_ROUTES:
                    page = _error_page(RATE_LIMITED_PAGE_TEXT, status=429)
                    page.headers.update(retry)
                    return page
                return _JSONResponse(
                    status_code=429,
                    content={
                        "error": "temporarily_unavailable",
                        "error_description": "rate limit exceeded",
                    },
                    headers={**retry, "Cache-Control": "no-store"},
                )
            return await http_exception_handler(request, exc)

        # GH-248: non-/v1 paths keep Starlette's plain 500. /v1/* is handled by
        # _A2AInternalErrorMiddleware (no re-raise, so the server never logs the
        # traceback or str(exc)).
        @app.exception_handler(Exception)
        async def _plain_internal_error(request: Any, exc: Exception) -> Any:
            from starlette.responses import PlainTextResponse as _PlainTextResponse

            return _PlainTextResponse("Internal Server Error", status_code=500)

        @app.exception_handler(_RequestValidationError)
        async def _a2a_validation_envelope(request: Any, exc: _RequestValidationError) -> Any:
            if request.url.path.startswith("/v1/"):
                # Report offending field LOCATIONS only — never echo submitted
                # values (SI-2: secrets hygiene). e.g. "body.historyLength".
                fields = ", ".join(
                    ".".join(str(loc) for loc in e["loc"]) for e in exc.errors()[:3]
                )
                detail = f"invalid params (check: {fields})" if fields else "invalid params"
                return _JSONResponse(
                    status_code=400,
                    content={"error": {"code": -32602, "message": detail}},
                )
            return await request_validation_exception_handler(request, exc)

        # frozen app.state contract (consumed by routes + console + tests)
        app.state.settings = settings
        app.state.auth = auth
        app.state.registry = registry
        app.state.ui_resources = ui_resources
        app.state.page_secrets = page_secrets
        app.state.adapters = {}  # filled at lifespan startup
        app.state.credential_store = credential_store
        app.state.mcp_session_key = derive_subkey(
            self._resolve_master_key(), _MCP_SESSION_KEY_INFO
        )
        app.state.credential_fields = {
            reg.adapter_cls.source_name: reg.credentials for reg in sources.values()
        }
        app.state.task_store = task_store
        app.state.skills = skills
        app.state.mcp_skills = self.mcp_skills
        app.state.exclude_from_catalog = frozenset(self.exclude_from_catalog)
        app.state.mcp_instructions = mcp_instructions
        app.state.served_texts = (
            *checked_texts,
        )
        app.state.model_client = model_client
        app.state.oauth = oauth_store
        app.state.idp_rp = None
        app.state.idp_flows = None
        app.state.id_jag = None
        app.state.assertion_client_ids = assertion_client_ids
        if assertion_on:
            from .auth.id_jag import IdJagVerifier

            app.state.id_jag = IdJagVerifier(
                settings.oauth_assertion_issuers,
                settings.oauth_assertion_email_domains,
                allow_all_email_domains=settings.oauth_assertion_allow_all_email_domains,
            )
        if idp_on:
            from .auth.oidc import IdpFlowStore, OidcConfig, OidcRelyingParty

            assert settings.oauth_idp_issuer and settings.oauth_idp_client_id
            app.state.idp_rp = OidcRelyingParty(
                OidcConfig(
                    issuer=settings.oauth_idp_issuer,
                    client_id=settings.oauth_idp_client_id,
                    tenant_id=parse_idp_issuer(settings.oauth_idp_issuer),
                    required_role=settings.oauth_idp_required_role,
                    required_group=settings.oauth_idp_required_group,
                    redirect_uri=f"{base_url}/oauth/idp/callback",
                ),
                lambda: credential_store.get(NS_OAUTH_IDP, "client_secret"),
            )
            app.state.idp_flows = IdpFlowStore()
        app.state.loop_policies = policies
        app.state.persona = persona_str
        app.state.system_prompt = system_prompt
        app.state.inject_current_date = settings.inject_current_date
        app.state.timezone = settings.timezone
        emits = card_emits(registry)
        app.state.a2ui_enabled = compute_a2ui_enabled(allowed_components, emits)
        app.state.agent_card = build_agent_card(
            settings, registry, app.state.credential_fields,
            allowed_components=allowed_components,
            a2ui_enabled=app.state.a2ui_enabled,
            emits=emits,
        )
        app.state.default_capabilities = A2uiCapabilities()
        app.state.console_static_dirs = []
        app.state.sync_reply = self._sync_reply  # SC-A1: bare-Message hook

        # routers are imported here, not at module top, so a missing surface
        # is a loud boot failure local to build_app()
        from .routes import a2a as a2a_routes
        from .routes import ag_ui as ag_ui_routes
        from .routes import agent_card as card_routes
        from .routes import mcp as mcp_routes
        from .routes import oauth as oauth_routes

        app.include_router(card_routes.router)
        app.include_router(a2a_routes.router)
        app.include_router(ag_ui_routes.router)
        app.include_router(oauth_routes.router)  # root-mounted, no prefix
        app.include_router(mcp_routes.router)  # carries its own /mcp prefix

        self._mount_console(app)
        return app

    def _mount_console(self, app: FastAPI) -> None:
        """Admin console + health routes. admin.py serves the static assets
        itself with file-by-file shadowing across ``console_static_dirs``
        (agent override dir first, SDK assets last — §10.3)."""
        from .routes import admin as admin_routes
        from .routes import health as health_routes

        app.include_router(health_routes.router)
        app.include_router(admin_routes.router)

        dirs: list[Any] = []
        if self.console_static_dir is not None:
            dirs.append(self.console_static_dir)
        dirs.append(admin_routes.SDK_STATIC_DIR)
        app.state.console_static_dirs = dirs
