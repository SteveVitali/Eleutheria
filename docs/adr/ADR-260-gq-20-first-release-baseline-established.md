# ADR-260 — GQ-20 on the first release: a "baseline established" pass keyed on two signals

- Date: 2026-12-06
- Status: accepted (engineering + records; no release is promoted and no registry or bucket is touched by this change —
  promotion is not authorised by the decision it implements)
- Ticket: none — the D-P37.65a-1 ninth-cut preparation, obligation D-P37.65a-25 (`docs/tickets/DEFERRALS.md`)
- Base: `r11/ops-v15-quality-scans` (PR #610)
- Authority: the operator, 2026-12-06, AskUserQuestion in the D-P37.65a-1 orchestration session — selection
  **"B: baseline-established (Recommended)"**, answered 2026-12-06T19:09:30Z; recorded as the GATE DECISIONS `decision`
  row of 2026-12-06T19:09Z for D-P37.65a-1 (branch `r11/P38.3c-round11-integration-plan-2`). The options packet the
  selection answered is agent-drafted research (`~/sig-work/gq20-options.md`, option B), not a decision record
- Relates: ADR-154 (the suite; decision 4, V15), ADR-204 (the outcome vocabulary; `not_evaluable` enforce fails closed),
  ADR-205 ("GQ-20 stays `enforce`"), SIG-CONF-007, SIG-ENG-042, SIG-REL-007, TX-14 / P36.67 (`exports.release_changes`)

## Context

GQ-20 is the registry's release-diff check: id retention of at least 99.9 %, every per-dossier delta beyond 5 % explained,
the top-N changes listed, per-check deltas carried. Its population is "candidate vs previous release", it is R-placed,
`enforce`, B1, with no fixing row. It never had an evaluator: `ops.quality.SEAM_DEFERRALS` named a "consumes the V14 diff"
seam that was never wired (V14 computes no retention share and writes nothing the quality runner reads). So every R run
reported GQ-20 `not_evaluable`, `run_release_gate` treated that as blocking (ADR-204), and V15 failed on any release.

On a first release the population is structurally empty: there is no previous release to retain ids from. Four signals in
the system say "first release", and they are not equivalent. V14's `deltas.baseline = null` and the classifier's
`first-release` trigger both conflate "no prior latest" with "baseline tree unreachable". The TX-14 changes index
(`r/<pub>/transparency/changes/index.json`, `sig.release-changes/1`, written by every release build) says
`baseline: true` / `previous: null` when no previous release was presented to the build. The release registry is the
only place that records whether any publication was ever promoted.

The changes index alone is not enough. `sig-ops release build` (`release_pipeline.verb_build`) calls
`exports.release.build_release` without a `previous_release`, so every pipeline-built candidate writes `baseline: true`
today, a second release included. Only `sig-exports release --changes-against` presents a previous tree. The registry
signal is therefore what keeps a later release from passing as a first one.

## Decision

1. **A first-release-only "baseline established" result for GQ-20.** A small evaluator (`ops.quality.evaluate_gq20`)
   returns it only when BOTH hold:
   - (a) the candidate's changes index is a readable `sig.release-changes/1` document with `baseline: true`,
     `previous: null` and a candidate `publication_id`; and
   - (b) the release registry records **zero** promoted publications other than the candidate. "Promoted" is read from
     every place promotion is written, through the existing `release_pipeline.Store` (read and list only): the journal's
     `promoted` events, each `registry/conf/<gen>/latest.json` pointer and the current generation's `promoted.map`,
     `registry/latest.json`, and `registry/catalog.json` entries whose `state` is `promoted`, `superseded`,
     `rolled-back-from` or `withdrawn-whole`, or that carry no `state` at all (the older exports-layout catalog lists a
     publication only once it is activated). The registry must also hold at least one journal event for the candidate,
     so an empty or wrong registry path cannot read as "zero promoted".
2. **Every other case fails closed, as today.** An absent, unreadable, ambiguous (several under the scan dir) or
   wrong-schema changes index; no registry; an unreadable registry object; a registry without the candidate's journal;
   the two signals disagreeing (a lost baseline); and an index that names a previous release (a second release, while
   no full evaluator exists) all record `not_evaluable` naming the owed evaluator, and the enforce gate blocks.
3. **Representation: `pass` with `detail.basis = "baseline-established"`, not a fifth outcome.** The row is
   `outcome: "pass"`, `offered: 0`, `evaluated: 0`, `measured: null` (no retention figure is asserted), and its `detail`
   records both signals and their values: `signals.changes_index` (path, schema, `publication_id`, `baseline`,
   `previous`, `totals`) and `signals.registry` (store, `promoted_publications`, `promoted`, per-source lists,
   `conf_generation`, `candidate_journal_events`). `exports.quality.baseline_established_outcome` is the only
   constructor and refuses any other check or incomplete evidence. `run_release_gate` honours such a row only for GQ-20
   and only when its evidence shows `baseline: true`, `previous: null`, `promoted_publications == 0` (an int) and an
   empty `promoted` list; any other row claiming the basis is blocking and listed as `invalid_baseline_established`.
   The gate record gains `baseline_established` / `invalid_baseline_established`; V15 (`release_verify.check_v15`)
   carries both in its evidence and names the first-release basis in its detail line.
   - **Why not a new outcome value.** ADR-204's `pass | fail | not_evaluable | unbaselined` vocabulary is closed and
     is read in more places than the gate: `summarize`, the `/quality/` page (`web/src/lib/quality.ts` validates the
     four values and rejects any other, which would fail the page) and the probe-run consumers. A fifth value would need
     each changed together and a schema decision. A `pass` with an explicit basis changes only the gate and V15, keeps
     ADR-204's vocabulary unchanged, and the gate still refuses the basis anywhere it is not earned.
4. **CLI.** `sig-ops quality run` gains `--changes-index` (default: the single `r/*/transparency/changes/index.json`
   under `--scan-dir`) and `--registry` (a local dir or `gs://<bucket>`, env `SIG_RELEASE_REGISTRY`, opened with the
   existing `release_pipeline.open_store`; no new network code). Without `--registry`, GQ-20 stays `not_evaluable`.
5. **The full evaluator is owed before the second release.** Deferral **D-P37.65a-34 (registered by the orchestrator)**:
   the full GQ-20 evaluator — retention share from the TX-14 totals, per-dossier delta explanations, the top-N list and
   per-check deltas — and a `verb_build` that presents the previous release to the changes diff. It must land before
   the second release's verify, or that verify fails on GQ-20 exactly as it did before this ADR.

## Consequences

- A first release whose two signals agree no longer fails V15 on GQ-20. That is the only gate change. Other R-placed
  enforce checks are unaffected: GQ-10, GQ-14, GQ-27, and GQ-15/GQ-24 without a DSN, may still keep V15 red on the ninth
  cut. The decided fallback for that case (a Class S waiver with the measured report attached) is unchanged.
- The rule cannot recur. Once any release is promoted, signal (b) is permanently false, so every later GQ-20 run is
  `not_evaluable` until D-P37.65a-34 lands.
- **SIG-ENG-042.** The pass rests on a positive, recorded condition (an empty candidate set, attested by two
  independent signals), not on "ran and saw nothing" over a non-empty set. The row reports `offered: 0` and
  `evaluated: 0` truthfully, and the basis says why.
- **SIG-CONF-007 / SIG-REL-007.** These are not weakened: GQ-20 stays `enforce` (ADR-205), and V15 passes rather than
  skips.
- **Not decided here (recorded for D-P37.65a-34 or a later ADR):**
  - **Whether `superseded` removals count against retention.** A TX-14 `removed` row with reason `superseded` means the
    entity survives under a different record key. Whether that row counts against the 99.9 % retention share is a
    definitional question for the full evaluator. The operator's selection did not answer it, and this ADR does not
    either.
  - **ADR-154 decision 4 and `run_release_gate` disagree.** ADR-154 d.4 says the first model release's gate is "0
    ratchet regressions and 0 failures on checks that landed rows have flipped to `enforce`", with residual misses as
    readout known-issue lines. The gate code blocks on every `enforce` failure or `not_evaluable`, seeded or flipped,
    and the registry has no machine-readable "flipped by row X" field. This ADR changes the gate for GQ-20's
    first-release case only. It does not resolve the mismatch.

## Alternatives considered

- **Implement the full evaluator now, with no first-release rule (option A):** rejected for now. On a first release the
  population is empty, so the full evaluator would still return `fail` or `not_evaluable`. It is owed by D-P37.65a-34.
- **`not_evaluable` with a reserved reason the gate excludes:** rejected. It keeps a non-result looking like a non-result
  while letting it pass. An explicit `pass` with a checked basis says what happened.
- **Gate only flipped enforce checks on the first model release (option C, ADR-154 d.4's wording):** not chosen. It
  needs a registry schema field, and it stops every seeded enforce R check from gating, not only GQ-20.
- **Demote GQ-20 to ratchet with a pending baseline (option D):** not chosen. It stops GQ-20 gating on every release
  until a re-flip, and it contradicts ADR-205.
- **Key on the changes index alone:** rejected. Every pipeline build writes `baseline: true` today (see Context), so a
  second release would pass.

## Revisit trigger

- **Before the second release's verify:** D-P37.65a-34's full evaluator must have landed. If it has not, that verify
  fails on GQ-20 by construction. Record the evaluator's ADR or landing row here.
- When D-P37.65a-34 decides whether `superseded` removals count against retention, or any ADR resolves the ADR-154
  decision 4 / `run_release_gate` mismatch.
- When `verb_build` starts presenting the previous release to the changes diff. Signal (a) then becomes informative on
  its own, so re-check that the two signals still agree on every first-release fixture.
- Any proposal to extend `baseline-established` to another check, or to widen ADR-204's outcome vocabulary instead.
- A registry layout change that adds a new place where promotion is recorded. `registry_promoted_publications` must read
  it, or signal (b) under-counts.
