# Writing tools

A tool is an async function on a `ToolSet`, declared with `@tools.tool`:

```python
from agent_sdk import ToolSet
from agent_sdk.models.content_types import TimeSeriesChart

tools = ToolSet()

@tools.tool(
    tier=1,                      # 1 = query (A2A + MCP), 2 = composite (A2A only)
    tags=["prices", "equities"], # card discovery tags (no default; empty tags log a warning)
    emits=TimeSeriesChart,       # structured artifact type (optional)
    sample={"symbol": "AAPL"},   # console "Try" sample (optional)
)
async def get_price_history(inp: PriceHistoryInput, *, api: EodhdAdapter) -> TimeSeriesChart:
    """Fetch OHLCV history for a symbol."""   # docstring = tool description
    ...
```

Rules the decorator enforces:

- The function must be `async`.
- At most **one positional parameter** typed as a pydantic `BaseModel` —
  that is the input model; its JSON schema is what the model and MCP
  clients see. A no-input tool simply omits it.
- Adapters are **keyword-only parameters** annotated with the adapter
  class. Injection is exact-class match, resolved at `build_app()` against
  `register_source(...)` registrations; a missing registration fails the
  boot. There is no `source=` kwarg — annotations are the single source of
  truth.
- Tool name = `__name__` (override with `name=`); duplicates across all
  toolsets raise at boot.

### Common pitfalls

- Naming the function `foo_tool` registers a tool literally named
  `foo_tool` (the `_tool` suffix is not stripped) — a frequent cause of a
  skill or persona being authored against the wrong tool name. When this
  happens without an explicit `name=` override, the SDK logs a `WARNING`
  at registration time; pass `name="foo"` to `@tools.tool(...)` to fix it.

## Unknown arguments are rejected

A call that carries a key the input model does not declare (by field name or
alias) fails with `ToolInputValidationError`, on the agent loop and on MCP
`tools/call` alike. The model sees the key's name, never its value. A tool
with no input model rejects any argument. `input_schema()` advertises
`additionalProperties: false` only when this is enforced.

To accept extra keys, set `model_config = ConfigDict(extra="allow")` on the
input model, or pass `allow_extra_args=True` to `@tools.tool(...)`. Both make
the schema advertise `additionalProperties: true`. The SDK never edits your
model class.

## "ID A or ID B" inputs

To say that a caller must give at least one of two fields, make both fields
optional and add an `anyOf` of `required` lists through `json_schema_extra`.
The keyword goes unchanged into the schema the model sees and into MCP
`tools/list` (the SDK does not strip or enforce it):

```python
class LookupInput(BaseModel):
    model_config = {
        "json_schema_extra": {"anyOf": [{"required": ["a"]}, {"required": ["b"]}]}
    }

    a: str | None = Field(default=None, description="ID A. Give A or B (at least one).")
    b: str | None = Field(default=None, description="ID B. Give A or B (at least one).")
```

Also say the rule in the field descriptions, and check it inside the tool (or
in a pydantic `model_validator`) so the model gets a clear error when it
ignores the schema.

Caution: some model APIs reject a top-level `anyOf`, `oneOf` or `allOf` in a
tool's input schema. If a model or MCP client you target does this, drop the
`json_schema_extra` and rely on the descriptions plus the validator.

`tools/list` drops pydantic's auto-generated `title` keys from tool schemas;
a field you name `title` is kept.

## MCP annotations

`readOnlyHint`/`destructiveHint` come from `read_only=`. `openWorldHint` is
derived from the function signature, not from `tier` or `read_only`: it is
`True` iff the tool has at least one `SourceAdapter`-backed keyword-only
parameter, `False` otherwise. This is a claim about the SDK's dependency-
injection contract — a tool receives external capability **only** as an
`SourceAdapter` passed by typed keyword-only parameter, never ambiently — so
a tool with no such parameter is closed-world by declared contract.

