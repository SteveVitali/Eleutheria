# SPDX-License-Identifier: Apache-2.0
# Copyright (C) 2026 The SIG project. Code is Apache-2.0; data and documentation
# carry per-artifact licences — see LICENSE and docs/2_canonical_design_spec.md §42.
#
# ops/gcp/config.sh — shared, PARAMETERISED configuration for the GCP IaC
# (P24.1 / DEPLOY.1 / GL-DEPLOY-01, ADR-075). Sourced by every script in this
# directory. It contains NO secret and NO literal project id: the project comes
# from the environment ($SIG_GCP_PROJECT, go-live spec D3 / RISK-P21-05), and
# every credential is a Secret Manager *reference* by name only (HG-09).
#
# shellcheck shell=bash

# --- project + location (env-parameterised) ----------------------------------
# The GCP project id is NEVER written literally in a tracked file (this repo is
# public). The operator exports SIG_GCP_PROJECT (name `eleutheria`, GL-GATE-04).
: "${SIG_GCP_PROJECT:=}"
# Region/zone default to an always-free-tier region (SIG-STORE-003 zero-cost):
# the e2-micro free instance is only free in us-west1 / us-central1 / us-east1.
: "${SIG_GCP_REGION:=us-central1}"
: "${SIG_GCP_ZONE:=us-central1-a}"

# --- resource names (derived from the project id) ----------------------------
# Buckets. Public-read is granted ONLY on the published compartment (sig-public)
# and the static site (sig-web); restricted compartments and backups stay
# private (Part VIII §42 compartment separation; GL-DEPLOY-01).
export SIG_BUCKET_WEB="${SIG_GCP_PROJECT}-sig-web"              # static Astro site (public-read)
export SIG_BUCKET_PUBLIC="${SIG_GCP_PROJECT}-sig-public"        # published compartment: exports/deposits/tiles (public-read)
export SIG_BUCKET_RESTRICTED="${SIG_GCP_PROJECT}-sig-restricted" # non-published compartments + mirrors (PRIVATE)
export SIG_BUCKET_BACKUPS="${SIG_GCP_PROJECT}-sig-backups"      # pg_dump + OCFL backup sync (PRIVATE)

# P37.3 (SIG-STORE-048, ADR-177): the dedicated evidence bucket — the OCFL
# capture store moves here under a 365-day UNLOCKED retention policy (B-14=a:
# lawful takedowns + the WV-06 deletion path stay possible; lock only after
# review) — and the weekly off-instance replica target (dual-region).
export SIG_BUCKET_EVIDENCE="${SIG_GCP_PROJECT}-sig-evidence"      # the OCFL capture store (PRIVATE, retention 365d unlocked)
export SIG_BUCKET_RESTRICTED_DR="${SIG_GCP_PROJECT}-sig-restricted-dr"  # weekly replica target (PRIVATE, dual-region)
# The bucket every ingest job's captures volume mounts. The committed default
# stays the restricted bucket until the D-P37.3-1 leg runs: evidence-store.sh
# exports the evidence bucket itself for its repoint leg, and the leg's own
# amendment flips this default — a pre-leg full reconcile can never mount a
# job on a bucket that does not exist yet.
export SIG_CAPTURE_BUCKET="${SIG_CAPTURE_BUCKET:-${SIG_BUCKET_RESTRICTED}}"
# The second project the monthly-export cross-copy lands in (env-only; a
# project id is never committed — GL-GATE-04).
export SIG_BACKUP_PROJECT="${SIG_BACKUP_PROJECT:-}"
export SIG_EXPORT_COPY_DEST="${SIG_BACKUP_PROJECT:+${SIG_BACKUP_PROJECT}-sig-backups}"

# P37.3 evidence-store leg constants (evidence-store.sh): the contract's
# retention in days (unlocked), the window the named mutation keeps (never
# 03:00-10:00Z daily — the QA metadata band every ops mutation holds; the
# repoint leg additionally refuses while an ingest execution runs), the
# recorded-author env (OM-20 scope discipline), and the test-only clock seam.
export SIG_EVSTORE_RETENTION_DAYS="365"
export SIG_EVSTORE_STATE_DIR="${SIG_EVSTORE_STATE_DIR:-${TMPDIR:-/tmp}/p37.3-evstore}"
export SIG_EVSTORE_AUTHOR="${SIG_EVSTORE_AUTHOR:-}"
export SIG_EVSTORE_NOW="${SIG_EVSTORE_NOW:-}"
export SIG_REPLICA_JOB="sig-restricted-replica"
export SIG_REPLICA_SCHED="sig-sched-restricted-replica"
export SIG_EXPORT_COPY_JOB="sig-pg-export-copy"
export SIG_EXPORT_COPY_SCHED="sig-sched-pg-export-copy"

