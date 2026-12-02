# D-P37.65a-21 (part) — source-page and dsrc-rest figure pointers resolve

## Why

The D-P37.65a-1 live-5 fifth re-cut's V6 failed 4,186 figures (all classified in `docs/build/runs/P37.65a-live-5.md`, on `r11/P37.65a-live-5`). 3,946 are pointers that cannot resolve: `/sources/<source_id>/…` into `transparency/sources.json`, whose `sources` is a list (1,476); `/volatility/…` and `/staleness/…` with no row step into `transparency/freshness.jsonl`, served as an array of rows (2,460); and `dsrc-rest`, a remainder pointed at the total (10).

## What

- `sourceRowPointer(id)` / `freshnessRowPointer(id)` (`web/src/lib/source-page.ts`) return the row's index in the served document; an absent row throws. The nine pointer sites on `/sources/[id]/` and `/sources/[id]/dossiers/` use them.
- `dsrc-rest` points at the `/sources` list it is derived from, as `dsrc-top-sources` already does. V6 treats a list as a derivation root (resolution checked, no recompute), so this figure is no longer value-checked.

- `/quality/` omits the `checks-passing` figure when no quality report is bound; before, it showed a default 0.

## Verification

- `vitest run`: 1,440 passed, including three new cases that resolve each pointer in the payload the artifact route serves. `astro check`: 0 errors. `check:paths`, `check:figures`, `check:dsrc` pass on a fixture build (528 pages).
- The verifier's own `_json_pointer` over that build: of 14 in-scope figures, 9 equal, 5 derivation roots, 0 misses.
- The no-report branch of `/quality/` was built once with the report forced to null (edit not in this PR).
- In #5's served artifacts, `sources.json` (614) and `freshness.json` (478) keep the export's row order.

Not verified: V6 over a real export build. The e2e, `check:perf` and the rest of `npm run check` were left to CI.

## Not covered

Dossier `row-what-is-deployed` (232) and `basis-rows` (2) stay a recorded residual (operator, 2026-12-02). The 4 entity counts still need a decision: no served artifact carries them.

🤖 Generated with [Claude Code](https://claude.com/claude-code)
