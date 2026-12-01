## What

The **check-machinery leg** of `D-P37.65a-13`: the third re-cut suite's V11 run recorded `zero_js=fail, budgets=fail, axe=skip · 581,377 violation(s)` over `p-9624930d` — almost entirely check-side false positives. `check_v11` (`ops/src/ops/release_verify.py`) now:

1. **`zero_js` consults the T1 allow-list** — `web/tests/e2e/t1-module-entries.json` (`sig.t1-module-entries/1`, the six ADR-224 `/_kit/sig-*.js` module entries) + `astro-runtime-script-hashes.json` (`sig.astro-runtime-script-hashes/1`, recorded Astro bootstrap inline bodies). A T1 page admits a `type="module"` element whose `src` is a registered entry, or an inline body hashing to a recorded bootstrap — **the same admission `script-policy.spec.ts` applies**, read from the same committed files, never duplicated. T0/unclassified pages stay zero-script; both lists fail closed to empty sets on absent/unreadable files. This collapses the ~4 legal kit mounts per T1 page that produced most of the 581k flags.
2. **`budgets` consults `measured_gaps`** — a `sig.page-budgets/1` `measured_gaps` row binding a route converts its ratified-ceiling document overage into a **recorded measured-gap gated by `regression_bound`** (ADR-254). `/r/**` binds the `/r/<pub>/c/<comp>/entity/<type>/<id>/` T0 record-dossier family only — index furniture under `/r/` keeps the ratified 153,600 B ceiling. `measure:"wire"` and `fixtures`-scoped rows are not evaluable on this static `documentMaxBytes` leg and never bind; unregistered class patterns bind nothing (fail-closed). Fail only when a page exceeds `regression_bound` (4,194,304 on the `/r/**` row) or no row covers the overage.

## Fix (check-side; emit bytes unchanged)

- `ops/src/ops/release_verify.py` — `VerifyContext` gains `t1_entries_path`/`script_hashes_path` test seams; new `_t1_module_entries`, `_bootstrap_script_hashes`, `_script_elements` (`(attrs, body)` pairs; unpaired `<script` opens counted unclassifiable → violation, never dropped), `_script_attr`, `_t1_script_admitted`, `_GAP_CLASS_BINDERS` + `_gap_route_binds`, `_document_gap_rows`/`_document_gap` (scoped `data_source` row outranks unscoped — the `find(scoped) ?? find(unscoped)` precedence of `page-budget-check.ts`). Evidence gains `measured_gaps_recorded`, `measured_gap_reports` ([:20]), `measured_gap_rows` (per-row `pages_bound`/`pages_over_ratified`/`max_measured`), `t1_module_entries` — **loud, never smoothed**. `s/` pages bind gap rows by their snapshot-prefix-stripped site route (byte-identical `v/` twin).
- `tests/ops/test_release_verify.py` — 6 new V11 pins: bound record page → recorded gap not fail; over `regression_bound` → fail; uncovered compartment index → ratified-ceiling fail; allow-listed kit srcs → pass; unlisted src / non-listed inline / classic src → fail; kit src on a T0 page → fail.
- Build records: `D-P37.65a-13` DEFERRALS row **OPEN → PARTIAL** (machinery leg landed; still owed: the mode-S re-run over a re-cut candidate), `D-P37.65a-13:e1` transition in `events.jsonl` (`obligation_events.py check` green), PHASE LOG entry.

## Verify

- ruff clean (also repaired the pre-existing ruff-0.16.4 format drift at `check_v4` — the base file fails `ruff format --check` under the locked 0.16.4)
- mypy clean
- `pytest tests/ops/test_release_verify.py` — **46/46 passed** (15m47s; the earlier 2 stale-fixture V8 failures did not reproduce on this run)

## Expected V11 residual on next re-cut

**~0 real violations** — the ~581k flags collapse to any page over a recorded `regression_bound` plus genuinely non-allow-listed scripts. The axe leg is unchanged (honest skip without a runner). The deferral row stays PARTIAL; its close is the mode-S V11 re-run over the next re-cut candidate.

## Merge note

`docs/build/LEDGER.md` appends the bare-id `D-P37.65a-13` PHASE LOG entry at file end — same one-file conflict posture as sibling legs #586/#587/#592 if the base's log has moved; keep both line sets chronological.