# --- P37.4a security baseline (ops/gcp/security-baseline.sh, ADR-231) --------
# The named OM-20 mutation: enable Artifact Registry scanning + KMS, create the
# sig-release keyring / sig-image-sign asymmetric key (key material never
# leaves GCP), sign every deployed image digest with cosign, and wire the
# signing hook into the deploy path (lib.sh `security_sign_image`, called by
# web.sh after a digest-pinned deploy — armed when SIG_SECB_SIGNING=1).
export SIG_SECB_STATE_DIR="${SIG_SECB_STATE_DIR:-${TMPDIR:-/tmp}/p37.4a-secb}"
export SIG_SECB_AUTHOR="${SIG_SECB_AUTHOR:-}"
export SIG_SECB_NOW="${SIG_SECB_NOW:-}"
export SIG_SECB_SIGNING="${SIG_SECB_SIGNING:-0}"
export SIG_KMS_LOCATION="global"
export SIG_KMS_RING="sig-release"
export SIG_KMS_KEY_NAME="sig-image-sign"
export SIG_COSIGN_KEY_URI="gcpkms://projects/${SIG_GCP_PROJECT}/locations/${SIG_KMS_LOCATION}/keyRings/${SIG_KMS_RING}/cryptoKeys/${SIG_KMS_KEY_NAME}/cryptoKeyVersions/1"
export SIG_SECB_RECORD_PREFIX="ops/security/"

# --- P37.4b restricted-byte access posture (ops/gcp/restricted-access.sh,
# ADR-232, SIG-SEC-005/SIG-EVID-012) ------------------------------------------
# The named OM-20 mutation's second half: the audited restricted-byte access
# function (`sig-ops restricted-access read` logs sig.restricted-access/1
# under ops/access-log/ BEFORE the fetch), the scheduled purge of expired log
# rows (sig-access-log-purge, weekly), the GCS Data Access audit logs
# (storage.googleapis.com DATA_READ+DATA_WRITE with the declared mechanical
# readers exempted — G1-13's volume control), the retention sink (a PRIVATE
# audit-logs bucket with a 90-day delete lifecycle + the log-volume alert
# def, FEA-18), and Cloud SQL sslMode ENCRYPTED_ONLY (G1-14). The gate cell
# names the log-volume cost read before and after — the prestate/cost legs
# record the byte_count/billing series into the state dir (measured, never
# smoothed).
export SIG_RACC_STATE_DIR="${SIG_RACC_STATE_DIR:-${TMPDIR:-/tmp}/p37.4b-racc}"
export SIG_RACC_AUTHOR="${SIG_RACC_AUTHOR:-}"
export SIG_RACC_NOW="${SIG_RACC_NOW:-}"
export SIG_BUCKET_AUDIT_LOGS="${SIG_GCP_PROJECT}-sig-audit-logs"   # the retention sink (PRIVATE)
export SIG_RACC_SINK="sig-data-access"
export SIG_RACC_ALERT_DEF="ops/gcp/data-access-alert-policy.json"
export SIG_RACC_PURGE_JOB="sig-access-log-purge"
export SIG_RACC_PURGE_SCHED="sig-sched-access-log-purge"
export SIG_RACC_PURGE_CRON="0 10 * * 0"   # weekly Sun 10:00Z — outside the 03:00-10:00Z band
export SIG_RACC_LOG_PREFIX="ops/access-log/"
export SIG_RACC_PURGE_PREFIX="ops/access-log-purge/"
export SIG_RACC_LIFECYCLE="ops/gcp/audit-logs-lifecycle.json"
export SIG_RACC_EXEMPT_SAS="sig-ingest-rt sig-export-rt sig-replica-rt"  # mechanical bulk readers (G1-13)

# Artifact Registry (the API image) + Cloud Run service (min-instances 0).
export SIG_AR_REPO="sig"
export SIG_AR_HOST="${SIG_GCP_REGION}-docker.pkg.dev"
export SIG_API_IMAGE="${SIG_AR_HOST}/${SIG_GCP_PROJECT}/${SIG_AR_REPO}/sig-api"
export SIG_RUN_SERVICE="sig-api"

# The compute host (ADR-075 DECISION = a single always-free e2-micro running the
# compose stack; Cloud SQL + Cloud Run for the API is the documented alternative).
export SIG_GCE_INSTANCE="sig-stack"
export SIG_GCE_MACHINE_TYPE="e2-micro"

# Cloud SQL (the DOCUMENTED ALTERNATIVE, ADR-075). Named here so the alternative
# path in provision.sh is complete; NOT provisioned by the default DECISION path.
# SIG_SQL_TIER is the live instance's steady-state tier — ADR-107's measured
# db-custom-1-3840 (1 vCPU / 3.75 GB), not the original db-f1-micro sketch
# (ADR-255). Bumps are temporary only (ADR-173 / Q-23): wave-c.sh L2 raises
# sig-pg to db-custom-2-7680 for a national run and L5 returns it here. Only
# provision.sh's plan-only alternative reads this value; nothing patches from it.
export SIG_SQL_INSTANCE="sig-pg"
export SIG_SQL_TIER="db-custom-1-3840"

# Secret Manager secret NAMES (references only — never values, HG-09). The
# operator creates the versions out-of-band; the runtime reads them by name.
export SIG_SECRET_PG_PASSWORD="sig-pg-password"
export SIG_SECRET_API_ENV="sig-api-env"

# The Astro static site + the export/tile bytes to sync (relative to repo root).
export SIG_WEB_DIST="web/dist"
export SIG_EXPORT_DIR="exports/out"

