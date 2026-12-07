# D-P37.65a-25 / ADR-261 + ADR-262 — `sig_audit` can read what its M/R quality checks read; the release-gate R quality run may run on the workstation, impersonated

## Why

V15 needs a real `sig.quality-report/1` from `sig-ops quality run --placement R` (operator row 2026-12-06T18:34Z). The
R placement's spine checks connect as the read-only `sig_audit` login (SIG-CONF-013). That login reaches only the public
read role's §37 surface plus the two NEW-16 tables. `public_read_allowlist` (P34.25) took `relationship` and the
`camera_site_*` tables off that role, so GQ-15 and GQ-24 hit `permission denied`. The nightly placement-M probe
(`quality nightly`) and the baseline leg also connect as `sig_audit`, and there GQ-05 (`ingest_run`) and GQ-13
(`resolution`) hit the same wall. `run_quality_probe` does not catch evaluator errors, so the denial aborts the whole
run and no report is written (the nightly verb records a failed run instead). CI missed this because the seeded
quality-probe test connects as the superuser.

The R run also needs the cut's local release tree as `--scan-dir`. ADR-202 rejected the operator workstation as an
execution host.

Operator decision row 2026-12-06T19:31Z for D-P37.65a-1 (GATE DECISIONS, branch `r11/P38.3c-round11-integration-plan-2`):
"Grant exact tables (Recommended)" + "Workstation, impersonated (Recommended)" + "All together after AR-3 (Recommended)".
Operator instruction 2026-12-06T20:07:08Z, recorded as decision row 2026-12-06T20:07Z: fix the placement-M gap in the
same unreleased change. Obligation: **D-P37.65a-25**.

## What

- **New sqitch change `audit_quality_read_surface`** (`[audit_login public_read_allowlist]`, appended to
  `db/sqitch.plan`; ADR-261):
  - deploy: `GRANT SELECT ON ingest_run, resolution, relationship, camera_site_execution, camera_site_match TO
    sig_audit`. Only `sig_audit`: `sig_read_public` gets nothing, there is no write, and this is the whole change.
  - revert: revokes exactly those five.
  - verify proves:
    1. the five grants exist;
    2. `sig_read_public` still cannot read them;
    3. `sig_audit` holds no INSERT/UPDATE/DELETE/TRUNCATE, at table or column level, on any relation in any non-system
       schema;
    4. `sig_audit` has no write-capable role membership.
  - **Which paths run as `sig_audit`:** `quality nightly` (M) and `quality baseline` (M and R) through `nightly_dsn`,
    and `quality run --placement R` (ADR-262) through `SIG_DB_DSN`. No path runs placement I (GQ-19,
    `ingest_run_report`) as `sig_audit`, so it is not granted; it stays a revisit trigger.
  - **How the list was derived:** every `FROM`/`JOIN` in the SQL of every implemented spine evaluator M or R selects
    (seam deferrals excluded), with CTE names removed and GQ-03's `_claim_block` f-string resolved to `claim`:

    | relation | read by | how `sig_audit` reads it |
    |---|---|---|
    | `ingest_run` | GQ-05 (M) | **this grant** |
    | `resolution` | GQ-13 (M) | **this grant** |
    | `relationship` | GQ-15 (M, R) | **this grant** |
    | `camera_site_execution` | GQ-24 (M, R) | **this grant** |
    | `camera_site_match` | GQ-24 (M, R) | **this grant** |
    | `claim` | GQ-03, 05, 07, 11, 13, 18, 21 | `sig_read_public` (tier-0 RLS) |
    | `claim_evidence` | GQ-03, 05, 11, 18 | `sig_read_public` (no RLS) |
    | `evidence_capture` | GQ-03, 05, 11, 18 | `sig_read_public` (tier-0 RLS) |
    | `evidence_artifact` | GQ-03, 05, 11, 18 | `sig_read_public` (tier-0 RLS) |
    | `entity` | GQ-07, 21 | `sig_read_public` (no RLS) |

    No evaluator reads a view. The only non-built-in function is PostGIS `ST_DWithin` over `::geography` (GQ-11),
    which PUBLIC can execute. The public-surface reads are intentional: the checks measure the public tier, and nothing
    is re-granted for them. `tests/ops/test_audit_quality_grant_matches_checks.py` re-derives the whole table from the
    evaluators' source and requires derived − public surface = the GRANT list = the REVOKE list, with the per-check
    provenance above. It also requires the five public reads to be on `public_read_allowlist`'s re-grant.
  - **RLS:** none of the five granted tables has RLS (`relrowsecurity`/`relforcerowsecurity` false, and no
    `ENABLE ROW LEVEL SECURITY` or `CREATE POLICY` on them anywhere in `db/deploy`). So no policy is needed or added. A
    DB test fails if RLS ever appears on them, which is ADR-261's revisit trigger. Another DB test pins the RLS state
    of the public-surface reads and `sig_visible_max_tier() = 0` for `sig_audit`.
- **`ops/src/ops/db_logins.py`:** `sig-ops db-login --role sig_audit verify` reads the five tables back as
  `quality_read_tables`. They report `not_evaluable` until the hosted deploy, the same way the NEW-16 grants do. Three
  refused-write probes are added for the granted tables (`relationship`, `camera_site_match`, `resolution`).
