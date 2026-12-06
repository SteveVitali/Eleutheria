# ADR-258 — `release verify --isolate-checks`: each suite check in its own interpreter, inside the verb

- Date: 2026-12-06
- Status: accepted (engineering only; no registry, bucket or production state is touched by this change — the next
  national-scale `verify --apply` that uses the flag runs later, under the leg's own go)
- Ticket: none — the D-P37.65a-1 release leg, obligation D-P37.65a-33 (`docs/tickets/DEFERRALS.md`)
- Base: `main`
- Authority: the operator, 2026-12-06T17:50Z, AskUserQuestion in the D-P37.65a-1 orchestration session — selection
  "Isolate checks in the verb"
- Relates: ADR-066 (`sig-ops` runtime composition), D-P37.65a-8 (the verifier's resident bound), SIG-REL-007 (the §5.5
  V1–V15 suite), SIG-ENG-042 (a skip or a dead check blocks; never a silent pass), `release_conf.PROMOTABLE_STATES`

## Context

`sig-ops release verify --mode S` runs the §5.5 suite (V1–V15) in one Python process and, under `--apply`, journals one
registry event: `verified`, `verified-p` or `failed`. `promote` admits only a candidate whose folded state is `verified`
(`release_conf.PROMOTABLE_STATES`).

At national scale the in-process suite does not survive. Live-3 hit a memory bound at about 5.8 h. Live-5 was killed by
the kernel's low-swap killer at 2 h 47 min. D-P37.65a-8 made the worst checks resident-bounded, but one process still
carries every check's peak and leftover heap, and a kill at any check loses every row from that run along with the event.

To get evidence, the operator ran the suite out of band with a read-only per-check driver
(`verify-percheck-driver-8.py`, gitignored under the live-5 logs). The parent spawns one fresh interpreter per check, and
the child rebuilds the same tree `VerifyContext`, runs `_CHECK_FNS[cid]` alone and writes one row. A child that exits
nonzero or writes no row gets the honest fail row `check could not complete: subprocess exited rc=<n>`. The driver records
no registry event, though. A candidate verified that way can never reach `verified`, so it can never be promoted
(D-P37.65a-33).

## Decision

1. **The verb isolates, behind a flag.** `sig-ops release verify` gains `--isolate-checks`
   (`verb_verify(isolate_checks=True)`). With `--mode S|P` it builds the context set exactly as today
   (`_verify_suite_contexts`), then for each context and each check of the mode, in suite order, runs
   `python -m ops.release_verify_child` once, serially. The child does exactly what the driver's `--one` form did. It
   rebuilds the context set by the same `_verify_suite_contexts` call, takes context `--suite-index` and refuses if its
   origin is not the parent's `--origin`, runs `release_verify.run_check(ctx, cid)` and writes the row JSON. Every
   suite is covered, one per origin: each `--origin`, plus the `--tree` origin.
2. **Same gate.** The rows are assembled by `release_verify.assemble_suite`, which the in-process `run_suite` now calls
   too. So the checks, the waiver handling (Class S only, V12 never waivable), the counts, the suite verdict, the verb
   verdict (`verified` only if the bounded leg is ok and every suite verdict is `pass` or `waived`), `write_results`, the
   event kind, `event_detail` and `PipelineError("verify-failed", …)` are all unchanged. The isolated suite document adds
   two things: `"isolation": "per-check-subprocess"`, and an `elapsed_s` per row (parent wall time, child start-up
   included).
3. **A dead check is a fail, recorded.** A child that exits nonzero (SIGKILL included: `rc=-9`), exits 0 without a row,
   or writes a row that is unreadable, for another check, or for another origin gets
   `check could not complete: subprocess exited rc=<n> (<why>) — last stderr: <≤300 chars> — recorded, not smoothed`.
   The row keeps `origin`, `origin_kind` and `elapsed_s`, and it blocks the suite like any other fail. The parent never
   runs a check itself.
4. **Arguments, not pickles.** The child gets a `sig.release-verify-child/1` JSON spec holding the verb's own inputs:
   the registry, work dir, pub, mode, origins and headers, tree flag, class, waivers, repo facts, the `now` instant, the
   API origin and headers, the quality report and the cadence path. It travels on the child's **stdin** because it
   carries the staging identity-token header, which must never go on argv (visible in `ps`) or in a file. The
   registry is rebuilt by `open_store`. Only a local-dir store or a default-client `gs://` store qualifies.
5. **Only rebuildable inputs.** An injected `axe_runner` callable, `api_fetcher`, `covers` oracle, a non-JSON
   `site_kwargs` value or a store with an injected client cannot be rebuilt identically in a fresh interpreter. With
   the flag, any of them refuses with `isolate-unsupported` before anything runs: no rows, no event. Every input the
   CLI can express is rebuildable. The fixture seams stay with the in-process path.
6. **Off by default.** Without the flag the verb is byte-identical to before: no child, no `isolation` key, no
   `elapsed_s`. It stays off for three reasons. Fixture and composed runs inject seams the child cannot rebuild. Small
   releases pay a child start-up and a context rebuild per check for no benefit. And a default flip would change every
   existing caller's process model in one step. The flag is **required for a national-scale `--mode S` run**: a leg's
   verify command must name it, and a national-scale verify without it is expected to be OS-killed again. Without `--mode` the
   flag is a no-op, because the bounded leg runs no suite.

## Consequences

- A national-scale candidate can reach `verified` through the verb itself, so `promote` can admit it with no
  out-of-band driver. An OS kill now costs one check's row, which is recorded as a fail, instead of the run.
- Peak memory is the worst single check plus a small parent, not every check's cumulative heap. The parent holds only the
  rows.
- Wall time grows by one interpreter start and one context rebuild per check (15 in mode S). Over a GCS registry the
  rebuild re-reads the conf generation's few small objects, and every child resolves its own access token. Both are
  negligible next to a multi-hour suite.
- A rerun of only the dead check is not added here. The verb reruns the whole suite, as before.
- Isolated rows are the JSON round trip of the in-process rows, the bytes `write_results` already persisted. Inside the
  in-memory result an integer evidence key (V5's `{404: […]}`) reads back as a string. The persisted files are
  unchanged.

## Alternatives considered

- **Keep the out-of-band driver and journal by hand:** rejected. It hand-writes a lifecycle event outside the verb that
  owns it, and the state machine (`VERB_OWNERS`) exists to prevent exactly that.
- **On by default:** rejected for now, for the reasons in decision 6. Revisit when the fixture seams become rebuildable.
- **Pickle the context into the child:** rejected. Fetchers hold sockets and file handles, and a pickle would hand the
  identity token to a file or pipe in an opaque form. Rebuilding from arguments makes a rebuild mismatch detectable
  (the origin check) rather than silent.
- **Parallel children:** rejected for now. Serial matches the driver and keeps the peak at one check. A bounded pool is
  a later step if wall time becomes the bound.
- **`multiprocessing` fork workers:** rejected. Fork inherits the parent's heap and is unsafe with threads on macOS, and
  spawn is the same fresh interpreter with less control over argv, stdin and exit codes.

## Revisit trigger

Revisit when a national-scale isolated run records a dead-check fail row (a single check alone exceeding the host's
memory), when a single check's `elapsed_s` exceeds 4 h on a national candidate, when the isolated suite's wall time
exceeds the in-process suite's by more than 25 % on the same candidate, when a fixture or composed caller needs isolation
with an injected seam, or when a third store kind (other than a local dir or `gs://`) backs the registry.