# --- recurring ingestion cadence (P25.7 / LIVE-OPS.7 d5) -----------------------
# The Cloud Run ingestion jobs exist (P25.2 created `sig-ingest-muckrock`); this
# wires ONLY the recurring trigger: a Cloud Scheduler HTTP job that invokes the
# job's :run endpoint with an OIDC-signed call from a dedicated service account
# (least-privilege: run.invoker on that job only). The cadence matches the
# source registry `cadence` field (`sig-orchestration interval --source
# muckrock` → 30 days); the job's targeted-lookup posture is unchanged
# (SIG-INGEST-036/037 — never a listing crawl).
export SIG_RUN_JOB_MUCKROCK="sig-ingest-muckrock"
export SIG_SCHEDULER_SA="sig-scheduler"
export SIG_SCHEDULER_JOB_MUCKROCK="sig-sched-muckrock"
export SIG_SCHEDULER_CRON_MUCKROCK="0 6 1 * *"   # monthly, 06:00 UTC

# --- scheduled live operations (P26.1 / OPS.2) ---------------------------------
# The `sig-probe` hosted-sweep job (every 6h) plus the per-source
# `sig-ingest-<id>` jobs driven by Cloud Scheduler triggers. The per-source
# rows — cadence, cron, job/scheduler names — live in `ops/cadence.toml` (the
# single source of truth, read via tomllib by scheduled-ops.sh); only the
# job-level constants live here. Alerts route through the existing sig-alerts
# receiver (P25.8): URL resolved at apply time, token via Secret Manager.
export SIG_RUN_JOB_PROBE="sig-probe"
export SIG_SCHEDULER_JOB_PROBE="sig-sched-probe"
export SIG_SCHEDULER_CRON_PROBE="0 */6 * * *"    # every 6h UTC
# P31.6 / ADR-113: the asserting-replay job — `sig-ops replay-ingest` over the
# persisted OCFL captures (ingest_run_capture digests), writing a fresh
# is_replay ingest_run. Operator-invoked only: deployed here, NEVER scheduled
# (a replay is a named decision, not a cadence).
export SIG_RUN_JOB_REPLAY="sig-replay-ingest"
# P35.1b (G1-NEW-4 keep-list): sig-export's BAKED args are a refused exit-64
# guard — `export.sh run` always overrides args at execute time, so a bare
# execute is a recorded no-op instead of a stale --as-of baked at deploy time.
# Shared by export.sh's job leg and fleet-sweep.sh's export-guard roll.
export SIG_EXPORT_GUARD="echo 'sig-export runs via ops/gcp/export.sh run — it supplies the real --as-of args at execute time; a bare execution is a refused no-op' >&2 && exit 64"
# --- the P35.1b fleet-hygiene sweep (ops/gcp/fleet-sweep.sh, ticket 291) -----
# One windowed leg-runner over the recorded contract sets: the six cruft-job
# deletions, the AR cleanup-policy dry-run + apply on the `sig` repo, the four
# cron reconciles, the sig-export guard roll, and the sig-alerts disposition.
# The contract window is a weekday 14:00–20:00Z slot ONLY (AR-3 + AR-2); an
# apply outside it exits 42 (queued). SIG_SWEEP_NOW overrides the clock for
# the offline guard test only; SIG_SWEEP_AUTHOR carries the recorded operator
# id every mutating apply needs (OM-20's scope discipline — silence is never
# consent); SIG_SWEEP_ALERTS_DISPOSITION names retire|rebuild for the
# sig-alerts leg; SIG_SWEEP_ALERT_IMAGE the rebuild's deployable image.
export SIG_SWEEP_STATE_DIR="${SIG_SWEEP_STATE_DIR:-${TMPDIR:-/tmp}/p35.1b-sweep}"
export SIG_ALERTS_SERVICE="sig-alerts"
export SIG_SECRET_ALERT_HOOK="sig-alert-webhook-token"
export SIG_WEB_SERVICE="sig-web"
export SIG_CADENCE_TOML="ops/cadence.toml"

# --- the P35.1c dispatcher consolidation (ops/gcp/dispatcher-consolidation.sh,
# ticket 291a; G1-TRIM B-13=a) ----------------------------------------------
# One windowed leg-runner over the committed [[retire_triggers]] contract set:
# prestate → deploy (the [dispatcher] job + its ONE hourly trigger on a pinned
# digest, plus the due-invoker bindings the dispatcher's class SA needs) →
# verify (shape assertions + a staged `--dry-run` execution — evaluation
# end-to-end, nothing executed) → retire (describe-first, target-checked
# deletes of exactly the disposition=retired names) → proof (every retired
# name absent, the kept pin + dispatcher trigger live, a closing live-diff
# carrying only recorded declared drift). Same weekday 14:00–20:00Z contract
# window as the sweep (AR-3 + AR-2); SIG_CONSOL_NOW overrides the clock for
# the offline guard test only; SIG_CONSOL_AUTHOR is the recorded operator id
# every mutating apply needs (OM-20); SIG_CONSOL_CADENCE_TOML is the offline
# test's fixture seam; SIG_CONSOL_STATE_DIR holds the sha256-sidecarred
# evidence captures.
export SIG_CONSOL_STATE_DIR="${SIG_CONSOL_STATE_DIR:-${TMPDIR:-/tmp}/p35.1c-consolidation}"

# --- custom domain + HTTPS load balancer (P27.10 / LAUNCH.10, ADR-098) ----------
# The canonical public origin. The domain + its DNS records are PUBLIC config, not
# secrets (HG-09) — a public domain name is safe to write literally, unlike any
# credential (which stays a Secret Manager reference by name). Env-overridable so a
# staging/preview domain can reuse the same IaC.
export SIG_WEB_DOMAIN="${SIG_WEB_DOMAIN:-surveillancegraph.org}"
export SIG_WEB_DOMAIN_WWW="${SIG_WEB_DOMAIN_WWW:-www.${SIG_WEB_DOMAIN}}"

