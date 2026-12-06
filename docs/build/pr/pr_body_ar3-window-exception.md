## Summary

ADR-263 is a one-time, scoped exception to the AR-3 window for D-P37.65a-1's ninth re-cut. It adds a recorded,
format-checked `--window-exception <REF>` flag, so the full release can run inside this month's AR-3 window without
being mislabelled as a takedown. `--emergency` is reserved for takedowns. Promotion still needs the operator's
verbatim HG-11 go at the D-P37.65b-1 readout.

**Authority.** The operator, 2026-12-06:

- 23:15:40Z: "why can't we make whatever amendments are needed to just get a full release as soon as we're able?"
- 23:17:15Z: confirmed by the AskUserQuestion selection "Yes, I approve promotion at readout (Recommended)".

The decision is recorded as the GATE DECISIONS `decision` row 2026-12-06T23:17Z on
`r11/P38.3c-round11-integration-plan-2`. It is staged there with its pre-authorization row, and the operator signs it
(OP-25). This PR adds no gate record.

## Code

- `exports/src/exports/release_identity.py`
  - `assert_not_frozen(t0, *, emergency=None, window_exception=None)` and a new `check_window_exception`.
  - The REF must match `^ADR-\d{3} @ \d{4}-\d{2}-\d{2}T\d{2}:\d{2}Z$` exactly: `re.ASCII`, `fullmatch`, so a
    trailing newline is refused. For this exception the REF is `ADR-263 @ 2026-12-06T23:17Z`. Anything else is
    refused with a clear message, whenever T0 falls.
  - A valid REF lifts only the monthly batch window. The daily 03:00–06:30Z band is checked on its own, because inside
    the monthly window `freeze_window` reports the monthly window first. The exception can never hide the band.
  - `freeze_window`'s labels and the `--emergency` path are unchanged byte for byte.
- `sig-exports build --from-spine --window-exception REF`: the export note gets a `[window-exception: REF]` prefix,
  in the same way as `[emergency: …]`.
- `sig-ops release cut --window-exception REF`: the `cut` event records `window_exception` next to `emergency`. It is
  `null` when unset.
- `ops/src/ops/release_classify.py`: a cut that carries `window_exception` is Class S, with its own trigger
  `window-exception-cut` on the `cut-provenance` check. `replay-or-emergency-cut` is unchanged.
- `ops/gcp/export.sh`: `SIG_EXPORT_WINDOW_EXCEPTION` → `--window-exception "…"`, mirroring `SIG_EXPORT_EMERGENCY`.

## Deliberately unchanged

- **`ops/src/ops/release_cadence.py`.** `evaluate` reads `freeze_window` to decide whether the *scheduled*
  (automatic) cut should start. The exception is an operator-invoked lift for one cut. It is not a schedule change, so
  the cadence lane must keep reporting `frozen` and must never start a cut on the strength of it. Two layers, one
  rule: the operator path is the only place the REF binds.
- **`sig-ops quality run --placement R`.** It has no in-code window refusal: ADR-262's Window clause is a procedural
  `date -u` check. ADR-263 lifts that clause as a record for this cut's single R run, under the same bounds: never
  03:00–06:30Z, and only after the day's scheduled `sig-pg` executions have completed. No flag is needed.
  `ops/src/ops/quality_job.py`'s `suppression_reason`/`leg_window_reason` bind only the nightly M probe and its
  deploy legs (`ops/gcp/quality-probe.sh`'s `assert_window`). Those stay unchanged.

## ADR-263 and bookkeeping

- `docs/adr/ADR-263-one-time-ar3-window-exception-for-the-ninth-re-cut.md` (accepted, 2026-12-06), covering:
  - scope (a)–(e) and the bounds on the GCE-10 export;
  - what is never lifted: the daily band, append-only, V12;
  - the expiry: the D-P37.65b-1 readout or 2026-12-13T12:00Z, whichever is first;
  - consequences: the release is as-of mid-month, without camreg batches 02–08 or the day 7–13 monthly sources;
  - alternatives: wait, or `--emergency` (which mislabels the release);
  - `## Revisit trigger`.
- The ADR lists the IAM that ADR-262 declares for the impersonated R run, including `roles/cloudsql.client` on
  `sig-quality-probe-rt`, under (a)'s non-DB steps. Nothing is applied here.
- The trigger row in `ADR_TRIGGERS.csv` (`adr_triggers.py check` green).
- The Appendix F row, and the spec rebuilt with `BUILD.sh`.
- `ADR-263` added to BL-087's sources, and `BACKLOG.md` regenerated.
- The ADR index regenerated. A hand-kept Notes line reserves ADR-258…ADR-262, the ninth-cut branches not yet on main
  that ADR-263 cites (ADR-259/261/262). This is the index's existing reserved-number convention.
- A CHANGELOG entry.

Nothing hosted was touched. No IAM, secret, DB or job change was made. Every hosted step the ADR permits still runs
under its own operator go.

## Tests

`tests/ops/test_ar3_window_exception.py` (offline, 55 cases) covers:

- monthly window + valid REF → allowed, including its first and last minute;
- daily band + valid REF → refused, both on its own and inside the monthly window, including band edges;
- 14 malformed REFs → refused, inside and outside windows;
- outside the windows → unaffected;
- `--emergency` messages and behaviour → unchanged;
- the exports CLI, with a pinned clock and stubbed DB:
  - the note prefix;
  - refusal in the daily band;
  - refusal in the monthly window without the flag;
  - a bad REF refused before any DB read;
- `release cut`: the event carries `window_exception` (`null` when unset); nothing is journalled on refusal;
- `run_verb` forwarding;
- `classify`: window-exception → Class S `window-exception-cut`; the emergency classification is unchanged;
- `export.sh --check run` renders the flag when set and omits it when unset.

## Gates

Real exit codes, run locally in the worktree:

| gate | exit |
|---|---|
| `make lint` | 0 |
| `make format-check` | 0 |
| `make typecheck` | 0 |
| `make verify-gen` | 0 |
| `uv run pytest -q` over `test_ar3_window_exception`, `test_release_identity`, `test_release_classify`, `test_release_cadence`, `test_p34_21b_export_legs`, `test_release_pipeline`, `test_policy_adrs` (488 passed) | 0 |
| `make docs-check` | 0 |
| `uv run python docs/build/tools/adr_triggers.py check` | 0 |
| `uv run python docs/build/tools/check_trailers.py --range origin/main..HEAD` | 0 |
| `scripts/docs/check-build-memory.sh . --range origin/main..HEAD` (history mode) | 0 |

🤖 Generated with [Claude Code](https://claude.com/claude-code)
