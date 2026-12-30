# ADR-265 — GQ-20 on a later release: strict id retention against the promoted release

- Date: 2026-12-30
- Status: accepted (engineering; no release is promoted and no registry or bucket is touched)
- Ticket: D-P37.68d-3 (the eleventh candidate's fixes), obligation D-P37.65a-34
- Base: `r11/boundary-place-per-state` (PR #627)
- Authority: the operator, 2026-12-30, in the D-P37.68d-3 orchestration session, asked whether a record still published
  under a new id counts as lost: "for now we can call those id's lost, maybe revisit later". That settles decision 2; the
  rest is engineering under D-P37.65a-34
- Relates: ADR-260 (the first-release rule, kept; it left the `superseded` question open), ADR-204, ADR-205, SIG-CONF-007,
  SIG-ENG-042, SIG-REL-007, TX-14 / P36.67 (`exports.release_changes`)

## Context

ADR-260 gave GQ-20 a pass for the first release only and owed the full check before the second release's verify. The tenth
candidate showed the gap: `sig-ops release build` never presented the promoted release, so the changes index said
`baseline: true` while `p-63aeeef6…` was promoted, and GQ-20 was `not_evaluable`.

Measured on 2026-12-30 from the two releases' own record indexes: all 227,314 records of the ninth release are in the tenth
(0 removed, 866 added). Every definition of retention gives 1.000 for that pair, so the definition below changes no result
measured so far.

The ninth release recorded no place path on any record; the tenth records one on all 228,180. A comparison of place names
alone would read every dossier as new.

## Decision

1. **`release build` requires the promoted release's tree** (`--previous-release`) once the registry serves one. A missing,
   wrong or incomplete tree refuses before the lock and the label allocation. `--previous-export-dir` is optional, feeds the
   sources diff only, and must be the export recorded on the promoted release's `built` event.
2. **Retention is strict:** `(previous_records - removed) / previous_records`, at least 0.999. Every record id that is gone
   counts as lost, including `superseded` (the entity survives under another id), `withdrawn` and `source_withdrawn`. The
   recorded reasons stay visible, but they never raise the figure.
3. **Per-dossier deltas follow records.** The changes set gains `dossiers.json` (`sig.release-dossier-changes/1`) and a
   `dossiers` summary in its index. A record in both releases that changes place is `moved_in` / `moved_out`. A delta beyond
   5 % is explained unless a removal behind it records no cause (`no_longer_published`). One unexplained delta fails GQ-20.
4. **The top 20 changes are listed** in the summary, and the report row carries every other check's value beside its value
   in the promoted release's own quality report (`--previous-report`).
5. **Everything else fails closed** as `not_evaluable`: a diff against a release the registry does not serve, totals that do
   not reconcile, no per-dossier deltas, or no quality report on the previous release. ADR-260's first-release rule is
   unchanged.

## Consequences

- A deliberate mass withdrawal, or a re-keying of more than 0.1 % of record ids, fails GQ-20. It then needs an operator
  decision, which is the intent: a published id that stops resolving is a broken citation.
- A small dossier fails on a single removal with no recorded cause, because one record can exceed 5 %.
- Growth never fails GQ-20. It is listed and counted, not judged.
- The build host needs the promoted release's record tree, and the R run needs its quality report.

## Alternatives considered

- **Count `superseded` ids as retained.** Rejected: the old id stops resolving, and the figure would hide it.
- **Compare dossier totals by place name.** Rejected: it reads a placement change as growth (see Context).
- **Read the previous release from the bucket inside `build`.** Rejected for now: a local tree, checked against its
  manifest, keeps the build free of network reads.

## Revisit trigger

The operator accepted decision 2 for now and may revisit it. Revisit if a release fails GQ-20 for removals the operator
approved in advance, if record ids gain a redirect from the old id to the new one, or if small dossiers fail repeatedly on
single removals.