# The external HTTPS Application Load Balancer that fronts the sig-web Cloud Run
# service with Google-managed TLS (ADR-098 — chosen over a Cloud Run domain mapping
# because the mapping requires interactive Search Console domain verification the
# cloud-platform ADC cannot perform; the LB needs none and yields a real reserved
# static IP as the apex/www A-record value). Names are derived, no literal project.
export SIG_LB_IP="sig-web-ip"                       # reserved global external IPv4
export SIG_LB_NEG="sig-web-neg"                     # serverless NEG → sig-web (regional)
export SIG_LB_BACKEND="sig-web-backend"             # global backend service (EXTERNAL_MANAGED)
export SIG_LB_CERT="sig-web-cert"                   # Google-managed cert (apex + www)
export SIG_LB_URLMAP="sig-web-urlmap"               # HTTPS url map: apex→backend, www→apex 301
export SIG_LB_HTTPS_PROXY="sig-web-https-proxy"     # target HTTPS proxy
export SIG_LB_HTTPS_FR="sig-web-fr-https"           # :443 global forwarding rule
export SIG_LB_REDIRECT_URLMAP="sig-web-http-redirect" # HTTP url map: :80 → HTTPS 301
export SIG_LB_HTTP_PROXY="sig-web-http-proxy"       # target HTTP proxy
export SIG_LB_HTTP_FR="sig-web-fr-http"             # :80 global forwarding rule

# P34.40 / ACT-17 (G3 §4.3 option 3a): the L2 `/v1/*` path rule — a serverless
# NEG + backend service for `sig-api`, then a URL-map path rule on the apex
# matcher. The `/intake/*` rule is DECLARED in ops/lb_routes.toml behind
# `enabled = false` (no `sig-intake` service exists; P37.59 owns it) — these
# names exist so the written-not-applied rule and its eventual service have
# stable, parameterised names. The release-registry bucket is P35.53's; named
# here so the (unrolled) registry-mount command is derived, never literal.
export SIG_LB_API_NEG="sig-api-neg"                 # serverless NEG → sig-api (regional)
export SIG_LB_API_BACKEND="sig-api-backend"         # global backend service
export SIG_INTAKE_SERVICE="sig-intake"              # the (nonexistent) receiver service
export SIG_LB_INTAKE_NEG="sig-intake-neg"           # serverless NEG → sig-intake
export SIG_LB_INTAKE_BACKEND="sig-intake-backend"   # global backend service
export SIG_BUCKET_RELEASE="${SIG_GCP_PROJECT}-sig-release"  # release registry (PRIVATE, P35.53)
export SIG_RELEASE_MOUNT="/mnt/rel"                 # sig-api's registry mount root
export SIG_RELEASE_REGISTRY_DIR="${SIG_RELEASE_MOUNT}/registry"  # --release-registry value

# --- the P35.53 release pipeline + staging origins (ops/gcp/release-infra.sh,
# row 331; REL-03a; SIG-REL-004/005; G3 §4.1/§5.1) -------------------------
# The three creates this row's OM-20 listing names: the private
# ${SIG_BUCKET_RELEASE} bucket (versioned, 30-day noncurrent lifecycle,
# uniform bucket-level access, public-access-prevention enforced, NO
# allUsers/allAuthenticatedUsers — its single-writer IAM conditions
# sig-release-rt to everything EXCEPT status/** and sig-status-rt to
# status/** only) + the IAM-only sig-web-staging/sig-api-staging services
# (same live digests as sig-web/sig-api, --no-allow-unauthenticated,
# SIG_STAGING=1, min-instances 0 — D-G3-10's ≈$0 answer) + the sig-release
# Cloud Run job on the reserved sig-release-rt SA (created by P34.42b's leg;
# this script binds it, never creates it). Same AR-3 + AR-2 window contract
# as the IAM legs: applies ≥ SIG_RELEASE_EARLIEST and never 03:00–06:30Z —
# the weekday 14:00–20:00Z slot is the preferred note, not the gate.
# SIG_RELEASE_NOW overrides the clock for the offline guard test only;
# SIG_RELEASE_AUTHOR is the recorded operator id every mutating apply needs
# (OM-20's scope discipline — silence is never consent).
export SIG_WEB_STAGING="sig-web-staging"
export SIG_API_STAGING="sig-api-staging"

# P36.38 / D-K3-5 [B-30] = yes: sig-api serves the v2 search indexes from
# verified local copies (Cloud Run local disk is memory — K3 §5.5), so the
# service memory is 1 GiB (was the 512 MiB default; ≈ +$3/mo recorded). The
# staged roll `ops/gcp/search-v2-roll.sh` applies it to the live service —
# never pre-authorised (D-P36.38-1); provision emits it so a fresh deploy
# matches the post-roll posture.
export SIG_API_MEMORY="1Gi"
export SIG_RELEASE_JOB="sig-release"
export SIG_RELEASE_LIFECYCLE="ops/gcp/release-bucket-lifecycle.json"
export SIG_RELEASE_EARLIEST="2026-10-13T12:00:00Z"  # same AR-3 freeze end as SIG_IAM_EARLIEST (declared later in this file)
export SIG_RELEASE_STATE_DIR="${SIG_RELEASE_STATE_DIR:-${TMPDIR:-/tmp}/p35.53-release}"
export SIG_RELEASE_AUTHOR="${SIG_RELEASE_AUTHOR:-}"
export SIG_RELEASE_REGISTRY_URI="gs://${SIG_BUCKET_RELEASE}"

