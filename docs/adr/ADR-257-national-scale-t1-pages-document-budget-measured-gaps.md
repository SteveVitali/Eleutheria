# ADR-257: National-scale T1/T2 documents that exceed their page budgets — bounded measured gaps under ADR-155

- **Status:** Accepted. Implements the operator's selection "Record gaps via ADR + fix forward (Recommended)",
  recorded in the operator-signed GATE DECISIONS row `2026-12-05T02:40Z` (`docs/build/LEDGER.md`, commit `3fcbf226`, `Harness: operator`).
- **Phase:** Round 11 / P37 / sub-round 11D, live release verification.
- **Ticket:** P37.65a, the D-P37.65a-1 seventh re-cut. Branch `r11/web-v11-measured-gaps`. Obligation D-P37.65a-30.
- **Written:** 2026-12-05 by Claude Code (`Harness: claude-code/claude-opus-5-5/main`). The agent drafted this record
  of an operator decision; it implements the decision and does not re-decide it (OP-25).
- **Amends** ADR-155 through its own `measured_gaps` mechanism, as ADR-254 did for `/r/**`.
- **Cites:**
  - ADR-155;
  - ADR-254 (the precedent, and the class-row coverage rule it added);
  - K0 §4.3;
  - D-P35.51-3 (the national `/map/` and `/explore/` document gaps);
  - D-P37.65a-13.

## Context

The seventh re-cut `p-7cb92041…` (`sig-2026-12-04.1`) was built from the GCE-9 national export. An uncapped run of release
verify V11 over its release tree had these results:
- zero-JS: pass;
- axe: pass (0 serious violations);
- budgets: fail, with **535 documents over their ratified ceiling**, all pages of the static site at national scale.

The measure is the emitted file's `st_size`. The v/ and s/ trees hold the same bytes. The overages:

| route or registered class | type | ceiling (B) | pages over | max (B) |
|---|---|---|---|---|
| `/data/` | T1 | 153,600 | 2 | 736,537 |
| `/releases/*/data/**` | T0 | 153,600 | 1 | 652,368 |
| `/entity/org/` | T1 | 153,600 | 2 | 485,723 |
| `/sources/` | T1 | 153,600 | 2 | 454,795 |
| `/coverage-metrics/` | T1 | 153,600 | 2 | 332,234 |
| `/watch/**` | T1 | 153,600 | 3 | 258,332 |
| `/dossier/**/sources/sort/*/` | T1 | 153,600 | 12 | 240,906 |
| `/dossier/**/sources/` | T1 | 153,600 | 2 | 240,764 |
| `/sources/by/**` | T1 | 153,600 | 207 | 221,053 |
| `/sources/sort/**` | T1 | 153,600 | 279 | 220,515 |
| `/sources/page/**` | T1 | 153,600 | 20 | 187,968 |
| `/search/` | T2 | 102,400 | 2 | 166,997 |
| `/research-queue/` | T1 | 153,600 | 1 | 154,979 |

- **The source-table family accounts for 508 of the 535.** Each row of the source table carries the source's name,
  status, cadence, rights and counts. At national scale a 30-row page measures a median of about 177 KB.
- **The rest are single index pages that list a whole national set on one page.** Examples are every published
  artifact, every resolved organisation, and the unresolved dossier's sources.
- **The ratified ceilings were written for the demo corpus.** These pages were never measured at national scale before
  this run.

ADR-155 makes the budgets law. Raising one needs a new ADR that amends ADR-155. The operator chose to record the
overages as bounded gaps and fix the pages forward, rather than block the candidate or change the ceilings.

## Decision

