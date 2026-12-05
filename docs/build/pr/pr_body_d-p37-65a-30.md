# D-P37.65a-30 / ADR-257 — national-scale page overages as bounded measured gaps; V11 binds class rows by the site manifest

## Why

On the seventh re-cut `p-7cb92041…` (D-P37.65a-1), the uncapped V11 run passed zero-JS and axe (0 serious). The budgets
leg failed with **535** documents over their ratified ceiling:
- **508** are source-table pages (`/sources/`, `/sources/sort/**`, `/sources/by/**`, `/sources/page/**`; max 454,795 B
  against 153,600 B);
- **27** are spread across 9 single-index families:
  - `/data/` 736,537 B;
  - `/releases/<pub>/data/` 652,368 B;
  - `/entity/org/` 485,723 B;
  - `/coverage-metrics/`;
  - watch items;
  - the unresolved dossier's source views;
  - `/search/` (T2);
  - `/research-queue/`.

ADR-155 makes the budgets law, so recording these needs an ADR that amends it.

Operator decision (2026-12-05, AskUserQuestion): "Record gaps via ADR + fix forward (Recommended)". The GATE DECISIONS
row `2026-12-05T02:40Z` is staged for the operator's signature.

## What

- **ADR-257.** Thirteen `national`-scoped `documentMaxBytes` rows in `web/tests/e2e/page-budgets.json`:
  - 6 exact rows and 7 rows on registered class patterns;
  - each at its measured max, with a regression bound about 10 % above it;
  - each with deferral `D-P37.65a-30` and a named owner;
  - **no ratified ceiling changes**.
- **Coverage rule** (`page-budget-check.ts` `measuredGapProblems`). A class row over a pattern that `dist/` also emits is
  admitted only when it is a national release-tree row (`isReleaseTreeClassGap`: tagged `measure: "release-tree"`).
  Every other class row over an emitted pattern still fails. No `dist/` leg and no generated Lighthouse config binds a
  release-tree row, so `dist/` pages keep the ratified ceiling and the smaller national CI build never reads the rows
  as stale.
- **V11** (`ops/release_verify.py`):
  - a v/ or s/ page binds a class row when the tree's `page-types.json` classifies it under that exact pattern, so the
    registry's own specificity decides;
  - `releases/` pages fall back to `_registry_pattern_matches`, which mirrors `page-types.ts`;
  - `/r/**` keeps ADR-254's record-dossier binder.
- **Lighthouse.** The regenerated `web/lighthouserc.national.json` gates `/search/`, `/sources/` and `/coverage-metrics/`
  at the bound, with the ratified ceiling as a warn twin. This is the existing `/map/` machinery.
- **ADR bookkeeping.** Trigger register row, Appendix F row plus the rebuilt spec, the BL-087 home, and the ADR index.

## Evidence

- `tests/ops/test_release_verify{,_b}.py`: 133 passed. New tests cover:
  - a manifest-classified page bound at 200 KB and failed at 260 KB;
  - a page in another class that keeps the ceiling;
  - parity cases for the registry matcher;
  - the binder's precedence.
- `web/tests/unit/page-budgets.test.ts` and `lhci-generated.test.ts`: 33 passed. New tests:
  - admit a national release-tree class row;
  - reject unscoped, export-scoped and wire-tagged class rows over an emitted pattern;
  - pin the committed class rows.
- Real data: V11 re-run uncapped on the #7 tree with this branch. The result is in the `r11/P37.65a-live-5` journal.

🤖 Generated with [Claude Code](https://claude.com/claude-code)