# The P34.40 live window (OM-19): both legs ≥ the SIG_LB_EARLIEST bound below
# and never 03:00–10:00Z (the contract's named window open, row 249).
# lb-routes.sh + web-roll.sh enforce it in --apply; the override
# exists for the offline guard test only.
export SIG_LB_EARLIEST="2026-10-13T12:00:00Z"  # future-ok: scheduled: contract window
# The legs' restore-point + byte-compare capture dir (each script defaults to
# ${TMPDIR}/p34.40-l{1,2}); export to keep a run's prestate across invocations.
export SIG_LB_STATE_DIR="${SIG_LB_STATE_DIR:-${TMPDIR:-/tmp}/p34.40}"

# --- least-privilege runtime identities (P34.42a / G1-01, F-272, SIG-SEC-007) --
# One per-workload service account per Cloud Run service (AR-8). The committed
# declaration ops/iam_identities.toml (`sig.iam-identities/1`, read by
# `sig-ops iam`) carries the bindings + the sig-alerts invoker change; the
# windowed leg ops/gcp/iam-service-accounts.sh creates the SAs and makes the
# mutations — it must run BEFORE any deploy that names these accounts.
export SIG_SA_API="sig-api-rt"          # cloudsql.client + sig-pg-password accessor only
export SIG_SA_WEB="sig-web-rt"          # objectViewer on ${SIG_BUCKET_WEB} only
export SIG_SA_ALERTS="sig-alerts-rt"    # no project roles; accessor on sig-alert-webhook-token only (D-P34.42a-1 option (a))
export SIG_API_SA_EMAIL="${SIG_SA_API}@${SIG_GCP_PROJECT}.iam.gserviceaccount.com"
export SIG_WEB_SA_EMAIL="${SIG_SA_WEB}@${SIG_GCP_PROJECT}.iam.gserviceaccount.com"
export SIG_ALERTS_SA_EMAIL="${SIG_SA_ALERTS}@${SIG_GCP_PROJECT}.iam.gserviceaccount.com"
export SIG_IAM_TOML="ops/iam_identities.toml"
# The P34.42a live window (OM-19): the IAM leg applies ≥ the bound below and
# never 03:00–06:30Z (the contract's AR-3 + AR-2 window, row 251 — narrower
# than P34.40's band, matching the AR-3 daily freeze). SIG_IAM_NOW overrides
# the clock for the offline guard test only.
export SIG_IAM_EARLIEST="2026-10-13T12:00:00Z"  # future-ok: scheduled: contract window
export SIG_IAM_STATE_DIR="${SIG_IAM_STATE_DIR:-${TMPDIR:-/tmp}/p34.42a-iam}"

# --- least-privilege JOB identities (P34.42b / G1-01, F-272) -------------------
# One service account per job CLASS — ingest / probe / export / materialize —
# plus the reserved identities the jobs leg creates with no grants (the
# scheduler invoker + P34.44b/P35.53/P36.43's future runtime SAs). The job→class
# map + bindings live in ops/iam_identities.toml (read via `sig-ops iam plan
# --leg jobs`); ops/gcp/iam-job-identities.sh owns the (windowed) mutations:
# prestate → identities → bindings → jobs (88 same-image updates) → invokers
# (the scheduler move + the sig-alerts jobs-posture rule) → editor (the
# roles/editor removal — LAST, only after no workload still runs as it).
export SIG_SA_INGEST="sig-ingest-rt"
export SIG_SA_PROBE="sig-probe-rt"
export SIG_SA_EXPORT="sig-export-rt"
export SIG_SA_MATERIALIZE="sig-materialize-rt"
export SIG_SA_QUALITY_PROBE="sig-quality-probe-rt"  # reserved: P34.44b
export SIG_SA_RELEASE="sig-release-rt"              # reserved: P35.53
export SIG_SA_STATUS="sig-status-rt"                # reserved: P36.43
export SIG_SA_SCHEDULER="sig-scheduler"             # invoker only, never a runtime
# Same contract window as the services leg (OM-19, row 252): applies ≥
# SIG_IAM_EARLIEST and never 03:00–06:30Z; SIG_IAM_JOBS_NOW overrides the
# clock for the offline guard test only.
export SIG_IAM_JOBS_EARLIEST="${SIG_IAM_EARLIEST}"
export SIG_IAM_JOBS_STATE_DIR="${SIG_IAM_JOBS_STATE_DIR:-${TMPDIR:-/tmp}/p34.42b-iam}"

# --- declared-job seed bridge (P35.1a1 / D-P34.42b-2, manifest row 287a) -----
# The ONE authorized seed leg (ops/gcp/seed-declared-jobs.sh): create exactly
# the twelve declared-but-absent Cloud Run jobs (the ten r11-* batches + the
# two ADR-185 screened-lane sources) on the project default compute identity —
# migrated to sig-ingest-rt by P34.42b-live-2 — each with an existing
# sig-scheduler run.invoker binding and a Scheduler trigger created then
# immediately paused (R6 step 1). Its contract window is a weekday
# 14:00–20:00Z slot ONLY (apply exits 42 outside it); SIG_SEED_NOW overrides
# the clock for the offline guard test only.
export SIG_SEED_STATE_DIR="${SIG_SEED_STATE_DIR:-${TMPDIR:-/tmp}/p35.1a1-seed}"

