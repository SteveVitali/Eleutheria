# ADR-262 — The release-gate R-placement quality run may execute on the operator workstation, impersonating the exec identity

- Date: 2026-12-06
- Status: accepted. This change adds records and a declaration only; nothing is applied. The Token Creator binding, the
  exec identity's declared grants and the `sig-audit-password` value are hosted steps for the window after
  2026-12-13T12:00Z, each under its own signed go
- Ticket: none. Obligation D-P37.65a-25 (V15's `sig.quality-report/1`), under the D-P37.65a-1 orchestration
- Base: `main` (`d13391f5`)
- Authority: the operator, 2026-12-06T19:31:20Z, AskUserQuestion in the Claude Code orchestration session. Selection
  "Workstation, impersonated (Recommended)", recorded as the GATE DECISIONS `decision` row 2026-12-06T19:31Z for
  D-P37.65a-1 (branch `r11/P38.3c-round11-integration-plan-2`)
- Amends: ADR-202 (narrowly — its rejected alternative "Operator workstation as the execution host" gets one bounded
  exception; every other part of ADR-202 stands)
- Relates: ADR-261 (the `sig_audit` grants this run needs), ADR-154 (release gate V15), SIG-CONF-013 (least-privilege
  audit path + per-run probe record), HG-09 (secrets in environment / Secret Manager only)

## Context

ADR-202 rejected the operator workstation as an execution host: a workstation `gcloud`/proxy session carries the
operator's broad project credentials, so "least-privilege" would be unverifiable. It put hosted probes on ephemeral
`sig-exec-*` Cloud Run jobs running as `sig-quality-probe-rt`.

The release gate's R-placement run does not fit that host. `sig-ops quality run --placement R` has two halves:

- file scans (GQ-10, GQ-14, GQ-27) over the release tree passed as `--scan-dir`;
- spine checks (GQ-15, GQ-18, GQ-24) over `sig-pg` as `sig_audit`.

The release tree for a cut lives on the operator workstation, where the candidate is built and verified. The exec
host has no such tree. It mounts only `evidence/captures/` read-only. Getting the tree there would mean a new
fetch-and-mount path for the one-off job, which is more new machinery than this run needs. V15 needs a real report
after the ninth cut (operator row 2026-12-06T18:34Z).

Impersonation removes the core of ADR-202's objection for the cloud half. The Cloud SQL Auth Proxy (v2,
`--impersonate-service-account`) and `gcloud` (`--impersonate-service-account`) both mint short-lived tokens **as** a
named service account. Every cloud call in the run is then authorised by that account's IAM bindings, not the
operator's. Minting those tokens requires `iam.serviceAccounts.getAccessToken` on the target account. That permission
is in `roles/iam.serviceAccountTokenCreator`. It is **not** in the basic roles: the predefined `roles/owner` and
`roles/editor` definitions carry `iam.serviceAccounts.actAs` but not `getAccessToken` (`gcloud iam roles describe`,
read 2026-12-06). So the operator needs an explicit Token Creator grant on that one account. Before this change,
`ops/iam_identities.toml` did not declare it.

## Decision

**A narrow exception to ADR-202's rejected alternative.** It covers exactly one run type:

- **Run:** `sig-ops quality run --placement R`, the release-gate report V15 consumes (`sig-ops release verify
  --quality-report`). No other verb is covered. In particular, the M-placement nightly probe, the baseline leg, return
  passes, the recovery apply, any `--apply` leg and any other `sig-exec-*` purpose stay on the exec host or their own
  legs.
- **Host:** the operator workstation, against the local release tree as `--scan-dir`.
- **Cloud identity:** `sig-quality-probe-rt`, by impersonation only. The Cloud SQL Auth Proxy runs with
  `--impersonate-service-account` set to that account. The `sig-audit-password` read and the probe-record upload use
  `gcloud … --impersonate-service-account` with the same account. All three cloud actions run on that account's
  declared grants:
  - `roles/cloudsql.client`;
  - accessor on `sig-audit-password`;
  - create-only under `ops/probes/` on the restricted bucket.
- **DB identity:** `sig_audit` only. It is read-only by role default and by `connect_readonly`, has a 60 s statement
  timeout and NOBYPASSRLS, and reads the §37 surface plus the NEW-16 and ADR-261 tables. No other login is ever used on
  this path. In particular, never the owner `sig`, `sig_recovery_login`, `sig_materialize_login` or an intake login.
