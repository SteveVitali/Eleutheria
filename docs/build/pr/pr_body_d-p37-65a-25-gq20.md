# D-P37.65a-25 / ADR-260 — GQ-20 first release: a "baseline established" pass keyed on two signals

## Why

GQ-20 (release-diff id retention) is an R-placed `enforce` check that never had an evaluator. Every R run reported it
`not_evaluable`, and `run_release_gate` treats that as blocking (ADR-204), so V15 failed on any release, including the
first, where there is no previous release to retain ids from.

On 2026-12-06 the operator selected **"B: baseline-established (Recommended)"** (AskUserQuestion, answered
2026-12-06T19:09:30Z). It is recorded as the GATE DECISIONS `decision` row of 2026-12-06T19:09Z for D-P37.65a-1 on
`r11/P38.3c-round11-integration-plan-2`. This PR implements that decision and authors ADR-260. Promotion is not
authorised.

## What

- **`ops.quality.evaluate_gq20`** returns a pass only when BOTH signals hold:
  - (a) the candidate's TX-14 `r/<pub>/transparency/changes/index.json` (`sig.release-changes/1`) says
    `baseline: true` / `previous: null`;
  - (b) the release registry records zero promoted publications other than the candidate. The count covers the
    journal's `promoted` events, the conf generations' pointers and `promoted.map`, `registry/latest.json`, and
    `registry/catalog.json` entries that are promoted, superseded, rolled back or withdrawn, or that carry no `state`
    (the older layout). The registry must also hold the candidate's journal, so an empty or wrong path cannot read as
    "zero". The registry is read through the existing `release_pipeline.Store` (`read`/`list` only); no network code
    is added.
- **Every other case stays `not_evaluable` and fails closed**, naming the owed full evaluator (D-P37.65a-34):
  - a missing, unreadable, ambiguous or wrong-schema index;
  - no registry, an unreadable registry object, or a registry without the candidate's journal;
  - the two signals disagreeing;
  - an index that names a previous release.
- **Representation: `pass` with `detail.basis = "baseline-established"`**, not a fifth outcome value. The row has
  offered 0, evaluated 0 and `measured: null`, and `detail.signals` records both inputs and their values.
  - A new outcome value would also have to change `summarize`, the probe-run consumers, and `web/src/lib/quality.ts`,
    which validates the four outcome values and would fail the `/quality/` page on a fifth.
  - `exports.quality.baseline_established_outcome` is the only constructor. It refuses any check other than GQ-20
    and any evidence missing a signal.
  - `run_release_gate` honours the basis only for GQ-20 with both signals in the row's evidence. Any other row
    claiming the basis blocks and is listed as `invalid_baseline_established`. The gate record gains
    `baseline_established`.
- **V15** (`check_v15`) carries `baseline_established` / `invalid_baseline_established` in its evidence and names the
  first-release basis in its detail line.
- **CLI:** `sig-ops quality run` gains `--changes-index` and `--registry`.
  - `--changes-index` defaults to the single `r/*/…/index.json` under `--scan-dir`.
  - `--registry` takes a local dir or `gs://…` and defaults to env `SIG_RELEASE_REGISTRY`.
- **Regenerated:** the committed fixtures whose GQ-20 reason text changed.
  - `exports/src/exports/data/quality_page.json` (`scripts/eval/run_quality_page.py`).
  - `exports/src/exports/data/streaml_acceptance.json` and `docs/build/reports/P37.67_streaml_acceptance.md`
    (`scripts/eval/run_streaml_acceptance.py`). The `generated_at` stamp was restored, since the test pins
    regeneration at the committed stamp.

## ADR-260 and records

- `docs/adr/ADR-260-gq-20-first-release-baseline-established.md`: Context, Decision, Consequences, Alternatives and
  Revisit trigger (including "before the second release's verify").
- Two questions are recorded in Consequences and the Revisit trigger, and are **not decided**, because the operator's
  selection did not decide them:
  - whether `superseded` removals count against retention;
  - the mismatch between ADR-154 decision 4 ("flipped checks only") and `run_release_gate`.
- Deferral **D-P37.65a-34 (registered by the orchestrator)** covers the full id-retention evaluator, plus a
  `verb_build` that presents the previous release to the changes diff. It is owed before the second release.
  `docs/tickets/DEFERRALS.md` is not edited here.
- Register: an ADR-260 row (quiet, BL-087). ADR-204's row moves to `fired-answered(ADR-260)`: its trigger is "a check
  needs an outcome the four-value vocabulary cannot express". ADR-154 and ADR-205 triggers do not fire, because no
  baseline or threshold is loosened and GQ-20 stays `enforce`.
- Also updated: the Appendix F row (spec rebuilt with `BUILD.sh`), BL-087 sources (`BACKLOG.md` regenerated), the ADR
  index and the CHANGELOG.

## Finding worth knowing

`release_pipeline.verb_build` calls `build_release` without `previous_release`. As a result, **every
pipeline-built candidate writes `baseline: true` today, a second release included**. Only
`sig-exports release --changes-against` presents a previous tree. Signal (b) is what keeps a second release failing
closed. That is why the evaluator requires both signals, and why `verb_build` is named in D-P37.65a-34.

## Evidence

- `tests/ops/test_quality_gq20.py` (new, 24 tests):
  - A first release with both signals is a baseline-established pass with offered/evaluated 0 and `measured` null,
    and both signals' values are in the evidence. The gate passes.
  - The candidate itself already promoted (P posture) is still a baseline.
  - The index says baseline, but the registry has a promoted publication via the catalog, journal, `latest.json`,
    conf generation or legacy state-less catalog. Each case is `not_evaluable`, "signals disagree", and the gate fails.
  - A `never-promoted` catalog entry does not count.
  - A missing index, a named-but-absent index, ambiguous indexes, no registry, or a registry without the candidate's
    journal all fail closed.
  - An index with `baseline: false` (a second release) is `not_evaluable` naming D-P37.65a-34, and the gate fails, as
    today.
  - `baseline_established_outcome` refuses GQ-14. The gate blocks rows that claim the basis with the wrong id, no
    signals, `baseline: false`, `promoted_publications` 1, or `False` (a bool, not an int).
  - The R-placement runner and `sig-ops quality run --changes-index --registry` dispatch GQ-20 to the evaluator.
  - V15 passes a report carrying the result (`evidence.gate.baseline_established == ["GQ-20"]`), and fails one whose
    registry signal is altered.
- Gates (real exit codes):
  - `ruff check` and `ruff format --check` on the touched Python files: 0 and 0.
  - `uv run mypy -p ops -p exports`: 0 (199 files).
  - `uv run pytest -q tests/ops/`: 0 (2700 passed, 2 skipped; the skips are the web build legs, which need npm).
  - `uv run pytest -q tests/exports/ -k "quality or streaml"`: 0.
  - `uv run python docs/build/tools/adr_triggers.py check`: 0 (256 rows OK).
  - `uv run pytest -q tests/unit/test_policy_adrs.py`: 0 (257 passed).
  - `make docs-check`: 0.
  - `tests/db` was not run. This PR touches no `db/` code or migrations.

🤖 Generated with [Claude Code](https://claude.com/claude-code)