If a tool reaches an external system by any other route — a nested call into
another tool's function, a contrib source, anything not expressed as its own
`SourceAdapter` parameter — that is a contract violation to fix at the tool,
*or* pass `annotations={"openWorldHint": True}` explicitly to override the
seed (it always wins). A tier-2 composite tool with no adapter parameter and
no explicit override logs a `WARNING` at registration time for exactly this
reason.

An explicit `annotations={...}` always overrides the seeded fields,
field-by-field.

## `mcp_description=` — a different description for MCP

By default a tool's description is its docstring, on every surface. Pass
`@tools.tool(mcp_description="...")` to give MCP `tools/list` different text.
The agent loop and the agent card still use the docstring. Empty or
whitespace-only values, and values over 2048 characters, fail at boot.

## `ui=` — an MCP Apps page for a tool

A Tier 1 tool can show an HTML page in hosts that support MCP Apps. The page is
served over MCP only. The tool still returns its normal text result.

```python
from pathlib import Path
from agent_sdk import UiCsp, UiResource

@tools.tool(
    tier=1,
    ui=UiResource(
        uri="ui://alphageo/map",
        html=Path(__file__).parent / "ui" / "map.html",
        csp=UiCsp(
            connect_domains=["https://api.example.com"],
            resource_domains=[
                "https://a.tile.openstreetmap.org",
                "https://b.tile.openstreetmap.org",
                "https://c.tile.openstreetmap.org",
            ],
        ),
    ),
)
async def show_map(inp: MapInput) -> MapResult: ...
```

- `html` is an absolute `Path` (anchor it with `Path(__file__).parent`) or an inline string.
- `prefers_border` (bool or `None`) is sent as `_meta.ui.prefersBorder`.
- `domain`, if set, must be `<32 lowercase hex chars>.claudemcpcontent.com`. It is sent as `_meta.ui.domain`.
- The page is checked at boot (size, UTF-8, HTML start, secrets). See `docs/security.md`.
- One tool, one page. Tier 2 tools cannot use `ui`.
- List each tile host explicitly. Wildcards such as `https://*.example.com` are refused.
- Claude refuses the whole page if a `frame_domains` entry is an IP address, `localhost`,
  a single-label or private name, or an Anthropic domain. The SDK accepts these (so local
  testing works), so keep `frame_domains` to public sites.
- `base_uri_domains` is sent, but Claude ignores it today.
- A page cannot call this agent's routes directly: the page runs on a
  `*.claudemcpcontent.com` origin, which the Origin check and CORS refuse. Call tools
  through the host instead. `connect_domains` is for other APIs.
- Any signed-in caller can read the page, even when its tool has `require_role=` or
  `require_group=`. Do not put gated data in the HTML.
- A tool with `ui=` but no `emits=` sends the page only the text result, with no
  `structuredContent`. Add `emits=` if the page needs typed data.
- The CSP belongs to the page, so it is set on `UiResource`, not on the tool.
- To send the page raw values (numbers, rows, ids) instead of display strings, return `ToolResult(value, page_data)`. `value` is the normal result: the text block, `emits` coercion and `outputSchema` use it, and A2A, AG-UI, the console and commitments see only it. `page_data` must be a `dict` with `str` keys; it reaches the page as the result `_meta["io.a2a-sdk/page"]` on MCP `tools/call` only, on success only.

```python
from agent_sdk import ToolResult

@tools.tool(tier=1, ui=UiResource(uri="ui://app/view", html=PAGE))
async def positions(inp: In) -> ToolResult:
    """Open positions."""
    rows = await load_rows(inp)
    return ToolResult(
        f"{len(rows)} open positions",
        page_data={"rows": [{"id": r.id, "qty": r.qty, "px": r.px} for r in rows]},
    )
```

  `ToolResult` nests with `Reusable` in either order and works as a generator's last yield or a `DeferredResult` result. A non-dict, a non-finite float or a lone surrogate gives `isError` with `tool output not serializable`. The text block, `structuredContent` and `_meta` together may not exceed 150,000 characters. `page_data` is checked against the same secret values as the page at boot (stored values refreshed after each admin credential write); a hit gives `isError`. A tool without `ui=`, or any tool under `AGENT_SDK_MCP_APPS=off`, has `page_data` dropped with one warning that names the tool; the call still succeeds.