# --- execution host + least-privilege DB logins (P34.43 / SIG-CONF-013) ------
# The one-off Cloud Run execution host (ops/exec_host.toml, rendered by
# `sig-ops exec-host`; the windowed leg is ops/gcp/exec-host.sh) and the two
# least-privilege DB logins (ops/gcp/db-logins.sh): sig_audit (L1) and
# sig_recovery_login (L2 — gated live:P34.46, enforced by the catalog read).
# Same contract window as the IAM legs (OM-19, row 253): applies ≥
# SIG_EXEC_EARLIEST and never 03:00–06:30Z; SIG_EXEC_NOW /
# SIG_DBLOGINS_NOW override the clock for the offline guard tests only.
export SIG_EXEC_EARLIEST="2026-10-13T12:00:00Z"  # future-ok: scheduled: contract window
export SIG_EXEC_STATE_DIR="${SIG_EXEC_STATE_DIR:-${TMPDIR:-/tmp}/p34.43-exec}"
export SIG_DBLOGINS_STATE_DIR="${SIG_DBLOGINS_STATE_DIR:-${TMPDIR:-/tmp}/p34.43-db}"
export SIG_EXEC_SA="${SIG_SA_QUALITY_PROBE}"    # the exec host's runtime identity
export SIG_EXEC_PREFIX="sig-exec"               # every one-off job is <prefix>-<purpose>-<stamp>
export SIG_EXEC_BUCKET="${SIG_BUCKET_RESTRICTED}"
export SIG_EXEC_MOUNT="/mnt/captures"           # the read-only captures mount
export SIG_EXEC_CAPTURE_PREFIX="evidence/captures/"
export SIG_EXEC_PROBE_PREFIX="ops/probes"       # one sig.probe-run/1 per use
export SIG_SECRET_AUDIT_PASSWORD="sig-audit-password"
export SIG_SECRET_RECOVERY_PASSWORD="sig-recovery-password"
export SIG_DB_ROLE_AUDIT="sig_audit"
export SIG_DB_ROLE_RECOVERY="sig_recovery_login"
export SIG_DBLOGINS_EARLIEST="${SIG_EXEC_EARLIEST}"

# P34.49 Part VIII at-rest audit (ops/gcp/at-rest-audit.sh — the L1 scan leg +
# the L2 protective-seal leg over the exec host). The legs ride the P34.43
# host's window: applies ≥ SIG_ATREST_EARLIEST and never 03:00–06:30Z;
# SIG_ATREST_NOW overrides the clock for the offline guard test only.
export SIG_ATREST_EARLIEST="${SIG_EXEC_EARLIEST}"
export SIG_ATREST_STATE_DIR="${SIG_ATREST_STATE_DIR:-${TMPDIR:-/tmp}/p34.49-atrest}"

# --- the P36.79 held-out search relevance set seal (R11-K13-SRCH-00) -------
# The ONE restricted-bucket object write of the row (OM-14): the sealed
# `sig.held-out-relevance-set/1` under search/held-out/ on the PRIVATE
# restricted bucket; only its sha256 is committed (B-28 = b). Pre-authorised
# in-ticket — named verbatim in the GATE-G5 OM-20 list (2026-10-25T18:40Z,
# expires GATE-G6). Contract window: any time outside 03:00-10:00Z (wider
# than the usual AR-3 band — the row's own cell), plus SIG_HELDOUT_AUTHOR
# per apply (OM-20 scope discipline). SIG_HELDOUT_NOW overrides the clock
# for the offline guard test only.
export SIG_HELDOUT_OBJECT="search/held-out/sig.held-out-relevance-set-1.json"
export SIG_HELDOUT_EARLIEST="2026-10-24T00:00:00Z"   # contract day (2026-10-24 authorship)
export SIG_HELDOUT_STATE_DIR="${SIG_HELDOUT_STATE_DIR:-${TMPDIR:-/tmp}/p36.79-heldout}"
export SIG_HELDOUT_AUTHOR="${SIG_HELDOUT_AUTHOR:-}"

# The P36.70 second-release acceptance rehearsal (row 417, R11-REL-11): the
# bounded, reversible rollback + withdrawal rehearsal legs on the second
# activated release (P36.72b's). Class S under operator
# sig.operator-authority/1 records — the B-9 standing go is valid now but
# expires at GATE-G6, when the P36.72b-promoted precondition lands (the
# contract's own fallback). Contract window (verbatim): "after P36.72b
# promotes (>= 2026-11-13T12:00Z); weekday 14:00-20:00Z".  # future-ok: scheduled: the contract window
export SIG_REHEARSAL_EARLIEST="2026-11-13T12:00:00Z"  # contract window open — future-ok: scheduled: the contract window
export SIG_REHEARSAL_REGISTRY="${SIG_RELEASE_REGISTRY:-${SIG_RELEASE_REGISTRY_URI}}"
export SIG_REHEARSAL_STATE_DIR="${SIG_REHEARSAL_STATE_DIR:-${TMPDIR:-/tmp}/p36.70-rehearsal}"
export SIG_REHEARSAL_AUTHOR="${SIG_REHEARSAL_AUTHOR:-}"        # the recorded operator id
export SIG_REHEARSAL_GO="${SIG_REHEARSAL_GO:-}"                # authorities/<name> go record (rollback)
export SIG_REHEARSAL_AUTHORITY="${SIG_REHEARSAL_AUTHORITY:-}"  # authorities/<name> takedown record
export SIG_REHEARSAL_ENTITY="${SIG_REHEARSAL_ENTITY:-}"        # low-stakes entity id(s), ≤4
export SIG_ATREST_REPORT_PREFIX="ops/probes/at-rest"   # the exec identity's only write scope
export SIG_ATREST_DENY_OBJECT="ops/seal/deny-set.json"       # sig.seal-deny/1 — a new VERSION per update
export SIG_ATREST_PUB002_OBJECT="ops/seal/pub002-listing.json"  # counts-only operator listing
export SIG_ATREST_AUTHOR="${SIG_ATREST_AUTHOR:-}"            # the recorded operator id (L2)

