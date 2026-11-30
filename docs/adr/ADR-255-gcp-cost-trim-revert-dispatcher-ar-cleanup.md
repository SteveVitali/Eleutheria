# ADR-255 — GCP cost trim: the re-authorised sig-pg revert, a double-dispatch-safe consolidation, AR cleanup that keeps declared pins

- Date: 2026-11-29
- Status: accepted (engineering + records; no production mutation is made by
  this change — each live leg runs later, under the operator-signed GATE
  DECISIONS rows it names)
- Ticket: none — the off-ticket cost-trim leg `COST-GCP-TRIM`
  (`docs/build/runs/COST-GCP-TRIM.md`, branch `r11/cost-gcp-trim`)
- Base: `main` (`27d78f82`)
- Authority: the operator, 2026-11-29, AskUserQuestion in the GCP cost-audit
  session — selections "#2 Eleutheria sig-pg revert", "#12 Eleutheria
  dispatcher", "#3–5 small cleanups". The rows that record those answers are
  operator-signed GATE DECISIONS rows (OP-25 / Gotcha 9); this ADR never stands
  in for them.
- Relates: ADR-107 (`db-custom-1-3840` steady state), ADR-173 ("no permanent
  scale-up"; temporary Wave-C bump), ADR-111 (pinned job images), the P37.2
  Wave-C gate (`ops/src/ops/wave_c.py`), P35.1b (fleet sweep, AR policy),
  P35.1c (dispatcher consolidation), GATE DECISIONS 2026-11-20T06:45Z (the L5
  window consequence row)

## Context

A read-only GCP spend audit (2026-11-29) found three items in this repo's own
plan that had not reached production:

1. **sig-pg is still on the temporary Wave-C tier.** L2 bumped `sig-pg` to
   `db-custom-2-7680` on 2026-11-20. L5, the revert, could only admit inside the
   strict window (before 2026-11-21T00:00Z), so the consequence row queued it
   "until a re-authorized revert leg runs". The national run L3 never ran, so
   nothing still needs the bigger tier. Over the 7 days to 2026-11-29 the
   instance used 6.9 % CPU on average (peak 60 %) of 2 vCPU, 49 % of memory,
   3–5 backends and 7.5 GB of a 25 GB disk. That is about $49/month above the
   ADR-107 steady state. `wave_c.py` had no way to admit L5 after the window.
2. **The hourly dispatcher was never deployed.** There are 79 per-source
   `sig-sched-*` triggers ENABLED live, `sig-sched-due` does not exist, and the
   declaration bundle (`ops/declared/live-diff.json`) has never been published.
   The repo's apply is `dispatcher-consolidation.sh --apply all` (P35.1c).
   Its gate was the operator's amendment naming row 291a, and that amendment
   never came. A read-only dry run of the machinery against live state also
   found three defects that the apply would have hit:
   - the retire leg refuses when a kept-declared-pin trigger is absent, but 12 of
     the 13 pins are paused seats that were never deployed. Because that check
     ran after deploy, the refusal would have left the dispatcher deployed
     beside the per-source triggers;
   - `deploy` creates the dispatcher trigger ENABLED before `retire` runs, so an
     hourly `:13` fire inside the apply would double-dispatch. So would a
     `scheduled-ops.sh --apply` run (Wave-C L3 makes one) before consolidation;
   - the dispatcher reads `SIG_OPS_DECLARED_GCS`, which is absent live, so
     every dispatch would fail closed. In addition, the closing proof judged
     every live-diff finding, including image and bucket drift that a trigger
     consolidation cannot clear, so the proof leg could never pass.
3. **The `sig` Artifact Registry repo has no cleanup policy** (about 9.5 GB, 99
   versions). P35.1b's policy and sweep legs exist but were never applied. Its
   keep covered only live references. A declared pin that is not running
   today, such as `sig-export`'s `1cccde1a…` while the job runs a newer export
   image, survived only by chance inside the newest-10 window.

## Decision

1. **L5 may admit after the strict window on a recorded re-authorisation, and
   only L5 may.** `wave-c-gate` gains a `revert_reauth` input:
   `{verbatim, recorded_at, ledger_ref}`.
   - `verbatim` must be non-empty and must not be the ING-GO-C text.
   - `recorded_at` must fall inside `[window start, now]`.
   - `ledger_ref` cites the operator-signed GATE DECISIONS row.

   The input lifts only the window's end. The never-band, the leg order, the
   exclusions and serialisation, and the close evidence all still bind. Any
   other leg that carries the input is refused (`REAUTH_LEGS = ("L5",)`). The
   re-authorised leg only shrinks the instance back to the steady state; it
   never widens a mutation. A future national run re-asks L2's own tier go.
   `SIG_SQL_TIER` in `ops/gcp/config.sh` now names the real steady state,
   `db-custom-1-3840`. The only consumer is `provision.sh`'s plan-only
   alternative.
2. **The consolidation never runs two schedulers at once and never stops
   half-way.**
   - The keep list is pre-flighted before the first mutation (`all`,
     `deploy`). A paused pin seat may be absent, which is its declared posture;
     an enabled pin must be live.
   - `deploy` publishes the declaration bundle (the same `--emit-declared`
     bytes `scheduled-ops.sh` publishes). It then holds `sig-sched-due` PAUSED
     while any retired per-row trigger is still live.
   - `verify` proves the job with the staged `--dry-run` execution, and
     `retire` deletes the per-row set.
   - A new **`resume`** leg enables `sig-sched-due` only after retire is
     recorded and no retired name still describes.
   - `proof` asserts the trigger is ENABLED. It judges live-diff only on the
     consolidation's own scope: the retired names, the kept pins and the
     dispatcher job/trigger. Out-of-scope drift is recorded in
     `post/residual-drift.txt`.
   - `scheduled-ops.sh` holds the dispatcher trigger PAUSED under the same rule,
     so a reconcile run before the consolidation cannot double-dispatch.
3. **The AR policy keeps every declared pin and also expires untagged
   versions.**
   - The sweep's keep set is the live references plus every `[[pins]]` digest
     and the `[fleet].roll_record` digest (`declared_pin_digests`).
   - The committed policy adds `delete-untagged-older-than-14d`.
   - The age keep becomes `keep-tagged-younger-than-30d`, so the untagged
     expiry binds.
   - Newest-10 per package and the >30-day delete are unchanged.

   An offline evaluation over the 2026-11-29 live set gives 78 candidates out
   of 99 versions and keeps 21. No declared pin and no live reference is a
   candidate.

## Consequences

- About $49/month (sig-pg), about $7.6/month (Cloud Scheduler: 79 triggers
  become 1 plus the probe and the batch-05 pin), and about $5–9/month (AR, plus
  no further growth), once each leg runs.
- **Consolidation activates the declared crons.** Today the live triggers
  carry older crons for 9 rows. Under the dispatcher, `cadence.toml` is the
  schedule of record:
  - the four agenda platforms (legistar, primegov, civicclerk, escribe) move
    from monthly to **daily**, which is P37.33's declared intent;
  - `osm_overpass` moves from weekly to monthly (the 24th);
  - P35.1b's four OR-semantics corrections take effect.

  This is the repo's declared posture, not a new decision. It raises
  agenda-ingest compute and sig-pg load relative to the drifted live state, and
  the run ledger records it so the operator can weigh it.
- L5 restarts `sig-pg` once. `sig-api` (min 1) sees one short 503 window and
  reconnects.
- Nothing here runs a leg. Each leg still needs its window, ADC, author and the
  operator-signed GATE DECISIONS row. Those rows are staged for the operator,
  never committed by an agent.

## Alternatives considered

- **Patch the tier by hand with `gcloud sql instances patch`.** Rejected. It
  bypasses the leg runner's read-back, health check and close record (OM-19),
  and it is console drift.
- **Widen the whole Wave-C window.** Rejected. That would re-admit L1–L3, which
  grow or change production, under a revert's authority.
- **Make `scheduled-ops.sh --apply` delete the retired triggers.** Rejected.
  The reconcile is "listed, never deleted" by design, and its apply also rolls
  every job's image. The name-checked deletes stay in the consolidation leg.
- **Keep the 30-day-only AR policy.** Kept as the base. The untagged 14-day
  expiry is additive and frees nothing today: no untagged version is under 30
  days old. It stops future untagged churn from accumulating.

## Revisit trigger

Revisit if a national run, a re-materialize or an export build measures
sustained `sig-pg` CPU above 70 % at `db-custom-1-3840` (LATER-08's trigger);
if the dispatcher's run rows record enqueue failures or a missed due row; or if
an AR cleanup deletes a version that a job, service or declared pin later needs.