- `tools/list` carries `_meta.ui.resourceUri` and `_meta["ui/resourceUri"]`.
- Keep the text result. Hosts that cannot show the page use it.
- `AGENT_SDK_MCP_APPS=off` (default `on`) hides every page from MCP clients: no `resources` capability, no `_meta.ui` on `tools/list`, and `resources/*` answer -32601. The pages are still checked at boot. See `docs/deployment.md`.

## Tiers

- **Tier 1 (query):** exposed on A2A *and* MCP `tools/list`. 130s timeout.
- **Tier 2 (composite):** A2A only — typically multi-step or interactive
  (interrupts). 180s timeout.

## `emits=` — structured artifacts

When a tool returns an instance of its `emits` type, the SDK fans it out
to every protocol from one return value:

- **A2A:** a dual-part artifact — `TextPart` plain-text fallback +
  `DataPart` carrying the A2UI message sequence (capability-gated).
- **AG-UI:** `CUSTOM` events — `AGENT_ARTIFACT` (raw data) and
  `A2UI_UPDATE` (renderable card).
- **MCP:** the tool's `outputSchema` and `structuredContent`. `outputSchema` is left out under `AGENT_SDK_MCP_OUTPUT_SCHEMA=omit`; `structuredContent` is always sent.

`emits` must be a registered content type — a Standard Profile type or a
domain card you registered ([content-types.md](content-types.md)). Unknown
types fail `build_app()`.

### One tool, several card types (tuple `emits`)

A dispatcher tool that returns different content types declares a tuple:

```python
@tools.tool(tier=1, emits=(KpiCard, TimeSeriesChart))
async def dispatch(inp: DispatchInput) -> KpiCard | TimeSeriesChart:
    ...
```

- The card is sent when the result is an instance of any member, labelled
  with that member's `data_type`. A result matching no member gets text only.
- The return annotation must be absent, `Any`, a common superclass of every
  member, or a `Union`/`|` whose non-`None` arms are exactly the members.
- No empty tuple, no duplicates, every member a registered content type
  (inside `a2ui_allowed_components`), and no `MarketBriefing`.
- MCP `outputSchema` is `{"type": "object", "anyOf": [<member schemas>],
  "$defs": {<merged>}}`. Members whose `$defs` share a name with different
  content fail at boot. Raw dict results are coerced into the first member
  that validates.
- The agent card lists `x-sdk.emits` as a list of `data_type` strings, and
  the A2UI extension advertises every member's catalog.
- A `long_running` tool that declares `emits` and resolves to a value
  matching no member gets a text-only artifact (no card).

## `visibility=` — who may call a tool from a page (MCP Apps)

```python
@tools.tool(tier=1, ui=UiResource(uri="ui://app/view", html=PAGE))
async def open_dashboard(inp: In) -> Dashboard: ...

@tools.tool(tier=1, visibility={"app"})
async def refresh_rows(inp: In) -> Rows:
    """Called by the page only."""
```

Values are `"model"`, `"app"` or both, as a non-empty set. `{"app"}` means only
the page calls it; `{"model"}` means only the model. Tier 1 only. Anything else
fails at import with a fixed message. `Agent(default_tool_visibility={"model"})`
sets a default for every Tier 1 tool that sets none; a tool's own value wins.
Without either, nothing changes.

- `tools/list` adds `_meta.ui.visibility` (sorted array) and keeps `resourceUri`.
- App-only tools are left out of the SDK's own model tools (A2A, AG-UI) and the
  public agent card. The admin console still lists them, marked "app only".