# --- the nightly graph-quality probe (P34.44b / SIG-CONF-006/007, ADR-205) ----
# The permanent `sig-quality-probe` Cloud Run job — nightly spine-probe (M)
# checks on the `sig_audit` login — plus its `sig-sched-quality-probe`
# Cloud Scheduler trigger, declared in ops/quality_probe.toml
# (sig.quality-probe/1, rendered by `sig-ops quality job`). The windowed leg
# ops/gcp/quality-probe.sh owns the mutations; its live: edges are
# P34.42b's reserved runtime SA + P34.43's sig_audit login (the `deps`
# action names whichever is missing and exits 42). Same contract window as
# the IAM/exec legs (OM-19, row 256): applies ≥ SIG_QUALITY_EARLIEST, never
# 03:00–06:30Z, and never inside the monthly batch window (day 6 00:00Z →
# day 13 12:00Z — the ingest batch owns those nights). SIG_QUALITY_NOW
# overrides the clock for the offline guard test only.
export SIG_QUALITY_JOB="sig-quality-probe"
export SIG_QUALITY_SCHED="sig-sched-quality-probe"
export SIG_QUALITY_TOML="ops/quality_probe.toml"
export SIG_QUALITY_PREFIX="ops/probes/quality/"       # inside the conditioned ops/probes/ scope
export SIG_BASELINE_PREFIX="ops/probes/quality-baseline/"
export SIG_QUALITY_EARLIEST="${SIG_EXEC_EARLIEST}"   # same AR-3 window
export SIG_QUALITY_STATE_DIR="${SIG_QUALITY_STATE_DIR:-${TMPDIR:-/tmp}/p34.44b-quality}"
# The current public release's objects the baseline's R placement scans —
# operator-supplied at leg time (gs://<bucket>/<prefix>/), fetched read-only
# and bounded by `sig-ops quality baseline`.
export SIG_BASELINE_RELEASE_PREFIX="${SIG_BASELINE_RELEASE_PREFIX:-}"
# The workload image the job/baseline deploy from (a ${SIG_API_IMAGE}:<tag>
# or digest — resolved to a pinned digest at apply, ADR-111).
export SIG_QUALITY_IMAGE="${SIG_QUALITY_IMAGE:-}"

# --- the scheduled restricted-corpus probe (P35.23 / SIG-CONF-008/013) -----
# The permanent `sig-rdc-probe` Cloud Run job — the restricted half of the
# real-data regression corpus: fetch the restricted member bytes from the
# OCFL capture root (conditioned evidence/captures/ read), sha256-verify
# them against the committed manifest, run the full M-4/M-5/M-6 harness
# over an overlay corpus, and write sig.rdc-report/1 + sig.probe-run/1
# under ops/probes/rdc/ — plus its `sig-sched-rdc-probe` trigger, declared
# in ops/rdc_probe.toml (sig.rdc-probe/1, rendered by `sig-ops rdc job`).
# Same OM-19 window as the quality legs: applies ≥ SIG_RDC_EARLIEST, never
# 03:00–06:30Z, never inside the day-6→13 batch window; SIG_RDC_NOW
# overrides the clock for the offline guard test only. The runtime
# identity is the confidence program's probe identity sig-quality-probe-rt
# — its conditioned grants fit the surface exactly (read
# evidence/captures/, create ops/probes/; no new grant, no secret).
export SIG_RDC_JOB="sig-rdc-probe"
export SIG_RDC_SCHED="sig-sched-rdc-probe"
export SIG_RDC_TOML="ops/rdc_probe.toml"
export SIG_RDC_PREFIX="ops/probes/rdc/"           # inside the conditioned ops/probes/ scope
export SIG_RDC_EARLIEST="${SIG_EXEC_EARLIEST}"    # same AR-3 window
export SIG_RDC_STATE_DIR="${SIG_RDC_STATE_DIR:-${TMPDIR:-/tmp}/p35.23-rdc}"
export SIG_RDC_IMAGE="${SIG_RDC_IMAGE:-}"         # a ${SIG_API_IMAGE}:<tag> | @sha256