1. **Thirteen `measured_gaps` rows** go into `web/tests/e2e/page-budgets.json`, one per line of the table above. Each row:
   - sets `metric: "documentMaxBytes"`, `data_source: "national"` and **`measure: "release-tree"`**. The tag says the
     row records the release tree's emitted bytes (`st_size`), the quantity V11 measures. No `dist/` leg (static or
     wire) and no generated Lighthouse config binds a release-tree row. The national CI build is far smaller than the
     GCE-9 export, so its pages measure under the ceiling; without the tag, its wire suite would read every exact row
     as stale (`3c62c0ba`'s web job: six such failures);
   - sets `ratified_ceiling` to the type's or surface's ratified value;
   - sets `recorded_measure` to the measured maximum;
   - sets `regression_bound` about 10 % above that maximum, rounded;
   - sets `deferral` to `D-P37.65a-30`;
   - names an owner: the source-table compaction row for the `/sources/` family, or the page-compaction row for the
     rest.

   **No ratified ceiling changes.** Every ceiling is reported, and the bound is the hard gate.
2. **Exact rows for single pages; class rows for families.** A route the page-type registry classifies alone gets an
   exact row:
   - `/data/`, `/entity/org/`, `/sources/`, `/coverage-metrics/`, `/search/` and `/research-queue/`.

   A family gets a class row whose `route` is the registered pattern that classifies it:
   - `/sources/sort/**`, `/sources/by/**`, `/sources/page/**`;
   - `/dossier/**/sources/`, `/dossier/**/sources/sort/*/`;
   - `/watch/**`;
   - `/releases/*/data/**`.

   As with ADR-254, a class row records the **whole** registered class, including its pages under the ceiling.
3. **A narrow extension of ADR-254's coverage rule.** ADR-254 admitted a class row only when `dist/` emits no route of
   its class, because the exact-match evaluators would never bind the row to those routes. Six of the seven classes
   above are also emitted by the fixtures build. `measuredGapProblems` (`web/tests/e2e/page-budget-check.ts`) now admits
   a class row over a pattern that `dist/` emits only when it is a **release-tree class row**
   (`isReleaseTreeClassGap`):
   - `national`-scoped;
   - `documentMaxBytes`;
   - tagged `measure: "release-tree"`.

   No `dist/` leg binds a release-tree row at all, so every `dist/` page in those classes keeps the ratified ceiling. Any other class row over an emitted pattern still
   fails, and an unregistered pattern still fails.
4. **V11 binds a class row through the site's page-type manifest.**
   - **Matching rule.** In `check_v11` (`ops/src/ops/release_verify.py`), a v/ or s/ page binds a class row exactly
     when the tree's `page-types.json` classifies it under that pattern. This is the registry's own decision,
     specificity included: `/sources/sort/` classified by `/sources/*/` does not bind `/sources/sort/**`.
   - **Pages without a manifest entry.** The `releases/` tree is not in the manifest. Its pages fall back to the
     registry's match semantics (`_registry_pattern_matches`, mirroring `page-types.ts`).
   - **`/r/**` is unchanged.** It keeps ADR-254's record-dossier binder.
   - **Reporting.** A bound page is reported in `measured_gap_reports` against `D-P37.65a-30`. A page over its bound is
     a violation. An uncovered page keeps the ratified ceiling verbatim.
5. **The Lighthouse national twin follows the rows.** `gen-lhci.mjs` already renders a national exact
   `documentMaxBytes` row as its bound at error and the ratified ceiling as a warn twin, as it does for `/map/`. The
   regenerated `web/lighthouserc.national.json` does this for `/search/`, `/sources/` and `/coverage-metrics/`, the
   national rows among its collected URLs. Lighthouse measures the transferred document, which is a smaller quantity
   than `st_size`. The bound recorded from `st_size` is therefore looser there, never tighter.
6. **The owning work is compaction at emit, never truncation.**
   - **Source table:** slimmer rows, smaller pages, and the long fields moved to the per-source page.
   - **Single indexes** (`/data/`, the release data index, `/entity/org/`, `/coverage-metrics/`, watch items, the
     unresolved dossier's sources): split or paginate them.
   - **`/search/`:** a smaller server-rendered first paint.
   - **`/research-queue/`:** fewer cards on the first page.

   No page may drop a fact to fit; every listed item stays reachable with JS off (ADR-155 T1). D-P37.65a-30 stays OPEN
   until each row is removed because its page measures under the ceiling.

## Consequences

- **Positive:**
  - V11's budgets leg can pass on the seventh re-cut with every overage reported, without a new cut.
  - The ratified K0 §4.3 table is unchanged.
  - Each family has a bound that fails if it grows.
- **Negative:**
  - Thirteen recorded overages ship in the candidate. The site's national-scale page weight is a known debt, not a
    fixed one.
  - The coverage rule is less strict than ADR-254 left it, though only for national release-tree rows.
- **Neutral:**
  - The `dist/` budget suites (fixtures and national, wire and static) and the generated Lighthouse configs are
    unaffected; release-tree rows bind none of them.
  - The rows' notes name this ADR and the measured run.
- **Records:** the operator decision is the GATE DECISIONS row `2026-12-05T02:40Z`. This ADR is its implementation record.

## Alternatives considered

- **Hold the candidate and fix the pages first:** rejected by the operator. It needs a new cut, and the D-P37.65a-1
  verdict would wait on web work, not verification.
- **Raise the T1 ceiling:** rejected. ADR-155 treats a ceiling as law, and the demo corpus still meets it. A national
  number in the ratified table would hide the debt.
- **One exact row per page:** not possible. 400-odd of the routes exist only at national scale, so the exact-route
  coverage rule rejects them. A national-only manifest would be a second source of route truth.
- **Class rows without the coverage extension:** the committed contract would fail `budget.spec.ts` section C, because
  six of the patterns classify fixtures routes.

## Revisit trigger

Revisit when any of these happens:
- a national candidate measures a page past its recorded `regression_bound`;
- a family's measure drops under its ratified ceiling (remove the row);
- a fixtures or export build starts binding a class row;
- the page-type registry renames or splits a pattern these rows name;
- D-P37.65a-30 closes.
