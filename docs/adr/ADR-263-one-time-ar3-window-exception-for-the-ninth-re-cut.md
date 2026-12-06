# ADR-263 — One-time AR-3 window exception for D-P37.65a-1's ninth re-cut (`--window-exception`)

- Date: 2026-12-06
- Status: accepted (engineering: a new, format-checked `--window-exception <REF>` flag plus tests. No production
  mutation is made by this change. Every hosted step it permits still runs under its own operator go, and promotion
  still needs the operator's verbatim HG-11 go at the D-P37.65b-1 readout)
- Ticket: none. The D-P37.65a-1 orchestration (the ninth re-cut), feeding the D-P37.65b-1 readout
- Base: `main` (`64e95c72`)
- Authority: the operator, 2026-12-06, in the Claude Code orchestration session. Instruction at 23:15:40Z: "why can't
  we make whatever amendments are needed to just get a full release as soon as we're able?". Restated and confirmed
  by the AskUserQuestion selection "Yes, I approve promotion at readout (Recommended)" at 23:17:15Z. Recorded as the
  GATE DECISIONS `decision` row 2026-12-06T23:17Z for D-P37.65a-1 on `r11/P38.3c-round11-integration-plan-2` (staged
  there with its pre-authorization row; the operator signs the commit, OP-25)
- Amends: AR-3 (`docs/build/reports/OPERATING_MODE_R11.md` §7), for this chain only, within the bounds below; and
  the workstation R-placement quality run's Window clause, for this ninth re-cut's single run only (Decision 1 (d))
- Relates: ADR-259, ADR-261, ADR-262 (the ninth cut's prerequisites; this ADR amends ADR-262's Window clause as set
  out in Decision 1 (d), recorded here because ADR-262 is not yet on main), ADR-175 (the export leg is AR-3-bound),
  ADR-173 (the hosted runtime), ADR-161 (the §3.3 clock guards and `--emergency`)

## Context

AR-3 forbids any hosted DB write, schema change or job image roll during the monthly batch window (day 6 00:00Z →
day 13 12:00Z) and the daily 03:00–06:30Z band. Only emergency takedowns are exempt. The code enforces it in
`exports.release_identity.assert_not_frozen`, which both `sig-exports build --from-spine` and `sig-ops release cut`
call; `--emergency <reason>` is the only lift.

D-P37.65a-1's ninth re-cut is ready to run except for the window. Its remaining legs are the `sig_audit` provisioning
from ADR-261 (a grant deploy plus a role password), a one-off export image for an ephemeral GCE exec VM, the GCE-10
national export, and the release legs through `verify`. Waiting for the window to close (2026-12-13T12:00Z)
puts promotion at about 12-15/16. The operator asked for the full release as soon as possible, with promotion still
gated on the HG-11 go at the D-P37.65b-1 readout.

`--emergency` would lift the window today, but it records the release as a takedown. The cut event, the export note
and Class S classification would all describe it falsely. A release needs its own recorded flag.

## Decision

**1. The exception's scope.** Inside the 2026-12 monthly batch window only, for D-P37.65a-1's ninth re-cut only, AR-3
is lifted for:

- (a) the `sig_audit` provisioning: its DB writes (ADR-261's grant deploy and the role password) and its non-DB
  steps. The non-DB steps are the `sig-audit-password` secret and its value, and the IAM that ADR-262 declares for the
  impersonated R run: `roles/cloudsql.client` on `sig-quality-probe-rt`, that account's other declared grants (the
  accessor on `sig-audit-password`, the conditioned create-only grant under `ops/probes/`), and the operator's Token
  Creator on that one account. The operator applies each under its own go. This change applies no IAM;
- (b) building and pushing the one-off export image for the ephemeral GCE exec VM. This is not a Cloud Run job image
  roll: the `sig-export` job is not touched;
- (c) the GCE-10 national export (`sig-exports build --from-spine`), within these bounds:
  - it starts at or after 07:00Z, and only once every scheduled job execution of that day that touches `sig-pg` has
    completed, read back from the scheduler and its executions;
  - it never overlaps the daily 03:00–06:30Z band;
  - DB probes run serially. `sig-pg` is `db-custom-1-3840` (1 vCPU, 3.75 GB), and the GCE-9 concurrent probes
    OOM-restarted it once;
  - a Cloud SQL OOM/restart watcher runs for the whole build;
  - an AR-2 on-demand backup is confirmed first;
  - any `sig-pg` OOM or restart stops the leg;
- (d) `release cut`, build, dists, sites, stage, the R-placement quality run (ADR-262) and the single
  `release verify --mode S --isolate-checks --apply`. For that one R-placement run, ADR-262's Window clause ("never
  inside the monthly batch window", and the first run only after 2026-12-13T12:00Z) is lifted under the same bounds as
  (c): never 03:00–06:30Z, and only after every scheduled job execution of that day that touches `sig-pg` has
  completed. ADR-261's hosted steps in (a) must still have landed first. The nightly M-placement scheduled probe is
  unchanged: its cron, its in-job suppression and its legs still respect both windows;
- (e) the "promotion only after 2026-12-13T12:00Z" bar is lifted for this candidate only. Promotion still needs the
  operator's verbatim HG-11 go at the D-P37.65b-1 readout.

**Never lifted:** the daily 03:00–06:30Z band; append-only (no `UPDATE`/`DELETE`); V12, which is never waivable.

**Expiry:** at the D-P37.65b-1 readout or at 2026-12-13T12:00Z, whichever comes first. After that no leg may pass a REF
naming this ADR. The code checks the REF's form, not whether its exception is still live, so expiry is held by this
record and the operator's go on each leg, not by the flag.

**2. The flag.** `--window-exception <REF>` on `sig-exports build --from-spine` and `sig-ops release cut`.
`ops/gcp/export.sh` maps `SIG_EXPORT_WINDOW_EXCEPTION` to it, in the same way as `SIG_EXPORT_EMERGENCY` →
`--emergency`. `assert_not_frozen(t0, *, emergency=None, window_exception=None)` applies these rules:

- **REF format.** The REF must name the governing ADR and the signed GATE DECISIONS row. It must match
  `^ADR-\d{3} @ \d{4}-\d{2}-\d{2}T\d{2}:\d{2}Z$` exactly (ASCII digits, whole string). For this exception the REF is
  `ADR-263 @ 2026-12-06T23:17Z`. Any other value is refused with a message naming the format, whenever T0 falls.
- **Monthly window only.** A valid REF lifts only the monthly batch window. The daily band is checked separately,
  because inside the monthly window `freeze_window` reports the monthly window first. A REF therefore never hides
  the band: T0 inside 03:00–06:30Z is refused.
- **Recorded, never hidden.** The export note gets a `[window-exception: REF]` prefix, in the same way as
  `[emergency: …]`. The `cut` event records `window_exception` next to `emergency`. It is `null` when unset.
- **Class S.** `release_classify` treats a cut that carries `window_exception` as Class S, with its own trigger id
  `window-exception-cut` on the `cut-provenance` check.
- **`--emergency` is unchanged** in behaviour, messages and trigger (`replay-or-emergency-cut`).

**3. The quality run needs no code change.** `sig-ops quality run --placement R` has no in-code window refusal.
ADR-262's Window clause is procedural: the RUNBOOK's `date -u` check before the run. So `--window-exception` is not
added there, and this ADR lifts that clause as a record. The window code in `ops/src/ops/quality_job.py`
(`suppression_reason`, `leg_window_reason`) binds only the nightly M probe (`sig-ops quality nightly`) and the probe's
deploy legs (`sig-ops quality job window`, `ops/gcp/quality-probe.sh`'s `assert_window` on `job`, `trigger`,
`alerts-binding` and `baseline`). None of those is the R run, and all stay unchanged.

**4. `release_cadence` is deliberately unchanged.** `release_cadence.evaluate` reads `freeze_window` to decide
whether the *scheduled* (automatic) cut should start. Its `frozen` decision must stay true inside the window. The
exception is an operator-invoked, single-cut lift for one named chain. It is not a schedule change, so the cadence
lane never starts a cut on the strength of it. The operator path (`release cut --window-exception`) is the only place
the exception binds. The cadence record still truthfully reports `frozen` for the window.

## Consequences

- The ninth re-cut can run, and be promoted at the readout, inside the 2026-12 window instead of about 6 days later.
- **The release is as-of mid-month.** It does not carry camreg batches 02–08 or the monthly sources that land on days
  7–13. Its as-of states this honestly, and the next routine cut carries them.
- The candidate is Class S by its cut provenance (`window-exception-cut`), so it goes through the signed-readout path
  even if every other R-column check would be R.
- Every artifact of the run names the exception: the export note, the cut event and the classification trigger. A
  later reader can tell a window-exception release from a takedown and from a scheduled cut.
- ADR-262 is on the #619 branch (`r11/db-sig-audit-quality-grants`), not yet on main. When it lands, its
  `## Status updates` gains an "Amended by ADR-263 (2026-12-06)" line, in the same way as ADR-202's for ADR-262.
- The flag stays in the code after this exception expires. Any later use needs a new ADR and a new signed row, and
  the REF names both.

## Alternatives considered

- **Wait for the window to close.** That is about 6 days later, with promotion around 12-15/16. The operator rejected
  this ("as soon as we're able").
- **`--emergency`.** It lifts the window today with no code change, but it labels a release as a takedown in the export
  note, the cut event and the Class S trigger, and it would also lift the daily band. Rejected because it mislabels.
- **A free-text reason (like `--emergency`).** A required ADR + signed-row format makes each use traceable to a
  decision that can be checked. Rejected.
- **Changing `release_cadence` to honour the exception.** That would let the scheduler cut inside the window. Rejected
  (Decision 4).

## Revisit trigger

- Another cut is wanted inside an AR-3 window. That needs a new ADR and a new signed GATE DECISIONS row. This ADR's
  scope is not reused.
- `sig-pg` is resized. The serial-probe and OOM-watcher bounds in (c) were set for `db-custom-1-3840`.
- The exception's bounds are breached. A `sig-pg` OOM or restart during a window-exception leg stops the leg, and the
  exception is re-judged before any further leg runs under it.