- **Secret handling (HG-09):**
  - The password is read from Secret Manager into the process environment only, as libpq's `PGPASSWORD`.
  - `SIG_DB_DSN` carries a password-free conninfo (`host=127.0.0.1 port=<port> dbname=sig user=sig_audit`), so the
    DSN can never leak the value.
  - The password never goes in a file, argv, `.pgpass`, shell history or log.
  - Both variables are unset when the run ends.
  - `sig-ops quality run` already takes its DSN from `SIG_DB_DSN` and opens it read-only, so no code change is needed.
    `tests/db/test_audit_quality_read_surface.py` exercises exactly this environment shape against a real `sig_audit`
    login and asserts the value appears in no record or output.
- **IAM declaration:** `ops/iam_identities.toml` gains a **record-only** `[[impersonation]]` row:
  - It names the symbolic `operator`, `roles/iam.serviceAccountTokenCreator` **on the `sig-quality-probe-rt` resource**
    (never project-wide), authority this ADR, and scope this run type.
  - `load_declaration` validates it fail-closed: only `operator`, only Token Creator, only a one-off exec identity, and
    an ADR authority is required.
  - No leg renders or applies it, because `operator` never resolves to an IAM member. The operator applies it by hand
    under a signed go and may remove it after the run.
- **Window:**
  - Never inside 03:00–06:30Z.
  - Never inside the monthly batch window (day 6 00:00Z → day 13 12:00Z), which the scheduled probe also respects
    (`ops/src/ops/quality_job.py`).
  - For the first run, only after the hosted steps of the 19:31Z row's part (c) have landed, in the window after
    2026-12-13T12:00Z.
- **Per-use record (SIG-CONF-013):** each run writes `quality-report.json` and `probe-run.json` (`sig.probe-run/1`)
  under a local `--out` directory. The operator then uploads both, as the impersonated account, as new objects under
  `gs://<project>-sig-restricted/ops/probes/quality-r/<date>/`. The run's record is cited in the release-verify run
  ledger and the HG-11 readout. A run without an uploaded record did not happen for V15's purposes.

## Why this answers ADR-202's objection

ADR-202's concern was that the probe's rights would be the operator's rights, unverifiably. Under this exception:

- **Cloud rights are the scoped account's.** Every cloud call is made with a token minted for `sig-quality-probe-rt`.
  A missing grant on that account fails the call even though the operator holds Owner. The proxy reports the
  impersonated principal at startup. Where Data Access audit logs are enabled for IAM credentials and Cloud SQL, the
  token mint and the connection carry the account and its delegation chain.
- **DB rights are `sig_audit`'s.** The connection authenticates as `sig_audit`. Its grants are SELECT-only, as the
  verifies of `audit_login` and `audit_quality_read_surface` show. The session is read-only. The run cannot write to
  `sig-pg` whoever runs the host.

## Consequences

- V15 can bind a real R report built from the cut's own release tree and the live spine without new exec-host
  machinery.
- **What this weakens:**
  - The workstation still holds the operator's broad credentials (ADC, `gcloud` login) next to the run. Least
    privilege at the cloud layer depends on the procedure's flags, not on the host. A run started without
    `--impersonate-service-account` would connect with the operator's rights. The DB layer still binds it to
    `sig_audit`.
  - The Token Creator binding lets the operator mint `sig-quality-probe-rt` tokens for any purpose while it stands.
    That account's rights are a strict subset of the operator's, so this adds no reach the operator lacked. It does
    add a standing credential path to audit. Removing the binding after each run is the tighter posture.
  - The run's honesty rests on the operator following the procedure. It is not enforced by a job definition the way
    the exec host is.
- The IAM `diff` legs do not read service-account-level IAM policies, so the record-only row is not drift-checked
  automatically. Read the policy back as shown in the procedure.

## Operator procedure

Placeholders: `<project>` (shell only, never committed), `<operator account>`, `<release tree>` (the cut's local
candidate tree), `<pub>` (the publication id), `<stamp>` (`date -u +%Y%m%dT%H%M%SZ`), `<date>` (`date -u +%F`).

**Prerequisites.** Each is a hosted step under its own signed go, after 2026-12-13T12:00Z:

1. ADR-261's grant is deployed on `sig-pg`.
2. `sig-audit-password` exists, with `sig_audit`'s password set from it.
3. `sig-quality-probe-rt` holds its declared exec-leg grants: `roles/cloudsql.client`, the secret accessor on
   `sig-audit-password`, and the conditioned `objectCreator` on `ops/probes/`.
4. The Token Creator binding below is in place.

