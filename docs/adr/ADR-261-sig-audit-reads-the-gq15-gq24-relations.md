# ADR-261 — The read-only `sig_audit` login reads exactly the GQ-15/GQ-24 relations

- Date: 2026-12-06
- Status: accepted (engineering: one new sqitch change plus tests. No production mutation is made by this change. The
  hosted deploy runs later, in a `sig-pg` window after 2026-12-13T12:00Z, under its own signed go)
- Ticket: none. Obligation D-P37.65a-25 (V15's `sig.quality-report/1`), under the D-P37.65a-1 orchestration
- Base: `main` (`d13391f5`)
- Authority: the operator, 2026-12-06T19:31:20Z, AskUserQuestion in the Claude Code orchestration session. Selection
  "Grant exact tables (Recommended)", recorded as the GATE DECISIONS `decision` row 2026-12-06T19:31Z for D-P37.65a-1
  (branch `r11/P38.3c-round11-integration-plan-2`)
- Relates: ADR-202 (the `sig_audit` login and its SELECT-only posture), ADR-154 (the graph-quality suite and release
  gate V15), ADR-012 (sensitivity tiers by RLS), SIG-CONF-013, P34.25 (`public_read_allowlist`), P34.43 (`audit_login`)

## Context

Release gate V15 consumes a `sig.quality-report/1` from `sig-ops quality run --placement R`. The operator's 18:34Z row
on 2026-12-06 binds a real report to V15 after the ninth cut. The R placement runs three spine checks: GQ-15, GQ-18 and
GQ-24. They connect as `sig_audit`, the read-only login SIG-CONF-013 requires for checks over the production database.

`sig_audit` can read only what `audit_login` gave it: membership in `sig_read_public` plus SELECT on two NEW-16 tables
(`ingest_run_capture`, `entity_identity_key`). `public_read_allowlist` (P34.25) revoked the public read role's blanket
SELECT and granted back only the §37 surface that `PgReadStore` queries. `relationship` and the `camera_site_*` tables
went to `sig_materialize` instead. So as `sig_audit`:

- GQ-18 works. It reads `claim`, `claim_evidence`, `evidence_capture` and `evidence_artifact`, all on the §37 surface.
- GQ-15 raises `permission denied for table relationship`.
- GQ-24 raises `permission denied` on `camera_site_execution`.

`run_quality_probe` does not catch evaluator errors, so the first denial aborts the whole run and no report is
written. CI never saw this because the seeded quality-probe DB test connects as the superuser.

The relations come from the SQL in `ops/src/ops/quality.py` (every `FROM`/`JOIN`, joins included):

| check | evaluator | relations read |
|---|---|---|
| GQ-15 | `eval_gq15` | `relationship` (one SELECT over live rows, `upper_inf(sys_period)`) |
| GQ-24 | `eval_gq24` | `camera_site_execution` (the latest completed execution's `run_key`); `camera_site_match` (two SELECTs: the auto-written decisions, and the count of inferential-tier decisions in the latest run) |

Neither check calls a function or view that reads anything else. Both use only built-in operators (`upper_inf`,
`lower_inf`, `lower`, `~`).

**RLS.** None of the three tables has row-level security. `relrowsecurity` and `relforcerowsecurity` are false, and no
change under `db/deploy/` runs `ENABLE ROW LEVEL SECURITY` or `CREATE POLICY` on them. RLS in this schema covers
`claim`, `evidence_artifact` and `evidence_capture` (`access_control`) and the `human_eval_*` tables. A table-level
SELECT on the three therefore reaches every row, and there is no policy to satisfy.

## Decision

**One new, append-only sqitch change, `audit_quality_read_surface` (requires `audit_login` and
`public_read_allowlist`).** It runs:

```sql
GRANT SELECT ON relationship, camera_site_execution, camera_site_match TO sig_audit;
```

That is the whole change.

- **`sig_audit` only.** `sig_read_public`'s §37 allow-list is unchanged, so the API's public role still cannot read the
  three tables. The grant goes straight to the login, not through a group role.
- **SELECT only, table level.** The change grants no INSERT, UPDATE, DELETE, TRUNCATE, column grant or membership.
  The login keeps its read-only session default, 60 s statement timeout and four-connection cap.
- **No RLS policy.** None of the three tables has RLS. A policy on a table without RLS would do nothing, and enabling
  RLS on them would be a separate schema decision with its own ADR.
- **The revert** revokes exactly those three grants and leaves `sig_audit`, its membership and its NEW-16 grants alone.
- **The verify** checks four things:
  1. `sig_audit` holds SELECT on all three tables.
  2. `sig_read_public` does not.
  3. `sig_audit` holds no INSERT/UPDATE/DELETE/TRUNCATE, at table or column level, on any table, partitioned table,
     view, materialised view or foreign table in any non-system schema.
  4. `sig_audit` is not a member of any write-capable role.
- **`sig-ops db-login --role sig_audit verify`** now reads back the three tables as `quality_read_tables`. Until the
  hosted deploy they report `not_evaluable`, not `fail`, the same way the NEW-16 grants do. Its refused-write probes
  now include the granted tables.

**Hosted deploy is not part of this change.** Under the 19:31Z row's part (c), the hosted steps run in one window after
the AR-3 window ends (2026-12-13T12:00Z), in order, each under its own signed go: secret, IAM binding, secret value,
`sig-pg` backup, this grant's deploy, role password. Hosted `sqitch status` must then show exactly this one change
pending.

## Consequences

- `sig-ops quality run --placement R` as `sig_audit` reaches a verdict instead of aborting on GQ-15/GQ-24. The tests
  cover that path; it has not been run against `sig-pg` (see the hosted-deploy note above).
- `tests/db/test_audit_quality_read_surface.py` covers the following against the whole deployed plan:
  1. Both evaluators, the whole R run and the CLI run as a real `sig_audit` login.
  2. Over a seeded spine, both checks measure the seeded rows; the public read role is still refused the same
     evaluators.
  3. The login's direct ACL is exactly the NEW-16 pair plus these three, SELECT only.
  4. Writes are refused, including under a read-write `SET ROLE`.
  5. RLS is absent on the three tables.
  6. The change reverts and redeploys cleanly.
- `tests/ops/test_audit_quality_grant_matches_checks.py` derives the relation set from the evaluators' SQL and requires
  it to equal the GRANT list. A check that starts reading another relation fails CI there and needs a new change and
  ADR; it cannot reach a hosted run and fail with a permission error.
- **What the login can now see.** `sig_audit` reads every row of the three tables. `relationship` has no tier column,
  so the claim-level tier ceiling does not filter edges whose `evidence_claim` is above tier 0. This is accepted
  because:
  - the login is internal, read-only, time-bounded and capped at four connections;
  - the checks return counts and run keys, not row contents;
  - `sig_materialize` and `sig_export` already read these tables;
  - before P34.25 the public role read them too. The camera-site grant comment calls them "decisions over tier-0
    subjects and no claim values".
- **Still public-tier only:** GQ-18 reads `claim` through `sig_read_public`, so RLS limits it to tier 0. The R report
  should say so where it states its target.
- **Out of scope:** the nightly M-placement probe as `sig_audit` would still be denied on `ingest_run` (GQ-05) and
  `resolution` (GQ-13). That read scope is a separate decision.

## Alternatives considered

- **Grant the three tables to `sig_read_public`.** That reopens the §37 surface P34.25 closed, and the public API's
  role would read the camera-site machinery and graph internals. Rejected (the operator's selection names
  `sig_audit` only).
- **Make `sig_audit` a member of `sig_materialize` (or `sig_export`).** `sig_materialize` can write (INSERT on the
  materialised tables) and both read far more than two checks need. Rejected.
- **Column-level grants** on only the columns the two queries name. Tighter on paper, but the query columns would
  become schema: a reshaped evaluator, such as the server-side GQ-15 aggregate proposed for its 60 s risk, would need
  another migration and could fail on hosted. The three tables hold no Part VIII material beyond entity ids, so the
  extra precision does not justify that fragility. Rejected.
- **A `SECURITY DEFINER` function that returns the aggregates.** It moves check logic into the schema, so every
  evaluator change becomes a migration and the owner's rights run inside the audit path. Rejected.
- **Run the checks as the owner `sig`.** Violates SIG-CONF-013. Rejected.
- **Also grant the M-placement relations** (`resolution`, `ingest_run`, `ingest_run_report`). Outside the decision,
  which names exactly the GQ-15/GQ-24 tables. Left for a later decision.

## Revisit trigger

- GQ-15 or GQ-24 starts reading another relation, or stops reading one of the three. The derivation test fails. A new
  change and an amending ADR decide the new set; widening is never done by editing this change.
- RLS is enabled on `relationship`, `camera_site_execution` or `camera_site_match`. Under FORCE RLS without a
  `sig_audit` policy, the checks would quietly measure zero rows. The DB test fails, and an ADR decides the login's
  policy.
- `sig_audit` needs a read for a check outside R placement (the nightly M probe as `sig_audit`: GQ-05 `ingest_run`,
  GQ-13 `resolution`; the I-placement GQ-19 `ingest_run_report`). That widening is a new ADR.
- The hosted deploy finds `sig-pg` already holding a grant on one of the three tables to `sig_audit` or
  `sig_read_public`, or `sqitch status` shows any change pending besides this one. Stop and re-judge before deploying.