# --- the scheduled parser canary (P37.15 / BL-025 canary part, G6 §4) ------
# The permanent `sig-parser-canary` Cloud Run job — the daily fixture-replay
# canary per parser family: replay every declared family's committed sample
# through the family's own parse + canary_findings path, raise the typed
# `parser_drift` issue (the report's typed-issue entries + the recorded-alert
# seam) on drift — plus its `sig-sched-parser-canary` trigger, declared in
# ops/parser_canary.toml (sig.parser-canary/1, rendered by
# `sig-ops parser-canary job`). Same OM-19 window as the quality/rdc legs:
# applies ≥ SIG_PARSER_CANARY_EARLIEST, never 03:00–06:30Z, never inside the
# day-6→13 batch window; SIG_PARSER_CANARY_NOW overrides the clock for the
# offline guard test only. The runtime identity is sig-quality-probe-rt —
# its conditioned objectCreator on ops/probes/ is the exact write surface;
# no new grant, no DB, the one secret is the alert webhook token.
export SIG_PARSER_CANARY_JOB="sig-parser-canary"
export SIG_PARSER_CANARY_SCHED="sig-sched-parser-canary"
export SIG_PARSER_CANARY_TOML="ops/parser_canary.toml"
export SIG_PARSER_CANARY_PREFIX="ops/probes/parser-canary/"  # inside the conditioned ops/probes/ scope
export SIG_PARSER_CANARY_EARLIEST="${SIG_EXEC_EARLIEST}"     # same AR-3 window
export SIG_PARSER_CANARY_STATE_DIR="${SIG_PARSER_CANARY_STATE_DIR:-${TMPDIR:-/tmp}/p37.15-parser-canary}"
export SIG_PARSER_CANARY_IMAGE="${SIG_PARSER_CANARY_IMAGE:-}"  # a ${SIG_API_IMAGE}:<tag> | @sha256

# --- the v3-interim camera-site ER re-run (P34.45 / ADR-153+206, OM-20) ------
# The ONE append-only ER re-run under `sig_materialize_login` on the P34.43
# exec host (ops/gcp/er-rerun.sh). Same contract window as the IAM/quality
# legs (OM-19): applies ≥ SIG_ER_RERUN_EARLIEST, never 03:00–06:30Z, never
# inside the day-6→13 batch window; SIG_ER_RERUN_NOW overrides the clock for
# the offline guard test only. SIG_ER_RERUN_AUTHOR is the recorded operator
# id every mutating apply requires; SIG_ER_RERUN_IMAGE is the rolled
# v3-interim sig-api image the run rides (== sig-api's deployed digest).
export SIG_ER_RERUN_EARLIEST="${SIG_EXEC_EARLIEST}"   # same AR-3 window
export SIG_ER_RERUN_STATE_DIR="${SIG_ER_RERUN_STATE_DIR:-${TMPDIR:-/tmp}/p34.45-er-rerun}"
export SIG_DB_ROLE_MATERIALIZE_LOGIN="sig_materialize_login"
export SIG_SECRET_ER_RERUN_PASSWORD="sig-er-rerun-password"
export SIG_ER_RERUN_AUTHOR="${SIG_ER_RERUN_AUTHOR:-}"     # the recorded operator id
export SIG_ER_RERUN_IMAGE="${SIG_ER_RERUN_IMAGE:-}"       # a ${SIG_API_IMAGE}:<tag> | @sha256

# The canonical public origin + the run.app fallback the probe/uptime sweeps watch
# (P27.10 d4). No host literal is baked into cadence.toml — the operator resolves
# SIG_PROBE_WEB_URL from this at apply time (the *.run.app URL stays the documented
# fallback until Google-managed TLS provisions on the domain).
export SIG_WEB_CANONICAL_URL="https://${SIG_WEB_DOMAIN}"

# --- the dark sig-intake receiver (P37.59 / G2 step 6, ACT-23, D-P32.16-1) --
# The named mutation — the dark intake-service deploy (receiver not
# operating; loopback only, no exposure) — rides ops/gcp/intake-roll.sh;
# the two DB logins ride ops/gcp/db-logins.sh --role sig_intake_*.
# `sig-intake-rt` is the dedicated least-privilege runtime identity (AR-8),
# declared in ops/iam_identities.toml. Same OM-19 window shape as the other
# legs: applies ≥ SIG_INTAKE_EARLIEST, never 03:00–06:30Z, never inside the
# day-6→13 batch window; SIG_INTAKE_NOW overrides the clock for the offline
# guard test only. SIG_INTAKE_AUTHOR is the recorded operator id every
# mutating apply requires. B-8 (Q-27 'Email, no time promises'): the
# receiver stays e-mail-only and dark — SIG_INTAKE_OPERATIONAL is never
# set by the deploy.
export SIG_INTAKE_EARLIEST="${SIG_EXEC_EARLIEST}"     # same AR-3 window
export SIG_INTAKE_STATE_DIR="${SIG_INTAKE_STATE_DIR:-${TMPDIR:-/tmp}/p37.59-intake}"
export SIG_INTAKE_AUTHOR="${SIG_INTAKE_AUTHOR:-}"     # the recorded operator id
export SIG_INTAKE_SA="sig-intake-rt"                  # AR-8 dedicated identity
export SIG_INTAKE_SA_EMAIL="${SIG_INTAKE_SA}@${SIG_GCP_PROJECT}.iam.gserviceaccount.com"
export SIG_SECRET_INTAKE_FORM="sig-intake-form-secret"
export SIG_SECRET_INTAKE_ABUSE="sig-intake-abuse-secret"
export SIG_DB_ROLE_INTAKE_RECEIVER="sig_intake_receiver_login"
export SIG_DB_ROLE_INTAKE_REVIEWER="sig_intake_reviewer_login"
export SIG_SECRET_INTAKE_RECEIVER_PASSWORD="sig-intake-receiver-password"
export SIG_SECRET_INTAKE_REVIEWER_PASSWORD="sig-intake-reviewer-password"