```sh
export SIG_GCP_PROJECT=<project>                                     # shell only
SA="sig-quality-probe-rt@${SIG_GCP_PROJECT}.iam.gserviceaccount.com"
date -u +%FT%TZ          # refuse inside 03:00–06:30Z or day 6 00:00Z → day 13 12:00Z

# 0. Token Creator on THIS SA only (signed go; read back first, apply only if absent)
gcloud iam service-accounts get-iam-policy "$SA" --project "$SIG_GCP_PROJECT" --format=json
gcloud iam service-accounts add-iam-policy-binding "$SA" --project "$SIG_GCP_PROJECT" \
  --member "user:<operator account>" --role roles/iam.serviceAccountTokenCreator

# 1. the proxy, impersonating the scoped account (loopback only)
cloud-sql-proxy "${SIG_GCP_PROJECT}:us-central1:sig-pg" --address 127.0.0.1 --port 5433 \
  --impersonate-service-account "$SA" --quiet &

# 2. the password into the environment only, read AS the scoped account; the DSN carries no secret
PGPASSWORD="$(gcloud secrets versions access latest --secret=sig-audit-password \
  --project "$SIG_GCP_PROJECT" --impersonate-service-account "$SA")"
export PGPASSWORD
export SIG_DB_DSN="host=127.0.0.1 port=5433 dbname=sig user=sig_audit"

# 3. the run (read-only end to end; exit 0 pass / 3 partial / 4 fail)
uv run sig-ops quality run --placement R --scan-dir <release tree> \
  --target "hosted-spine+release:<pub>" --out ~/sig-work/quality-r-<stamp>
unset PGPASSWORD SIG_DB_DSN
kill %1

# 4. the per-use record, uploaded AS the scoped account (create-only scope)
gcloud storage cp ~/sig-work/quality-r-<stamp>/quality-report.json \
  "gs://${SIG_GCP_PROJECT}-sig-restricted/ops/probes/quality-r/<date>/<stamp>-quality-report.json" \
  --impersonate-service-account "$SA"
gcloud storage cp ~/sig-work/quality-r-<stamp>/probe-run.json \
  "gs://${SIG_GCP_PROJECT}-sig-restricted/ops/probes/quality-r/<date>/<stamp>-probe-run.json" \
  --impersonate-service-account "$SA"

# 5. the standalone gate verdict; V15 consumes the same file through
#    `sig-ops release verify … --quality-report ~/sig-work/quality-r-<stamp>/quality-report.json`
uv run sig-ops quality gate --report ~/sig-work/quality-r-<stamp>/quality-report.json

# 6. (recommended) remove the binding again
gcloud iam service-accounts remove-iam-policy-binding "$SA" --project "$SIG_GCP_PROJECT" \
  --member "user:<operator account>" --role roles/iam.serviceAccountTokenCreator
```

**Read-back.** In the report, GQ-15, GQ-18 and GQ-24 each have `outcome` in {`pass`, `fail`}. None reads
`not_evaluable` with "no spine connection", and there is no traceback. Whether they pass is V15's question.

**Stop rules.** Stop on any of these:

- `permission denied`: ADR-261 is not deployed, or the run is not connected as `sig_audit`.
- A proxy or `gcloud` error naming the operator's account rather than the scoped one: impersonation is not in effect.
- `canceling statement due to statement timeout`: GQ-15's whole-table read is the known 60 s risk.

## Alternatives considered

- **The exec host (ADR-202's shape) with a GCS-fetched release tree.** This is the strictest posture, but it needs a
  new fetch path, a current-code image and a release-tree staging step on the one-off job. Not needed for the first
  release's V15 binding. It remains the place to move this run if it becomes routine (see the revisit trigger).
- **Workstation with the operator's own credentials.** This is exactly what ADR-202 rejected: the run's cloud rights
  would be the operator's. Rejected.
- **A service-account key file for `sig-quality-probe-rt`.** A long-lived secret in a file violates HG-09, and the
  declaration requires zero user-managed keys. Rejected.
- **Project-level Token Creator for the operator.** That would allow impersonating every runtime identity, including
  writers. Rejected: the binding is on the one account.

## Revisit trigger

- The R run becomes routine: scheduled, repeated each cut, or run by anyone other than the operator. Move it to the
  exec host with a fetched release tree, and retire the exception and its `[[impersonation]]` row.
- Any other run type is proposed for the workstation path. That is a new ADR, never a widening of this one.
- The run needs a cloud permission `sig-quality-probe-rt` lacks, or a DB login other than `sig_audit`. Re-judge both
  halves of the "why this answers ADR-202" argument.
- GCP changes what `roles/iam.serviceAccountTokenCreator` carries, or the basic roles gain `getAccessToken`. Re-read
  whether the declaration is still needed and still the narrowest.