- Under `AGENT_SDK_MCP_APPS=off` app-only tools are not listed on MCP and
  `tools/call` answers them like an unknown name.
- Boot error: an app-only tool when no Tier 1 tool declares `ui=`. Boot warning:
  a `ui=` tool whose own visibility is `{"app"}`.

## `require_role=` / `require_group=` — limit a tool to some people

```python
@tools.tool(tier=1, require_role="Portfolio.Read")
async def get_positions(inp: PositionsIn, *, src: PositionsSource) -> Positions:
    """Open positions for the desk."""
```

`Portfolio.Read` is an Entra app role: define it on the app registration, assign
it to users or groups, and it arrives in the ID token `roles` claim at sign-in.
Prefer roles over groups. A user in many groups gets a groups overage (the token
carries no list), and an overage counts as unknown, so a `require_group=` tool
refuses that user. Roles have no overage.

Rules:
- Each value is a non-empty string of at most 256 characters with no whitespace or control characters. Anything else fails at import.
- Set both and the caller must hold both.
- A call is allowed only for a signed-in user (`Identity.user` set) whose `roles` / `groups` are known and contain the value. No identity, API keys (admin keys included), service keys, the bootstrap token and unknown claims are all refused. The admin try console cannot run a gated tool. There is no override.
- The tool body, its source adapters and any `resume_handler` never run on a refusal. The caller sees exactly `You do not have access to this tool.` on every surface (MCP: a normal `tools/call` result with `isError: true`; A2A and AG-UI: a failed tool result; admin try: the same text). The log line carries the tool name and a reason class (`no_user`, `missing_role`, `missing_group`, `unknown_claims`), never a value.
- The check runs on every call, before the per-run result cache, and again when a paused call resumes, against the person who resumes.
- A committed (scheduled) call to a gated tool is always refused and the commitment is marked failed with reason `no_user`: a committed call has no signed-in user.
- Gated tools stay listed in `tools/list`, the agent card and the tool specs the model sees. Only the call is refused.

Match is exact and case-sensitive. Copy a group id exactly as the token carries it. A value with a space, a control character or an invisible format character (such as U+200B) is refused at import.

Ruling: https://github.com/wailuen/a2a-sdk/issues/288#issuecomment-7251541276

## Who is calling

`current_identity()` returns the caller's frozen `Identity` inside a tool or a
`SourceAdapter` method, or `None` outside a request. It never carries tokens or
headers. Admin try-tool (`POST /admin/api/tools/{name}/try`) binds the admin
key's identity and any `X-Agent-Credentials` forwarded credentials, like MCP.

```python
from agent_sdk.auth import current_identity

who = current_identity()
owner = who.principal_key if who else "anonymous"
```

`Identity.label` is display text only. For an OAuth caller it comes from the
IdP claim (`preferred_username`, else `email`) when sign-in is on, and is
otherwise `oauth:<client_id[:8]>`. The DCR `client_name` is chosen by the
client and is never used as a label. `Identity.user` is the identity of record
for a signed-in person; never decide access from the label.

## Errors

Raise `AgentError(category, message, source=...)`. It becomes a tool
*result* the model can react to — never a crash, never a leaked secret
(write generic messages; the SDK also redacts known patterns). Any other
exception is folded to an opaque `"tool '<name>' failed"`.

### Validator hints (`SafeValueError`)

A plain `ValueError` or `AssertionError` raised in a validator reaches the
caller only as "value failed a validation rule". To give fixed guidance,
subclass `SafeValueError`, set the class attribute `message`, and raise it
with no arguments:

```python
from agent_sdk import SafeValueError

class UseTicker(SafeValueError):
    message = "Use a ticker such as AAPL, not a company name."

@field_validator("ticker")
@classmethod
def _check(cls, v: str) -> str:
    if " " in v:
        raise UseTicker()
    return v
```

