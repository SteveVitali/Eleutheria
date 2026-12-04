# D-P37.65a-21 (part) — source-page and dsrc-rest figure pointers resolve

## Why

The D-P37.65a-1 live-5 fifth re-cut's V6 failed 4,186 figures (all classified in `docs/build/runs/P37.65a-live-5.md`, on `r11/P37.65a-live-5`). 3,946 are pointers that cannot resolve: `/sources/<source_id>/…` into `transparency/sources.json`, whose `sources` is a list (1,476); `/volatility/…` and `/staleness/…` with no row step into `transparency/freshness.jsonl`, served as an array of rows (2,460); and `dsrc-rest`, a remainder pointed at the total (10).

## What

- `sourceRowPointer(id)` / `freshnessRowPointer(id)` (`web/src/lib/source-page.ts`) return the row's index in the served document; an absent row throws. The nine pointer sites on `/sources/[id]/` and `/sources/[id]/dossiers/` use them.
- `dsrc-rest` points at the `/sources` list it is derived from, as `dsrc-top-sources` already does. V6 treats a list as a derivation root (resolution checked, no recompute), so this figure is no longer value-checked.


- `/quality/` with no quality report bound renders a new copy row, QL-18 (operator-approved wording, recorded `pending` in batch-28 for confirmation), and drops the `checks-passing` figure. With a report, QL-01 renders unchanged.

## Verification

- `vitest run`: 1,440 passed, including three new cases that resolve each pointer in the payload the artifact route serves. `astro check`: 0 errors. `check:paths`, `check:figures`, `check:dsrc` pass on a fixture build (528 pages).
- The verifier's own `_json_pointer` over that build: of 14 in-scope figures, 9 equal, 5 derivation roots, 0 misses.
- Both `/quality/` forms were built: as committed (QL-01, figure present) and with the report forced to null in a scratch edit (QL-18, no figure). `test_p34_11_copy_batch.py`: 9 passed.
- In #5's served artifacts, `sources.json` (614) and `freshness.json` (478) keep the export's row order.

Not verified: V6 over a real export build. The e2e, `check:perf` and the rest of `npm run check` were left to CI.

## Not covered

Dossier `row-what-is-deployed` (232) and `basis-rows` (2) stay a recorded residual (operator, 2026-12-02). The 4 entity counts stay residual (operator, 2026-12-02): the only file carrying them, `labels/sig_graph.jsonl`, is a compartment row stream the artifact route keeps off page-served JSON.

🤖 Generated with [Claude Code](https://claude.com/claude-code)
