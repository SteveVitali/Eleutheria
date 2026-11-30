# ADR-254: The national-scale `/r/**` T0 record document — a bounded measured gap under ADR-155

- **Status:** Accepted (operator-signed disposition — GATE DECISIONS row 2026-11-29T04:45Z, commit `cce12504`)
- **Phase:** Round 11 / P37 / sub-round 11D — live release verification
- **Ticket:** P37.65a (manifest row 493) — the D-P37.65a-13 finding; branch `r11/ops-budget-amendment`
- **Written:** 2026-11-29 (`date -u`); Devin, `Harness: devin` — agent-drafted record of the operator's signed disposition; implemented, never re-decided (OP-25)
- **Implements:** the operator's signed selection **"Amend ADR-155 (measured_gaps)"** (GATE DECISIONS row
  `2026-11-29T04:45Z`, `docs/build/LEDGER.md`, commit `cce12504`, `Harness: operator`); **amends ADR-155** by
  exercising its own `measured_gaps` mechanism (`sig.page-budgets/1` — "recorded real-scale overages … bounded
  and loud — never a smoothed ceiling") on the T0 record class for the first time. **Cites:** ADR-155, ADR-224
  (the T1 kit allow-list the `zero_js` leg must consult), ADR-230 (the measured-gap accommodation precedent),
  K0 §4.3, D-P37.65a-13 (the registered V11 finding).

## Context

The D-P37.65a-1 mode-S verification re-run (`sig-ops release verify --mode S --per-check`,
`suite-S-tree-percheck` over the staged candidate `p-31371dfb…` — run ledger
`docs/build/runs/P37.65a-live-4.md` leg 6) let V11 complete for the first time at release scale:
**1,037,098 pages scanned**, legs `zero_js=fail, budgets=fail, axe=skip`, **581,377 violation(s)** recorded
(`docs/build/logs/p37.65a-live-4/verify-results-percheck/S-V11-*.json`; evidence truncates each list at 20).

- **The `zero_js` leg's failures are mostly machinery noise, not content defects.** `check_v11`
  (`ops/src/ops/release_verify.py`) counts ANY `<script>` on a T0/T1/unclassified page without consulting
  `web/tests/e2e/t1-module-entries.json` — the six `/_kit/sig-*.js` module entries ADR-224 admits page-locally
  on T1. Every flagged T1 page carries exactly the 4 registered kit entries its markup uses — legal under the
  allow-list, so the bulk of the 581,377 flags are false positives. Consulting the allow-list is
  check-machinery work, not a budget decision; it stays with `D-P37.65a-13` (the registered deferral keeps
  that half OPEN) — this ADR decides only the budgets leg.
- **The `budgets` leg's failure is a REAL measured overage.** `r/<pub>/c/**` T0 record documents measure over
  the ratified 153,600 B (150 KiB) document ceiling: a sampled max of **3,899,355 B** on an
  `operator_accepted` deployment record (`/r/p-31371dfb…/c/operator_accepted/entity/deployment/01a0b869-…/`),
  a ≈1.2 MB sibling cluster on the same compartment, `ogl_uk3` deployment records at 165,405–204,943 B. The
  V11 measure is the emitted file's `st_size` — the raw document bytes, a static measure, never a wire
  transfer.
- **The size is contractual, not waste.** A record page is a complete citable dossier: every claim anchor
  with its inline `sig.statement/1` provenance panel (P35.36), the per-claim record-basis/dedup block
  (P37.39), the evidence-capture table and the source attributions — all present with JS off, since T0 ships
  zero `<script>`. At national scale a deployment record carries thousands of claim anchors; rendering all of
  them — the defining standard's "every claim has evidence; every contradiction stays visible" — produces
  megabyte documents. The 150 KiB figure was ratified in K0 §4.3 against content pages measured at 7–24 KB
  (K0 §0): a multi-thousand-claim record dossier was never the case it was written for.

Asked how to record it, the operator signed **"Amend ADR-155 (measured_gaps)"** (2026-11-29T04:45Z): the
overage is recorded as a bounded `measured_gaps` entry — not relaxed into the ratified table, not silently
exempted — and `D-P37.65a-13` stays OPEN on the machinery half.

## Decision

1. **One `measured_gaps` row** in `web/tests/e2e/page-budgets.json`, exactly the mechanism the ratified table
   already declares: `route: "/r/**"` (the page-type registry's class pattern — the row records the WHOLE T0
   record family, not one page), `metric: "documentMaxBytes"`, `data_source: "national"`,
   `ratified_ceiling: 153600`, `recorded_measure: 3899355`, `regression_bound: 4194304`,
   `deferral: "D-P37.65a-13"`. The row is bounded (4 MiB ≈ 7.6 % over the recorded max) and loud — the
   ratified ceiling stands, reported; it is never rewritten.
2. **The ratified K0 §4.3 T0/T1 document ceiling is unchanged.** `types.T0.documentMaxBytes` stays
   153,600 B and keeps binding every T0 surface it was written for — `…/print/` pages, `/dispute/`,
   `/intake/**`, and the browse/jurisdiction/compartment/evidence index pages under `/r/` and `/releases/`.
   Only the per-record dossier class carries the recorded gap.
3. **The gap is recorded at the measure that produced it** — the emitted document's `st_size`, a static byte
   count, so the row carries no `measure: "wire"` tag: a wire/transferred re-measure of the class is a
   different quantity, and the record stays honest about what was actually measured.
4. **The enforcement posture is stated honestly.** Today no consumer evaluates this row: the web wire suite
   never emits `/r/` routes in `dist/` (release_pages.py emits them into the release tree), and `check_v11`'s
   budgets leg does not yet consult `measured_gaps` — it applies the ratified ceiling verbatim to every
   T0/T1/unclassified page, which is exactly the `fail` the re-run recorded. Teaching V11 the gap mechanism —
   class-scoped matching for the `/r/**` record family, alongside the `zero_js` leg's allow-list fix — is
   check-machinery follow-on recorded with `D-P37.65a-13`, deliberately not done here: this ticket scopes the
   ceiling; the deferral owns the machinery.
5. **The owning work is record-page compaction, never truncation.** The honest fix class is the one
   `D-P35.51-3` uses on the T2 documents — bounded per-claim provenance lists with paginated continuation at
   emit — because a record page may not drop claim anchors or their evidence: a page that silently truncated
   the dossier to fit 150 KiB would violate §3.1 (every claim has evidence; nothing asserted without
   provenance). The gap row's `owner` names that emit-side row.

## Consequences

- **Positive:** the overage is recorded, bounded and loud; the ratified K0 §4.3 table is byte-for-byte
  untouched; the real measurement is separated from the ~581k machinery-noise flags; `D-P37.65a-13` keeps the
  machinery half OPEN as recorded.
- **Negative:** V11's budgets leg keeps reporting the overage as `fail` until the gap mechanism lands in
  `check_v11` — intended: the mode-S suite stays honestly blocked rather than greened by an unread record;
  per the same disposition the release verdict holds OPEN until a green re-run.
- **Neutral:** the row's `route` is a class pattern the exact-match evaluator never binds today — its loud
  report is the row's own text plus the V11 violation list; the recorded bound is the scoping the machinery
  reads once taught.
- **Coverage-rule extension (operator decision 2026-11-30, "(a) Extend the spec, strictly"):** the
  `budget.spec.ts` "budget coverage" test accepted a `measured_gaps` row only when its `route` exactly named
  a discovered `dist/` route, so the `/r/**` row failed it. The rule now lives in `measuredGapProblems`
  (`web/tests/e2e/page-budget-check.ts`). A row whose `route` contains `*` is a class row. It passes only
  when the route exactly equals a registered `PAGE_TYPE_REGISTRY` pattern (`web/src/lib/page-types.ts`)
  and no discovered route is classified under that pattern, since a class row is for a release-tree class
  that `dist/` never emits. Its `ratified_ceiling` must equal that page type's row: for `/r/**` that is
  `types.T0.documentMaxBytes` = 153,600. An unregistered wildcard fails, and so does a wrong ceiling.
  Exact rows keep the discovered-route rule unchanged. The evaluators and `gen-lhci.mjs` still bind gaps
  by exact route, so the class row never binds a measured page. Every measured `/r/` page, such as the
  export leg's mounted `/r/_fixture-record/`, keeps the ratified T0 ceiling. The enforcement posture in
  §4 is unchanged.
- **Records:** no gate-affecting record is written by this change — the disposition is already
  operator-signed; this ADR is its implementation record, not a new decision.

## Alternatives considered

- **Raise `types.T0.documentMaxBytes` to fit (e.g. 4 MiB).** Rejected — it would unbound every T0 surface and
  smooth a measured overage into the ratified table; `measured_gaps` exists for exactly this case, and K0
  §4.3's figure stays the law for the pages it was written for.
- **Per-page `measured_gaps` rows for the violating records.** Rejected — the class is ≈460k emitted record
  pages and grows with every release; the class pattern records the shape the measurement actually describes.
- **Exempt `/r/**` from the document budget entirely.** Rejected — an exemption removes the loud report; the
  measured gap keeps the ratified ceiling visible and the regression bound hard.
- **Fix the `zero_js` allow-list blindness in this change.** Rejected — it is check-machinery (the -13 row's
  other half); folding a machinery fix into a decision-scoping change muddies both records.

## Revisit trigger

1. The emit-side record-page compaction/pagination row lands and a mode-S or wire re-measure finds the
   `/r/**` class under 153,600 B — the gap row is then stale and is removed in the same change (the
   stale-row rule).
2. Any re-measure finds a record document over the 4,194,304 B bound — a real regression, never a bound
   raise without a new measurement record.
3. `check_v11` learns the `measured_gaps` mechanism, or the `/r/**` class is proposed for a real budgeted
   ceiling — the note-only enforcement posture is re-scoped, and a raise is a new ADR amending ADR-155.
4. A second T0 class shows the same dossier-scale signature — the accommodation then needs a fleet-level
   revisit of the 150 KiB T0 document ceiling itself, not more class rows.
5. The `zero_js` leg's allow-list fix lands — the budgets-leg overage this row records becomes the leg's
   standing loud report until the compaction work closes it.