Only `type(err).message` is shown (control characters collapsed, invisible
format and bidi characters dropped, cut at 256 characters). If nothing is left
after that, the generic phrase shows. Text passed when raising is never shown.
Never put input in the class text. A subclass whose class `message` is not a
non-blank string raises `TypeError` when the class is defined.

A custom error code is itself never echoed (a built-in code may still show as
the bare code). A custom code that is not listed in `input_error_types` (for
example one built with `PydanticCustomError(f"x_{v}", ...)`) still shows
"input failed validation".

#### Showing a template (`input_error_types`)

To show the text of a custom error, list its code on the tool:

```python
@tools.tool(input_error_types={"location_xor"})
async def find_place(inp: PlaceInput) -> PlaceResult: ...

# in the model_validator:
raise PydanticCustomError("location_xor", "give address or latitude+longitude, not both")
```

Each code must match `^[a-z][a-z0-9_]{0,63}$` and must not be a built-in
pydantic code or `unknown_argument`; otherwise decoration fails. A listed code
shows its template text only when the error carries no context values, the
template has no `{` or `}`, and it is at most 200 characters. The text is
cleaned by `safe_line_text` (control characters collapsed to a space, invisible
format and bidi characters dropped). If any of that fails, the generic phrase
shows. The SDK never adds the input value itself.

The template must be a string literal. A `PydanticCustomError` template is
built when you raise it, so an f-string such as
`PydanticCustomError("location_xor", f"got {self.address}")` has no braces
left and the SDK cannot detect it. The tool author owns that risk: never
interpolate input into a template of a listed code.

### Allowed values (`Literal` and `Enum` fields)

When a `Literal[...]` or `Enum` field gets a value outside its choices, the
error names the choices: `sort — must be one of: "appointment_date", "-appointment_date"`.
The values come from the field's declared type, never from the rejected input.
At most 20 values and 300 characters are shown; when some are left out the list
ends `, …and N more`. A single value that is too long to show whole (over 256
characters after cleaning) is left out and counted in that tail, never shown cut.
The old phrase `value is not one of the allowed choices` is kept when the choices
cannot be read from the declared type (no input model, a dict key in the path, a
custom validator on a plain field, a value that is not JSON) or when no value is
short enough to show.

## Interrupts (human-in-the-loop)

```python
raise ToolInterrupt(
    reason="confirmation",                 # "auth..." → A2A auth-required state
    message="Publish this note?",
    response_schema={...},                 # JSON Schema for the client form
    resume_handler=confirmed,              # async fn(user_value) -> tool result
)
```

The task parks in `input-required`/`auth-required`; the wall-clock deadline
suspends while parked. Resume arrives via A2A `message:send` with `taskId`,
or an AG-UI run with `resume=[{interruptId, status, payload}]` — identity
bound either way. `status` must be the protocol literal (`"resolved"` /
`"cancelled"`), with the decision in `payload.decision` (see protocols.md). Without a `resume_handler`, the raw user response is
folded back to the model as the tool result.

### Interrupts over MCP (elicitation)

Over MCP a `ToolInterrupt` normally ends the call with an `isError` reply.
When the client declared the `elicitation` capability (2025-06-18 or newer) and
accepts `text/event-stream`, the SDK sends the user an `elicitation/create`
form instead, and the answer reaches your `resume_handler` as
`{"status": None, "payload": <form content>}`, the same shape as an A2A data
resume. To elicit, `response_schema` must be a flat object of primitives:
string (with `minLength`, `maxLength`, `format` of email, uri, date or
date-time), number or integer (with `minimum`, `maximum`), boolean, or a string
`enum`. Nested objects, arrays, `$ref` and unions do not elicit (a plain
`Optional[x]` and a pydantic `Enum` do). So do not these: `pattern`, `const`
(a one-value `Literal`), `exclusiveMinimum` / `exclusiveMaximum` (pydantic
`gt` / `lt`), `multipleOf`, `examples`, and non-string enums (a `Literal[1, 2]`
or an int `Enum`). Use `ge` / `le` for number bounds. A `None` or empty
(`{}`) schema asks a form with no fields.

