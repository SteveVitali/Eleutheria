# D-P37.65a-28 — V6 recomputes text-cell figures by the site's own first-numeral rule

## Why

Release candidate #7 (`p-7cb92041…`, D-P37.65a-1) fails V6 with 238 failures. Run uncapped over the #7 tree, **234** fall
in one class, and none of them is a wrong number:
- 232 dossier rows (dossier page plus print page);
- 2 cases of the express-terms basis sentence on `/sources/`.

Each figure points at a text cell, e.g. `447 of 447 evaluable geolocated site observations in iso3166-1:BD` or
`I accept the express-terms risk for all ≈8,088 currently public rows…`. The site's registries define that figure's value
as the cell's **first material numeral**:
- `firstNumeral` in `web/src/lib/dossier-figures.ts`, with the row's note as the fallback;
- `basisNumeral` in `web/src/pages/sources.astro`.

The page renders `447` correctly, but V6 compared it with the whole sentence, which can never be equal. The other 4
failures (org-count figures citing a file the release doesn't publish) are real and are not touched here; they are
recorded as a separate residual.

Operator decisions (2026-12-05, AskUserQuestion): "Fix V6 check, strict (Recommended)". Re-asked after the conflict with
D-P37.65a-19 surfaced (that deferral pinned "a figure points at a bare value, never a sentence" and fixed its case
export-side): "Scoped check + twins next (Recommended)".

## What

`ops/release_verify.py` V6:
- **Text-cell rule.** When a figure's pointer names a text cell and the plain compare fails, V6 recomputes the cell's
  first material numeral with `_MATERIAL_NUMERAL`, the site's `MATERIAL_NUMERAL_PATTERN` verbatim (ASCII, as JavaScript
  without the `u` flag). It falls back to the sibling `note` only for a `…/value` pointer whose value has no numeral,
  mirroring the site.
- **Still fails:** a later numeral, a wrong number, a note that overrides a numeral in the value, a cell with no numeral,
  and a numeral formatted differently from the site's rendering.
- **New evidence:** `figures_text_cell_numeral` counts the figures this rule admitted.

**Scope (D-P37.65a-19).** The rule applies only at `_TEXT_CELL_NUMERAL_SITES`, the two cells where the site itself
takes the first numeral:
- `web/dossiers.json` `/<i>/sections/<j>/rows/<k>/value`;
- `web/terms_disclosure.json` `/basis/adopted_sentence`.

Any other prose pointer fails as before, with the same text or the right numeral. The export's numeric twin cells are the
owed follow-up that retires these entries (D-P37.65a-28).

## Evidence

- Tests in `tests/ops/test_release_verify_b.py`:
  - pass case: dossier value, note fallback, basis sentence;
  - 5 fail cases;
  - a pin test asserting the Python pattern equals the TypeScript source.
- `tests/ops/test_release_verify{,_b}.py`: 127 passed, including fail cases for the same prose at an undeclared cell. mypy clean.
- Real data: V6 re-run uncapped on the #7 tree (`p-7cb92041`) with this branch: `failures_total` 238 → **4** (all
  org-count `labels/sig_graph.jsonl` citations, D-P37.65a-29), `figures_text_cell_numeral` 234, 1,344 s. All 234 are in
  the scoped sites (checked against the uncapped failure list).

🤖 Generated with [Claude Code](https://claude.com/claude-code)