- **ADR-262 (amends ADR-202 narrowly):** only `sig-ops quality run --placement R`, on the operator workstation, may
  run against the local release tree, under these conditions:
  - every cloud call impersonates `sig-quality-probe-rt`: the Cloud SQL Auth Proxy `--impersonate-service-account`,
    the `gcloud secrets versions access` read and the `gcloud storage cp` record upload;
  - the DB login is `sig_audit` only;
  - the password lives only in `PGPASSWORD`, and `SIG_DB_DSN` carries no secret (HG-09).

  No code change was needed: `quality run` already takes `SIG_DB_DSN` from the environment and opens it read-only.
  Each run's records go under `ops/probes/quality-r/<date>/` (SIG-CONF-013). The ADR includes the operator procedure,
  with placeholders only, and `docs/ops/RUNBOOK.md` §16 points to it. ADR-202 gets
  `- **Status:** Amended by ADR-262 (2026-12-06)`.
- **IAM declaration:** impersonation needs `iam.serviceAccounts.getAccessToken`. The predefined `roles/owner` and
  `roles/editor` do not carry it (`gcloud iam roles describe`, read-only), so the operator needs
  `roles/iam.serviceAccountTokenCreator` on that one service account. `ops/iam_identities.toml` gains a **record-only**
  `[[impersonation]]` row: symbolic `operator`, Token Creator, resource-level on `sig-quality-probe-rt`, authority
  ADR-262. `ops/src/ops/iam_identities.py` validates it fail-closed: only `operator`, only Token Creator, only a
  one-off exec identity, and an ADR authority is required. No leg renders or applies it. **Nothing was applied.**
- **Bookkeeping:**
  - revisit-trigger rows for ADR-261 and ADR-262 (home BL-087; both quiet at authoring);
  - Appendix F rows and the regenerated spec;
  - BL-087 sources and the regenerated `BACKLOG.md`;
  - the regenerated ADR index;
  - CHANGELOG.

  Revisit triggers: ADR-202's triggers were evaluated and did not fire (`sig_audit` gains no write; this adds no
  second exec-host workload class). ADR-201's did not fire (no new conditioned storage grant). ADR-012's did not fire.
  P34.25 has no ADR of its own.

## Not in this PR (hosted)

No hosted infrastructure was touched: no `gcloud` mutation and no connection to `sig-pg`. Under the 19:31Z row's part
(c), these steps run in one `sig-pg` window after the AR-3 window ends (2026-12-13T12:00Z), in order, each under its own
signed go:

1. the `sig-audit-password` secret;
2. the IAM bindings (the exec-leg grants and the Token Creator binding);
3. the secret value;
4. an on-demand `sig-pg` backup;
5. **this change's deploy** (hosted `sqitch status` must show exactly this one change pending);
6. the role password.

## Evidence

All runs are local; exit codes are the real ones.

- `SIG_REQUIRE_DB_TESTS=1 uv run pytest -q tests/db/test_audit_quality_read_surface.py tests/db/test_audit_login.py
  tests/db/test_public_read_allowlist.py tests/db/test_quality_probe.py tests/db/test_er_rerun_login.py
  tests/db/test_materialize_role.py`: **139 passed, exit 0**.
- `SIG_REQUIRE_DB_TESTS=1 uv run pytest -q tests/db` (the whole plan deployed with `--verify`, so every change's verify
  runs, including this one's, plus the per-change revert drills): **850 passed, exit 0**. The repo has no
  plan-wide deploy→revert round-trip suite. This change's own drill runs on its own container: deploy, `revert --to
  @HEAD^` (the five grants are gone and `audit_login`'s posture stays), then `deploy --verify` again.
- `tests/db/test_audit_quality_read_surface.py` covers:
  - GQ-05, GQ-13, GQ-15, GQ-24, the whole M and R placements, the `quality run` CLI and the `quality nightly` verb
    as a real `sig_audit` login. The CLI and nightly tests use a password-free DSN plus `PGPASSWORD` and check the
    password is absent from every record and output.
  - Over a seeded spine under `SET LOCAL ROLE sig_audit`: every M and R spine check measures exactly what the
    superuser measures (GQ-05 evaluates 1 / measures 1.0; GQ-13 1 / 1; GQ-15 2 / 3; GQ-24 1 / 1). The public read
    role is refused GQ-05, GQ-13, GQ-15 and GQ-24.
  - The exact direct ACL: NEW-16 plus these five, SELECT only, and no column ACLs.
  - No write privilege on any relation.
  - Sixteen write statements refused under a read-write `SET ROLE`, and five refused on a real login.
  - No RLS on the five tables; the public-surface reads are tier-0-bounded.
  - `db-login verify` reports `overall=pass`.
- `uv run pytest -q tests/ops`: **2677 passed, 2 skipped, exit 0**. This includes the new
  `test_audit_quality_grant_matches_checks.py` and the `[[impersonation]]` load and refusal tests in
  `test_iam_exec_leg.py`.
- `uv run pytest -q tests/unit`: **3065 passed, 9 skipped, exit 0**. This includes `test_policy_adrs.py`, `test_sqitch_hygiene.py` (planner
  identity, planned_at ≤ commit) and `test_no_future_date_literals.py`.
- `uv run pytest -q docs/build/tools/test_adr_index_check.py docs/build/tools/test_adr_triggers.py
  docs/build/tools/test_check_spec_src.py tests/unit/test_backlog_housekeeping.py`: **50 passed**.
- `uv run python docs/build/tools/adr_triggers.py check`: **257 rows OK, exit 0**.
- `make docs-check`: **exit 0** (ADR index, triggers, runbook checker, live-claims corpus, redaction guard).
- `make lint format-check`: clean. `uv run mypy -p ops`: no issues. `make verify-gen`: **exit 0** (the DB change
  touches no generated artifact).
- Range checks over `origin/main...HEAD`, all exit 0: build-memory history, trailers, gate signatures (0
  gate-affecting records), changelog gate, live-claims range, recorded-CI verifier.

🤖 Generated with [Claude Code](https://claude.com/claude-code)