If the user accepts and the interrupt has a `resume_handler`, its return value
becomes the tool result. With no `resume_handler`, the result is the text
`{"interrupt": <reason>, "user_response": <content>}`, the same shape the A2A
and AG-UI loop folds back. A tool that declares `emits` and has no
`resume_handler` ends with a fixed `isError` instead: its output must come from
your code, never straight from what the user typed. If your `resume_handler`
raises another `ToolInterrupt`, MCP answers with the first interrupt's
`isError`. A field whose name looks like a secret (token,
password, api key, secret, credential and similar) never elicits, and neither
does an interrupt whose `reason` contains "auth": credentials are never asked
through elicitation. In all those cases the call falls back to the plain
`isError` reply.

## Loop policies

Per task: max 20 turns, 600s deadline (interrupt-suspended), 200k token
budget *across resumes*, and a task-local result cache (an identical
`(tool, args)` call is served from cache, not re-invoked). Tune via
`BaseAgentSettings` or `LoopPolicies`.

`LoopPolicies.empty_reply_retry` (default `True`): if the model answers
right after a tool result with no tool calls and only blank text, the loop
makes ONE more model call with tools off. It does not use a `max_turns`
turn, its tokens count toward the token budget, and it emits a usage event.
If that call is also blank or fails, the user sees a fixed notice and the
task still ends `ok=True`. No notice is added when a card was already
delivered this turn. No retry runs when the task is sealed, past its
deadline, or out of token budget. Set `False` for the old silent end.

## Reusable values (cross-turn references)

A tool can mark a return value as citable in later turns, instead of
relying on the model to retype it from memory (retyping is where a model
most often substitutes a different, wrong-but-plausible id):

```python
from agent_sdk import Reusable

@tools.tool(tier=1)
async def resolve_entity(inp: LookupInput) -> str:
    entity_id = await source.lookup(inp.name)
    return Reusable(value=entity_id, kind="entity_id", label=inp.name)
```

The loop unwraps `Reusable` before the model sees the result — the model
receives `.value`, exactly as if the tool had returned it directly — and
records the resolution so a later tool call can reference it by token
instead of retyping it: the literal `$ref:<kind>`, or `$ref:<kind>:<label>`
to disambiguate multiple resolutions of the same kind.

An input field opts in to the substitution/validation contract via
`Annotated[<type>, ReuseKind("<kind>")]` on the tool's `input_model`:

```python
from typing import Annotated
from agent_sdk import ReuseKind

class TransferInput(BaseModel):
    entity_id: Annotated[str, ReuseKind("entity_id")]
```

Before invoking such a tool, the loop:

- substitutes a `$ref:<kind>`/`$ref:<kind>:<label>` token with the
  matching resolved value;
- rejects the call with a generic tool error when a raw value is supplied
  that does NOT match any prior resolution of that kind, and at least one
  resolution of that kind exists — this is the check that catches the
  model substituting a wrong id instead of the one it actually resolved;
- rejects the call as ambiguous — a bare `$ref:<kind>`, or ANY raw value
  including one that happens to equal a resolved value — once MORE than
  one resolution of that kind is on record: membership in the union of
  resolved values is not proof a value is the one meant for THIS call.
  The rejection names the kind's own on-record **labels** (display names,
  never a resolved value) so `$ref:<kind>:<label>` — the disambiguation
  move it recommends — is actually constructible from the rejection text
  alone, on every transport;
- passes a raw value through unchanged when no resolution of that kind
  exists yet, or the raw value matches one that does.

**`strict` and `allow_raw_override`** — `ReuseKind(kind, strict=True,
allow_raw_override=False)`:

