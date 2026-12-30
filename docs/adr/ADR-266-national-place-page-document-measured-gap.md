# ADR-266 — Place pages over the document ceiling because of their drawn map: a bounded measured gap under ADR-155

- Date: 2026-12-30
- Status: accepted (engineering record of an operator decision; no release is promoted)
- Ticket: D-P37.68d-3 (the eleventh candidate's fixes), obligation D-P37.65a-30
- Base: `r11/boundary-place-per-state` (PR #627); landed on PR #630
- Authority: the operator, 2026-12-30, in the D-P37.68d-3 orchestration session, choosing "Record an exception
  (Recommended)": "Allow place pages up to 280 KB, in a new written decision record, as was done for the map and other
  large pages. Maps stay as they are, with clickable counties." The matching GATE DECISIONS row is staged for the
  operator's signature; this ADR implements the decision and does not re-decide it (OP-25)
- Relates: ADR-155 (its own `measured_gaps` mechanism, used as ADR-254 and ADR-257 used it; no ceiling is amended),
  ADR-257 (class-row binding and the `release-tree` measure), ADR-157 (the drawn dossier figures), K0 §4.3

## Context

The practice verify over the tenth candidate `p-4cbc247e…` (2026-12-30) failed V11: 1,294 documents were over their
ceiling. Most were lists that printed every one of 5,614 places. PR #630 pages, groups or moves those lists.

What stays over is the place page itself. A state, country or county page carries an inline drawn map: outlines of its
children, coverage areas and points, with links. The largest drawing is Texas, 140,132 bytes of a page whose other content
is about 88 KB.

Computed from the tenth candidate's `s/` tree, with each child list cut to 12 rows:

| pages | ceiling (B) | over | largest (B) |
|---|---|---|---|
| place pages | 153,600 | 77 | 267,926 (`usa/tx`) |
| print pages | 153,600 | 1 | 193,796 (`usa/tx/print`) |

The print figure is a measured file. The place-page figures are estimates, because no tree has been built from the new
code. The eleventh candidate's V11 run replaces them.

## Decision

1. **Two `measured_gaps` rows** go into `web/tests/e2e/page-budgets.json`, both `national`, `documentMaxBytes` and
   `measure: "release-tree"`, against D-P37.65a-30:
   - class row `/dossier/**`: `regression_bound` 280,000 B, the operator's figure;
   - exact row `/dossier/usa/tx/print/`: `regression_bound` 215,000 B, about 10 % over its measure.
2. **No ratified ceiling changes.** Every page over 153,600 B is reported; a page over its bound fails V11.
3. **The class row covers the whole registered pattern**, as under ADR-254 and ADR-257. That includes the dossier index,
   the sorted, A–Z and facet listings, and the `/places/` lists, which are expected under the ceiling. They are paged at 20
   rows for that reason. One of them over 153,600 B is a defect to fix, not a use of this exception.
4. **The maps stay as they are**: full outlines, with linked children.

## Consequences

- V11's budgets leg can pass with these pages reported.
- Seventy-odd place pages remain heavier than the ratified ceiling. That is recorded debt under D-P37.65a-30.
- `dist/` suites and Lighthouse configs bind no release-tree row, so the fixtures build keeps the ratified ceiling.

## Alternatives considered

- **Compact map coordinates (one decimal, relative moves).** Not chosen: an estimated 24 pages stay over, at up to about
  237 KB, so an exception is still needed, and every figure baseline changes.
- **Load each map as a separate image.** Not chosen: links inside the drawing stop working.
- **Raise the T1 ceiling.** Rejected, as in ADR-257: it would hide the debt for every T1 page.

## Revisit trigger

Revisit when any of these happens:
- a national candidate measures a place page past 280,000 B;
- V11 reports a listing, index or `/places/` page under this row;
- the figure kit changes how outlines are written or drawn;
- the largest place page measures under 153,600 B (remove the rows);
- D-P37.65a-30 closes.
