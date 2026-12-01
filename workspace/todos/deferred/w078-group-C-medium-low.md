# w078 — unit:C — deferred medium/low findings

- Wave: w078
- Scope: unit:C
- Date: 2026-12-01

Non-blocking — these did not block w078's archive. Address opportunistically or fold into a future wave.

Findings are deduped by file + description. Where two redteam rounds reported the same defect, they are merged and both IDs are listed.

## M-1 (medium) — `agent_sdk/app.py:192-194` — rebuild_async does not settle on cancellation [SDK] (RT-001, RT-002)

Quote: `        except Exception as exc:`

`PageSecrets.rebuild_async` bumps `_gen`, then catches only `Exception`. `asyncio.CancelledError` is a `BaseException`, so a cancelled task skips `_settle`. Cancellation can come from shutdown or from a `BaseHTTPMiddleware` (e.g. one installed by `app.middleware('http')`) cancelling the downstream handler. The default uvicorn stack does not cancel a plain handler on disconnect.

Round reports disagree on the outcome:
- RT-001 repro: cancel mid-build, wait for the thread to finish. Holder shows gen=1 settled=0 failed=False and `scan_values()` returns None. Every page_data tool answers `tool output unavailable` until the next admin credential write or a restart. Fails closed, but no `page secret rebuild failed` line is logged.
- RT-002 probe: after cancel plus gate release, `scan_values()` still returned the old map, and an older in-flight rebuild was discarded as stale. That is fail-open until the next admin write.

Either way the docstring at line 185 ("Never raises") is wrong for this case.

Fix: in `rebuild_async` add `except BaseException as exc: self._settle(gen, None, exc); raise`, or settle via a done-callback on the `to_thread` future / run under `asyncio.shield`. Correct the docstring. Add a test in `tests/test_gh297_page_secret_rebuild.py` that cancels `rebuild_async` while the build is gated, then asserts `scan_values()` is None, `_failed` is True, exactly one `rebuild failed` line is logged (`capture_agent_sdk_logs`), and the next successful rebuild clears it.

Codify: a generation-guarded async state holder that bumps a generation before awaiting must settle that generation on `BaseException` (cancellation) too. Catching only `Exception` leaves a security holder stuck or stale with no log line.

sdkCandidate: true

## L-1 (low) — `agent_sdk/app.py:170-172` — sync `rebuild()` has no production caller; docstring drift [SDK] (RT-003, both rounds)

Quote: `    def rebuild(self) -> None:`

No code in `agent_sdk/` calls the sync `PageSecrets.rebuild()`. Only tests do (`tests/test_gh297_page_secret_rebuild.py:121`). It runs the build on the caller's thread, the pattern GH-297 removed. The class docstring (line 145, "the admin credential writes call it") still names it as the admin path.

Fix: remove `rebuild()` and switch the test to `rebuild_async`, or keep it documented as test-only. Update the class docstring to name `rebuild_async` and the fail-closed `scan_values()` contract.

sdkCandidate: true

## L-2 (low) — `agent_sdk/app.py:197` — `values()` bypasses the fail-closed gate [SDK] (RT-004, RT-003)

Quote: `    def values(self) -> Mapping[str, str]:`

`values()` returns the possibly stale map with no failed or in-flight check. It has no `agent_sdk` caller now; only tests use it (`test_gh297` line 121, `test_gh291` lines 689/695). A future caller that picks it for a scan would fail open and lose the GH-297 guarantee.

Fix: remove `values()` and have tests read `scan_values()`, or rename to a private test-only accessor (e.g. `_raw_values()` / `_values_for_test`) with a docstring saying it skips the gate. Keep `scan_values()` as the single public read.

sdkCandidate: true

## L-3 (low) — `agent_sdk/app.py:161` — superseded rebuild failure is never logged [SDK] (RT-005)

Quote: `            return`

`_settle` returns silently when `gen != self._gen`, so a failed older rebuild is never logged. With intermittent store read failures during racing writes, the operator gets no signal about the first failure.

Fix: before the stale-generation return, when `exc is not None`, log a debug or warning line with the error class only (e.g. `page secret rebuild superseded error_type=%s`). Keep SI-2: no `str(exc)`.

sdkCandidate: true

## L-4 (low) — `docs/security.md:203` + `DESIGN.md:436` — GH-297 fail-closed docs incomplete [SDK] (RT-002, docs round)

Quote (security.md): "...a tool that returns `page_data` gets an `isError` result with the fixed text `tool output unavailable` and no `_meta`, until a later rebuild succeeds."

`scan_values()` (`agent_sdk/app.py:202`) also fails closed while a rebuild is in flight, so page_data calls overlapping an admin write get `tool output unavailable`. The doc does not say so. It also does not say there is no automatic retry: recovery needs another admin credential PUT/DELETE or a restart, so one transient store error turns page_data off indefinitely. `DESIGN.md:436` (GH-291 page_data check order) lacks the new `tool output unavailable` state.

Fix: in `docs/security.md` add that an in-flight rebuild also fails closed, and that recovery needs another admin credential write (e.g. re-saving any credential) or a restart. Add the `tool output unavailable` step (failed, in-flight or missing holder) to the check order at `DESIGN.md:436`.

sdkCandidate: true