- `strict=False` turns off the mismatch rejection for that field entirely
  (`$ref` still resolves; a raw value is simply never checked against
  prior resolutions). Use it on a field where the correctness risk of a
  silently-wrong substitution doesn't justify blocking every genuinely new
  value the model or user supplies directly.
- `allow_raw_override=True` lets a call pass `$raw:<value>` to bypass the
  mismatch check for that one call — the escape hatch for a genuinely new,
  legitimate value (without it, a rejected call has no way to succeed
  except retrying the resolver tool). The rejection error never mentions
  this token, by design: it exists to stop a model that hallucinated a
  wrong id, not to be discoverable by that same model. Treat it as a
  deliberate per-field operator opt-in, not a capability every `ReuseKind`
  field gets by default.

**Bounded recovery for a stuck raw value (opt-in, RT-002)** — a field left
at every default (`strict=True`, `allow_raw_override=False`) has no
in-band way out when the model keeps retrying the exact same
wrong-but-plausible raw value: without opting in, it is rejected forever,
and the model can only keep calling the resolver tool until `max_turns`.
`LoopPolicies.reuse_forced_passthrough_limit` **defaults to `0` —
reject-forever** — because this gate exists to catch GH-148's silent
wrong-id substitution, and a correctness gate must never default to
fail-open. Set it to a positive integer to opt IN to the liveness
fallback: after that many consecutive rejections of the *identical* value
on that field, the next call passes it through unchanged instead of
rejecting again, and the loop emits an
`AuditEvent(code="reuse_forced_passthrough")` so the bypass is auditable,
not silent. The budget is scoped to the exact `(tool, field, raw value)`
triple — a sequence of *different* hallucinated ids on the same field is
still rejected forever regardless of this setting; only a genuinely stuck
retry of one identical value recovers once opted in.

**Restrictions:** `ReuseKind` supports a top-level scalar field only —
`str`, `int`, or `<scalar> | None`. A container field
(`Annotated[list[str], ReuseKind(...)]`) or `ReuseKind` on a field of a
nested model raises `TypeError` at `@tools.tool` registration time rather
than shipping a silent no-op.

On a **non-string** scalar (`int`, `float`, `bool`, or those `| None`) the
tool schema the loop advertises to the model widens that property to
`{"anyOf": [<your type>, {"type": "string", ...}]}`, because `$ref:<kind>`
is itself a string token and a provider that constrains tool arguments to
the declared schema (Bedrock Converse among them) would otherwise never
let the model emit it. Your `input_model` is untouched: the token is
replaced with the resolved value of the real type before the tool's own
validation runs, so the tool body still receives an `int` where it
declared one. Every other surface (MCP `tools/list`, the agent card, the
admin console) advertises your schema unwidened.

**Transport carriage:** the mechanism rides the conversation's `messages`
transcript, and cross-turn reuse works on **both A2A and AG-UI**, by two
different routes. A2A's `record.messages` is seeded directly from
`TaskStore.context_messages(context_id)` — the prior task's Converse-format
messages, replayed verbatim — so a `__resolved__` marker folded in turn N
is still part of the model-visible transcript in turn N+1. AG-UI's
`_fold_history` (`agent_sdk/routes/ag_ui.py`) collapses a resent tool-result
block down to plain text, so it can't carry a marker back into `messages`
the same way; instead the route calls
`TaskStore.context_reusable_messages(thread_id, identity)` (`thread_id` and
`context_id` are the same value for an AG-UI task) and passes the result
into `run_task_worker`/`run_loop` as `extra_resolved_messages` — scanned
only to seed the resolved-value index, never appended to `messages` and
never shown to the model, so AG-UI's smaller, text-only transcript is
unchanged. A resolve-then-reference sequence always worked within a single
run/request (the loop's turns inside one request); both transports now also
carry the resolution to the next request on the same context/thread.

**Why `context_reusable_messages()`, not `context_messages()`, on AG-UI
(RT-001):** each new AG-UI `TaskRecord.messages` starts fresh from that
run's own folded text only — it never inherits the prior task's `messages`
the way A2A's does. Seeding from `context_messages()` (the single most
recent terminal task) would decay after exactly one intervening, unrelated
run: as soon as a run with no marker of its own becomes the newest terminal
task, the next run's seed goes empty and `$ref:<kind>` stops resolving —
silently reopening the wrong-but-real-id substitution GH-148 exists to
catch. `context_reusable_messages()` scans EVERY terminal task in the
thread instead, so a marker survives for the life of the conversation.
RT-010: that scan is bounded — only the newest `MAX_REUSABLE_TASKS`
terminal tasks are scanned per call, and each contributes only its
`__resolved__` marker content, never its full messages, since `scan_resolved`
(the sole reader of the result) never looks at anything else.

