# ADR-261 — The read-only `sig_audit` login reads exactly the relations its quality checks need

- Date: 2026-12-06
- Status: accepted (engineering: one new sqitch change plus tests. No production mutation is made by this change. The
  hosted deploy runs later, in a `sig-pg` window after 2026-12-13T12:00Z, under its own signed go)
- Ticket: none. Obligation D-P37.65a-25 (V15's `sig.quality-report/1`), under the D-P37.65a-1 orchestration
- Base: `main` (`d13391f5`)
- Authority: the operator, in two AskUserQuestion answers in the Claude Code orchestration session, both recorded as
  GATE DECISIONS `decision` rows for D-P37.65a-1 (branch `r11/P38.3c-round11-integration-plan-2`):
  - 2026-12-06T19:31:20Z, selection "Grant exact tables (Recommended)" (row 2026-12-06T19:31Z): grant exactly the
    tables GQ-15/GQ-24 read;
  - 2026-12-06T20:07:08Z, the instruction to fix the gap the first change left (row 2026-12-06T20:07Z): the nightly
    placement-M probe as `sig_audit` would hit `permission denied` on GQ-05 (`ingest_run`) and GQ-13 (`resolution`).
- Relates: ADR-202 (the `sig_audit` login and its SELECT-only posture), ADR-205 (the nightly quality probe), ADR-154
  (the graph-quality suite and release gate V15), ADR-012 (sensitivity tiers by RLS), SIG-CONF-013, P34.25
  (`public_read_allowlist`), P34.43 (`audit_login`)

## Context

SIG-CONF-013 requires that checks over the production database run as a login that can only read. That login is
`sig_audit`. These code paths in `ops/src/ops/quality.py` connect as `sig_audit`:

| path | placements | how it gets `sig_audit` |
|---|---|---|
| `sig-ops quality nightly` (the scheduled probe, ADR-205) | M | `nightly_dsn`: `SIG_QUALITY_DSN`/`SIG_DB_DSN`, else the Cloud SQL socket as `user=sig_audit` with the mounted `SIG_AUDIT_PASSWORD` |
| `sig-ops quality baseline` (the L2 baseline leg) | M and R | `nightly_dsn`, as above |
| `sig-ops quality run --placement R` (the release gate V15 consumes; ADR-262) | R | `SIG_DB_DSN` naming `user=sig_audit` |

No code path runs placement I (sink hooks), P or S against the spine as `sig_audit`. Placement I is the only one that
would add a relation (`ingest_run_report`, GQ-19). Every other spine check in I also runs in M.

`sig_audit` can read only what `audit_login` gave it: membership in `sig_read_public` plus SELECT on two NEW-16 tables
(`ingest_run_capture`, `entity_identity_key`). `public_read_allowlist` (P34.25) revoked the public read role's blanket
SELECT and granted back only the §37 surface `PgReadStore` queries. As `sig_audit`, four checks therefore raise
`permission denied`: GQ-05, GQ-13, GQ-15 and GQ-24.

- `run_quality_probe` does not catch evaluator errors, so under `quality run` and `quality baseline` the first denial
  aborts the run and no report is written.
- Under `quality nightly` the error is caught, and the night records a failed run instead of a report.

CI never saw this because the seeded quality-probe DB test connects as the superuser.

**Derivation.** The table below covers every spine evaluator that M or R selects, minus the seam-deferred checks (GQ-02,
GQ-12, GQ-23, GQ-25, GQ-26, and in R GQ-06/08/09/16/17/20). The relations were taken from the evaluators' SQL string
literals: every `FROM`/`JOIN`, CTE names removed, the `_claim_block` f-string resolved to `claim`. All the SQL is plain
SELECTs over tables. No evaluator reads a view.

| check | placements | relations read | covered by |
|---|---|---|---|
| GQ-03 | M | `claim` (or its `TABLESAMPLE`), `claim_evidence`, `evidence_capture`, `evidence_artifact` | `sig_read_public` |
| GQ-05 | M | `claim`, `claim_evidence`, `evidence_capture`, `evidence_artifact`; **`ingest_run`** (the run order) | public + **this grant** |
| GQ-07 | M | `claim`, `entity` | `sig_read_public` |
| GQ-11 | M | `claim`, `claim_evidence`, `evidence_capture`, `evidence_artifact` | `sig_read_public` |
| GQ-13 | M | **`resolution`**, `claim` | **this grant** + public |
| GQ-15 | M, R | **`relationship`** | **this grant** |
| GQ-18 | M, R | `claim`, `claim_evidence`, `evidence_capture`, `evidence_artifact` | `sig_read_public` |
| GQ-21 | M | `entity`, `claim` | `sig_read_public` |
| GQ-24 | M, R | **`camera_site_execution`**, **`camera_site_match`** | **this grant** |

**Functions.** Besides built-ins (`upper_inf`, `lower_inf`, `lower`, `cardinality`, `coalesce`, `count`, `~`,
`ANY`), the checks call PostGIS `ST_DWithin` over a `::geography` cast (GQ-11), which PUBLIC can execute. The RLS
policies call `sig_visible_max_tier()`, which returns 0 for `sig_audit`. GQ-11 and the whole M run are exercised as a
real `sig_audit` login in the DB test.

**RLS on the added tables.** None of the five tables (`ingest_run`, `resolution`, `relationship`,
`camera_site_execution`, `camera_site_match`) has row-level security. `relrowsecurity` and `relforcerowsecurity` are
false, and no change under `db/deploy/` runs `ENABLE ROW LEVEL SECURITY` or `CREATE POLICY` on them. RLS in this schema
covers `claim`, `evidence_artifact` and `evidence_capture` (`access_control`) and the `human_eval_*` tables. A
table-level SELECT on the five therefore reaches every row, and there is no policy to satisfy.

**RLS on the public-surface reads, which is intended.** `claim`, `evidence_capture` and `evidence_artifact` carry the
tier ceiling (`sensitivity_tier <= sig_visible_max_tier()` / the storage-tier ladder). Through `sig_read_public`
membership that ceiling is tier 0 for `sig_audit`. `claim_evidence` and `entity` have no RLS. So the checks that read
claims (GQ-03, GQ-05, GQ-07, GQ-11, GQ-13's considered claims, GQ-18, GQ-21) measure the **public tier**. That is the
intended audit posture: SIG-CONF-013 asks for the least-privileged reader, and the reports should say so where they
state their target. Those five relations are listed here but **not** re-granted.

## Decision

**One new, append-only sqitch change, `audit_quality_read_surface` (requires `audit_login` and
`public_read_allowlist`).** It runs:

```sql
GRANT SELECT ON ingest_run, resolution, relationship, camera_site_execution, camera_site_match TO sig_audit;
```

That is the whole change. Each of the five relations is listed with the checks that read it:

| relation | read by |
|---|---|
| `ingest_run` | GQ-05 (M) — `SELECT run_id FROM ingest_run ORDER BY finished_at …` |
| `resolution` | GQ-13 (M) — current resolutions joined to their `considered_claims` |
| `relationship` | GQ-15 (M, R) — live edges |
| `camera_site_execution` | GQ-24 (M, R) — the latest completed execution's `run_key` |
| `camera_site_match` | GQ-24 (M, R) — the auto-written decisions and the latest run's inferential-tier count |

- **`sig_audit` only.** `sig_read_public`'s §37 allow-list is unchanged, so the API's public role still cannot read the
  five tables. The grant goes straight to the login, not through a group role.
- **SELECT only, table level.** The change grants no INSERT, UPDATE, DELETE, TRUNCATE, column grant or membership.
  The login keeps its read-only session default, 60 s statement timeout and four-connection cap.
- **No RLS policy.** None of the five tables has RLS. A policy on a table without RLS would do nothing, and enabling
  RLS on them would be a separate schema decision with its own ADR.
- **The revert** revokes exactly those five grants and leaves `sig_audit`, its membership and its NEW-16 grants alone.
- **The verify** checks four things:
  1. `sig_audit` holds SELECT on all five tables.
  2. `sig_read_public` does not.
  3. `sig_audit` holds no INSERT/UPDATE/DELETE/TRUNCATE, at table or column level, on any table, partitioned table,
     view, materialised view or foreign table in any non-system schema.
  4. `sig_audit` is not a member of any write-capable role.
- **`sig-ops db-login --role sig_audit verify`** now reads back the five tables as `quality_read_tables`. Until the
  hosted deploy they report `not_evaluable`, not `fail`, the same way the NEW-16 grants do. Its refused-write probes
  now include `relationship`, `camera_site_match` and `resolution`.

**Hosted deploy is not part of this change.** Under the 19:31Z row's part (c), the hosted steps run in one window after
the AR-3 window ends (2026-12-13T12:00Z), in order, each under its own signed go: secret, IAM binding, secret value,
`sig-pg` backup, this grant's deploy, role password. Hosted `sqitch status` must then show exactly this one change
pending.

## Consequences

- As `sig_audit`, `sig-ops quality run --placement R`, `quality baseline` and `quality nightly` reach a verdict over
  every implemented M/R spine check instead of hitting `permission denied`. The tests cover these paths; none has been
  run against `sig-pg` (see the hosted-deploy note above).
- `tests/db/test_audit_quality_read_surface.py` covers the following against the whole deployed plan:
  1. The four unblocked evaluators, the whole M and R runs, the `quality run` CLI and the `quality nightly` verb as a
     real `sig_audit` login.
  2. Over a seeded tier-0 spine, under `SET LOCAL ROLE sig_audit`, every M and R spine check measures exactly what the
     superuser measures. The public read role is still refused GQ-05/13/15/24.
  3. The login's direct ACL is exactly the NEW-16 pair plus these five, SELECT only.
  4. Writes are refused on all five tables, including under a read-write `SET ROLE`.
  5. RLS is absent on the five tables, and the public-surface reads are bounded at tier 0.
  6. `db-login verify` passes.
  7. The change reverts and redeploys cleanly.
- `tests/ops/test_audit_quality_grant_matches_checks.py` re-derives, from the evaluators' own source, the relation set
  of every M/R spine check `sig_audit` runs. It requires that set to equal the public-surface reads plus the GRANT
  list, with the per-check provenance above, and checks the five public reads are on `public_read_allowlist`'s
  re-grant. A check that starts reading another relation fails CI there; it cannot reach a hosted run and fail with a
  permission error.
- **What the login can now see.** `sig_audit` reads every row of the five tables. None has a tier column, so the
  claim-level tier ceiling does not filter, for example, edges or resolutions whose evidence is above tier 0, or run
  rows of any connector. This is accepted because:
  - the login is internal, read-only, time-bounded and capped at four connections;
  - the checks return counts, run keys and ids, not row contents;
  - `sig_materialize` and `sig_export` already read these tables;
  - before P34.25 the public role read all five.
- **Not covered:** placement I (GQ-19 reads `ingest_run_report`). No path runs it as `sig_audit`, so it is not granted;
  see the revisit trigger.

## Alternatives considered

- **Grant the five tables to `sig_read_public`.** That reopens the §37 surface P34.25 closed, and the public API's
  role would read run records, resolutions, the camera-site machinery and graph internals. Rejected (the operator's
  selection names `sig_audit` only).
- **Make `sig_audit` a member of `sig_materialize` (or `sig_export`).** `sig_materialize` can write (INSERT on the
  materialised tables) and both read far more than the checks need. Rejected.
- **Column-level grants** on only the columns the queries name. Tighter on paper, but the query columns would become
  schema: a reshaped evaluator, such as the server-side GQ-15 aggregate proposed for its 60 s risk, would need another
  migration and could fail on hosted. The five tables hold no Part VIII material beyond entity ids, so the extra
  precision does not justify that fragility. Rejected.
- **Re-grant the public-surface reads directly to `sig_audit`.** That changes nothing for SELECT, because membership
  already provides it, and it would blur the intended tier-0 bound. Rejected.
- **A `SECURITY DEFINER` function that returns the aggregates.** It moves check logic into the schema, so every
  evaluator change becomes a migration and the owner's rights run inside the audit path. Rejected.
- **Run the checks as the owner `sig`.** Violates SIG-CONF-013. Rejected.
- **Also grant `ingest_run_report` (GQ-19, placement I).** No `sig_audit` path runs placement I, so it would be a grant
  without a reader. Left for the decision that gives it one.

## Revisit trigger

- A check that `sig_audit` runs (any implemented M or R spine evaluator) starts reading another relation, or stops
  reading one of the five. The derivation test fails. A new change and an amending ADR decide the new set; widening is
  never done by editing this change once it is deployed.
- RLS is enabled on any of the five tables. Under FORCE RLS without a `sig_audit` policy, the checks would quietly
  measure zero rows. The DB test fails, and an ADR decides the login's policy.
- A new `sig_audit` path appears for another placement, for example placement I with GQ-19 on `ingest_run_report`, or
  the checks need to measure above tier 0. That widening is a new ADR.
- The hosted deploy finds `sig-pg` already holding a grant on one of the five tables to `sig_audit` or
  `sig_read_public`, or `sqitch status` shows any change pending besides this one. Stop and re-judge before deploying.