**Admin privilege must not leak another identity's resolved values into a
caller's tool arguments — on EITHER transport (RT-004, extending RT-009):**
neither `context_reusable_messages()` nor `context_messages()` honours an
admin api_key identity's cross-identity override — both apply the identity
filter even to an admin caller, so neither transport's carrier ever
contains another identity's marker or transcript. `context_messages()`
previously special-cased admin api_key identities (framed as "operator task
inspection") to return a foreign identity's transcript into the admin's own
new task; that bypass fed straight into the model's context on the exact
same request path a same-identity caller uses to continue their own
thread, not a read-only view, so it was the same covert side channel this
paragraph already closed for AG-UI's carrier — it is now removed rather
than mitigated. A same-identity result (including an admin's own prior
task) is unaffected. Genuine operator inspection of another identity's
task remains available, safely, as a read that never seeds a new task's
model context: `GET /v1/tasks/{id}`.

**`TaskStore.context_messages()`/`context_reusable_messages()` caveat:**
these calls are the sole carriers of a prior task's `__resolved__` markers
across a request boundary on A2A and AG-UI respectively. Neither is
abstract on the base `TaskStore` (`agent_sdk/tasks/store.py`) — both return
`[]` by default — so an external durable `TaskStore` that does not override
the one its transport(s) use will not error or warn: it silently starts
every continued A2A task, and every continued AG-UI thread, with an empty
resolved-value index. The mismatch check then silently stops applying: a
raw value passes through unvalidated, while an explicit `$ref:<kind>` token
still fails loudly, since the empty index has no entry to resolve it
against. A single task/run with no continuation is unaffected, since
`run_loop` reads and writes the same in-memory `messages` list (or
`resolved_index`) throughout that one request.

MCP `tools/call`, the admin try-tool endpoint, and the commitments
executor have no conversation transcript to resolve a token against, so
`invoke_any` (the shared dispatch helper behind all three) rejects a
`$ref:`/`$raw:` token on a `ReuseKind` field outright with a generic tool
error — it does NOT hand the literal string to the tool body. Callers on
those three surfaces must supply a raw value. (The agent card's
`x-sdk.inputSchema` is advisory metadata only, not a dispatch path — it
never sees a token to act on either way.)

`Reusable`, `ReuseKind`, and `DeferredResult` are all top-level `agent_sdk`
exports — import them as
`from agent_sdk import Reusable, ReuseKind, DeferredResult`
(`tests/test_public_api_exports.py` pins this; DESIGN.md §4.0 lists all
three as stable-core, strict-SemVer). Their submodule paths,
`agent_sdk.agent.reuse` and `agent_sdk.agent.deferred`, remain valid too.

## Skills

Markdown files under `skills_dir` with frontmatter:

```markdown
---
name: widget-briefing
description: How to produce a widget status briefing
---
...instructions...
```

The catalog (name + description) is appended to the system prompt; the
model loads full bodies on demand via the built-in `load_skill` tool. Keep
personas short; put per-job procedure in skills.
