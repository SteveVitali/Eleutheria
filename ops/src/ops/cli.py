# SPDX-License-Identifier: Apache-2.0
# Copyright (C) 2026 The SIG project. Code is Apache-2.0; data and documentation
# carry per-artifact licences — see LICENSE and docs/2_canonical_design_spec.md §42.
"""Plain-CLI entry point for the `ops` stage (SIG-ENG-013, P21.4, ADR-066).

`sig-ops` is the SIG **runtime composition** command: it stands the whole system
up as a service on one small machine (SIG-STORE-003, the zero-cost posture), not a
test suite. The stateful piece — the PG18+PostGIS claim spine with the real sqitch
plan deployed on start — lives in ``ops/docker-compose.yml``; the read API
(uvicorn) and the static server for ``web/dist`` are launched here as host
processes (the HG-12 local-staging default: uvicorn + a static file server), so
they run the host toolchain at HEAD without baking a platform-specific image.

Sub-commands (P21.4 deliverable 1):

* ``up --jurisdiction okc`` — bring up PG (+ sqitch deploy), then start the API and
  the static server; wait until all three answer.
* ``status`` — report PG / API / static health (exit non-zero if any is down).
* ``down`` — stop the API + static host processes and tear down the compose
  project (``down -v``), leaving **no containers** and no stray processes.
* ``seed --jurisdiction okc`` — load the Oklahoma City slice claims into the spine
  (the 299-vs-190 ``claimed_device_count`` contradiction and its neighbours),
  append-only, via ``db.claim_sink.PgClaimSink``.

Staging endpoints default to local and are overridable by env (HG-12):
``SIG_STAGING_DSN``, ``SIG_STAGING_API_URL``, ``SIG_STAGING_STATIC_URL``.

Observability & alerting sub-commands (OBS.1 / GL-OBS-01, ADR-077):

* ``egress-report --alert`` — INFRA.1's egress alarm wired to the notifier seam:
  a warn/alarm threshold breach fires a *recorded* alert (append-only ledger).
* ``keepalive-check`` — verify the dormant-scheduler keepalive (workflow intact +
  real degraded rebuild); a failure fires a recorded ``critical`` alert.
* ``probe [--alert]`` — measure the stack (ok/latency per service) into the
  bounded probe log; ``--alert`` records an alert per DOWN service.
* ``alerts`` — read the recorded-alert ledger; ``dashboard`` — render the
  markdown readout (health, uptime vs error budget, egress, keepalive, alerts).

State files live under ``.sig/ops/`` (gitignored), env-overridable:
``SIG_ALERT_LOG`` / ``SIG_PROBE_LOG``. Notifier: ``SIG_ALERT_WEBHOOK_URL`` +
``SIG_ALERT_WEBHOOK_TOKEN`` (env-only, HG-09); absent → ledger + log line only.
"""

from __future__ import annotations

import argparse
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .gcs import GcsBucket
    from .scheduled import CadenceConfig

from . import __version__
from .alerts import Alert
from .observe import ObservabilityConfig
from .observe import http_ok as _http_ok
from .observe import pg_ready as _pg_ready

#: Repo root: ops/src/ops/cli.py -> parents[3].
_REPO_ROOT = Path(__file__).resolve().parents[3]
_COMPOSE_FILE = Path(__file__).resolve().parents[2] / "docker-compose.yml"
#: Gitignored runtime state (pids, ports) so a worktree's stack is self-describing.
_STATE_DIR = _REPO_ROOT / ".sig" / "ops"
_STATE_FILE = _STATE_DIR / "state.json"
_COMPOSE_PROJECT = "sig"


# --- staging endpoint defaults (HG-12: local staging is acceptable) -----------


def _pg_port() -> str:
    return os.environ.get("SIG_PG_PORT", "5432")


def default_dsn() -> str:
    user = os.environ.get("SIG_PG_USER", "sig")
    password = os.environ.get("SIG_PG_PASSWORD", "sig")
    db = os.environ.get("SIG_PG_DB", "sig")
    return os.environ.get(
        "SIG_STAGING_DSN",
        f"postgresql://{user}:{password}@127.0.0.1:{_pg_port()}/{db}",
    )


def _api_host_port() -> tuple[str, int]:
    return os.environ.get("SIG_API_HOST", "127.0.0.1"), int(os.environ.get("SIG_API_PORT", "8000"))


def default_api_url() -> str:
    host, port = _api_host_port()
    return os.environ.get("SIG_STAGING_API_URL", f"http://{host}:{port}")


def _static_host_port() -> tuple[str, int]:
    return (
        os.environ.get("SIG_STATIC_HOST", "127.0.0.1"),
        int(os.environ.get("SIG_STATIC_PORT", "4321")),
    )


def default_static_url() -> str:
    host, port = _static_host_port()
    return os.environ.get("SIG_STAGING_STATIC_URL", f"http://{host}:{port}")


def _curation_host_port() -> tuple[str, int]:
    # Bound to loopback by default: the curation surface is authenticated and MUST
    # NOT be world-reachable (P21.6, ADR-068, Part VIII §0.7, RISK-P21-10).
    return (
        os.environ.get("SIG_CURATION_HOST", "127.0.0.1"),
        int(os.environ.get("SIG_CURATION_PORT", "8001")),
    )


def default_curation_url() -> str:
    host, port = _curation_host_port()
    return os.environ.get("SIG_STAGING_CURATION_URL", f"http://{host}:{port}")


# --- parser -------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    """Return the argument parser for the `ops` stage."""
    parser = argparse.ArgumentParser(
        prog="sig-ops",
        description="SIG runtime composition (P21.4): compose the PG spine + API + static site.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command")

    up = sub.add_parser("up", help="bring up PG (+ sqitch deploy), the API, and the static server")
    up.add_argument("--jurisdiction", default="okc", help="jurisdiction slug (default okc)")
    up.add_argument("--seed", action="store_true", help="also seed the jurisdiction after up")
    up.add_argument(
        "--no-static",
        action="store_true",
        help="skip the static server (e.g. web/dist not built yet)",
    )

    sub.add_parser("status", help="report PG / API / static health (non-zero if any is down)")
    sub.add_parser("down", help="stop the API + static processes and tear down the compose project")

    seed = sub.add_parser("seed", help="load a jurisdiction's slice claims into the spine")
    seed.add_argument("--jurisdiction", default="okc", help="jurisdiction slug (default okc)")
    seed.add_argument("--dsn", default=None, help="PostgreSQL DSN (default: SIG_STAGING_DSN/local)")

    dpkt = sub.add_parser(
        "dossier-packet",
        help="P32.18 (SIG-DOS-003, ADR-137): emit the reviewed Oklahoma City "
        "dossier evidence set — the sig.dossier-packet/1 (fixture replay over the "
        "three dossier documents + the shadow-document + P06.1 evidence packs), "
        "the composed dossier + portfolio + print HTML, the authored "
        "sig.seed-correction-packet/1, the evidence pack, and the bounded live "
        "RETURN PASS packet (D-P32.18-1). Offline only: no fetch, no rights flip",
    )
    dpkt.add_argument(
        "--out", required=True, help="output directory for the committed artifact set"
    )

    tpkt = sub.add_parser(
        "dossier-packet-tulsa",
        help="P32.19 (SIG-DOS-004, ADR-138): emit the reviewed Tulsa dossier "
        "evidence set — the sig.dossier-packet/1 (fixture replay over the three "
        "dossier documents: TPD policies 113C/113E + the MOU template), the "
        "composed dossier + portfolio + print HTML, the drafted follow-up/"
        "request queue (drafted, never sent), the evidence pack, and the "
        "bounded live RETURN PASS packet (D-P32.19-1). Offline only: no fetch, "
        "no rights flip, no request sent",
    )
    tpkt.add_argument(
        "--out", required=True, help="output directory for the committed artifact set"
    )

    spkt = sub.add_parser(
        "dossier-packet-san-diego",
        help="P32.20 (SIG-DOS-005, ADR-139): emit the San Diego dossier "
        "evidence set — the sig.dossier-packet/1 (fixture replay over the four "
        "dossier documents: the 2025 Vigilant ASR, the Ubicquia/Flock "
        "agreement, and the technology + PAB indexes), the composed dossier + "
        "portfolio + print HTML, the drafted follow-up/request queue "
        "(drafted, never sent), the metadata-only Part VIII preflight for "
        "SRC-027, the evidence pack, and the bounded live RETURN PASS packet "
        "(D-P32.20-1). Offline only: no fetch, no rights flip, no request "
        "sent, no workbook transport",
    )
    spkt.add_argument(
        "--out", required=True, help="output directory for the committed artifact set"
    )

    dlp = sub.add_parser(
        "dossier-live-pass",
        help="P37.16a/b (D-P32.18-1 / D-P32.19-1 / D-P32.20-1 / D-P32.21-1): "
        "run — or stage — a family's bounded return pass "
        "(sig.dossier-live-return-pass/1 for okc | tulsa | san-diego; "
        "sig.acq-pilot-return-pass/1 for acq-pilot). The pass executes only "
        "on the operator's explicit verbatim go (IN-TICKET PAUSE, never "
        "pre-authorised under OM-20) with every HG-03 line applied and the "
        "family's Part VIII clear recorded; otherwise nothing fetches, the "
        "sig.dossier-live-pass-result/1 records prepared_not_executed, and "
        "the command exits 42 (queued)",
    )
    dlp.add_argument(
        "--family",
        required=True,
        choices=["okc", "tulsa", "san-diego", "acq-pilot"],
        help="the live-pass family (okc | tulsa | san-diego | acq-pilot)",
    )
    dlp.add_argument(
        "--out",
        default=None,
        help="output directory (default: the family's committed report dir)",
    )
    dlp.add_argument(
        "--go",
        default=None,
        help="the operator's explicit verbatim go for the capture run "
        "(required to execute — never pre-authorised under OM-20)",
    )
    dlp.add_argument(
        "--go-file",
        default=None,
        help="a file carrying the operator's verbatim go (alternative to --go)",
    )
    dlp.add_argument(
        "--capture-dir",
        default=None,
        help="OCFL captures root for an executed pass (default .sig/captures)",
    )
    dlp.add_argument(
        "--check",
        action="store_true",
        help="evaluate and print the preconditions only — never fetches, never writes (read-only)",
    )

    dpc = sub.add_parser(
        "dossier-part-viii-clear",
        help="P37.16a/b (B-42 'Agent clears, disclosed', ADR-185 §2): evaluate "
        "a family's drafted Part VIII screen(s) against their mechanical "
        "enforcements and emit the sig.part-viii-clear/1 record(s) — disclosed "
        "'cleared by agent screen, no human review' (the pilot emits one "
        "record per drafted screen). --check verifies the queue rows carry "
        "the recorded clear",
    )
    dpc.add_argument(
        "--family",
        required=True,
        choices=["okc", "tulsa", "san-diego", "acq-pilot"],
        help="the live-pass family",
    )
    dpc.add_argument(
        "--out",
        default=None,
        help="output directory (default: the family's committed report dir)",
    )
    dpc.add_argument(
        "--screened-on",
        default=None,
        help="the screen date (default: today's date -u)",
    )
    dpc.add_argument(
        "--check",
        action="store_true",
        help="verify the queue candidates carry the recorded clear — read-only",
    )

    seedfix = sub.add_parser(
        "seed-correct",
        help="P32.18: apply the authored OKC seed-correction packet to a spine "
        "holding the legacy (pre-P32.3) rows — §16.6 belief closure on each "
        "target + appended corrected claims carrying revises_claim + "
        "correction_reason (append-only; never deletes or mutates history)",
    )
    seedfix.add_argument("--dsn", default=None, help="PostgreSQL DSN (else SIG_STAGING_DSN/local)")
    seedfix.add_argument(
        "--packet",
        default=None,
        help="a sig.seed-correction-packet/1 JSON file (default: the authored OKC packet)",
    )
    seedfix.add_argument(
        "--dry-run",
        action="store_true",
        help="resolve the packet's targets and report what would change — no writes",
    )

    egress = sub.add_parser(
        "egress-report",
        help="check monthly egress against the ops/config.toml budget (§38.5, RISK-P21-09)",
    )
    egress.add_argument(
        "--config", default=None, help="ops/config.toml path (default: ops/config.toml)"
    )
    egress.add_argument(
        "--usage-gb",
        type=float,
        default=None,
        help="observed monthly egress (GB); omit when no live usage API (gate pending: HG-07).",
    )
    egress.add_argument(
        "--usage-usd",
        type=float,
        default=None,
        help="operator-reported monthly mirror spend (USD) checked against the "
        "$50 hard ceiling (SIG-TRANSP-019); omit when no figure was reported.",
    )
    egress.add_argument(
        "--alert",
        action="store_true",
        help="fire a RECORDED alert via the notifier seam when the threshold is breached "
        "(warn/alarm); the alert is appended to the ledger and sent to env-configured "
        "notifiers (OBS.1, ADR-077).",
    )

    swh = sub.add_parser(
        "swh-save", help="build a Software Heritage save-code-now request (SIG-GOV-022/023/024)"
    )
    swh.add_argument(
        "--repo-url",
        default=None,
        help="the public repository origin URL to save (default: the repo's `origin` "
        "remote, then SIG_REPO_URL).",
    )
    swh.add_argument("--visit-type", default="git", help="SWH visit type (default: git).")
    swh.add_argument(
        "--scan-report",
        default=None,
        help="the sig.history-scan/1 report discharging the Q-E2-23 scan-first "
        "ordering; required with --now and must read disposition 'clean'.",
    )
    swh.add_argument(
        "--now",
        action="store_true",
        help="actually submit to Software Heritage (default: print the request only, "
        "untriggered). Operator-only in-ticket verbatim go (P37.55, OM-20); requires "
        "--scan-report with disposition 'clean'.",
    )

    degraded = sub.add_parser(
        "degraded",
        help="build the fully static site with NO API (degraded-but-alive, SIG-GOV-021)",
    )
    degraded.add_argument(
        "--data-source",
        default="fixtures",
        choices=["fixtures", "export"],
        help="fixtures (committed typed fixtures) or export (last committed export snapshot).",
    )
    degraded.add_argument("--export-dir", default=None, help="export snapshot dir (export mode).")

    deploy = sub.add_parser(
        "deploy",
        help="deploy the API image + static/exports to a hosted target (P24.1, GL-DEPLOY-01)",
    )
    deploy.add_argument(
        "--target",
        default="gcp",
        choices=["gcp"],
        help="hosted target (only 'gcp' is supported; GL-GATE-04).",
    )
    deploy.add_argument(
        "--dry-run",
        action="store_true",
        help="print the plan and exit 0 without pushing (forced when no ADC is present).",
    )
    deploy.add_argument(
        "--prepare-only",
        action="store_true",
        help="build web/dist from the real national export (SIG_DATA_SOURCE=export, fail-loud "
        "if absent) + partition the bundle into exports/out/{public,restricted} + PROVE the "
        "public compartment carries no ODbL/share-alike/UNDETERMINED byte (§42). Network-free; "
        "no push. Publication runs through `sig-ops publish-web` (P34.10) — hand-typed "
        "bucket syncs are forbidden (SIG-OPS-004).",
    )
    deploy.add_argument(
        "--export-dir",
        default=None,
        help="the national export the public build reads (default: SIG_EXPORT_DIR / "
        "exports/out/national). NEVER a fixtures fall-back for the public build.",
    )

    pub = sub.add_parser(
        "publish-web",
        help="the ONE repository-owned publish path for the public surface "
        "(P34.10, SIG-OPS-003/004): assert the built tree against "
        "ops/public_routes.toml + the internal/demo markers, write "
        ".sig-release.json, run ONE sync that never deletes the release "
        "namespaces (r/, releases/, entity/, conf/), then prove the denied "
        "routes absent on every public origin. Dry-run by default; --apply "
        "performs the sync + post-sync probes. Hand-typed bucket syncs are "
        "forbidden — this command is the path.",
    )
    pub.add_argument(
        "--dist",
        default=None,
        help="the built site tree to publish (default: web/dist — built by "
        "`npm --prefix web run build`, which never emits internal routes "
        "without SIG_BUILD_INTERNAL=1).",
    )
    pub.add_argument(
        "--export-dir",
        default=None,
        help="when given, run the full prepare first: build web/dist from this "
        "real export (SIG_DATA_SOURCE=export, never fixtures) and partition it "
        "into exports/out/{public,restricted} — the public tree then publishes "
        "through this same command.",
    )
    pub.add_argument(
        "--release-tree",
        default=None,
        help="a staged release tree (e.g. <registry>/staged) to publish to the "
        "web bucket in the same run — append-only, its top-level entries must "
        "be release namespaces (r/, releases/, entity/, conf/, …).",
    )
    pub.add_argument(
        "--public-tree",
        default=None,
        help="the partitioned public compartment tree (default: "
        "exports/out/public when --export-dir ran the prepare).",
    )
    pub.add_argument(
        "--bucket",
        default=None,
        help="the site bucket (default: SIG_WEB_BUCKET, else "
        "{SIG_GCP_PROJECT}-sig-web). Required for --apply.",
    )
    pub.add_argument(
        "--public-bucket",
        default=None,
        help="the public compartment bucket for --public-tree (default: "
        "SIG_PUBLIC_BUCKET, else {SIG_GCP_PROJECT}-sig-public).",
    )
    pub.add_argument(
        "--allowlist",
        default=None,
        help="ops/public_routes.toml path (default: the committed file / SIG_PUBLIC_ROUTES).",
    )
    pub.add_argument(
        "--cadence",
        default=None,
        help="ops/cadence.toml path — its http-absent targets are the post-sync "
        "verify (default: the packaged file / SIG_OPS_CADENCE).",
    )
    pub.add_argument(
        "--release-id",
        default=None,
        help="the publish release id written to .sig-release.json (default: web-<utc>-<commit>).",
    )
    pub.add_argument(
        "--apply",
        action="store_true",
        help="perform the sync + post-sync absence probes. Without it this is a "
        "dry-run: assertions + release record + the printed sync plan only.",
    )
    pub.add_argument(
        "--mirror",
        default=None,
        metavar="NAME",
        help="attach the zero-egress mirror leg (P35.5, SIG-TRANSP-019): the "
        "named object-store row in ops/mirrors.toml preflights BEFORE any write "
        "(enabled row, zero/low-egress provider via assert_low_egress, push "
        "caps, egress join) and --apply pushes the public tree to it under "
        "content-hash keys after the syncs + probes. Needs --export-dir or "
        "--public-tree.",
    )
    pub.add_argument(
        "--mirrors",
        default=None,
        help="ops/mirrors.toml path for --mirror / mirror-push (default: the "
        "committed file / SIG_OPS_MIRRORS).",
    )
    pub.add_argument(
        "--release-registry",
        default=None,
        help="the release registry (gs://… or a local dir; default: "
        "SIG_RELEASE_REGISTRY) — read for the P35.59 retirement guard: once "
        "the cutover's registry/serving.json declares the legacy bucket-root "
        "publish class retired, --apply refuses (SIG-OPS-004/SIG-REL-004).",
    )

    mp = sub.add_parser(
        "mirror-push",
        help="push a built export/release tree to a named object-store row in "
        "ops/mirrors.toml (P35.5, SIG-TRANSP-019): the row must be enabled + "
        "zero/low-egress (assert_low_egress), the run is fail-closed bounded "
        "(per-file/run caps + the request-rate guard), and the origin must not "
        "answer an anonymous listing. Dry-run prints the preflight plan; "
        "--apply probes the origin then pushes.",
    )
    mp.add_argument(
        "--name",
        required=True,
        metavar="NAME",
        help="the [[mirror]] row name (e.g. the R2 public mirror row).",
    )
    mp.add_argument(
        "--export-dir",
        required=True,
        help="a built export/release tree carrying manifest.json.",
    )
    mp.add_argument(
        "--release-dir",
        default=None,
        help="(P36.68) a built release tree whose "
        "r/<pub>/transparency/sources/*/versions.json set rides the same "
        "content-hash keys — digest-verified against the release's own "
        "integrity manifest.",
    )
    mp.add_argument(
        "--mirrors",
        default=None,
        help="ops/mirrors.toml path (default: the committed file / SIG_OPS_MIRRORS).",
    )
    mp.add_argument(
        "--config",
        default=None,
        help="ops/config.toml path for the egress join (default: ops/config.toml).",
    )
    mp.add_argument(
        "--usage-gb",
        type=float,
        default=None,
        help="observed monthly egress (GB) for the egress-accounting join.",
    )
    mp.add_argument(
        "--usage-usd",
        type=float,
        default=None,
        help="operator-reported monthly mirror spend (USD) for the $50 ceiling join.",
    )
    mp.add_argument(
        "--no-probe",
        action="store_true",
        help="skip the anonymous non-listable probe (e.g. the CDN route is not "
        "bound yet) — an applied push then records the probe as not-run, "
        "never as verified.",
    )
    mp.add_argument(
        "--apply",
        action="store_true",
        help="probe the origin + push. Without it: the preflight plan only.",
    )

    rprobe = sub.add_parser(
        "republish-probe",
        help="P34.21b: the republish-#2 pre-flight probe — emits a "
        "sig.probe-run/1 record (absence probes over the denied routes, the "
        "count-only handle crawl over the trees the republish will serve + a "
        "downloaded sig-public listing, a tile sample, and the attribution "
        "sample proving required rows carry holder + terms_url). The leg "
        "requires the record's generated_at to be no older than 24 hours; "
        "legs it cannot run are 'skipped', never fabricated. Read-only.",
    )
    rprobe.add_argument(
        "--cadence",
        default=None,
        help="ops/cadence.toml path — its http-absent targets are the absence "
        "leg (default: the packaged file / SIG_OPS_CADENCE).",
    )
    rprobe.add_argument(
        "--export-dir",
        action="append",
        default=[],
        help="an export tree the republish will serve — handle-crawled (repeatable).",
    )
    rprobe.add_argument(
        "--tiles-dir",
        action="append",
        default=[],
        help="a tiles tree to handle-crawl (repeatable).",
    )
    rprobe.add_argument(
        "--build-dir",
        action="append",
        default=[],
        help="a built site tree to handle-crawl (repeatable).",
    )
    rprobe.add_argument(
        "--bucket-listing",
        default=None,
        help="a downloaded `gcloud storage ls` capture of sig-public — counted "
        "objects + count-only handle scan.",
    )
    rprobe.add_argument(
        "--tile-url",
        action="append",
        default=[],
        help="a tile URL to ranged-GET (repeatable; the tile sample leg).",
    )
    rprobe.add_argument(
        "--public-dir",
        default=None,
        help="the partitioned public export root — the attribution sample scans "
        "its *.jsonl rows for holder + terms_url.",
    )
    rprobe.add_argument(
        "--handle-list",
        default=None,
        help="the C3 personal-handle list (gitignored; absent → the crawl leg "
        "reports 'skipped', never a fake pass).",
    )
    rprobe.add_argument(
        "--dist",
        default=None,
        help="the built site tree — its .sig-release.json supplies the "
        "release/export identifiers in the record.",
    )
    rprobe.add_argument(
        "--out",
        default=None,
        help="write the sig.probe-run/1 record here (default: stdout).",
    )

    pcprobe = sub.add_parser(
        "post-cutover-probe",
        help="P35.67: the post-DNS-cutover probe — emits a sig.probe-run/1 "
        "record verifying the OP-09 posture (Cloudflare NS serving, grey-cloud "
        "A records, www→apex + :80→HTTPS redirects, apex TLS SAN/dates, DNSSEC "
        "DS+RRSIG+ad, the managed cert's ACTIVE state via gcloud describe, "
        "every sitemap route, mail posture, registrar lock state). READ-ONLY "
        "by construction: dig/curl -sSI/openssl s_client/gcloud describe/whois "
        "only — no mutating command is reachable. --leg l1 is the full "
        "post-switch checklist; --leg l2 is the cert-renewal read.",
    )
    pcprobe.add_argument(
        "--leg",
        choices=("l1", "l2"),
        default="l1",
        help="l1 = the full post-cutover checklist (after OP-09); l2 = the "
        "cert-renewal read (~2026-11-22; expiry 2026-12-22).",  # future-ok: scheduled: L2
    )
    pcprobe.add_argument(
        "--domain",
        default=None,
        help="the domain to probe (default: SIG_WEB_DOMAIN or "
        "surveillancegraph.org) — env-overridable per the HG-12 convention.",
    )
    pcprobe.add_argument(
        "--expected-ip",
        default=None,
        help="the LB static IP the A records must answer (default: "
        "SIG_WEB_EXPECTED_IP or 136.81.80.102).",
    )
    pcprobe.add_argument(
        "--cert",
        default=None,
        help="the Google-managed cert name for the gcloud describe read "
        "(default: SIG_LB_CERT or sig-web-cert).",
    )
    pcprobe.add_argument(
        "--project",
        default=None,
        help="the GCP project for the cert read (default: SIG_GCP_PROJECT; "
        "unset → the cert leg reports 'skipped', never fabricated).",
    )
    pcprobe.add_argument(
        "--max-routes",
        type=int,
        default=400,
        help="cap on sitemap routes HEAD-checked (0 = all).",
    )
    pcprobe.add_argument(
        "--capture",
        default=None,
        help="write every raw command output under this directory — the "
        "committed evidence the run ledger cites.",
    )
    pcprobe.add_argument(
        "--from-capture",
        default=None,
        help="replay a --capture directory offline (no commands run).",
    )
    pcprobe.add_argument(
        "--out",
        default=None,
        help="write the sig.probe-run/1 record here (default: stdout).",
    )

    cgprobe = sub.add_parser(
        "conf-gen-probe",
        help="P35.55 (REL-08, the P1 probe set): the conf-generation "
        "regression probe — every --origin's X-SIG-Conf-Gen header must "
        "equal the generation recorded in the release registry. An OLDER "
        "generation served is the rollback-revives-withdrawn-routes alarm "
        "(RR-7); a NEWER unrecorded one means the registry record is stale. "
        "Emits a sig.probe-run/1 record; a leg it cannot evaluate is "
        "'skipped', never fabricated. Read-only.",
    )
    cgprobe.add_argument(
        "--registry",
        default=None,
        help="the release registry — gs://<bucket>[/<prefix>] or a local "
        "dir (env SIG_RELEASE_REGISTRY; the recorded generation is read "
        "from it — unset → every leg reports 'skipped', never a guess)",
    )
    cgprobe.add_argument(
        "--origin",
        action="append",
        default=[],
        help="an origin to probe (repeatable — api + web origins each name one leg).",
    )
    cgprobe.add_argument(
        "--record-out",
        default=None,
        help="write the sig.probe-run/1 record here (default: stdout).",
    )

    # --- P35.3 (G10): the fixture-sentinel scan, the claim-marker binding, the
    # probe sweep's registered legs and the registry's own surface. All
    # read-only; every one emits sig.probe-run/1 via the shared ops.probe_run
    # seam (one record format, never a parallel schema). -----------------------
    sscan = sub.add_parser(
        "sentinel-scan",
        help="P35.3: the fixture-sentinel scan (SIG-OPS-012) — sweeps the "
        "public web build / release-candidate output / sampled API responses "
        "for the ops/sentinels.toml sentinels (the placeholder-domain sentinels, "
        "_FIXTURE, demo_, Reviewer A/B, loopback URLs, undisclosed stand-in "
        "captures, unregistered contact domains). A hit outside a declared "
        "fixture compartment fails. Emits the fixture-sentinel probe-run/1.",
    )
    sscan.add_argument(
        "--config",
        default=None,
        help="the sentinels table (default: ops/sentinels.toml).",
    )
    sscan.add_argument(
        "--scan",
        action="append",
        default=[],
        help="a directory to sweep (repeatable). Default: web/dist when present.",
    )
    sscan.add_argument(
        "--rc",
        action="append",
        default=[],
        help="a release-candidate build-output tree to sweep (repeatable).",
    )
    sscan.add_argument(
        "--api-sample",
        action="append",
        default=[],
        help="a directory of sampled live API responses to sweep (repeatable).",
    )
    sscan.add_argument(
        "--record-out",
        default=None,
        help="write the sig.probe-run/1 record here (default: stdout).",
    )

    cmscan = sub.add_parser(
        "claim-marker-scan",
        help="P35.3: the claim-marker check (DR-C3-03) — 'human-verified' / "
        "'Reviewed' / 'independent review' assertions count only where a "
        "recorded human-completion marker exists (a marker:<path> citation "
        "resolving to a committed reviewer/recorded/subject record). An agent "
        "label never counts as a human label. Emits the claim-markers probe-run/1.",
    )
    cmscan.add_argument(
        "--config",
        default=None,
        help="the sentinels table (default: ops/sentinels.toml).",
    )
    cmscan.add_argument(
        "--scan",
        action="append",
        default=[],
        help="a directory to sweep (repeatable). Default: web/dist when present.",
    )
    cmscan.add_argument(
        "--rc",
        action="append",
        default=[],
        help="a release-candidate build-output tree to sweep (repeatable).",
    )
    cmscan.add_argument(
        "--api-sample",
        action="append",
        default=[],
        help="a directory of sampled live API responses to sweep (repeatable).",
    )
    cmscan.add_argument(
        "--record-out",
        default=None,
        help="write the sig.probe-run/1 record here (default: stdout).",
    )

    pswp = sub.add_parser(
        "probe-sweep",
        help="P35.3: run one registered production-truth probe and emit its "
        "sig.probe-run/1 record (the evidence form this row binds; each leg's "
        "deeper check logic is its owning row's — a leg without inputs is "
        "'skipped', never fabricated).",
    )
    pswp.add_argument(
        "--only",
        required=True,
        choices=sorted(
            [
                "attribution-sanity",
                "jurisdiction-coordinate",
                "api-release-parity",
                "number-truth",
            ]
        ),
        help="the registered probe id to run.",
    )
    pswp.add_argument(
        "--public-dir",
        default=None,
        help="the partitioned public export root (attribution sanity / "
        "jurisdiction-coordinate / number-truth).",
    )
    pswp.add_argument(
        "--api-sample",
        default=None,
        help="a directory of sampled /v1/dossier/{scope} API responses (api-release-parity).",
    )
    pswp.add_argument(
        "--release-dir",
        default=None,
        help="the release JSON tree the API samples compare against (api-release-parity).",
    )
    pswp.add_argument(
        "--record-out",
        default=None,
        help="write the sig.probe-run/1 record here (default: stdout).",
    )

    preg = sub.add_parser(
        "probe-registry",
        help="P35.3: the committed production-truth probe registry "
        "(docs/build/tools/record_policy/tail_probe_sweep.toml) — `check` "
        "validates the grammar + dry-run-resolves every via surface against "
        "the real job/publish surfaces; `list` prints the table. Offline.",
    )
    preg.add_argument("action", choices=("check", "list"))
    preg.add_argument(
        "--json",
        dest="as_json",
        action="store_true",
        help="print the registry report as JSON.",
    )

    drill = sub.add_parser(
        "backup-drill",
        help="dump the compose PG and restore into a fresh DB, asserting the graph reproduces",
    )
    drill.add_argument(
        "--dsn", default=None, help="source PostgreSQL DSN (default: SIG_STAGING_DSN/local)"
    )
    drill.add_argument(
        "--target-db", default="sig_restore", help="fresh database name to restore into"
    )
    csdrill = sub.add_parser(
        "cloudsql-drill",
        help="P34.6: at-T append-only parity between two Cloud SQL instances "
        "(the restore drill's verification half; DSNs arrive via "
        "SIG_DRILL_DSN_SOURCE / SIG_DRILL_DSN_CLONE env, never argv)",
    )
    csdrill.add_argument("--at", required=True, help="restore point T (ISO-8601 UTC)")
    csdrill.add_argument(
        "--clone-instance",
        required=True,
        help="the drill instance name — must match sig-pg-drill(-b)?-<stamp> "
        "(sig-pg is refused outright)",
    )
    csdrill.add_argument(
        "--clone-started-at",
        default=None,
        help="when the clone op was submitted (ISO-8601 UTC; for the RTO field)",
    )
    csdrill.add_argument(
        "--out",
        default=None,
        help="write the drill record JSON here (default: stdout only)",
    )
    reh = sub.add_parser(
        "sqitch-rehearsal",
        help="P34.24b: the L44-52 deploy rehearsal on a drill clone — read-only "
        "snapshots, the pg_locks/index sampler and the sig.sqitch-rehearsal/1 "
        "record assembly (DSN via SIG_REHEARSAL_DSN env, never argv)",
    )
    reh.add_argument(
        "action",
        choices=["snapshot", "sample", "record", "plan-hashes"],
        help="snapshot: one read-only capture (sqitch tip, sizes, counters); "
        "sample: the lock/index poller until --stop-file exists; "
        "record: assemble the rehearsal record from measured parts; "
        "plan-hashes: the C-10 plan/L44-52 sha256 pair",
    )
    reh.add_argument(
        "--instance",
        default=None,
        help="the rehearsal target for snapshot/sample — must match "
        "sig-pg-drill(-b|-l44)?-<stamp> (sig-pg is refused outright)",
    )
    reh.add_argument("--out", default=None, help="write JSON output here")
    reh.add_argument(
        "--stop-file",
        default=None,
        help="(sample) stop sampling when this file exists",
    )
    reh.add_argument(
        "--interval-ms",
        type=float,
        default=None,
        help="(sample) poll cadence in ms (default 250)",
    )
    reh.add_argument(
        "--deadline-s",
        type=float,
        default=None,
        help="(sample) backstop duration (default 4h)",
    )
    for opt in ("meta", "pre", "post", "samples", "deploy-log", "verify", "source"):
        reh.add_argument(f"--{opt}", default=None, help=f"(record) input path for {opt}")
    reh.add_argument("--plan", default=None, help="(plan-hashes) path to db/sqitch.plan")
    reh.add_argument(
        "--base-plan",
        default=None,
        help="(plan-hashes) path to the base ref's sqitch.plan (C-10 diff)",
    )

    disp = sub.add_parser(
        "disposition",
        help="P34.26 / ADR-124+159 (G2-ADR124 + D-K2-1 [A-10]): the INSERT-only "
        "allow-disposition verb (record --allow --from <sig.disposition-list/1>; "
        "dry-run by default, --apply writes) and the read-only flagged-"
        "organisation census (sig.org-census/1). DSN via SIG_DISPOSITION_DSN "
        "env (or --dsn-env's variable), never argv",
    )
    disp.add_argument(
        "action",
        choices=["record", "census"],
        help="record: verify + record allow dispositions from a "
        "sig.disposition-list/1 file; census: the read-only "
        "publication_review_required census -> sig.org-census/1 artifacts",
    )
    disp.add_argument(
        "--allow",
        action="store_true",
        help="(record) the disposition being recorded — required today "
        "(only 'allow' is supported; the flag keeps the intent explicit)",
    )
    disp.add_argument(
        "--from",
        dest="from_list",
        default=None,
        help="(record) path to the sig.disposition-list/1 input file",
    )
    mode = disp.add_mutually_exclusive_group()
    mode.add_argument(
        "--dry-run",
        action="store_true",
        help="(record) verify and print the plan; write nothing (default)",
    )
    mode.add_argument(
        "--apply",
        action="store_true",
        help="(record) actually INSERT the verified allow rows "
        "(one transaction; never UPDATE/DELETE)",
    )
    disp.add_argument(
        "--authority",
        default=None,
        help="(record) REQUIRED — the deciding authority (the ADR-159 rule + registry id)",
    )
    disp.add_argument(
        "--decided-by",
        dest="decided_by",
        default=None,
        help="(record) REQUIRED — the recording actor: a role or rule token, never a personal name",
    )
    disp.add_argument(
        "--dsn-env",
        dest="dsn_env",
        default="SIG_DISPOSITION_DSN",
        help="name of the env var carrying the DSN (default "
        "SIG_DISPOSITION_DSN; a DSN is never accepted on argv)",
    )
    disp.add_argument(
        "--out-dir",
        dest="out_dir",
        default=None,
        help="(census) output directory for the sig.org-census/1 artifacts "
        "(CENSUS.md / CENSUS.csv / census.json / allow-list.json)",
    )
    disp.add_argument(
        "--spine",
        dest="spine",
        default="fixture",
        help="(census) the spine name stamped on the report "
        "(e.g. 'sig-pg (read-only sig_read_public)' — honest provenance)",
    )
    disp.add_argument(
        "--role",
        dest="role",
        default=None,
        help="(census) role to SET ROLE to for the read — the hosted leg "
        "uses sig_read_public (least privilege; the fixture omits it)",
    )
    disp.add_argument(
        "--out",
        dest="out",
        default=None,
        help="write the JSON plan/census record to this path as well as stdout",
    )

    rgate = sub.add_parser(
        "roll-gate",
        help="P34.46 (FEA-07; plan §5.9): the L2 deploy-slot go/no-go — "
        "judges a recorded inputs JSON (rehearsal record, disk, lock_timeout, "
        "plan diff, P34.39a verdict, AR-2 backup, the verbatim go, the "
        "window instant) and emits sig.roll-gate/1; exit 0 = go, exit 42 = "
        "no-go (the leg refuses and queues), exit 2 = usage",
    )
    rgate.add_argument(
        "--inputs",
        required=True,
        help="the recorded inputs JSON (see ops/src/ops/roll_gate.py for the shape)",
    )
    rgate.add_argument(
        "--out",
        dest="out",
        default=None,
        help="also write the verdict JSON to this path",
    )

    wag = sub.add_parser(
        "wave-a-gate",
        help="P35.11 (I8 ACQ-07; OM-19/OM-20): the Wave-A leg go/no-go — "
        "judges a recorded inputs JSON (the ING-GO-A verbatim, the window "
        "instant, the leg order, the declared run set + wave-open flip "
        "list, the Legistar-trigger mitigation, serialisation, AR-2 backup "
        "and prestate) and emits sig.wave-a-gate/1; exit 0 = go, exit 42 = "
        "no-go (the leg refuses and queues), exit 2 = usage",
    )
    wag.add_argument(
        "--inputs",
        required=True,
        help="the recorded inputs JSON (see ops/src/ops/wave_a.py for the shape)",
    )
    wag.add_argument(
        "--out",
        dest="out",
        default=None,
        help="also write the verdict JSON to this path",
    )

    wap = sub.add_parser(
        "wave-a-plan",
        help="P35.11 (I8 ACQ-07): the deterministic Wave-A step plan "
        "(L1 roll+load-seed+manual first runs one at a time → L2 +0 "
        "re-runs → L3 trigger resume) → sig.wave-a-plan/1; plan-only "
        "output, never a mutation",
    )
    wap.add_argument("--json", action="store_true", help="emit the JSON record")

    wbg = sub.add_parser(
        "wave-b-gate",
        help="P36.12 (I8 §7.2–7.8; OM-19/OM-20): the Wave-B leg go/no-go — "
        "judges a recorded inputs JSON (action admit|close, the verbatim "
        "ING-GO-B, the window instant, the L0…L10 order + family-day "
        "pacing, the declared run set + per-family OP-26 flips, the "
        "exclusions, serialisation, L0 prestate/backup and the leg-close "
        "evidence — +0 re-runs, probe record, vocab_* registration, "
        "materialize/next-fires) and emits sig.wave-b-gate/1; exit 0 = "
        "go, exit 42 = no-go (the leg refuses and queues), exit 2 = usage",
    )
    wbg.add_argument(
        "--inputs",
        required=True,
        help="the recorded inputs JSON (see ops/src/ops/wave_b.py for the shape)",
    )
    wbg.add_argument(
        "--out",
        dest="out",
        default=None,
        help="also write the verdict JSON here",
    )

    wbp = sub.add_parser(
        "wave-b-plan",
        help="P36.12 (I8 §7.2–7.8): the deterministic Wave-B step plan "
        "(L0 opening → L1–L8 family days → L9 Flock probe → L10 "
        "materialize/coverage/resume) → sig.wave-b-plan/1; plan-only "
        "output, never a mutation",
    )
    wbp.add_argument("--json", action="store_true", help="emit the JSON record")

    wcg = sub.add_parser(
        "wave-c-gate",
        help="P37.2 (I8 §4.3/§7.4/§7.7; OM-19/OM-20): the Wave-C leg "
        "go/no-go — judges a recorded inputs JSON (action admit|close, "
        "the verbatim ING-GO-C, the window instant, the L1…L5 order, "
        "Q-23's adopted disk posture, osm_overpass review-status green, "
        "the declared run set, the Wave-B pause posture, exclusions, "
        "serialisation, L1 prestate/AR-2/disk, the L2 in-ticket tier go, "
        "the L3 national-run verify set + ER + mirror-retirement record, "
        "the L4 24 h soak read, the L5 revert) and emits "
        "sig.wave-c-gate/1; exit 0 = go, exit 42 = no-go (the leg refuses "
        "and queues), exit 2 = usage",
    )
    wcg.add_argument(
        "--inputs",
        required=True,
        help="the recorded inputs JSON (see ops/src/ops/wave_c.py for the shape)",
    )
    wcg.add_argument(
        "--out",
        dest="out",
        default=None,
        help="also write the verdict JSON here",
    )

    wcp = sub.add_parser(
        "wave-c-plan",
        help="P37.2 (I8 §4.3 ACQ-18 steps): the deterministic Wave-C step "
        "plan (L1 pre-grow → L2 tier bump after the go → L3 national run "
        "+ verify + ER + retire → L4 24 h soak read → L5 revert) → "
        "sig.wave-c-plan/1; plan-only output, never a mutation",
    )
    wcp.add_argument("--json", action="store_true", help="emit the JSON record")

    wdg = sub.add_parser(
        "wave-d-gate",
        help="P37.54 (R11-ACQ-27, I8 §7.2–7.8; OM-19/OM-20): the Wave-D leg "
        "go/no-go — judges a recorded inputs JSON (action admit|close, "
        "the verbatim ING-GO-D answer recorded at GATE-G6 b91f8e58, the "
        "two-window instant 11-23→12-04 / 12-14→12-18 minus the 12-15 "
        "cut day, the L0…L11 order + family-day pacing, the declared "
        "run set + per-family OP-26 flips, the exclusions, serialisation, "
        "L0 prestate/backup and the leg-close evidence — +0 re-runs, "
        "materialize/next-fires/cadence-state resume) and emits "
        "sig.wave-d-gate/1; exit 0 = go, exit 42 = no-go (the leg refuses "
        "and queues), exit 2 = usage",
    )
    wdg.add_argument(
        "--inputs",
        required=True,
        help="the recorded inputs JSON (see ops/src/ops/wave_d.py for the shape)",
    )
    wdg.add_argument(
        "--out",
        dest="out",
        default=None,
        help="also write the verdict JSON here",
    )

    wdp = sub.add_parser(
        "wave-d-plan",
        help="P37.54 (R11-ACQ-27): the deterministic Wave-D step plan "
        "(L0 opening → L1–L9 Tier-2 family days → L10 S6 extras → L11 "
        "materialize/coverage/resume) → sig.wave-d-plan/1; plan-only "
        "output, never a mutation",
    )
    wdp.add_argument("--json", action="store_true", help="emit the JSON record")

    acsw = sub.add_parser(
        "acceptance-sweep",
        help="P34.47 (plan §5.1/§13.1): the 11A live-read acceptance sweep "
        "→ sig.probe-run/1 (read-only crawl of site/API/tiles/sig-public/"
        "repo tip, handle + claim-word counts only). Gated on P34.46's L2 "
        "landing + the window floor — exits 42 queued otherwise; --check "
        "evaluates the gate only",
    )
    acsw.add_argument("--check", action="store_true", help="evaluate the gate only")
    acsw.add_argument("--inputs", default=None, help="a recorded inputs JSON")
    acsw.add_argument("--map", dest="map_path", default=None)
    acsw.add_argument("--at", dest="at", default=None)
    acsw.add_argument("--handle-list", default=None)
    acsw.add_argument("--record-out", default=None)
    acsw.add_argument("--site-url", action="append", default=[])
    acsw.add_argument("--sitemap-url", default=None)
    acsw.add_argument("--max-pages", type=int, default=500)
    acsw.add_argument("--api-url", action="append", default=[])
    acsw.add_argument("--tile-url", action="append", default=[])
    acsw.add_argument("--cadence", default=None)
    acsw.add_argument("--listing-file", default=None)
    acsw.add_argument("--reads-file", default=None)
    acsw.add_argument("--export-dir", action="append", default=[])
    acsw.add_argument("--tiles-dir", action="append", default=[])
    acsw.add_argument("--build-dir", action="append", default=[])

    ac11 = sub.add_parser(
        "acceptance-sweep-11b",
        help="P35.64 (plan S2 §4.2): the 11B live-read acceptance sweep "
        "→ sig.probe-run/1 (read-only GETs over the promoted release's "
        "routes, release-search, withdrawal aliases, dossiers, /network/, "
        "tiles, parity pairs and disclosure routes — caller-supplied). "
        "Gated on the promoted release existing (P35.63's promotion leg "
        "out of the RETURN PASS queue) — exits 42 queued otherwise; "
        "--check evaluates the gate only",
    )
    ac11.add_argument("--check", action="store_true", help="evaluate the gate only")
    ac11.add_argument("--inputs", default=None, help="a recorded inputs JSON")
    ac11.add_argument("--map", dest="map_path", default=None)
    ac11.add_argument("--at", dest="at", default=None)
    ac11.add_argument("--routes-file", default=None, help="a routes-spec JSON")
    ac11.add_argument("--site-base", default=None)
    ac11.add_argument("--record-out", default=None)
    ac11.add_argument("--release-url", action="append", default=[])
    ac11.add_argument("--search-url", action="append", default=[])
    ac11.add_argument("--withdrawal-alias", action="append", default=[])
    ac11.add_argument("--dossier", action="append", default=[])
    ac11.add_argument("--network-url", default=None)
    ac11.add_argument("--tile-url", action="append", default=[])
    ac11.add_argument("--parity", action="append", default=[])
    ac11.add_argument("--disclosure", action="append", default=[])
    ac11.add_argument("--reads-file", default=None)

    ac12 = sub.add_parser(
        "acceptance-sweep-11c",
        help="P36.73 (plan S2 §4.3): the 11C live-read acceptance sweep "
        "→ sig.probe-run/1 (read-only GETs over the promoted core-surfaces "
        "release's routes — advertised-route resolve, wire-byte budgets, "
        "label checks, changelog + mirrors, search-resolve, rate-limit "
        "headers, withdrawals, dossiers, parity, disclosures, tiles — "
        "caller-supplied). Gated on the promoted release existing "
        "(P36.72b's promote leg out of the RETURN PASS queue) — exits 42 "
        "queued otherwise; --check evaluates the gate only",
    )
    ac12.add_argument("--check", action="store_true", help="evaluate the gate only")
    ac12.add_argument("--inputs", default=None, help="a recorded inputs JSON")
    ac12.add_argument("--map", dest="map_path", default=None)
    ac12.add_argument("--at", dest="at", default=None)
    ac12.add_argument("--routes-file", default=None, help="a routes-spec JSON")
    ac12.add_argument("--site-base", default=None)
    ac12.add_argument("--record-out", default=None)
    ac12.add_argument("--release-url", action="append", default=[])
    ac12.add_argument("--route", action="append", default=[])
    ac12.add_argument("--budget", action="append", default=[])
    ac12.add_argument("--label-page", action="append", default=[])
    ac12.add_argument("--changelog-url", action="append", default=[])
    ac12.add_argument("--mirror-url", action="append", default=[])
    ac12.add_argument("--search-url", action="append", default=[])
    ac12.add_argument("--search-resolve", action="append", default=[])
    ac12.add_argument("--ratelimit-url", action="append", default=[])
    ac12.add_argument("--withdrawal-alias", action="append", default=[])
    ac12.add_argument("--dossier", action="append", default=[])
    ac12.add_argument("--network-url", default=None)
    ac12.add_argument("--tile-url", action="append", default=[])
    ac12.add_argument("--parity", action="append", default=[])
    ac12.add_argument("--disclosure", action="append", default=[])
    ac12.add_argument("--reads-file", default=None)

    # --- OBS.1 / GL-OBS-01: observability & alerting (ADR-077) ------------------
    keepalive = sub.add_parser(
        "keepalive-check",
        help="verify the dormant-scheduler keepalive (workflow intact + degraded rebuild); "
        "a failure fires a RECORDED alert (SIG-GOV-021, RISK-P0-12)",
    )
    keepalive.add_argument(
        "--data-source",
        default="fixtures",
        choices=["fixtures", "export"],
        help="fixtures (committed typed fixtures) or export (last committed export snapshot).",
    )
    keepalive.add_argument("--export-dir", default=None, help="export snapshot dir (export mode).")

    probe = sub.add_parser(
        "probe",
        help="probe the live stack (PG/API/curation/static), append to the bounded "
        "metrics log, and print the results",
    )
    probe.add_argument(
        "--alert",
        action="store_true",
        help="fire a RECORDED alert for each service that is DOWN.",
    )
    probe.add_argument(
        "--config", default=None, help="ops/config.toml path (default: ops/config.toml)"
    )

    # --- P26.1 / OPS.2: scheduled live operations (probes + reingestion) ------
    hosted = sub.add_parser(
        "probe-hosted",
        help="sweep the HOSTED targets recorded in ops/cadence.toml (read API, "
        "sig-web, public export objects, Cloud SQL), append the sweep as a "
        "per-run object under gs://…-sig-restricted/ops/probes/ (WORM)",
    )
    hosted.add_argument(
        "--cadence",
        default=None,
        help="ops/cadence.toml path (default: the packaged file / SIG_OPS_CADENCE)",
    )
    hosted.add_argument(
        "--gcs-bucket",
        default=None,
        help="bucket for the sweep object (default: SIG_OPS_GCS_BUCKET; "
        "unset = local probe log only, no upload)",
    )
    hosted.add_argument(
        "--extra-target",
        action="append",
        default=[],
        metavar="NAME=URL",
        help="probe an extra ad-hoc http target (repeatable; e.g. a "
        "deliberately-bad URL for a forced-failure drill)",
    )
    hosted.add_argument(
        "--alert",
        action="store_true",
        help="fire a RECORDED alert for each target that is DOWN (through the "
        "env-configured notifiers — the sig-alerts receiver in deployment).",
    )

    history = sub.add_parser(
        "probe-history",
        help="fold the stored sweep objects (gs://…/ops/probes/) into a "
        "per-target uptime summary: count, latest state, last-N p95",
    )
    history.add_argument(
        "--cadence",
        default=None,
        help="ops/cadence.toml path (for the probe prefix; default packaged)",
    )
    history.add_argument(
        "--gcs-bucket",
        default=None,
        help="bucket holding the sweeps (default: SIG_OPS_GCS_BUCKET)",
    )
    history.add_argument(
        "--local",
        default=None,
        help="read a local JSONL probe log instead of GCS (offline path)",
    )
    history.add_argument(
        "--last",
        type=int,
        default=20,
        help="latency window per target for the p95 (default: last 20 probes)",
    )

    # --- P35.2 (SIG-OPS-006/007): the SLO readout + the measured-nothing gate --
    slo = sub.add_parser(
        "slo-readout",
        help="generate the monthly 99.5%% availability readout (SIG-OPS-007) "
        "over stored ops/probes sweep rows into docs/build/reports/; fails when "
        "it measured nothing (SIG-ENG-042)",
    )
    slo.add_argument("--month", required=True, help="YYYY-MM")
    slo.add_argument(
        "--local",
        default=None,
        help="read a local JSONL probe log (repeatable — concat several sweeps); "
        "the offline path (no GCS bucket configured)",
        action="append",
    )
    slo.add_argument(
        "--gcs-bucket",
        default=None,
        help="bucket holding the sweeps (default: SIG_OPS_GCS_BUCKET)",
    )
    slo.add_argument(
        "--cadence",
        default=None,
        help="ops/cadence.toml path (for the probe prefix; default packaged)",
    )
    slo.add_argument(
        "--out",
        default=None,
        help="readout path (default docs/build/reports/slo-<month>.md)",
    )
    slo.add_argument(
        "--objective",
        type=float,
        default=99.5,
        help="the monthly availability objective pct (default 99.5 — SIG-OPS-007)",
    )

    gate = sub.add_parser(
        "observe-gate",
        help="SIG-ENG-042 gate for .github/workflows/observability.yml: read the "
        "offered/evaluated counts file and FAIL when a scheduled check measured "
        "nothing",
    )
    gate.add_argument(
        "--counts",
        required=True,
        help="the counts file — one `key=N` line per leg (*_offered / *_evaluated)",
    )

    ingest = sub.add_parser(
        "scheduled-ingest",
        help="run one source live through the gated connector and append the run "
        "row (source/mode/outcome/claims/capture digests/refusal) under "
        "gs://…-sig-restricted/ops/runs/ — the scheduled-reingestion audit trail",
    )
    ingest.add_argument("--source", default=None, help="source id (live-gated)")
    ingest.add_argument(
        "--batch",
        default=None,
        help="cadence.toml [[batches]] id — runs every member source in order, "
        "appending one ops/runs row per member (P26.16 GL-GATE-07 batches)",
    )
    ingest.add_argument(
        "--sink",
        default="pg",
        choices=("memory", "pg"),
        help="claim sink (default pg — the hosted spine)",
    )
    ingest.add_argument("--dsn", default=None, help="PostgreSQL DSN for --sink pg")
    ingest.add_argument(
        "--gcs-bucket",
        default=None,
        help="bucket for the run row (default: SIG_OPS_GCS_BUCKET; unset = local mirror only)",
    )
    ingest.add_argument(
        "--cadence",
        default=None,
        help="ops/cadence.toml path (for the runs prefix; default packaged)",
    )
    ingest.add_argument(
        "--commit-chunk-size",
        type=int,
        default=None,
        help="PG sink: claims committed per transaction (default: $SIG_COMMIT_CHUNK_SIZE "
        "else the sink default; a very-large source commits progressively) — P26.18",
    )
    ingest.add_argument(
        "--logical-run",
        default=None,
        help="P31.4: pin the logical-run (resume) key; default = the source's cadence "
        "window, <source>@<last cron fire> (a re-execution in the window resumes)",
    )
    ingest.add_argument(
        "--no-resume",
        action="store_true",
        help="P31.4: never resume (no logical-run key, no capture marks)",
    )
    ingest.add_argument(
        "--target-limit",
        type=int,
        default=None,
        help="P31.4: bound the run to its first N fetch targets (a measured slice; "
        "the completion is recorded partial)",
    )
    ingest.add_argument(
        "--wacz",
        action="store_true",
        help="P37.56 / BL-026: store a WACZ 1.1.1 in the evidence store for each "
        "HTML capture and record the per-capture WACZ digests on the run row "
        "(the cadence.toml wacz = true rows' job args carry this flag)",
    )

    replay = sub.add_parser(
        "replay-ingest",
        help="P31.6 / ADR-113: the asserting replay — re-run a source's PERSISTED "
        "captures (ingest_run_capture digests resolved from the mounted OCFL "
        "capture store) through the post-capture stages and assert the new claim "
        "set as a fresh is_replay ingest_run. Never fetches: a digest absent from "
        "the store is reported missing and skipped",
    )
    replay.add_argument("--source", required=True, help="source id to replay")
    replay.add_argument(
        "--run-id",
        action="append",
        default=None,
        help="replay only these ingest_run ids' capture marks (repeatable; "
        "default: every non-replay run of the source's logical-run prefix)",
    )
    replay.add_argument(
        "--replay-key",
        default=None,
        help="the replay run's logical_run key scoping its lineage marks "
        "(default <source>@replay-p31-6)",
    )
    replay.add_argument(
        "--dsn", default=None, help="PostgreSQL DSN (else SIG_STAGING_DSN / SIG_PG_* parts)"
    )
    replay.add_argument(
        "--gcs-bucket",
        default=None,
        help="bucket for the run row (default: SIG_OPS_GCS_BUCKET; unset = local mirror only)",
    )
    replay.add_argument(
        "--cadence",
        default=None,
        help="ops/cadence.toml path (for the runs prefix; default packaged)",
    )
    replay.add_argument(
        "--commit-chunk-size",
        type=int,
        default=None,
        help="PG sink: claims committed per transaction (default: $SIG_COMMIT_CHUNK_SIZE "
        "else the sink default)",
    )

    sink_bench = sub.add_parser(
        "sink-bench",
        help="P31.3 (ADR-110): fetch ONE green source once through the gated live "
        "connector, then time N PgClaimSink passes over its real records: claims/min and "
        "round trips per claim. Pass 1 lands any upstream change; later passes are +0 "
        "(the idempotency proof). Each pass is a real, completed ingest execution",
    )
    sink_bench.add_argument("--source", required=True, help="source id (live-gated)")
    sink_bench.add_argument("--dsn", default=None, help="PostgreSQL DSN (else SIG_PG_* parts)")
    sink_bench.add_argument("--passes", type=int, default=2, help="timed PG passes (>= 1)")
    sink_bench.add_argument("--commit-chunk-size", type=int, default=None)
    sink_bench.add_argument(
        "--code-commit", default="sink-bench", help="recorded on each pass's ingest_run"
    )

    roll = sub.add_parser(
        "roll-jobs",
        help="P31.4 (ADR-111): roll Cloud Run jobs onto an image BY PINNED DIGEST (never "
        ":latest): resolve the image, plan each job's before/after digest, mount the GCS "
        "capture store on scheduled-ingest jobs, apply with `gcloud run jobs update` (all "
        "other job settings preserved) and verify. Plan-only unless --apply",
    )
    roll.add_argument("--image", required=True, help="image ref: a SHA tag or @sha256 digest")
    roll.add_argument(
        "--job",
        action="append",
        default=[],
        help="a job to roll (repeatable); default: every cadence.toml job + the probe job",
    )
    roll.add_argument("--exclude", action="append", default=[], help="a job to leave as is")
    roll.add_argument(
        "--capture-bucket",
        default=None,
        help="mount this bucket as the capture store on scheduled-ingest jobs "
        "(default: SIG_OPS_GCS_BUCKET; pass '' to skip)",
    )
    roll.add_argument("--project", default=None, help="GCP project (default: SIG_GCP_PROJECT)")
    roll.add_argument("--region", default=None, help="region (default: SIG_GCP_REGION)")
    roll.add_argument("--cadence", default=None, help="ops/cadence.toml path")
    roll.add_argument(
        "--service-account",
        default=None,
        help="pin a runtime identity on the update (P34.42b): a SA email applied "
        "to every rolled job, or 'class' to resolve each job's declared class SA "
        "from ops/iam_identities.toml (fails closed on an unmapped job). "
        "Default: each job's current SA is preserved untouched",
    )
    roll.add_argument("--record", default=None, help="write the before/after JSON record here")
    roll.add_argument("--apply", action="store_true", help="apply (default: plan only)")
    roll.add_argument(
        "--allow-unresolved-rollback",
        action="store_true",
        help="apply even when a job's current image cannot be resolved to a digest",
    )

    backfill = sub.add_parser(
        "backfill-run-completions",
        help="P31.2 (ADR-109): append ingest_run_completion rows for the WORM "
        "ops/runs rows that prove an execution finished (labelled backfilled_from; "
        "unmatched rows are reported, never guessed; a re-run is +0)",
    )
    backfill.add_argument("--dsn", default=None, help="PostgreSQL DSN (else SIG_PG_* parts)")
    backfill.add_argument(
        "--role", default=None, help="role to SET ROLE to (hosted: sig_materialize)"
    )
    backfill.add_argument(
        "--gcs-bucket",
        default=None,
        help="the restricted bucket holding ops/runs (default: SIG_OPS_GCS_BUCKET)",
    )
    backfill.add_argument(
        "--prefix", default=None, help="run-row prefix (default: cadence.toml [runs])"
    )
    backfill.add_argument("--cadence", default=None, help="ops/cadence.toml path")
    backfill.add_argument(
        "--dry-run", action="store_true", help="plan + count only; append nothing"
    )

    reports = sub.add_parser(
        "backfill-run-reports",
        help="P35.32 (J3 §3.3 item 1, K10 §18): append one typed "
        "ingest_run_report row per execution — every WORM ops/runs row "
        "(linked live / backfill:<basis> / unmatched:<reason> by the P31.2 "
        "matcher) plus the repo-pinned live-run records (repo_record / "
        "git_only). INSERT-only; a re-run is +0; prints the reconcile read-back",
    )
    reports.add_argument("--dsn", default=None, help="PostgreSQL DSN (else SIG_PG_* parts)")
    reports.add_argument(
        "--role", default=None, help="role to SET ROLE to (hosted: sig_materialize)"
    )
    reports.add_argument(
        "--gcs-bucket",
        default=None,
        help="the restricted bucket holding ops/runs (default: SIG_OPS_GCS_BUCKET)",
    )
    reports.add_argument(
        "--prefix", default=None, help="run-row prefix (default: cadence.toml [runs])"
    )
    reports.add_argument(
        "--repo-records",
        default="docs/build/reports/live_runs",
        help="the pinned live-run record dir (default: docs/build/reports/live_runs)",
    )
    reports.add_argument("--cadence", default=None, help="ops/cadence.toml path")
    reports.add_argument("--dry-run", action="store_true", help="plan + count only; append nothing")

    readback = sub.add_parser(
        "scheduled-readback",
        help="P34.39a (D-P31.4-1): READ-ONLY read-back of a scheduled-ingest "
        "execution — the execution result, every member's ops/runs row, the "
        "ingest_run_completion row, the claim-table update/delete counters, "
        "probe health and Cloud SQL metrics, judged against the deferral's "
        "success criteria. Clock-guarded: before the fire it refuses (exit 42, "
        "queued) with the leg re-run prompt. Never executes or cancels a job, "
        "never writes to production",
    )
    readback.add_argument(
        "--batch",
        default="camreg-batch-05",
        help="cadence.toml [[batches]] id (default: camreg-batch-05)",
    )
    readback.add_argument(
        "--date",
        default="2026-10-10",  # future-ok: scheduled: D-P31.4-1's 10-10T03:35Z fire
        help="the run date to read back "
        "(YYYY-MM-DD; default: 2026-10-10)",  # future-ok: scheduled: D-P31.4-1
    )
    readback.add_argument(
        "--now",
        default=None,
        help="ISO-8601 'now' override (tests / fixture replay; default: the clock)",
    )
    readback.add_argument("--project", default=None, help="GCP project (default: SIG_GCP_PROJECT)")
    readback.add_argument(
        "--region",
        default=None,
        help="GCP region/location (default: SIG_GCP_REGION else us-central1)",
    )
    readback.add_argument(
        "--gcs-bucket",
        default=None,
        help="restricted bucket holding ops/runs + ops/probes (default: SIG_OPS_GCS_BUCKET)",
    )
    readback.add_argument(
        "--dsn",
        default=None,
        help="read-only PostgreSQL DSN for completion rows / claim-table counters "
        "(else SIG_STAGING_DSN / SIG_PG_* parts); omitted = those criteria "
        "degrade to not_evaluable, loudly",
    )
    readback.add_argument(
        "--api-url",
        default=None,
        help="the read API's base URL for an authenticated /health read (optional)",
    )
    readback.add_argument(
        "--baseline",
        default=None,
        help="a prior --write-baseline JSON (pre-run counters/disk/counts)",
    )
    readback.add_argument(
        "--write-baseline",
        default=None,
        metavar="FILE",
        help="capture the pre-run baseline JSON to FILE instead of running the "
        "read-back (D-P31.4-1's baseline bullet; read-only, unguarded)",
    )
    readback.add_argument(
        "--fixtures-dir",
        default=None,
        help="replay a recorded fixture directory (scheduler.json, "
        "executions.json, run_rows/, probes/, db.json, monitoring.json) instead "
        "of live reads — the identical report shape, offline",
    )
    readback.add_argument(
        "--cadence", default=None, help="ops/cadence.toml path (default packaged)"
    )
    readback.add_argument("--out", default=None, help="also write the report JSON to this path")

    firstfire = sub.add_parser(
        "scheduled-firstfire",
        help="P34.39b: READ-ONLY read-back of the scheduled-ingest first-fire "
        "wave — every trigger whose first fire lands "
        "2026-10-01 → 2026-10-21T06:09Z — "  # future-ok: scheduled: contract L1 window
        "plus the camreg_peel_on first fire "
        "on/after 2026-10-29T12:00Z — "  # future-ok: scheduled: contract L2 bound
        "the fleet table plus named reads, verdicts and "
        "routing rows for DEFERRALS. Three clock-guarded legs (l1 wave, l2 "
        "peel-on, l3 final read): before a leg's window opens the command "
        "queues (exit 42) with the verbatim re-run prompt. Never executes or "
        "cancels a job, never writes to production, never blocks a GATE",
    )
    firstfire.add_argument(
        "--leg",
        choices=["l1", "l2", "l3"],
        required=True,
        help="the monitoring leg: l1 = the first-fire wave table, l2 = the "
        "camreg_peel_on first fire, l3 = the final read after l2",
    )
    firstfire.add_argument(
        "--now",
        default=None,
        help="ISO-8601 'now' override (tests / fixture replay; default: the clock)",
    )
    firstfire.add_argument("--project", default=None, help="GCP project (default: SIG_GCP_PROJECT)")
    firstfire.add_argument(
        "--region",
        default=None,
        help="GCP region/location (default: SIG_GCP_REGION else us-central1)",
    )
    firstfire.add_argument(
        "--gcs-bucket",
        default=None,
        help="restricted bucket holding ops/runs (default: SIG_OPS_GCS_BUCKET)",
    )
    firstfire.add_argument(
        "--dsn",
        default=None,
        help="read-only PostgreSQL DSN for ingest_run_completion / claim-table "
        "counters (else SIG_STAGING_DSN / SIG_PG_* parts); omitted = those "
        "fields are recorded unread, loudly",
    )
    firstfire.add_argument(
        "--fixtures-dir",
        default=None,
        help="replay a recorded fixture directory (schedulers.json, "
        "executions/<job>.json, run_rows/<src>/<date>/, db.json) instead of "
        "live reads — the identical report shape, offline",
    )
    firstfire.add_argument(
        "--cadence", default=None, help="ops/cadence.toml path (default packaged)"
    )
    firstfire.add_argument("--out", default=None, help="also write the report JSON to this path")

    cadence_cmd = sub.add_parser(
        "cadence",
        help="print the resolved scheduled-ops table from ops/cadence.toml "
        "(probe sweep + per-source cadence/cron/job/scheduler)",
    )
    cadence_cmd.add_argument(
        "--cadence",
        default=None,
        help="ops/cadence.toml path (default: the packaged file / SIG_OPS_CADENCE)",
    )
    cadence_cmd.add_argument(
        "--check",
        action="store_true",
        help="exit 1 if any loadable source with live targets lacks a cadence row "
        "OR the cadence file fails the P35.1a lints (cron OR-semantics, pin schema)",
    )

    due = sub.add_parser(
        "dispatch-due",
        help="P35.1c (G1-TRIM B-13=a): the hourly due dispatcher — evaluate "
        "every [[sources]]/[[batches]] row in ops/cadence.toml against the "
        "window since the previous dispatch, enqueue each due Cloud Run job "
        "(jobs:run — the same call the retired triggers made), and append the "
        "sig.dispatch-due/1 run row under ops/runs/_dispatcher/ "
        "(exit 0 ok, 1 enqueue failure, 2 defect — an empty evaluation fails)",
    )
    due.add_argument(
        "--cadence",
        default=None,
        help="ops/cadence.toml path (default: the published declaration bundle "
        "via SIG_OPS_DECLARED_GCS, else the packaged file / SIG_OPS_CADENCE)",
    )
    due.add_argument(
        "--declared",
        default=None,
        metavar="PATH|gs://URI",
        help="the declaration bundle to read cadence from (default: "
        "$SIG_OPS_DECLARED_GCS, else the repo file)",
    )
    due.add_argument(
        "--at",
        default=None,
        metavar="ISO-8601",
        help="evaluation instant (default: now — the hourly trigger passes nothing)",
    )
    due.add_argument(
        "--since",
        default=None,
        metavar="ISO-8601",
        help="override the due window's open edge for a recorded catch-up run "
        "(default: the dispatcher cron's previous fire)",
    )
    due.add_argument(
        "--dry-run",
        action="store_true",
        help="evaluate + record the run row WITHOUT executing any job "
        "(due rows are recorded would-execute — the staging/verify path)",
    )
    due.add_argument("--project", default=None, help="GCP project (default: SIG_GCP_PROJECT)")
    due.add_argument(
        "--region",
        default=None,
        help="GCP region (default: $SIG_GCP_REGION else us-central1)",
    )
    due.add_argument(
        "--gcs-bucket",
        default=None,
        help="bucket for the run row (default: SIG_OPS_GCS_BUCKET; unset = no upload)",
    )

    ldiff = sub.add_parser(
        "live-diff",
        help="P35.1a (SIG-OPS-005): the read-only repo-vs-live reconciler — diff "
        "the declared scheduler/jobs/services/identities/bucket posture in "
        "ops/cadence.toml against live GCP and append the run row under "
        "ops/runs/_live-diff/ (exit 0 clean, 1 drift, 2 error — fail-closed)",
    )
    ldiff.add_argument(
        "--live",
        action="store_true",
        help="read live GCP state (default when --from-state is absent)",
    )
    ldiff.add_argument(
        "--from-state",
        default=None,
        metavar="PATH",
        help="diff against a state fixture instead of live GCP — a JSON bundle "
        "file or a directory of schedulers/jobs/services/buckets .json maps",
    )
    ldiff.add_argument(
        "--declared",
        default=None,
        metavar="PATH|gs://URI",
        help="the declaration bundle (default: $SIG_OPS_DECLARED_GCS, else the "
        "repo's ops/cadence.toml + [fleet].roll_record)",
    )
    ldiff.add_argument(
        "--cadence",
        default=None,
        help="ops/cadence.toml path for the repo-side declared state "
        "(default: the packaged file / SIG_OPS_CADENCE)",
    )
    ldiff.add_argument("--project", default=None, help="GCP project (default: SIG_GCP_PROJECT)")
    ldiff.add_argument("--region", default="us-central1", help="GCP region")
    ldiff.add_argument(
        "--gcs-bucket",
        default=None,
        help="bucket for the run row (default: SIG_OPS_GCS_BUCKET; unset = no upload)",
    )
    ldiff.add_argument(
        "--alert",
        action="store_true",
        help="fire a RECORDED alert when drift is found (the daily trigger's flag)",
    )
    ldiff.add_argument(
        "--emit-declared",
        action="store_true",
        help="print the declaration bundle JSON to stdout instead of diffing "
        "(scheduled-ops.sh publishes it to gs://…/ops/declared/live-diff.json)",
    )

    # P36.43 (TX-07, SIG-TRANSP-021/034): the status lane — emit the status/**
    # file set from scrubbed run records + the source universe, or emit + push
    # status/** through the status-scoped publish leg (the OM-20 job create is
    # ops/gcp/status-publish.sh's, not this verb's).
    spub = sub.add_parser(
        "status-publish",
        help="P36.43 (SIG-TRANSP-021/034): the 6-hourly status lane — emit "
        "status/{state.json,lane.json,index.html,sources/**,issues/,archive/**} "
        "from scrubbed run records (exit 0 ok, 2 refusal, 42 queued on --apply "
        "without the hosted env)",
    )
    spub.add_argument("--runs", required=True, help="transparency/runs.jsonl (sig.run-record/1)")
    spub.add_argument(
        "--sources", required=True, help="transparency/sources.json (sig.source-row/1)"
    )
    spub.add_argument("--cadence", default=None, help="ops/cadence.toml path (default: packaged)")
    spub.add_argument(
        "--scheduler-report",
        default=None,
        help="latest sig.live-diff/1 report for the drift flag (absent → not_evaluated)",
    )
    spub.add_argument(
        "--release",
        default=None,
        help="release.json for the release/as-of label (absent → not_recorded)",
    )
    spub.add_argument("--status-time", required=True, help="the lane's status time (ISO-8601 UTC)")
    spub.add_argument(
        "--known-issues",
        default=None,
        help="exports/…/data/known_issues.toml path (P36.49; default: packaged)",
    )
    spub.add_argument("--out", required=True, help="output directory (status/** written under it)")
    spub.add_argument(
        "--apply",
        action="store_true",
        help="also push status/** through the scoped publish leg — needs "
        "SIG_STATUS_BUCKET; without it the leg queues (exit 42)",
    )
    spub.add_argument(
        "--bucket", default=None, help="destination bucket (default: SIG_STATUS_BUCKET)"
    )

    # P37.33 (K7 WX-03, D-K7-2 [B-22] = the lane): the watch lane — emit the
    # watch/** file set from a sig/watch/2 payload, or emit + push watch/**
    # through the watch-scoped publish leg (the OM-20 job create is
    # ops/gcp/watch-publish.sh's, not this verb's).
    wpub = sub.add_parser(
        "watch-publish",
        help="P37.33 (D-K7-2): the daily watch lane — emit "
        "watch/{state.json,lane.json,watch.json,index.html,place/**,item/**,archive/**} "
        "from a sig/watch/2 payload at the watch clock (exit 0 ok, 2 refusal, "
        "42 queued on --apply without the hosted env)",
    )
    wpub.add_argument(
        "--watch", required=True, help="sig/watch/2 payload (exports.watch.build_watch_payload)"
    )
    wpub.add_argument(
        "--release",
        default=None,
        help="release.json for the release/as-of label (absent → not_recorded)",
    )
    wpub.add_argument(
        "--lane-time", required=True, help="the lane's watch-checked time (ISO-8601 UTC)"
    )
    wpub.add_argument("--out", required=True, help="output directory (watch/** written under it)")
    wpub.add_argument(
        "--apply",
        action="store_true",
        help="also push watch/** through the scoped publish leg — needs "
        "SIG_WATCH_BUCKET; without it the leg queues (exit 42)",
    )
    wpub.add_argument(
        "--bucket", default=None, help="destination bucket (default: SIG_WATCH_BUCKET)"
    )

    # P36.44 (REL-07, SIG-REL-011 + SIG-OPS-008; D-G3-4 [B-9] = yes): the
    # release cadence evaluator — the shared drift half the status lane
    # names. `sig-sched-release-cut` invokes this verb (the OM-20 job create
    # is ops/gcp/release-cadence.sh's, not this verb's).
    rcad = sub.add_parser(
        "release-cadence",
        help="P36.44 (SIG-REL-011/OPS-008): evaluate the release cadence "
        "over the registry — scheduled cut (first weekday on/after the 15th "
        "at 14:00Z), Class-S-14d suppression, the ≥10%%/≥14d early trigger, "
        "the 35-day max-age alert, the recorded AR-3 freeze (exit 0 ok, "
        "2 refusal, 6 a recorded alert fired)",
    )
    rcad.add_argument(
        "--registry",
        default=None,
        help="the release registry — gs://<bucket>[/<prefix>] or a local dir "
        "(env SIG_RELEASE_REGISTRY; the local dir is the fixture leg)",
    )
    rcad.add_argument(
        "--facts",
        default=None,
        help="JSON facts input: spine_eligible + release_published + "
        "cut_running (the delta inputs the hosted job reads; absent → the "
        "early trigger reports not_evaluable)",
    )
    rcad.add_argument("--spine-eligible", type=int, default=None)
    rcad.add_argument("--release-published", type=int, default=None)
    rcad.add_argument(
        "--cut-running",
        action="store_true",
        help="assert a cut is in flight (the journal's in-flight fold ORs in)",
    )
    rcad.add_argument(
        "--at", default=None, metavar="ISO-8601", help="evaluation instant (default: now)"
    )
    rcad.add_argument(
        "--out",
        default=None,
        help="emit the sig.release-cadence/1 record under <out>/cadence/ "
        "(append-only decision file + decisions.jsonl)",
    )
    rcad.add_argument(
        "--alert",
        action="store_true",
        help="fire the recorded max-age alert when the release is >35 days old",
    )
    rcad.add_argument(
        "--ledger",
        default=None,
        help="recorded-alert ledger path (default: SIG_ALERT_LOG/.sig/ops/alerts.jsonl)",
    )
    rcad.add_argument(
        "--apply",
        action="store_true",
        help="journal the evaluation + fire the alert + run `release cut` "
        "when the decision is cut (never inside AR-3 — the verb refuses too)",
    )
    rcad.add_argument(
        "--skip-host-clock-check",
        action="store_true",
        help="record a declared skip of the §3.3 host-clock check on the cut leg",
    )

    # P35.6 (I8 ACQ-01): the Round-11 acquisition plumbing — generator +
    # verification CLIs. Each forwards its argv tail to the module's own
    # argparse so flags live in one place (additive verbs only).
    acqg = sub.add_parser(
        "acq-generate",
        help="P35.6 (ACQ-01): generate registry/target/cadence/disposition "
        "rows from the Round-11 acquisition plan CSV — emits text for review; "
        "every source row lands ingestion_permitted=false",
    )
    acqg.add_argument("--plan", default=None, help="acquisition_plan.csv path")
    acqg.add_argument("--candidates", default=None, help="candidates_consolidated.csv path")
    acqg.add_argument("--plan-rows", default=None, help="round11_plan.csv path (ACQ→ticket map)")
    acqg.add_argument("--row", action="append", default=[], help="plan_id filter (repeatable)")
    acqg.add_argument("--family", action="append", default=[], help="family substring filter")
    acqg.add_argument("--emit-sources", default=None, metavar="PATH")
    acqg.add_argument("--emit-targets", default=None, metavar="PATH")
    acqg.add_argument("--emit-cadence", default=None, metavar="PATH")
    acqg.add_argument("--emit-dispositions", default=None, metavar="PATH")
    acqg.add_argument("--emit-manifest", default=None, metavar="PATH")
    acqg.add_argument(
        "--check", action="store_true", help="dry run — print the summary, exit 1 on errors"
    )

    cdelta = sub.add_parser(
        "coverage-delta",
        help="P35.6 (ACQ-01): I1's blind-spot coverage-delta as a committed, "
        "read-only tool — per blind spot, tier-A/B state, GL1 city, "
        "technology class, country (I8 §7.7)",
    )
    cdelta.add_argument("--baseline", default=None, help="pre-wave snapshot (JSON or CSV)")
    cdelta.add_argument("--current", default=None, help="post-wave/generated snapshot")
    cdelta.add_argument("--expected", default=None, help="JSON/CSV of expected cells→reason")
    cdelta.add_argument("--plan", default=None, help="derive expected cells from the plan")
    cdelta.add_argument("--candidates", default=None)
    cdelta.add_argument(
        "--from-source-coverage",
        default=None,
        help="convert an I1 source_coverage.csv to a snapshot JSON and exit",
    )
    cdelta.add_argument("--format", choices=("text", "json"), default="text")
    cdelta.add_argument("--fail-on-unexplained", action="store_true")

    wv = sub.add_parser(
        "wave-verify",
        help="P35.6 (ACQ-01): I8 §7.7 per-source/per-wave verification — "
        "registry + cadence + plan + run evidence, reported at the layer it "
        "reached (pending, never a false green)",
    )
    wv.add_argument("--source", action="append", default=[], help="scope to source ids")
    wv.add_argument("--plan", default=None)
    wv.add_argument("--candidates", default=None)
    wv.add_argument("--cadence", default=None, help="ops/cadence.toml path")
    wv.add_argument("--shadow", default=None, help="JSON of per-source shadow diffs")
    wv.add_argument("--live-runs", default=None, help="JSON of per-source run records")
    wv.add_argument("--er-summary", default=None)
    wv.add_argument("--coverage", default=None, help="coverage-delta JSON output")
    wv.add_argument("--release", default=None)
    wv.add_argument(
        "--expect-permitted",
        action="append",
        default=[],
        help="source ids expected flipped (the wave's HG-03 list)",
    )
    wv.add_argument(
        "--require",
        choices=("machinery", "live"),
        default="machinery",
        help="'live' promotes pending live-layer evidence to failures",
    )
    wv.add_argument("--json", action="store_true")

    alerts = sub.add_parser(
        "alerts", help="list the recorded alerts (the append-only alert ledger)"
    )
    alerts.add_argument(
        "--config", default=None, help="ops/config.toml path (default: ops/config.toml)"
    )
    alerts.add_argument("--limit", type=int, default=0, help="show only the last N alerts")
    alerts.add_argument(
        "--prune",
        action="store_true",
        help="apply the [observability] retention policy to the ledger first.",
    )

    alert_cmd = sub.add_parser(
        "alert",
        help="record + notify an alert (used by workflow failure steps, e.g. keepalive)",
    )
    alert_cmd.add_argument("--kind", required=True, help="alert kind (e.g. keepalive)")
    alert_cmd.add_argument("--severity", default="critical", choices=["warn", "alarm", "critical"])
    alert_cmd.add_argument("--message", required=True, help="human-readable alert text")

    alert_serve = sub.add_parser(
        "alert-serve",
        help="run the repo-owned sig-alerts receiver (P35.1b / G1-11): POST with "
        "the SIG_ALERT_WEBHOOK_TOKEN bearer → a scrubbed SIG-ALERT-RECEIVED log "
        "line → 204. The digest-pinned rebuild target for the inline base64 "
        "service.",
    )
    alert_serve.add_argument(
        "--port",
        type=int,
        default=0,
        help="listen port (default: $PORT, else 8080 — the Cloud Run contract)",
    )

    arcleanup = sub.add_parser(
        "ar-cleanup",
        help="P35.1b: the Artifact Registry cleanup-policy evaluator — compute "
        "the candidate delete set or the merged (static + live-referenced) "
        "policy offline before fleet-sweep.sh applies it",
    )
    arsub = arcleanup.add_subparsers(dest="ar_cleanup_command")
    ar_merge = arsub.add_parser(
        "merged-policy",
        help="print the committed policy + the generated keep-live-referenced "
        "policy for the digests listed in --digests (one sha256:… per line)",
    )
    ar_merge.add_argument("--policy", required=True, help="the committed policy JSON")
    ar_merge.add_argument("--digests", required=True, help="live-referenced digests file")
    ar_cand = arsub.add_parser(
        "candidates",
        help="evaluate a policy against an image-version list → the recorded "
        "candidate delete set (sig.ar-cleanup-candidates/1; exit 0)",
    )
    ar_cand.add_argument("--policy", required=True, help="policy JSON (the merged file)")
    ar_cand.add_argument(
        "--images",
        required=True,
        help="`gcloud artifacts docker images list --include-tags --format=json` output",
    )
    ar_cand.add_argument(
        "--now",
        default=None,
        help="evaluation instant (ISO-8601; default: now — tests pin it)",
    )

    mdefs = sub.add_parser(
        "monitoring-defs",
        help="P34.4 (QA-3/QA-4/QA-5): the committed Cloud Monitoring alert set in "
        "ops/monitoring/*.json — list the definitions, verify them against the live "
        "project (or a --from-state capture), or render a policy body for "
        "`gcloud monitoring policies create|update --policy-from-file`",
    )
    msub = mdefs.add_subparsers(dest="monitoring_defs_command")
    mverify = msub.add_parser(
        "verify",
        help="read-only diff: OK/DRIFT/MISSING per declared resource + EXTRA for "
        "undeclared live ones; exit 1 on any non-OK (P35.3-probe shape)",
    )
    mverify.add_argument("--defs", default=None, help="definitions dir (default: ops/monitoring)")
    mvsrc = mverify.add_mutually_exclusive_group(required=True)
    mvsrc.add_argument("--live", action="store_true", help="read the live project (gcloud * list)")
    mvsrc.add_argument(
        "--from-state",
        default=None,
        help="a capture dir with channels.json + uptime-checks.json + alert-policies.json",
    )
    mverify.add_argument("--project", default=None, help="GCP project (default: SIG_GCP_PROJECT)")
    mlist = msub.add_parser("list", help="print the declared resources (offline)")
    mlist.add_argument("--defs", default=None, help="definitions dir (default: ops/monitoring)")
    mrender = msub.add_parser(
        "render",
        help="print a policy def's REST body (project substituted) — the "
        "--policy-from-file payload",
    )
    mrender.add_argument("--defs", default=None, help="definitions dir (default: ops/monitoring)")
    mrender.add_argument(
        "--slug", required=True, help="file stem, e.g. alert-policy.tls-cert-expiry"
    )
    mrender.add_argument("--project", default=None, help="GCP project (default: SIG_GCP_PROJECT)")
    mruptime = msub.add_parser(
        "render-uptime",
        help="print an uptime-check def's gcloud argv (JSON list): `uptime "
        "update <check-id> …` when --check-id is given, else `uptime create …` "
        "— the P35.2 uptime leg's flag set, never a hand-built command",
    )
    mruptime.add_argument("--defs", default=None, help="definitions dir (default: ops/monitoring)")
    mruptime.add_argument("--slug", required=True, help="file stem, e.g. uptime-check.site")
    mruptime.add_argument("--project", default=None, help="GCP project (default: SIG_GCP_PROJECT)")
    mruptime.add_argument(
        "--check-id",
        default=None,
        help="the live uptime-check config id to update (empty => render create)",
    )

    dash = sub.add_parser(
        "dashboard",
        help="render the observability readout (markdown) from the recorded state",
    )
    dash.add_argument(
        "--config", default=None, help="ops/config.toml path (default: ops/config.toml)"
    )
    dash.add_argument(
        "--out", default=None, help="write the readout to this file instead of stdout"
    )
    dash.add_argument(
        "--usage-gb",
        type=float,
        default=None,
        help="observed monthly egress (GB) for the egress-budget row (omit = gate pending).",
    )
    dash.add_argument(
        "--verify-keepalive",
        action="store_true",
        help="also run the keepalive verification into the readout (runs the degraded build).",
    )

    audit = sub.add_parser(
        "evidence-audit",
        help="P32.6 (SIG-TRUST-007, ADR-125): the offline, read-only, reproducible "
        "legacy-evidence audit. Loads the spine's claim→evidence lineage through a "
        "READ-ONLY session (--dsn) or a committed input dump (--input-json), verifies "
        "recorded capture bytes at their pinned OCFL version (--capture-dir), samples "
        "deterministically by the recorded seed, and writes audit_report.json + "
        "AUDIT_REPORT.md. Never fetches, never writes the spine",
    )
    src = audit.add_mutually_exclusive_group(required=True)
    src.add_argument(
        "--dsn",
        default=None,
        help="PostgreSQL DSN; connected with default_transaction_read_only=on "
        "(else SIG_STAGING_DSN / SIG_PG_* parts)",
    )
    src.add_argument(
        "--input-json",
        default=None,
        help="a previously dumped audit input (db.evidence_audit.dump_rows shape) — "
        "the fully offline/fixture path",
    )
    audit.add_argument(
        "--capture-dir",
        default=None,
        help="the OCFL capture root to probe (mounted gcsfuse path or a fixture dir); "
        "absent → every byte check reports 'unverified', never 'missing'",
    )
    audit.add_argument("--seed", required=True, help="the sampling seed (recorded)")
    audit.add_argument(
        "--sample",
        type=int,
        default=400,
        help="probability-sample size across strata (default 400; ≥ corpus ⇒ census)",
    )
    audit.add_argument(
        "--roll-boundary",
        default=None,
        help="persistent-capture-roll timestamp (default: the 2026-09-25 roll)",
    )
    audit.add_argument(
        "--byte-budget",
        type=int,
        default=None,
        help="max capture bytes read (default: the 2 GiB pilot ceiling)",
    )
    audit.add_argument(
        "--targeted",
        default=None,
        help="file of claim ids for the separately-reported targeted set",
    )
    audit.add_argument(
        "--adjudications",
        default=None,
        help="JSON {claim_id: established|not_established|unresolved} — the "
        "adjudicator instrument's verdicts for the semantic metrics",
    )
    audit.add_argument(
        "--claim-ids",
        default=None,
        help="file of claim ids selecting a bounded population (default: the corpus)",
    )
    audit.add_argument(
        "--dump-input",
        default=None,
        help="also write the loader's input rows here (the reproducible input of record)",
    )
    audit.add_argument(
        "--out",
        required=True,
        help="output directory for audit_report.json + AUDIT_REPORT.md",
    )

    rplan = sub.add_parser(
        "recovery-plan",
        help="P32.6 (SIG-TRUST-007, ADR-125): the bounded, dry-run-only recovery "
        "planner. Reads an evidence-audit report, emits append-only action proposals "
        "(typed re-bindings, adjudicator-specified repairs, withhold dispositions) "
        "with zero writes for ambiguous lineage, unrecoverable preserved, batches "
        "honouring the S1 bounds, and the live return-pass packet. Never writes the spine",
    )
    rplan.add_argument("--audit", required=True, help="an audit_report.json to plan over")
    rplan.add_argument(
        "--applied",
        default=None,
        help="file of action digests already applied (the resume marker → +0 re-plan)",
    )
    rplan.add_argument(
        "--repairs",
        default=None,
        help="JSON {claim_id: {revised_fields, basis, locator}} — adjudicator repairs",
    )
    rplan.add_argument(
        "--no-withhold-unverifiable",
        action="store_true",
        help="do not propose pending_publication_review dispositions for public "
        "unverifiable claims",
    )
    rplan.add_argument(
        "--free-storage-bytes",
        type=int,
        default=None,
        help="projected free space on the target store (headroom rules evaluated)",
    )

    rserve = sub.add_parser(
        "release-serve",
        help="P32.13 (SIG-FIND-001/002, ADR-132): the release-serving barrier — "
        "apply the current withdrawal registry to a staged public tree and check "
        "route access BEFORE origin/CDN (offline staging only; GATE-G3 owns publish)",
    )
    rsrv = rserve.add_subparsers(dest="serve_command", required=True)
    rsrv_apply = rsrv.add_parser(
        "apply", help="re-apply withdrawals to a staged tree + regenerate the nginx deny map"
    )
    rsrv_apply.add_argument("--registry", required=True)
    rsrv_apply.add_argument("--staged", required=True)
    rsrv_check = rsrv.add_parser(
        "check", help="the pure route access check under current dispositions"
    )
    rsrv_check.add_argument("--registry", required=True)
    rsrv_check.add_argument("--route", required=True)

    rroute = sub.add_parser(
        "renamed-routes",
        help="P34.18 / ADR-178: generate conf/renamed_sources.conf — the nginx "
        "exact-match barrier that serves the neutral N-5 page on retired "
        "identifier routes (never a redirect that would repeat a handle)",
    )
    rroute.add_argument(
        "--out",
        required=True,
        help="output conf path (e.g. <staged>/conf/renamed_sources.conf)",
    )
    rroute.add_argument("--dry-run", action="store_true", help="count rules only; write nothing")

    lbm = sub.add_parser(
        "lb-map",
        help="P34.40 / G3 §4.3: the canonical-origin LB path-rule declaration "
        "(ops/lb_routes.toml) — plan, render the url-maps import document, "
        "diff the live map, render the composed edge conf. Offline; "
        "ops/gcp/lb-routes.sh owns the (windowed) mutations",
    )
    lbms = lbm.add_subparsers(dest="map_command", required=True)
    lbms.add_parser("plan", help="print the parsed declaration (offline)")
    lbms_render = lbms.add_parser(
        "render", help="merge enabled rules onto a live URL map → import YAML"
    )
    lbms_render.add_argument("--live", required=True)
    lbms_render.add_argument("--project", required=True)
    lbms_render.add_argument("--declaration", default=None)
    lbms_render.add_argument("--out", default=None)
    lbms_diff = lbms.add_parser("diff", help="verify: live map vs declaration (exit 4 on drift)")
    lbms_diff.add_argument("--live", required=True)
    lbms_diff.add_argument("--project", required=True)
    lbms_diff.add_argument("--declaration", default=None)
    lbms_edge = lbms.add_parser(
        "render-edge", help="emit the composed edge nginx conf (ops/edge.conf)"
    )
    lbms_edge.add_argument("--declaration", default=None)
    lbms_edge.add_argument("--out", default=None)

    iamp = sub.add_parser(
        "iam",
        help="P34.42a+b / G1-01 (SIG-SEC-007): the least-privilege runtime "
        "identity declaration (ops/iam_identities.toml) — plan a leg "
        "(--leg services|jobs|exec|all), diff a recorded IAM snapshot, gate "
        "the same-image check. Offline; ops/gcp/iam-service-accounts.sh + "
        "iam-job-identities.sh + exec-host.sh own the (windowed) mutations",
    )
    iams = iamp.add_subparsers(dest="iam_command", required=True)
    iams_plan = iams.add_parser("plan", help="print the declaration + ordered steps")
    iams_plan.add_argument("--declaration", default=None)
    iams_plan.add_argument("--cadence", default=None)
    iams_plan.add_argument("--leg", choices=["services", "jobs", "exec", "all"], default="all")
    iams_plan.add_argument("--project", default=None)
    iams_plan.add_argument("--region", default=None)
    iams_plan.add_argument("--json", action="store_true")
    iams_diff = iams.add_parser(
        "diff", help="judge a recorded IAM snapshot vs the declaration (exit 4 on drift)"
    )
    iams_diff.add_argument("--state-dir", required=True)
    iams_diff.add_argument("--project", required=True)
    iams_diff.add_argument("--compute-sa", default=None)
    iams_diff.add_argument("--declaration", default=None)
    iams_diff.add_argument("--cadence", default=None)
    iams_diff.add_argument("--leg", choices=["services", "jobs", "exec", "all"], default="all")
    iams_rev = iams.add_parser(
        "check-revisions", help="same-image gate: pre/post describes must carry identical digests"
    )
    iams_rev.add_argument("--pre", required=True)
    iams_rev.add_argument("--post", required=True)

    wconf = sub.add_parser(
        "web-conf",
        help="D-P34.13-1 / P34.40: generate the dark conf/ fragments the "
        "sig-web nginx glob-includes — chrome_routes.conf (branded 403/410 + "
        "/task/→404); terms_redirect.conf only with --api-base; "
        "release_headers.conf (P35.13 §6.3) only with "
        "--release-label+--release-pub+--conf-gen all three",
    )
    wconf.add_argument("--out-dir", required=True, help="the staged tree's conf/ dir")
    wconf.add_argument("--api-base", default=None, help="or $SIG_API_BASE_URL")
    wconf.add_argument("--release-label", default=None, help="or $SIG_LATEST_LABEL")
    wconf.add_argument("--release-pub", default=None, help="or $SIG_LATEST_PUB")
    wconf.add_argument("--conf-gen", default=None, help="or $SIG_CONF_GEN")

    rcmp = sub.add_parser(
        "route-compare",
        help="P34.40 dark check: byte-compare every allow-listed route between "
        "two captures (status + body sha256); an unreachable origin is an "
        "error, never a deny. Read-only GETs",
    )
    rcmps = rcmp.add_subparsers(dest="rc_command", required=True)
    rcap = rcmps.add_parser("capture", help="fingerprint an origin → JSON")
    rcap.add_argument("--base", required=True)
    rcap.add_argument("--out", required=True)
    rcap.add_argument("--allowlist", default=None)
    rver = rcmps.add_parser("verify", help="diff two captures (exit 4 on any diff)")
    rver.add_argument("--a", required=True)
    rver.add_argument("--b", required=True)

    rplan.add_argument(
        "--out",
        required=True,
        help="output directory for recovery_plan.json + the live return-pass packet",
    )

    rapply = sub.add_parser(
        "recovery-apply",
        help="P32.22 (SIG-TRUST-008, ADR-141): the bounded recovery apply — "
        "reconciles the dry-run plan against the audit it was built over, "
        "executes ONLY the selected proposed actions under the sig_recovery "
        "role (per-action atomic receipt = exactly-once across restart), "
        "re-verifies bind bytes at the pinned occurrence (never fetches), "
        "records before/after inventories + resource use + a +0 rerun, and "
        "optionally rematerializes in dependency order. --apply is required "
        "to write; without it the command reconciles and reports only",
    )
    rapply.add_argument(
        "--dsn", default=None, help="writable PostgreSQL DSN (else SIG_STAGING_DSN/local)"
    )
    rapply.add_argument("--plan", required=True, help="the recovery_plan.json to apply")
    rapply.add_argument(
        "--audit", required=True, help="the audit_report.json the plan was built over"
    )
    rapply.add_argument(
        "--apply",
        action="store_true",
        help="execute the selected scope (without it the command reconciles and "
        "reports the scope only — zero writes)",
    )
    rapply.add_argument(
        "--execution-id", default=None, help="recorded execution id (required with --apply)"
    )
    rapply.add_argument(
        "--authority",
        default=None,
        help="the operator authorization stamped on receipts + dispositions "
        "(required with --apply — the plan's placeholder never lands)",
    )
    rapply.add_argument(
        "--decided-by", default=None, help="the deciding operator handle (dispositions)"
    )
    rapply.add_argument(
        "--adjudicator", default=None, help="the adjudicator handle (repair asserted_by)"
    )
    rapply.add_argument(
        "--capture-dir",
        default=None,
        help="the OCFL capture root bind actions re-verify against (required "
        "when the selection contains bind_verified_capture actions)",
    )
    rapply.add_argument(
        "--batches", default=None, help="comma list of batch ids selecting the scope"
    )
    rapply.add_argument(
        "--kinds", default=None, help="comma list of action kinds selecting the scope"
    )
    rapply.add_argument("--claims", default=None, help="file of claim ids selecting the scope")
    rapply.add_argument(
        "--max-actions", type=int, default=None, help="abort threshold on selected actions"
    )
    rapply.add_argument(
        "--role",
        default="sig_recovery",
        help="the least-privilege applier role (default sig_recovery; empty to "
        "run under the session login — tests only)",
    )
    rapply.add_argument(
        "--verify-rerun", action="store_true", help="verify a +0 rerun over the receipts"
    )
    rapply.add_argument(
        "--rematerialize",
        action="store_true",
        help="rematerialize the read surface in dependency order after the apply",
    )
    rapply.add_argument(
        "--out", default=None, help="output directory for APPLY_REPORT.json/.md + the live packet"
    )

    rfreeze = sub.add_parser(
        "recovery-freeze",
        help="P32.22 (SIG-TRUST-008, ADR-141): freeze the unpublished "
        "repaired-input snapshot + audit preview — the HUMAN-H4 frame. Re-runs "
        "the audit over the SAME population on the repaired spine and freezes "
        "the result as sig.repaired-snapshot/1 (explicitly provisional; NOT a "
        "release candidate — P32.23a owns that). Never a public pointer",
    )
    rfreeze.add_argument("--dsn", default=None, help="PostgreSQL DSN (read-only session)")
    rfreeze.add_argument(
        "--apply-report", required=True, help="the APPLY_REPORT.json from recovery-apply"
    )
    rfreeze.add_argument("--plan", required=True, help="the recovery_plan.json the apply executed")
    rfreeze.add_argument(
        "--audit", required=True, help="the audit_report.json the plan was built over"
    )
    rfreeze.add_argument(
        "--capture-dir", default=None, help="the OCFL capture root for the post-apply audit"
    )
    rfreeze.add_argument(
        "--seed", default=None, help="the recorded sampling seed (default: the audit's)"
    )
    rfreeze.add_argument(
        "--sample", type=int, default=None, help="sample size (default: the audit's)"
    )
    rfreeze.add_argument("--targeted", default=None, help="file of claim ids (targeted set)")
    rfreeze.add_argument("--adjudications", default=None, help="adjudicator verdicts JSON")
    rfreeze.add_argument("--sqitch-head", default=None, help="recorded schema identity")
    rfreeze.add_argument(
        "--out",
        required=True,
        help="output directory for REPAIRED_SNAPSHOT.json + AUDIT_PREVIEW.md",
    )

    rseed = sub.add_parser(
        "recovery-fixture-seed",
        help="P32.22 (SIG-TRUST-008): seed a REAL deployed spine from the P32.6 "
        "audit fixture (fixture_spine.json + capture_root) with deterministic "
        "uuid5 id mapping — the test/fixture stage for the bounded apply. "
        "Append-only ON CONFLICT DO NOTHING; writes the id map + remapped "
        "targeted/adjudications files",
    )
    rseed.add_argument(
        "--dsn", default=None, help="writable PostgreSQL DSN (a deployed TEST spine)"
    )
    rseed.add_argument(
        "--fixture",
        default="docs/build/reports/p32.6-legacy-evidence",
        help="the fixture packet directory (fixture_spine.json + capture_root)",
    )
    rseed.add_argument(
        "--out", default=None, help="write id_map.json + remapped targeted/adjudications here"
    )

    rcand = sub.add_parser(
        "release-candidate",
        help="P32.23a (SIG-TRUST-010, ADR-142): build the ONE unpublished "
        "release candidate from the frozen repaired-input snapshot. The S3 "
        "human-evaluation spine is deferred (the operator's recorded GATE "
        "DECISIONS decision, commit a33cd6ec — no final decision) — "
        "the candidate runs under the PROVISIONAL ruleset with the deferral "
        "disclosed everywhere, verifies the frozen population frame "
        "fail-closed, rematerializes in dependency order + proves +0, exports "
        "all compartments and stages the release namespace WITHOUT activation "
        "(latest.json stays byte-identical), and emits the manifest + "
        "disclosure + rollback packet + the open live return-pass",
    )
    rcand.add_argument(
        "--dsn", default=None, help="writable PostgreSQL DSN (else SIG_STAGING_DSN/local)"
    )
    rcand.add_argument(
        "--snapshot",
        required=True,
        help="the frozen sig.repaired-snapshot/1 (REPAIRED_SNAPSHOT.json) to pin",
    )
    rcand.add_argument("--plan", default=None, help="the recovery_plan.json the apply executed")
    rcand.add_argument(
        "--audit", default=None, help="the post-apply audit_report.json (recorded input)"
    )
    rcand.add_argument(
        "--apply-report",
        default=None,
        help="the APPLY_REPORT.json (recorded change/suppression counts)",
    )
    rcand.add_argument(
        "--shadow",
        default=None,
        help="a recorded sig.provisional-vs-shadow/1 to pin instead of re-reading "
        "the installed eval-confidence/1 posture",
    )
    rcand.add_argument(
        "--as-of",
        default=None,
        help="the export as-of cut (default: the snapshot watermark date)",
    )
    rcand.add_argument(
        "--registry",
        default=None,
        help="the served release registry dir — its latest.json is read before "
        "and after staging and must stay byte-identical (never written)",
    )
    rcand.add_argument(
        "--role",
        default=None,
        help="the materializer role (default: the session login)",
    )
    rcand.add_argument(
        "--dossier-packet",
        action="append",
        default=[],
        help="a committed sig.dossier-packet/1 to compose into the dossier answers (repeatable)",
    )
    rcand.add_argument(
        "--sqitch-head", default=None, help="recorded schema identity for the run row"
    )
    rcand.add_argument(
        "--out",
        required=True,
        help="the candidate packet directory (export/, release/, manifest, "
        "disclosure, rollback packet, return-pass)",
    )

    jv = sub.add_parser(
        "journey-verify",
        help="P32.24 (SIG-FIND-007, ADR-143): run the public-investigation "
        "acceptance portfolio — verifies the P32.23a candidate packet's "
        "digests/identity/deferral posture (read-only), then runs the three "
        "documented journeys over ONE staged acceptance release it builds + "
        "stages itself (never the published registry): A discover-inspect-"
        "trace across three dossiers, B typed relationship traversal, the "
        "withdrawal barrier, and the no-JS/print/citation walkthroughs. "
        "Offline only; the intake journey is Docker-gated (journey-intake / "
        "tests/db) and marked verified_by_test here. Exit 1 on any material "
        "failure — the report names an owner + landing per failed check",
    )
    jv.add_argument(
        "--candidate",
        default="docs/build/reports/p32.23a-release-candidate",
        help="the committed P32.23a candidate packet directory (default: the landed packet)",
    )
    jv.add_argument(
        "--out",
        required=True,
        help="the acceptance report directory — JOURNEY_PORTFOLIO.json/.md, "
        "the corpus export + staged release + staged registry evidence",
    )
    jv.add_argument(
        "--intake-proof",
        default=None,
        help="a sig.journey-intake-proof/1 (from journey-intake) to fold into "
        "the journey-C checks; absent → they stay honestly verified_by_test",
    )
    jv.add_argument(
        "--renderer",
        default="p32.24",
        help="the recorded renderer revision (default: p32.24)",
    )

    rpub = sub.add_parser(
        "release-publish",
        help="P32.25 (SIG-TRUST-009, ADR-144): publish and verify the "
        "GATE-G3-accepted release with rollback — in the BOUNDED staging "
        "namespace only. Preflight-pins the committed candidate packet to "
        "the signed inputs, activates it atomically in a fresh registry "
        "(validate-first, latest-pointer-last), verifies unauthenticated "
        "reads/citations/withdrawal/disclosure/intake-unavailable over the "
        "staged surface, rehearses prior-release + no-prior-pointer + "
        "failed-deploy rollback in labelled scratch registries, and emits "
        "PUBLISH_PROOF + the prepared-not-executed live return pass. "
        "Offline only — NO production serve, no synthetic submission, no "
        "gate tick. Exit 1 on any failed check",
    )
    rpub.add_argument(
        "--candidate",
        required=True,
        help="the candidate packet directory whose CANDIDATE_MANIFEST.json "
        "carries the release pins — no default (P34.22a): the publish "
        "verifies the candidate named on the command line; the p32.23a "
        "packet is rehearsal evidence of a superseded candidate (B-4), "
        "never a production subject",
    )
    rpub.add_argument(
        "--out",
        required=True,
        help="the report directory — PUBLISH_PROOF.json/.md, staging_registry/, "
        "rehearsal/, ROLLBACK_REHEARSAL, LIVE_RETURN_PASS",
    )
    rpub.add_argument(
        "--prior-export",
        default="docs/build/reports/p32.24-investigation-journey-verification/corpus_export",
        help="the export the rehearsal's stand-in 'prior release' is rebuilt "
        "from (default: the committed P32.24 acceptance-corpus export)",
    )
    rpub.add_argument(
        "--gate-readout",
        default="docs/build/readouts/GATE-G3.md",
        help="the signed gate readout carrying the publish authority",
    )

    rel = sub.add_parser(
        "release",
        help="P35.53 (REL-03a, SIG-REL-004/005, G3 §5.1): the ONE release "
        "pipeline — cut → build → stage → verify → classify → promote → "
        "(rollback|clear-latest|withdraw) → status over the private release "
        "registry (gs://…-sig-release or a local dir). Every verb takes the "
        "registry lock (registry/LOCK, create-if-absent; a stale lock needs "
        "--break-lock <reason>), is resumable, journals one "
        "sig.release-event/1, and WRITES ONLY UNDER --apply — --dry-run is "
        "the default and mutates nothing. Stage uploads "
        "staged/{r,v,s,releases}/<pub>/ with if-generation-match=0 — a name "
        "collision refuses and no staged byte is ever overwritten. The verbs "
        "whose behaviour later rows own (the V1–V14 suite→P35.56/58, the "
        "classifier→P35.60) are declared and journal a refused outcome "
        "naming the owner — never a fake success. P35.54 landed promote; "
        "P35.55 landed rollback/clear-latest/withdraw/import-floor (REL-08) "
        "— every reversal verb needs --reason (and --to/--disposition/--from "
        "as its shape takes) plus a --go/--authority record under "
        "registry/authorities/ for --apply.",
    )
    dlt = sub.add_parser(
        "deletion",
        help="P37.71 (ADR-181/WV-06 + ADR-189/WV-11; SIG-GOV-008): the ONE "
        "operator-only true-deletion mechanism — deletion of named evidence "
        "bytes / restricted objects / derived artifacts plus the sole "
        "SIG-STORE-011 claim purge via sig_purge_claims. Every run verifies a "
        "sig.deletion-order/1 naming the material verbatim + a "
        "sig.operator-authority/1 record (checked, never created — "
        "SIG-SEC-010); it leaves a tombstone (category + date, never "
        "content), an internal audit record, the sig.editorial-decision/1 "
        "entry for the public log, and a receipt. Never pre-authorised, "
        "never agent-initiated — an operator act.",
    )
    dsub = dlt.add_subparsers(dest="deletion_command", required=True)

    def _dlt_common(p: argparse.ArgumentParser) -> None:
        p.add_argument("--order", required=True, help="the sig.deletion-order/1 file")
        p.add_argument(
            "--registry",
            default=None,
            help="the release registry (authorities + deletion records) — "
            "gs://<bucket>[/<prefix>] or a local dir (env SIG_RELEASE_REGISTRY)",
        )
        p.add_argument(
            "--evidence-store",
            default=None,
            help="the evidence object store — gs://… or dir (env SIG_EVIDENCE_STORE)",
        )
        p.add_argument(
            "--restricted-store",
            default=None,
            help="the restricted object store — gs://… or dir (env SIG_RESTRICTED_STORE)",
        )
        p.add_argument(
            "--artifact-store",
            default=None,
            help="the derived-artifact store — gs://… or dir (env SIG_DERIVED_STORE)",
        )

    dplan = dsub.add_parser("plan", help="validate the order + list what it names (read-only)")
    _dlt_common(dplan)
    dexec = dsub.add_parser(
        "execute",
        help="run the governed deletion under --authority (mutating; operator-only)",
    )
    _dlt_common(dexec)
    dexec.add_argument("--authority", required=True, help="the authority record name")
    dexec.add_argument(
        "--dsn",
        default=None,
        help="the claim-spine DSN (env SIG_SPINE_DSN) — required when the order names claims",
    )
    dver = dsub.add_parser(
        "verify", help="post-run probe: every named object must be absent (sig.probe-run/1)"
    )
    _dlt_common(dver)
    dver.add_argument("--dsn", default=None, help="the claim-spine DSN (env SIG_SPINE_DSN)")
    dver.add_argument("--record-out", default=None, help="write the probe record here")

    rsub = rel.add_subparsers(dest="release_command", required=True)

    def _rel_common(p: argparse.ArgumentParser) -> None:
        p.add_argument(
            "--registry",
            default=None,
            help="the release registry — gs://<bucket>[/<prefix>] or a local "
            "dir (env SIG_RELEASE_REGISTRY; never defaulted — the private "
            "release bucket is the production value)",
        )
        p.add_argument(
            "--apply",
            action="store_true",
            help="perform the writes; absent → dry-run plans + reads only",
        )
        p.add_argument(
            "--break-lock",
            default=None,
            metavar="REASON",
            help="clear a stale registry/LOCK — the reason is recorded into the fresh lock record",
        )

    rcut = rsub.add_parser("cut", help="fix T0 under the §3.3 clock guards and journal the cut")
    _rel_common(rcut)
    rcut.add_argument(
        "--as-of",
        default=None,
        help="optional ISO as-of instant (same-day only; earlier ⇒ --replay)",
    )
    rcut.add_argument(
        "--replay",
        default=None,
        metavar="REASON",
        help="a historical snapshot is a labelled replay (Class S)",
    )
    rcut.add_argument(
        "--emergency",
        default=None,
        metavar="REASON",
        help="an AR-3 freeze-window cut needs a recorded reason",
    )
    rcut.add_argument(
        "--window-exception",
        default=None,
        metavar="REF",
        help="ADR-263: a scoped, operator-signed AR-3 window exception, exactly "
        "'ADR-NNN @ YYYY-MM-DDTHH:MMZ' (e.g. 'ADR-263 @ 2026-12-06T23:17Z'); lifts "
        "ONLY the monthly batch window (never the daily 03:00–06:30Z band), is "
        "recorded on the cut event and makes the candidate Class S",
    )
    rcut.add_argument(
        "--skip-host-clock-check",
        action="store_true",
        help="record a declared skip of the §3.3 host-clock check",
    )

    rbld = rsub.add_parser(
        "build", help="wrap sig-exports release build + allocate the label under the lock"
    )
    _rel_common(rbld)
    rbld.add_argument("--export-dir", required=True, help="the fetched export bundle dir")
    rbld.add_argument(
        "--work-dir", required=True, help="the local build dir the release tree lands in"
    )
    rbld.add_argument(
        "--environment", default=None, choices=["production", "staging", "fixture", "replay"]
    )
    rbld.add_argument(
        "--label", default=None, help="a pre-allocated sig-YYYY-MM-DD.N (validated, never trusted)"
    )
    rbld.add_argument("--schema-version", type=int, choices=[1, 2], default=2)
    rbld.add_argument(
        "--renderer-revision", default=None, help="(v1 only) the renderer code revision"
    )
    rbld.add_argument(
        "--boundaries-root",
        default=None,
        help="(v2) the JUR-01 jurisdiction-boundaries content root",
    )
    rbld.add_argument(
        "--previous-release",
        default=None,
        metavar="DIR",
        help="the promoted release's tree (r/ + releases/) the changes index diffs "
        "against — required once any release is promoted (D-P37.65a-34)",
    )
    rbld.add_argument(
        "--previous-export-dir",
        default=None,
        metavar="DIR",
        help="the export the promoted release was built from, for the sources diff; "
        "without it that diff reads not_evaluable",
    )

    plbind = rsub.add_parser(
        "label-bind",
        help="bind an allocated label to an already-built publication id — "
        "the recorded reconciliation form of build's post-build bind "
        "(D-P37.65a-7): fills in a stranded labels.json entry under the "
        "registry lock and journals `label-bound`",
    )
    _rel_common(plbind)
    plbind.add_argument("--label", required=True, help="the allocated sig-YYYY-MM-DD.N")
    plbind.add_argument(
        "--publication",
        required=True,
        help="the p-<sha256> publication id the label binds to",
    )
    plbind.add_argument(
        "--reason",
        default=None,
        metavar="TEXT",
        help="the recorded reconciliation reason — the authorisation ref "
        "(go / gate-decision row) the bind rides",
    )

    psites = rsub.add_parser(
        "sites",
        help="P36.66b (TX-13b b, ADR-161/162, D-J3-6 [B-19] = yes): assemble "
        "the v/<pub>/ + s/<pub>/ site trees under work-dir from the two "
        "export-mode Astro builds (SIG_BASE_PATH=/ and /s/<pub>) — copies "
        "release.json into both roots, emits s/<pub>/page_index.json (the "
        "withdrawal index) + the v/ entity stubs + compat_index.json, and "
        "refuses a snapshot whose same-origin links escape the base",
    )
    _rel_common(psites)
    psites.add_argument("--work-dir", required=True, help="the built release tree dir")
    psites.add_argument(
        "--latest-dist",
        default=None,
        help="the Astro dist of the base-/ export-mode build → v/<pub>/",
    )
    psites.add_argument(
        "--snapshot-dist",
        default=None,
        help="the Astro dist of the SIG_BASE_PATH=/s/<pub> build → s/<pub>/",
    )
    psites.add_argument(
        "--publication",
        default=None,
        help="the p-<sha256> id (default: the tree's lone releases/<pub>/)",
    )

    pstage = rsub.add_parser(
        "stage",
        help="upload staged/{r,v,s,releases}/<pub>/ if-generation-match=0 — "
        "resume-safe, a collision refuses",
    )
    _rel_common(pstage)
    pstage.add_argument("--work-dir", required=True, help="the built release tree dir")
    pstage.add_argument(
        "--publication",
        default=None,
        help="the p-<sha256> id (default: the tree's lone releases/<pub>/)",
    )
    pstage.add_argument(
        "--workers",
        type=int,
        default=None,
        help="the bounded insert pool's width (D-P37.65a-3; default "
        "16: 1 = serial). A worker refusal fails the verb closed with "
        "the lock held — never an ambiguous write",
    )
    pstage.add_argument(
        "--lock-refresh-s",
        type=float,
        default=None,
        metavar="SECONDS",
        help="the stale-generation heartbeat interval (D-P37.65a-3; default "
        "60s, also every 512 objects). The digest is always re-checked at "
        "lock release",
    )

    pver = rsub.add_parser(
        "verify",
        help="P35.56 (REL-04a, SIG-REL-007): the staged==built/integrity leg "
        "plus, under --mode S|P, the G3 §5.5 suite A — V1–V5 + V11–V13 with "
        "a JSON result row per check; any failure or skip blocks promotion "
        "(a Class-S readout may waive a named non-V12 check). No --mode → "
        "the pre-P35.56 bounded scope only.",
    )
    _rel_common(pver)
    pver.add_argument("--work-dir", required=True, help="the built release tree dir")
    pver.add_argument(
        "--publication",
        default=None,
        help="the p-<sha256> id (default: the tree's lone releases/<pub>/)",
    )
    pver.add_argument(
        "--mode",
        default=None,
        choices=["S", "P"],
        help="the §5.5 suite mode — S: the staging origin before promote "
        "(V1–V5 + V11–V13); P: every public origin after promote "
        "(V1 sample 200, V3, V4, V5 sample, V13)",
    )
    pver.add_argument(
        "--origin",
        action="append",
        default=None,
        metavar="URL",
        help="the origin under verification — S: the IAM-only staging "
        "origin; P: repeatable for every public origin. Never defaulted: "
        "a verify leg without an origin records every HTTP check skipped "
        "(which blocks).",
    )
    pver.add_argument(
        "--origin-header",
        action="append",
        default=None,
        metavar="'NAME: value'",
        help="a request header for --origin fetches (the staging identity "
        "token on S-mode legs); repeatable",
    )
    pver.add_argument(
        "--tree",
        action="store_true",
        help="serve the built --work-dir through the §4.2 mapping as the "
        "origin — the fixture/local posture; result rows record "
        "origin_kind=tree, never a staging/public claim",
    )
    pver.add_argument(
        "--results-dir",
        default=None,
        help="where the JSON result rows land (default: <work-dir>.verify-results/)",
    )
    pver.add_argument(
        "--class",
        dest="release_class",
        default=None,
        choices=["class_r", "class_s"],
        help="the promotion class the waiver rule reads (waivers apply only "
        "under class_s; absent → no waiver applies)",
    )
    pver.add_argument(
        "--waiver",
        action="append",
        default=None,
        metavar="'V<N>=<readout-ref>'",
        help="a Class-S waiver naming the check and the readout record it "
        "is backed by; recorded in the result + event; V12 is never waivable",
    )
    pver.add_argument(
        "--repo-root",
        default=None,
        help="the git worktree V2 probes for the pushed/clean facts "
        "(default: probe the repo the command runs in; pass "
        "--no-repo-probe to record the facts unverifiable instead)",
    )
    pver.add_argument(
        "--no-repo-probe",
        action="store_true",
        help="do not touch git for V2 — the pushed/clean facts record as "
        "unverifiable (a skip leg, which blocks)",
    )
    pver.add_argument(
        "--repo-facts",
        default=None,
        metavar='\'{"pushed":true,"clean":true}\'',
        help="inject V2's pushed/clean facts verbatim (fixture runs only — "
        "the injection is recorded in the evidence, never hidden)",
    )
    pver.add_argument(
        "--api-origin",
        default=None,
        metavar="URL",
        help="P35.58 (suite B): the API base URL V7's served-parity legs "
        "probe — S names sig-api-staging, P the live API. Unset → the "
        "served legs record a skip, which blocks.",
    )
    pver.add_argument(
        "--api-header",
        action="append",
        default=None,
        metavar="'NAME: value'",
        help="a request header for --api-origin fetches; repeatable",
    )
    pver.add_argument(
        "--quality-report",
        default=None,
        metavar="PATH",
        help="P35.58 (suite B): the sig.quality-report/1 file V15 gates on "
        "(exports.quality.run_release_gate — hosted, never re-implemented). "
        "Unset → V15 records a skip, which blocks.",
    )
    pver.add_argument(
        "--cadence",
        default=None,
        metavar="PATH",
        help="the cadence.toml P1's declaration leg reads (default: the repo's ops/cadence.toml)",
    )
    pver.add_argument(
        "--isolate-checks",
        action="store_true",
        help="ADR-258 (D-P37.65a-33): run each suite check in its own fresh "
        "interpreter (python -m ops.release_verify_child) so an OS kill at "
        "national scale takes one check, not the suite — a dead check "
        "records an honest fail row; same checks, verdict rule and event. "
        "Off by default; required for a national-scale --mode S run.",
    )

    ppro = rsub.add_parser(
        "promote",
        help="P35.54 (REL-03b, SIG-REL-006): metadata-only promotion — check "
        "the approval, write registry/conf/<gen+1>, roll sig-api then "
        "sig-web by digest (min-instances=1 through the flip), run the "
        "post-promote checks, journal `promoted`. Copies no release bytes.",
    )
    _rel_common(ppro)
    ppro.add_argument("--publication", required=True, help="the p-<sha256> id")
    ppro.add_argument(
        "--approval",
        default=None,
        metavar="NAME",
        help="the approval record object under registry/approvals/ — a "
        "standing go (Class R) or a signed readout naming this pub "
        "(Class S). Required for --apply; the verb checks the record the "
        "operator wrote, it never creates one.",
    )
    ppro.add_argument(
        "--label",
        default=None,
        help="the release's sig-YYYY-MM-DD.N (default: the staged "
        "descriptor/catalog_entry stamp; an arg is validated against it)",
    )
    ppro.add_argument(
        "--class",
        dest="release_class",
        default=None,
        choices=["class_r", "class_s"],
        help="the promotion class (default: the journal's classified "
        "event; fail-closed class_s when the journal is silent)",
    )
    ppro.add_argument(
        "--api-image",
        default=None,
        help="the digest-pinned sig-api image (<repo>/<image>@sha256:<64>)",
    )
    ppro.add_argument(
        "--web-image",
        default=None,
        help="the digest-pinned sig-web image (<repo>/<image>@sha256:<64>)",
    )
    ppro.add_argument(
        "--min-instances",
        type=int,
        default=1,
        help="the sig-web floor through the flip (default 1 — the latest "
        "view never scales to zero)",
    )
    ppro.add_argument("--project", default=None, help="the GCP project (roll legs)")
    ppro.add_argument("--region", default=None, help="the GCP region (roll legs)")
    ppro.add_argument(
        "--execute-rolls",
        action="store_true",
        help="run the gcloud service-update legs for real (the operator's "
        "leg). Absent: the conf generation writes and the roll args are "
        "recorded `prepared` verbatim — the composed stack flips by "
        "recreating the service with the new env.",
    )

    def _rel_roll_args(p: argparse.ArgumentParser) -> None:
        """The api→web NEW-revision roll legs every reversal verb prepares
        (RR-7: never a traffic reversion — an old revision's pinned
        SIG_CONF_GEN would re-serve denied routes)."""
        p.add_argument(
            "--api-image",
            default=None,
            help="the digest-pinned sig-api image (<repo>/<image>@sha256:<64>)",
        )
        p.add_argument(
            "--web-image",
            default=None,
            help="the digest-pinned sig-web image (<repo>/<image>@sha256:<64>)",
        )
        p.add_argument(
            "--min-instances",
            type=int,
            default=1,
            help="the sig-web floor through the flip (default 1)",
        )
        p.add_argument("--project", default=None, help="the GCP project (roll legs)")
        p.add_argument("--region", default=None, help="the GCP region (roll legs)")
        p.add_argument(
            "--execute-rolls",
            action="store_true",
            help="run the gcloud service-update legs for real (the operator's "
            "leg). Absent: the conf generation writes and the roll args are "
            "recorded `prepared` verbatim — the composed stack flips by "
            "recreating the service with the new env.",
        )

    p = rsub.add_parser(
        "classify",
        help="P35.60 (REL-06, SIG-REL-012): the §7.3 classifier — consumes the "
        "emitted V14/V15 result docs + declared release metadata, returns "
        "class_r only when every R condition is proven (fail-closed to "
        "class_s), drafts the agent-labelled readout and fires the "
        "pending-readout notice on the landed alert path under --apply.",
    )
    _rel_common(p)
    p.add_argument("--publication", required=True, help="the p-<sha256> id")
    p.add_argument(
        "--results",
        default=None,
        metavar="PATH",
        help="the verify results — a suite-S/P doc or the verify-results "
        "directory `release verify --mode S --results-dir` wrote (the "
        "classifier's only input; absent → fail-closed class_s)",
    )
    p.add_argument(
        "--go",
        default=None,
        metavar="NAME",
        help="the standing-go record under registry/approvals/ to evaluate "
        "as evidence — a voiding trigger (ratchet regression · Part VIII "
        "screen change · new source) appends its .voided marker under --apply",
    )

    prb = rsub.add_parser(
        "rollback",
        help="P35.55 (REL-08): point latest at an activated release — or an "
        "imported legacy floor — re-apply the CURRENT withdrawal set, write "
        "conf/<gen+1>, roll api→web as NEW revisions. Refuses a target under "
        "a current denying disposition (a rollback never resurrects).",
    )
    _rel_common(prb)
    prb.add_argument(
        "--to",
        required=True,
        help="the rollback target: a p-<sha256> publication id, a known "
        "release label, or an imported legacy-<YYYYMMDD> floor",
    )
    prb.add_argument("--reason", required=True, help="the operator reason the journal records")
    prb.add_argument(
        "--go",
        default=None,
        metavar="NAME",
        help="the operator go / pre-authorisation record under "
        "registry/authorities/ — required for --apply; the verb verifies "
        "it, never creates one (§7.3)",
    )
    _rel_roll_args(prb)

    pcl = rsub.add_parser(
        "clear-latest",
        help="P35.55 (REL-08): the honest no-current-release state — the "
        "latest pointer clears (v/none/ serves a fully-set env pair), the "
        "archive keeps serving every promoted release behind the barrier.",
    )
    _rel_common(pcl)
    pcl.add_argument("--reason", required=True, help="the operator reason the journal records")
    pcl.add_argument(
        "--go",
        default=None,
        metavar="NAME",
        help="the operator go / pre-authorisation record under "
        "registry/authorities/ — required for --apply (§7.3)",
    )
    _rel_roll_args(pcl)

    pwd = rsub.add_parser(
        "withdraw",
        help="P35.55 (REL-08, SIG-OPS-010/SIG-SEC-009): append a "
        "sig.withdrawal-order/1 disposition set, re-apply the barrier over "
        "every staged namespace (deny map + dated tombstones on EVERY "
        "alias), write conf/<gen+1>, roll api→web, purge hooks (dormant), "
        "probe every alias, journal a dated receipt. --purge-versions "
        "(Part VIII takedowns only) deletes the removed objects' "
        "noncurrent bucket versions — never the claim spine.",
    )
    _rel_common(pwd)
    pwd.add_argument(
        "--disposition",
        required=True,
        metavar="FILE",
        help="the sig.withdrawal-order/1 order file — the disposition set to append",
    )
    pwd.add_argument(
        "--authority",
        default=None,
        metavar="NAME",
        help="the takedown authority record under registry/authorities/ — "
        "required for --apply (SIG-SEC-010); the verb verifies it",
    )
    pwd.add_argument(
        "--purge-versions",
        action="store_true",
        help="delete the removed staged objects' NONCURRENT bucket versions "
        "(the legal-takedown lane — live generations stay)",
    )
    _rel_roll_args(pwd)

    pif = rsub.add_parser(
        "import-floor",
        help="P35.55 (REL-08, §8.5): import a pre-registry serving tree "
        "under staged/v/legacy-<YYYYMMDD>/, labelled legacy-<date> (never "
        "a p-<64hex> id). `rollback --to legacy-<date>` serves it.",
    )
    _rel_common(pif)
    pif.add_argument(
        "--from",
        dest="from_dir",
        required=True,
        help="the local serving tree to import as the legacy floor",
    )
    pif.add_argument(
        "--label",
        default=None,
        help="the floor label (default: legacy-<today>) — legacy-<YYYYMMDD>, "
        "never a publication id",
    )
    pif.add_argument(
        "--go",
        default=None,
        metavar="NAME",
        help="the operator go / pre-authorisation record under "
        "registry/authorities/ — required for --apply (§7.3)",
    )

    pco = rsub.add_parser(
        "cutover",
        help="P35.59 (REL-09, OM-20-named): the dark cutover's registry half "
        "— compose genesis conf/0 serving an imported legacy floor "
        "byte-identically (empty promoted set, the floor's own conf/ deny + "
        "selector fragments carried verbatim, no releases/ index), carry "
        "staged/conf/, write registry/serving.json retiring the bucket-root "
        "publish class, and record the sig-web roll intent. "
        "ops/gcp/web-cutover.sh runs the deploy + byte-compare leg.",
    )
    _rel_common(pco)
    pco.add_argument(
        "--label",
        required=True,
        help="the imported floor label — legacy-<YYYYMMDD>, never a publication id",
    )
    pco.add_argument(
        "--go",
        default=None,
        metavar="NAME",
        help="the operator go / pre-authorisation record under "
        "registry/authorities/ — required for --apply (§7.3)",
    )
    pco.add_argument(
        "--web-image",
        default=None,
        help="the digest-pinned sig-web image (<repo>/<image>@sha256:<64>) — "
        "recorded into the roll intent; the deploy is web-cutover.sh's act",
    )
    pco.add_argument(
        "--min-instances",
        type=int,
        default=1,
        help="the sig-web floor through the flip (default 1 — the latest "
        "view never scales to zero)",
    )
    pco.add_argument(
        "--withdrawals",
        default=None,
        metavar="FILE",
        help="an optional sig.withdrawal-registry/* document seeded verbatim "
        "as registry/withdrawals.json (the live disposition set — keeps the "
        "first promotion's re-derived barrier continuous with the carried one)",
    )
    pco.add_argument("--service", default="sig-web", help="the service being rolled")
    pco.add_argument(
        "--release-bucket",
        default=None,
        help="the release-layout bucket the roll mounts at --mount-path "
        "(default: the <project>-sig-release convention the leg passes)",
    )
    pco.add_argument("--mount-path", default="/mnt/rel", help="the release mount")
    pco.add_argument("--project", default=None, help="the GCP project (roll intent)")
    pco.add_argument("--region", default=None, help="the GCP region (roll intent)")

    pstat = rsub.add_parser(
        "status", help="print the candidate's §3.4 state machine from the journal"
    )
    _rel_common(pstat)
    pstat.add_argument(
        "--publication", default=None, help="the p-<sha256> id (default: fold the whole journal)"
    )

    cv = sub.add_parser(
        "composed-verify",
        help="P33.2 (sig.composed-verification/1): drive the composed "
        "Round-10 path over ONE fixture on a real PG spine — capture→claim "
        "(the eight-stage connector pipeline + actual-capture bindings), "
        "temporal/role resolution (pure model vs the SQL twin), eligible "
        "release (materialize→export→build_release→activate with licence "
        "compartments + disposition/licensing exclusions), search/record "
        "(released FTS5 index + serving barrier), and the P32.16→P32.16a "
        "correction chain on a claim THIS release published. Offline only; "
        "needs a writable TEST DSN (sqitch-deployed). Exit 1 on any failed "
        "check — a missing/unusable DSN is a failure, never a silent green",
    )
    cv.add_argument(
        "--dsn",
        default=None,
        help="writable PostgreSQL DSN of the TEST spine (else SIG_STAGING_DSN/local)",
    )
    cv.add_argument(
        "--out",
        required=True,
        help="the report directory — COMPOSED_VERIFICATION.json/.md plus the "
        "export/, release/ and registry/ trees it built",
    )
    cv.add_argument(
        "--renderer",
        default="p33.2",
        help="the recorded renderer revision (default: p33.2)",
    )

    ji = sub.add_parser(
        "journey-intake",
        help="P32.24 (SIG-FIND-007, journey C): execute the durable "
        "receipt→moderation→canonical-correction journey end-to-end on a REAL "
        "PG spine — submit, restart-survival, authorized moderation, the "
        "exactly-once correct apply, publish linkage, and a live "
        "receiver-role canonical-write refusal. Emits "
        "sig.journey-intake-proof/1 JSON",
    )
    ji.add_argument(
        "--dsn",
        default=None,
        help="writable PostgreSQL DSN (else SIG_STAGING_DSN/local) — a TEST spine",
    )
    ji.add_argument(
        "--publication",
        default=None,
        help="the immutable publication id the report cites (required)",
    )
    ji.add_argument(
        "--record",
        default=None,
        help="the cited record_key (default: the acceptance corpus record)",
    )
    ji.add_argument(
        "--key",
        default=None,
        help="deterministic report key (default: a fresh nonce)",
    )
    ji.add_argument(
        "--out",
        default=None,
        help="write the proof JSON here (default: stdout)",
    )

    # P34.43 verbs carry their own parsers in the ops modules — registered
    # here for discoverability; the dispatch in main() passes raw argv through.
    sub.add_parser(
        "exec-host",
        help="P34.43 / SIG-CONF-013 (G2 ACT-13, L3 CP-0): the one-off Cloud "
        "Run execution host for hosted return passes + quality probes — "
        "plan|render|run|verify-describe|smoke (ops/exec_host.toml)",
    )
    sub.add_parser(
        "db-login",
        help="P34.43 / SIG-CONF-013: the least-privilege DB logins "
        "sig_audit (L1) + sig_recovery_login (L2, gated live:P34.46) — "
        "plan|apply|verify over --dsn",
    )
    sub.add_parser(
        "intake-op",
        help="P37.59 / D-P32.16-1 (B-8, OM-20/GATE-G6 §4): the dark "
        "intake-service declaration — plan renders the sig.intake-operation/1 "
        "packet (sig-intake receiver_not_operating; SIG_INTAKE_OPERATIONAL "
        "never set; prepared_not_executed)",
    )
    sub.add_parser(
        "map-acceptance",
        help="P37.63 / K1 MAP-07: the map-acceptance leg declaration — "
        "plan renders the sig.map-acceptance/1 leg set, check verifies the "
        "committed leg machinery, run executes a deterministic leg while "
        "every candidate/live leg queues exit 42 (prepared_not_executed; "
        "publish rides P37.65 Class S)",
    )
    sub.add_parser(
        "capstone-advocate",
        help="P37.68a / K13 CAP-01 split a: the advocate-journeys (A1–A4) "
        "capstone leg declaration — plan renders the "
        "sig.capstone-advocate/1 leg set, check verifies the committed leg "
        "machinery, run executes a deterministic leg (journeys-fixture, "
        "cost-ledger) while every live/operator leg queues exit 42 "
        "(prepared_not_executed; publish rides P37.65 Class S)",
    )
    sub.add_parser(
        "capstone-journalist",
        help="P37.68b / K13 CAP-01 split b: the journalist-journeys (J1–J5) "
        "capstone leg declaration — plan renders the "
        "sig.capstone-journalist/1 leg set, check verifies the committed "
        "leg machinery, run executes a deterministic leg (journeys-fixture, "
        "cost-ledger) while every live/operator leg queues exit 42 "
        "(prepared_not_executed; publish rides P37.65 Class S; J4's "
        "durable half rides ACT-24, J5's diff rides the activated "
        "predecessor)",
    )
    sub.add_parser(
        "capstone-organizer",
        help="P37.68c / K13 CAP-01 split c: the organizer-journeys (O1–O4) "
        "capstone leg declaration — plan renders the "
        "sig.capstone-organizer/1 leg set, check verifies the committed "
        "leg machinery, run executes a deterministic leg (journeys-fixture, "
        "cost-ledger) while every live/operator leg queues exit 42 "
        "(prepared_not_executed; publish rides P37.65 Class S; O3's "
        "attribution leg rides ACT-07, O4's channel is settled per "
        "D-K11-4)",
    )
    sub.add_parser(
        "capstone-consolidated",
        help="P37.68d / K13 CAP-01 split d (the consolidated row): the "
        "U-003.1…11 per-ask checks (SIG-UI-077), the consolidated "
        "13-journey sweep (SIG-UI-078), the ROUTES.csv re-check, budgets "
        "+ axe on the real release, cost read and the consolidated "
        "walkthrough packet — plan renders the sig.capstone-consolidated/1 "
        "leg set, check verifies the committed leg machinery, run executes "
        "a deterministic leg (per-ask-fixture, routes-csv-dist, "
        "budgets-axe-fixture, cost-ledger) while every live/operator leg "
        "queues exit 42 (prepared_not_executed; publish rides P37.65 "
        "Class S)",
    )
    sub.add_parser(
        "transparency-acceptance",
        help="P37.65a / J3 TX-16: the transparency-acceptance leg "
        "declaration — plan renders the sig.transparency-acceptance/1 leg "
        "set, check verifies the committed machinery, run executes a "
        "deterministic leg (scrub-audit, journeys, budgets) while the "
        "release-cut and live-crawl legs queue exit 42 "
        "(prepared_not_executed; the HG-11 readout + promote are "
        "P37.65b's pause)",
    )
    sub.add_parser(
        "at-rest",
        help="P34.49 / ADR-185 (F-406): the Part VIII at-rest audit — "
        "scan|seal-plan|seal-apply over the OCFL capture root "
        "(ops/at_rest_audit.toml); counts only, no byte is deleted",
    )
    sub.add_parser(
        "basemap",
        help="P36.33 / SIG-UI-100 (K1 MAP-02, ADR-229): the basemap pipeline "
        "+ host — check | glyphs | context-build | refresh | host | "
        "kill-switch over ops/basemap.lock.json (sig.basemap-lock/1)",
    )
    return parser


# --- state --------------------------------------------------------------------


def _read_state() -> dict[str, object]:
    if _STATE_FILE.exists():
        try:
            return json.loads(_STATE_FILE.read_text())  # type: ignore[no-any-return]
        except (ValueError, OSError):
            return {}
    return {}


def _write_state(state: dict[str, object]) -> None:
    _STATE_DIR.mkdir(parents=True, exist_ok=True)
    _STATE_FILE.write_text(json.dumps(state, indent=2, sort_keys=True))


# --- helpers ------------------------------------------------------------------


def _compose(*args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    cmd = ["docker", "compose", "-p", _COMPOSE_PROJECT, "-f", str(_COMPOSE_FILE), *args]
    return subprocess.run(cmd, capture_output=True, text=True, check=check, cwd=str(_REPO_ROOT))


def _wait(predicate: object, *, label: str, timeout: float = 90.0) -> bool:
    deadline = time.time() + timeout
    check = predicate  # callable
    while time.time() < deadline:
        if check():  # type: ignore[operator]
            return True
        time.sleep(1.0)
    print(f"  timed out waiting for {label}")
    return False


# --- up -----------------------------------------------------------------------


def _cmd_up(args: argparse.Namespace) -> int:
    dsn = default_dsn()
    print("sig-ops up: composing the SIG runtime (PG spine + API + static)")

    # 1. PG spine + sqitch deploy (containers).
    print("  → docker compose up -d (PG18+PostGIS, sqitch deploy)")
    try:
        _compose("up", "-d", "--wait", "db")
    except subprocess.CalledProcessError as exc:
        print(exc.stderr or exc.stdout)
        print("  docker compose failed to start the DB — is the Docker daemon running?")
        return 1
    if not _wait(lambda: _pg_ready(dsn), label="PostgreSQL"):
        return 1
    # sqitch is a one-shot deploy that exits 0; run it to completion.
    print("  → sqitch deploy db/sqitch.plan")
    deploy = _compose("run", "--rm", "sqitch", check=False)
    if deploy.returncode != 0:
        # sqitch exits non-zero if there is nothing to deploy on some versions; treat
        # "Nothing to deploy" as success but surface any real error.
        combined = (deploy.stdout or "") + (deploy.stderr or "")
        if "Nothing to deploy" not in combined:
            print(combined)
            print("  sqitch deploy failed")
            return 1

    state = _read_state()
    state["dsn"] = dsn

    # 2. API (uvicorn) as a host process over the PG spine.
    api_host, api_port = _api_host_port()
    print(f"  → sig-api serve --dsn <staging> on {api_host}:{api_port}")
    api_log = _STATE_DIR / "api.log"
    _STATE_DIR.mkdir(parents=True, exist_ok=True)
    api_proc = subprocess.Popen(
        ["sig-api", "serve", "--host", api_host, "--port", str(api_port), "--dsn", dsn],
        stdout=api_log.open("w"),
        stderr=subprocess.STDOUT,
        cwd=str(_REPO_ROOT),
        start_new_session=True,
    )
    state["api_pid"] = api_proc.pid
    state["api_url"] = default_api_url()

    # 2b. The AUTHENTICATED curation service (P21.6, ADR-068) as a SEPARATE host
    # process, bound to loopback and gated on SIG_CURATION_ENABLED=1 (RISK-P21-10,
    # Part VIII §0.7). It is never the public read API and never world-reachable.
    cur_host, cur_port = _curation_host_port()
    print(f"  → sig-api serve-curation on {cur_host}:{cur_port} (authenticated, non-public)")
    curation_log = _STATE_DIR / "curation.log"
    curation_env = {**os.environ, "SIG_CURATION_ENABLED": "1"}
    curation_proc = subprocess.Popen(
        ["sig-api", "serve-curation", "--host", cur_host, "--port", str(cur_port)],
        stdout=curation_log.open("w"),
        stderr=subprocess.STDOUT,
        cwd=str(_REPO_ROOT),
        env=curation_env,
        start_new_session=True,
    )
    state["curation_pid"] = curation_proc.pid
    state["curation_url"] = default_curation_url()

    # 3. Static server for web/dist as a host process.
    if not args.no_static:
        static_host, static_port = _static_host_port()
        dist = _REPO_ROOT / "web" / "dist"
        if not dist.exists():
            print(f"  ! web/dist not found ({dist}); run the web build first. Skipping static.")
        else:
            print(f"  → static server for web/dist on {static_host}:{static_port}")
            static_log = _STATE_DIR / "static.log"
            static_proc = subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "http.server",
                    str(static_port),
                    "--bind",
                    static_host,
                    "--directory",
                    str(dist),
                ],
                stdout=static_log.open("w"),
                stderr=subprocess.STDOUT,
                cwd=str(_REPO_ROOT),
                start_new_session=True,
            )
            state["static_pid"] = static_proc.pid
            state["static_url"] = default_static_url()
    _write_state(state)

    ok_api = _wait(lambda: _http_ok(default_api_url() + "/"), label="API", timeout=45)
    ok_curation = _wait(
        lambda: _http_ok(default_curation_url() + "/"), label="curation", timeout=45
    )
    if not ok_curation:
        print("  ! curation service did not become healthy (see .sig/ops/curation.log)")
    ok_static = True
    if not args.no_static and "static_pid" in state:
        ok_static = _wait(lambda: _http_ok(default_static_url()), label="static", timeout=30)

    if args.seed:
        _cmd_seed(argparse.Namespace(jurisdiction=args.jurisdiction, dsn=dsn))

    if ok_api and ok_static and ok_curation:
        print("sig-ops up: OK — run `sig-ops status` to confirm.")
        return 0
    print("sig-ops up: one or more services did not become healthy (see `sig-ops status`).")
    return 1


# --- status -------------------------------------------------------------------


def _cmd_status(_args: argparse.Namespace) -> int:
    state = _read_state()
    dsn = str(state.get("dsn") or default_dsn())
    api_url = str(state.get("api_url") or default_api_url())
    static_url = str(state.get("static_url") or default_static_url())
    curation_url = str(state.get("curation_url") or default_curation_url())

    pg = _pg_ready(dsn)
    api = _http_ok(api_url + "/")
    curation = _http_ok(curation_url + "/")
    # A static file server has no health route; the root listing is the signal.
    static = _http_ok(static_url)

    def mark(ok: bool) -> str:
        return "healthy" if ok else "DOWN"

    print(f"PG        ({dsn}): {mark(pg)}")
    print(f"API       ({api_url}): {mark(api)}")
    # The curation service is reported SEPARATELY: it is a distinct, authenticated,
    # non-public process (P21.6, ADR-068), never folded into the public API line.
    print(f"curation  ({curation_url}): {mark(curation)}  [authenticated, non-public]")
    print(f"static    ({static_url}): {mark(static)}")
    return 0 if (pg and api and static and curation) else 1


# --- down ---------------------------------------------------------------------


def _kill_pid(pid: object) -> None:
    if not isinstance(pid, int):
        return
    try:
        # start_new_session=True => the child leads its own process group.
        os.killpg(os.getpgid(pid), signal.SIGTERM)
    except (ProcessLookupError, PermissionError, OSError):
        try:
            os.kill(pid, signal.SIGTERM)
        except (ProcessLookupError, OSError):
            pass


def _cmd_down(_args: argparse.Namespace) -> int:
    print("sig-ops down: tearing down the SIG runtime")
    state = _read_state()
    for key in ("api_pid", "curation_pid", "static_pid"):
        _kill_pid(state.get(key))
    print("  → docker compose down -v")
    try:
        _compose("down", "-v", check=False)
    except FileNotFoundError:
        print("  docker not found on PATH")
    if _STATE_FILE.exists():
        _STATE_FILE.unlink()
    print("sig-ops down: OK — no SIG containers or host processes remain.")
    return 0


# --- seed ---------------------------------------------------------------------


def _cmd_seed(args: argparse.Namespace) -> int:
    from .seed import seed_jurisdiction, seedable_jurisdictions

    dsn = args.dsn or default_dsn()
    if args.jurisdiction not in seedable_jurisdictions():
        print(
            f"no slice for jurisdiction {args.jurisdiction!r}; seedable: "
            f"{', '.join(seedable_jurisdictions())}"
        )
        return 2
    report = seed_jurisdiction(dsn, jurisdiction=args.jurisdiction)
    print(
        f"seeded jurisdiction {args.jurisdiction!r}: {report['inserted']} claim(s) inserted, "
        f"{report['duplicates']} duplicate(s), {report['entities']} entity(ies)"
    )
    return 0


def _cmd_dossier_packet(args: argparse.Namespace) -> int:
    from .dossier_packet import write

    written = write(Path(args.out))
    for key, path in written.items():
        print(f"  {key}: {path}")
    return 0


def _cmd_dossier_packet_tulsa(args: argparse.Namespace) -> int:
    from .tulsa_dossier_packet import write

    written = write(Path(args.out))
    for key, path in written.items():
        print(f"  {key}: {path}")
    return 0


def _cmd_dossier_packet_san_diego(args: argparse.Namespace) -> int:
    from .san_diego_dossier_packet import write

    written = write(Path(args.out))
    for key, path in written.items():
        print(f"  {key}: {path}")
    return 0


def _cmd_dossier_live_pass(args: argparse.Namespace) -> int:
    from .dossier_live_pass import family, load_pass_packet, preconditions, run_pass

    fam = family(args.family)
    packet = load_pass_packet(fam)
    if args.check:
        go = args.go or (
            Path(args.go_file).read_text(encoding="utf-8").strip() if args.go_file else None
        )
        pre = preconditions(fam, packet, operator_go=go)
        for sid, line in pre["hg03_lines"]["lines"].items():
            print(f"  hg03 {sid}: {line['status']} — {line['note']}")
        for cid, st in pre["part_viii"]["candidates"].items():
            print(f"  part-viii {cid}: {st['status']} ({st['disclosure']})")
        print(f"  operator_go present: {pre['operator_go']['present']}")
        print(f"  ready: {pre['ready']}")
        return 0 if pre["ready"] else 42
    go = args.go or (
        Path(args.go_file).read_text(encoding="utf-8").strip() if args.go_file else None
    )
    record, code = run_pass(
        fam,
        operator_go=go,
        out_dir=Path(args.out) if args.out else None,
        capture_dir=Path(args.capture_dir) if args.capture_dir else None,
    )
    status = record["status"]
    if code != 0:
        print(f"dossier-live-pass {fam.key}: QUEUED — {status}", file=sys.stderr)
        for reason in record["paused_reasons"]:
            print(f"  {reason}", file=sys.stderr)
        print(f"  result: {record['schema']} written", file=sys.stderr)
    else:
        print(f"dossier-live-pass {fam.key}: {status}")
        for t in record["targets"]:
            print(f"  {t['doc_id']}: {t['outcome']}")
    return code


def _cmd_dossier_part_viii_clear(args: argparse.Namespace) -> int:
    from .dossier_live_pass import (
        clear_record,
        family,
        part_viii_state,
        write_clears,
    )

    fam = family(args.family)
    if args.check:
        state = part_viii_state(fam)
        ok = True
        for cid, st in state["candidates"].items():
            good = st["status"] == "clear"
            ok = ok and good
            print(f"  {cid}: preflight {st['status']}{' — OK' if good else ' — not clear'}")
        print(f"  part-viii clear recorded: {ok} ({state['candidates'] and 'disclosed'})")
        return 0 if ok else 2
    paths = write_clears(
        fam,
        out_dir=Path(args.out) if args.out else None,
        screened_on=args.screened_on,
    )
    worst = 0
    for name, out in zip(fam.all_screen_families, paths, strict=True):
        record = clear_record(fam, screened_on=args.screened_on, screen_family_name=name)
        print(f"  {record['schema']}: {out}")
        print(f"  status: {record['status']} — {record['disclosure']}")
        if record["status"] != "clear":
            worst = 3
    return worst


def _cmd_seed_correct(args: argparse.Namespace) -> int:
    import json as _json

    from .seed_correction import apply_packet, correction_packet

    packet = _json.loads(Path(args.packet).read_text()) if args.packet else correction_packet()
    report = apply_packet(args.dsn or default_dsn(), packet, dry_run=args.dry_run)
    print(_json.dumps(report, indent=2, sort_keys=True, default=str))
    errors = [c for c in report["corrections"] if c.get("outcome") == "error"]
    return 1 if errors else 0


# --- OBS.1 helpers (alert ledger + probe log live under .sig/ops/, env-overridable) ---


def _alert_ledger_path() -> Path:
    return Path(os.environ.get("SIG_ALERT_LOG", str(_STATE_DIR / "alerts.jsonl")))


def _probe_log_path() -> Path:
    return Path(os.environ.get("SIG_PROBE_LOG", str(_STATE_DIR / "probes.jsonl")))


def _fire_alert(
    kind: str, severity: str, message: str, *, detail: dict[str, object] | None = None
) -> Alert:
    """Record an alert in the ledger, then notify every env-configured sink (ADR-077)."""
    from .alerts import AlertLedger, fire, notifiers_from_env

    alert = Alert.create(kind, severity, message, detail=detail)
    fire(alert, ledger=AlertLedger(_alert_ledger_path()), notifiers=notifiers_from_env())
    return alert


def _observability_config(config_arg: str | Path | None) -> ObservabilityConfig:
    """Resolve ``ops/config.toml`` → observability config.

    Candidates: explicit arg → ``$SIG_OPS_CONFIG`` → the file next to
    ``docker-compose.yml`` (repo checkout) → ``./ops/config.toml`` under the CWD
    (the image's ``WORKDIR /app`` layout). When no file exists at all the
    documented ``ObservabilityConfig()`` defaults are used (an explicit arg that
    does not exist still raises — fail closed on a typo, not silently default).
    """
    candidates: list[Path] = []
    if config_arg:
        candidates.append(Path(config_arg))
    env_path = os.environ.get("SIG_OPS_CONFIG", "").strip()
    if env_path:
        candidates.append(Path(env_path))
    candidates += [_COMPOSE_FILE.parent / "config.toml", Path.cwd() / "ops" / "config.toml"]
    resolved = next((c for c in candidates if c.is_file()), None)
    if resolved is None:
        return ObservabilityConfig.from_toml(candidates[0]) if config_arg else ObservabilityConfig()
    return ObservabilityConfig.from_toml(resolved)


def _cmd_egress_report(args: argparse.Namespace) -> int:
    from .egress import EgressConfig, build_report, exit_code_for

    config_path = args.config or (_COMPOSE_FILE.parent / "config.toml")
    config = EgressConfig.from_toml(config_path)
    report = build_report(config, args.usage_gb, args.usage_usd)
    print(json.dumps(report.as_json(), indent=2, sort_keys=True))
    if report.gate_pending:
        print(
            "gate pending: HG-07 — no live object-store usage API (no credentials); "
            f"budget threshold {config.monthly_budget_gb} GB and hard ceiling "
            f"${config.hard_ceiling_usd:.0f}/month (SIG-TRANSP-019) documented, "
            "not measured (RISK-P21-09).",
            file=sys.stderr,
        )
    # Wire INFRA.1's alarm to the notifier seam (OBS.1): a warn/alarm threshold
    # breach fires a RECORDED alert. The breach decision stays in ops.egress —
    # this consumes it, it does not re-implement it.
    if args.alert and report.level in ("warn", "alarm"):
        parts = []
        if report.usage_gb is not None:
            parts.append(f"{report.usage_gb} GB of {report.budget_gb} GB")
        if report.usage_usd is not None:
            parts.append(
                f"${report.usage_usd} of the ${report.ceiling_usd:.0f}/month hard "
                "ceiling (SIG-TRANSP-019 — the kill switch is the operator's step)"
            )
        _fire_alert(
            "egress-budget",
            report.level,
            f"egress threshold breached: {'; '.join(parts)} ({report.level})",
            detail=report.as_json(),
        )
    return exit_code_for(report)


def _cmd_swh_save(args: argparse.Namespace) -> int:
    from .swh import build_save_request, default_origin_url, scan_report_clean, submit

    repo_url = args.repo_url or os.environ.get("SIG_REPO_URL") or default_origin_url(_REPO_ROOT)
    if not repo_url:
        print(
            "gate pending: no public repository URL to save (pass --repo-url, set "
            "SIG_REPO_URL, or configure the `origin` remote). Software Heritage save "
            "NOT triggered this run.",
            file=sys.stderr,
        )
        return 4
    token = os.environ.get("SIG_SWH_TOKEN")
    request = build_save_request(repo_url, visit_type=args.visit_type, token=token)
    if not args.now:
        print(json.dumps(request.as_json(), indent=2, sort_keys=True))
        print(
            "(untriggered — re-run with --now --scan-report <sig.history-scan/1 clean> "
            "to submit to Software Heritage; no token is needed for a public repo; "
            "the submission is the operator's explicit verbatim go — P37.55, OM-20)",
            file=sys.stderr,
        )
        return 0
    scan_report = getattr(args, "scan_report", None)
    if not scan_report:
        print(
            "gate pending: --now requires --scan-report naming a sig.history-scan/1 "
            "report (Q-E2-23: scan the public history first, then submit). Wrote nothing.",
            file=sys.stderr,
        )
        return 4
    ok, reason = scan_report_clean(scan_report)
    if not ok:
        print(
            f"gate pending: the history scan does not clear the save — {reason}. Wrote nothing.",
            file=sys.stderr,
        )
        return 4
    result = submit(request)
    print(json.dumps(result, indent=2, sort_keys=True, default=str))
    return 0


def _cmd_degraded(args: argparse.Namespace) -> int:
    from .degraded import DegradedBuildError, build_static_site

    print("sig-ops degraded: building the fully static site (NO API; last-export banner)")
    try:
        dist = build_static_site(
            repo_root=_REPO_ROOT,
            data_source=args.data_source,
            export_dir=args.export_dir,
        )
    except DegradedBuildError as exc:
        print(str(exc), file=sys.stderr)
        print("sig-ops degraded: FAILED — the site could not be rebuilt.", file=sys.stderr)
        return 1
    print(f"sig-ops degraded: OK — static site at {dist} (cost = $0 beyond the static host).")
    return 0


def _cmd_deploy(args: argparse.Namespace) -> int:
    from .deploy import adc_present, plan_for

    if getattr(args, "prepare_only", False):
        return _cmd_deploy_prepare(args)

    plan = plan_for(args.target)
    # In this isolated context there are no Application Default Credentials, so the
    # command runs in plan mode regardless: it prints the plan and exits 0 without
    # opening the network. The real push/sync is gate-pending (HG-12 / D-ACCT.1-1).
    forced = args.dry_run or not adc_present()
    plan = plan.__class__(
        target=plan.target,
        project=plan.project,
        region=plan.region,
        steps=plan.steps,
        dry_run=forced,
        adc_present=plan.adc_present,
    )
    for line in plan.as_lines():
        print(line)
    if forced and not plan.adc_present:
        print(
            "gate pending: HG-12 / D-ACCT.1-1 — no Application Default Credentials; "
            "plan printed, nothing pushed. Export ADC + SIG_GCP_PROJECT and re-run "
            "without --dry-run to apply.",
            file=sys.stderr,
        )
    elif forced:
        print(
            "dry-run: plan printed, nothing pushed. Re-run without --dry-run to apply "
            "(the real push/sync is the operator-gated RETURN PASS action, D-DEPLOY.1-1).",
            file=sys.stderr,
        )
    return 0


def _cmd_deploy_prepare(args: argparse.Namespace) -> int:
    """Build + partition + prove-clean the public surface locally (P27.8; network-free)."""
    from pathlib import Path

    from .publish import PublishError, run_public_prepare

    export_dir = Path(args.export_dir).resolve() if args.export_dir else None
    print("sig-ops deploy --prepare-only: building the public surface from the real export")
    try:
        result = run_public_prepare(repo_root=_REPO_ROOT, export_dir=export_dir)
    except PublishError as exc:
        print(str(exc), file=sys.stderr)
        print(
            "sig-ops deploy --prepare-only: FAILED — the public surface was NOT produced "
            "(no fixtures fall-back, no restricted byte published).",
            file=sys.stderr,
        )
        return 1
    for line in result.as_lines():
        print(f"  {line}")
    print(
        "  built-from watermark: "
        + json.dumps(result.partition.watermark, sort_keys=True, default=str)
    )
    print(
        "sig-ops deploy --prepare-only: OK — web/dist + exports/out/public ready; publish "
        "them with `sig-ops publish-web` (P34.10 — the one repository-owned publish "
        "path; hand-typed bucket syncs are forbidden, SIG-OPS-004)."
    )
    return 0


def _cmd_publish_web(args: argparse.Namespace) -> int:
    """The one allow-listed publish path (P34.10; SIG-OPS-003/004)."""
    from .gcs import GcsBucket, GcsError
    from .observe import ProbeResult
    from .publish import PublishError, run_public_prepare, run_publish_web
    from .scheduled import load_cadence, probe_hosted, resolve_targets

    dist = Path(args.dist).resolve() if args.dist else _REPO_ROOT / "web" / "dist"
    public_tree: Path | None = None
    data_release: str | None = None
    if args.export_dir:
        # The full prepare leg: export-mode build + partition + clean proof —
        # the publish then rides on the tree this command itself produced.
        try:
            prepare = run_public_prepare(
                repo_root=_REPO_ROOT, export_dir=Path(args.export_dir).resolve()
            )
        except PublishError as exc:
            print(str(exc), file=sys.stderr)
            return 1
        for line in prepare.as_lines():
            print(f"  {line}")
        dist = prepare.dist
        public_tree = prepare.partition.public_root
        # the export's own release id rides the site release record — the
        # provenance link from a published page back to the data build.
        data_release = prepare.partition.watermark.get("release_id")
    if args.public_tree:
        public_tree = Path(args.public_tree).resolve()

    project = os.environ.get("SIG_GCP_PROJECT", "").strip()
    bucket_name = (
        args.bucket
        or os.environ.get("SIG_WEB_BUCKET", "").strip()
        or (f"{project}-sig-web" if project else "")
    )
    public_bucket_name = (
        args.public_bucket
        or os.environ.get("SIG_PUBLIC_BUCKET", "").strip()
        or (f"{project}-sig-public" if project else "")
    )
    bucket = GcsBucket(bucket_name) if bucket_name else None
    public_bucket = GcsBucket(public_bucket_name) if public_bucket_name else None
    if args.apply and bucket is None:
        print(
            "publish-web --apply: no destination bucket — set --bucket, "
            "SIG_WEB_BUCKET or SIG_GCP_PROJECT (nothing was synced)",
            file=sys.stderr,
        )
        return 2
    if args.apply and public_tree is not None and public_bucket is None:
        print(
            "publish-web --apply: --public-tree needs a compartment bucket — set "
            "--public-bucket, SIG_PUBLIC_BUCKET or SIG_GCP_PROJECT",
            file=sys.stderr,
        )
        return 2

    # P35.5 / SIG-TRANSP-019: the zero-egress mirror leg — a mirrors.toml
    # object-store row pushed under content-hash keys after the syncs + probes.
    mirror_leg = None
    if args.mirror:
        from .egress import EgressConfig
        from .mirror_push import DEFAULT_MIRRORS_PATH, MirrorPushLeg, http_get

        if public_tree is None:
            print(
                "publish-web --mirror needs the public export tree — pass "
                "--export-dir (runs the prepare) or --public-tree",
                file=sys.stderr,
            )
            return 2
        mirrors_path = (
            Path(args.mirrors).resolve()
            if args.mirrors
            else Path(os.environ.get("SIG_OPS_MIRRORS", str(_REPO_ROOT / DEFAULT_MIRRORS_PATH)))
        )
        mirror_leg = MirrorPushLeg(
            mirrors_path=mirrors_path,
            name=args.mirror,
            export_dir=public_tree,
            fetch=http_get if args.apply else None,
            egress_config=EgressConfig.from_toml(_COMPOSE_FILE.parent / "config.toml"),
        )

    def absent_verify() -> list[ProbeResult]:
        # the post-sync proof (SIG-OPS-003): cadence http-absent targets
        cadence = load_cadence(args.cadence)
        specs = {s.name: s for s in cadence.probe_targets}
        resolved, skipped = resolve_targets(cadence)
        targets = [
            (name, specs[name].kind, url)
            for name, url in resolved
            if specs[name].kind == "http-absent"
        ]
        for name in skipped:
            if specs.get(name) is not None and specs[name].kind == "http-absent":
                print(
                    f"  ! absent-probe target {name!r} skipped — URL not resolvable "
                    "(that origin's absence goes unproven this run)",
                    file=sys.stderr,
                )
        return probe_hosted(targets)

    try:
        result = run_publish_web(
            dist=dist,
            apply=args.apply,
            bucket=bucket,
            allowlist_path=args.allowlist,
            release_tree=Path(args.release_tree).resolve() if args.release_tree else None,
            export_tree=public_tree,
            export_bucket=public_bucket,
            release_id=args.release_id,
            data_release=data_release,
            absent_verify=absent_verify if args.apply else None,
            mirror=mirror_leg,
            release_registry=args.release_registry
            or os.environ.get("SIG_RELEASE_REGISTRY", "").strip()
            or None,
        )
    except PublishError as exc:
        print(str(exc), file=sys.stderr)
        print("sig-ops publish-web: REFUSED — nothing was published.", file=sys.stderr)
        return 3
    except GcsError as exc:
        print(f"sig-ops publish-web: bucket operation failed: {exc}", file=sys.stderr)
        return 7
    for line in result.as_lines():
        print(line)
    if not args.apply:
        print(
            "dry-run: assertions green, release record written, sync plan above; "
            "re-run with --apply to sync + probe (the first --apply is P34.17's "
            "gated leg).",
            file=sys.stderr,
        )
    return 0


def _cmd_mirror_push(args: argparse.Namespace) -> int:
    """P35.5 / SIG-TRANSP-019: the standalone mirror leg — push a built export
    tree to a named object-store row of ops/mirrors.toml."""
    from .egress import EgressConfig
    from .mirror_push import DEFAULT_MIRRORS_PATH, MirrorPushLeg, MirrorRefusal, http_get

    mirrors_path = (
        Path(args.mirrors).resolve()
        if args.mirrors
        else Path(os.environ.get("SIG_OPS_MIRRORS", str(_REPO_ROOT / DEFAULT_MIRRORS_PATH)))
    )
    config_path = (
        Path(args.config).resolve() if args.config else _COMPOSE_FILE.parent / "config.toml"
    )
    leg = MirrorPushLeg(
        mirrors_path=mirrors_path,
        name=args.name,
        export_dir=Path(args.export_dir).resolve(),
        fetch=None if args.no_probe or not args.apply else http_get,
        egress_config=EgressConfig.from_toml(config_path) if config_path.is_file() else None,
        usage_gb=args.usage_gb,
        usage_usd=args.usage_usd,
        release_dir=Path(args.release_dir).resolve() if args.release_dir else None,
    )
    try:
        if not args.apply:
            for line in leg.preflight():
                print(f"  {line}")
            print(
                "sig-ops mirror-push: DRY-RUN — preflight green; re-run with "
                "--apply to probe the origin + push under content-hash keys."
            )
            return 0
        outcome = leg.push()
    except MirrorRefusal as exc:
        print(str(exc), file=sys.stderr)
        print("sig-ops mirror-push: REFUSED — nothing was pushed.", file=sys.stderr)
        return 3
    except Exception as exc:  # noqa: BLE001 — store client errors (missing creds, 5xx)
        print(f"sig-ops mirror-push: store operation failed: {exc}", file=sys.stderr)
        return 7
    for line in outcome.as_lines():
        print(line)
    if outcome.non_listable is None:
        print(
            "  note: the non-listable probe did not run (--no-probe or no URL) — "
            "the mirror's listability is unverified this run.",
            file=sys.stderr,
        )
    return 0


def _cmd_republish_probe(args: argparse.Namespace) -> int:
    """P34.21b: emit the sig.probe-run/1 pre-republish probe record."""
    from .republish_probe import (
        DEFAULT_HANDLE_LIST,
        read_release_record,
        run_republish_probe,
    )

    dist = Path(args.dist).resolve() if args.dist else None
    handle_list = Path(args.handle_list).resolve() if args.handle_list else DEFAULT_HANDLE_LIST
    record = run_republish_probe(
        cadence_path=args.cadence,
        handle_list=handle_list,
        export_dirs=[Path(d).resolve() for d in args.export_dir],
        tiles_dirs=[Path(d).resolve() for d in args.tiles_dir],
        build_dirs=[Path(d).resolve() for d in args.build_dir],
        bucket_listing=Path(args.bucket_listing).resolve() if args.bucket_listing else None,
        tile_urls=list(args.tile_url),
        public_dir=Path(args.public_dir).resolve() if args.public_dir else None,
        release=read_release_record(dist),
    )
    text = json.dumps(record, indent=2, sort_keys=True)
    if args.out:
        Path(args.out).write_text(text + "\n", encoding="utf-8")
        print(f"sig-ops republish-probe: record -> {args.out}")
    else:
        print(text)
    print(
        f"sig-ops republish-probe: overall={record['overall']} "
        f"generated_at={record['generated_at']} — a republish leg needs this "
        "record no older than 24h (P34.21b L2).",
        file=sys.stderr,
    )
    return 0 if record["overall"] != "fail" else 1


def _cmd_post_cutover_probe(args: argparse.Namespace) -> int:
    """P35.67: emit the sig.probe-run/1 post-cutover probe record."""
    from .post_cutover_probe import (
        DEFAULT_CERT,
        DEFAULT_DOMAIN,
        EXPECTED_APEX_IP,
        CaptureRunner,
        LiveRunner,
        ProbeRunner,
        run_probe,
    )

    runner: ProbeRunner
    if args.from_capture:
        runner = CaptureRunner(Path(args.from_capture).resolve())
    else:
        runner = LiveRunner(capture_dir=Path(args.capture).resolve() if args.capture else None)
    record = run_probe(
        leg=args.leg,
        domain=args.domain or os.environ.get("SIG_WEB_DOMAIN", DEFAULT_DOMAIN),
        expected_ip=args.expected_ip or os.environ.get("SIG_WEB_EXPECTED_IP", EXPECTED_APEX_IP),
        cert=args.cert or os.environ.get("SIG_LB_CERT", DEFAULT_CERT),
        project=args.project or os.environ.get("SIG_GCP_PROJECT") or None,
        runner=runner,
        max_routes=args.max_routes,
    )
    text = json.dumps(record, indent=2, sort_keys=True)
    if args.out:
        Path(args.out).write_text(text + "\n", encoding="utf-8")
        print(f"sig-ops post-cutover-probe: record -> {args.out}")
    else:
        print(text)
    print(
        f"sig-ops post-cutover-probe: leg={record['leg']} "
        f"overall={record['overall']} cutover={record['cutover_detected']} "
        f"generated_at={record['generated_at']}",
        file=sys.stderr,
    )
    return 0 if record["overall"] != "fail" else 1


def _cmd_conf_gen_probe(args: argparse.Namespace) -> int:
    """P35.55 (REL-08): emit the sig.probe-run/1 conf-gen regression record."""
    from . import probe_run
    from . import release_pipeline as rp
    from .release_reversal import conf_gen_probe

    registry = args.registry or os.environ.get("SIG_RELEASE_REGISTRY", "")
    if not registry:
        record = probe_run.build_record(
            "conf-gen-regression",
            {
                "conf-gen:no-registry": probe_run.CheckResult(
                    "skipped",
                    {
                        "reason": "--registry/SIG_RELEASE_REGISTRY unset — the "
                        "recorded generation is unknown; nothing evaluated"
                    },
                )
            },
            subject={"origins": list(args.origin or [])},
        )
        return _emit_probe_record(record, args.record_out, "conf-gen-probe")
    store = rp.open_store(registry)
    record = conf_gen_probe(store, origins=args.origin or [])
    return _emit_probe_record(record, args.record_out, "conf-gen-probe")


# --- P35.3 (G10): sentinel scan / claim-marker scan / probe sweep / registry ---


def _emit_probe_record(record: dict, record_out: str | None, label: str) -> int:
    """Write/print the sig.probe-run/1 record + its sha256 output digest."""
    from .probe_run import write_record

    if record_out:
        digest = write_record(record, Path(record_out).resolve())
        print(f"sig-ops {label}: record -> {record_out} sha256:{digest}")
    else:
        print(json.dumps(record, indent=2, sort_keys=True))
    print(
        f"sig-ops {label}: overall={record['overall']} "
        f"generated_at={record['generated_at']} probe={record.get('probe')}",
        file=sys.stderr,
    )
    return 0 if record["overall"] != "fail" else 1


def _scan_roots(args: argparse.Namespace) -> list[Path]:
    roots = [Path(d).resolve() for d in (*args.scan, *args.rc, *args.api_sample)]
    if not roots:
        default = Path("web/dist")
        if default.is_dir():
            roots = [default.resolve()]
    return roots


def _scan_subject(roots: list[Path], cfg_path: Path) -> dict:
    """Repo-relative subject paths — a committed record never embeds the
    machine-local checkout path (it must be reproducible off any checkout)."""

    def rel(p: Path) -> str:
        try:
            return str(p.relative_to(_REPO_ROOT))
        except ValueError:
            return str(p)

    return {"scan_roots": [rel(r) for r in roots], "config": rel(cfg_path)}


def _cmd_sentinel_scan(args: argparse.Namespace) -> int:
    """P35.3: the fixture-sentinel scan — emits the fixture-sentinel record."""
    from .truth_scan import SENTINELS_PATH, _iter_files, load_sentinels, sentinel_record

    cfg_path = Path(args.config).resolve() if args.config else SENTINELS_PATH
    cfg, errors = load_sentinels(cfg_path)
    roots = _scan_roots(args)
    files = _iter_files(roots, _REPO_ROOT)
    record = sentinel_record(cfg, errors, files, _REPO_ROOT, subject=_scan_subject(roots, cfg_path))
    return _emit_probe_record(record, args.record_out, "sentinel-scan")


def _cmd_claim_marker_scan(args: argparse.Namespace) -> int:
    """P35.3: the claim-marker check — emits the claim-markers record."""
    from .truth_scan import SENTINELS_PATH, _iter_files, claim_marker_record, load_sentinels

    cfg_path = Path(args.config).resolve() if args.config else SENTINELS_PATH
    cfg, errors = load_sentinels(cfg_path)
    roots = _scan_roots(args)
    files = _iter_files(roots, _REPO_ROOT)
    record = claim_marker_record(
        cfg, errors, files, _REPO_ROOT, subject=_scan_subject(roots, cfg_path)
    )
    return _emit_probe_record(record, args.record_out, "claim-marker-scan")


def _cmd_probe_sweep(args: argparse.Namespace) -> int:
    """P35.3: run one registered probe — emits its probe-run/1 record."""
    from .truth_scan import sweep_record

    record = sweep_record(
        args.only,
        public_dir=Path(args.public_dir).resolve() if args.public_dir else None,
        api_sample=Path(args.api_sample).resolve() if args.api_sample else None,
        release_dir=Path(args.release_dir).resolve() if args.release_dir else None,
    )
    return _emit_probe_record(record, args.record_out, f"probe-sweep {args.only}")


def _cmd_probe_registry(args: argparse.Namespace) -> int:
    """P35.3: validate + dry-run-resolve the committed probe registry."""
    from .probe_registry import describe, registry_report

    report = registry_report(_REPO_ROOT)
    if args.as_json:
        print(json.dumps(report, indent=2, sort_keys=True))
    elif args.action == "list":
        for p in report["probes"]:
            print(describe(p))
    if report["errors"]:
        for e in report["errors"]:
            print(f"sig-ops probe-registry: {e}", file=sys.stderr)
        return 1
    if args.action == "check":
        print(
            f"sig-ops probe-registry: OK — {report['probe_count']} probes, "
            "every via surface resolved (dry-run)"
        )
    return 0


def _cmd_backup_drill(args: argparse.Namespace) -> int:
    from .backup import DrillError, restore_drill

    dsn = args.dsn or default_dsn()
    admin_dsn = dsn  # connect to the source DB to (re)create the fresh target DB
    print(f"sig-ops backup-drill: pg_dump {dsn} → restore into fresh {args.target_db!r}")
    try:
        report = restore_drill(source_dsn=dsn, admin_dsn=admin_dsn, target_dbname=args.target_db)
    except DrillError as exc:
        print(f"sig-ops backup-drill: FAILED — {exc}", file=sys.stderr)
        return 1
    print(json.dumps(report.as_json(), indent=2, sort_keys=True))
    if not report.reproduced:
        print(
            "sig-ops backup-drill: FAILED — the restored graph did not reproduce.",
            file=sys.stderr,
        )
        return 1
    print("sig-ops backup-drill: OK — the restored graph reproduces the source cardinality.")
    return 0


def _cmd_cloudsql_drill(args: argparse.Namespace) -> int:
    """P34.6: run the at-T parity comparison and emit the drill record."""
    import os
    from datetime import UTC, datetime

    from .cloudsql_drill import DrillNameError, assert_drill_name, drill_parity

    try:
        clone_instance = assert_drill_name(args.clone_instance)
    except DrillNameError as exc:
        print(f"sig-ops cloudsql-drill: REFUSED — {exc}", file=sys.stderr)
        return 42
    source_dsn = os.environ.get("SIG_DRILL_DSN_SOURCE", "").strip()
    clone_dsn = os.environ.get("SIG_DRILL_DSN_CLONE", "").strip()
    if not source_dsn or not clone_dsn:
        print(
            "sig-ops cloudsql-drill: SIG_DRILL_DSN_SOURCE and SIG_DRILL_DSN_CLONE "
            "must be set (env only — a DSN on argv leaks into the process list).",
            file=sys.stderr,
        )
        return 2
    try:
        at = datetime.fromisoformat(args.at.replace("Z", "+00:00"))
        started = (
            datetime.fromisoformat(args.clone_started_at.replace("Z", "+00:00"))
            if args.clone_started_at
            else None
        )
    except ValueError as exc:
        print(f"sig-ops cloudsql-drill: bad timestamp — {exc}", file=sys.stderr)
        return 2
    record = drill_parity(
        source_dsn=source_dsn,
        clone_dsn=clone_dsn,
        at=at,
        clone_instance=clone_instance,
        clone_started_at=started,
        verified_at=datetime.now(UTC),
    )
    payload = record.as_json()
    text = json.dumps(payload, indent=2, sort_keys=True)
    print(text)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as fh:
            fh.write(text + "\n")
        print(f"sig-ops cloudsql-drill: record -> {args.out}")
    if not record.reproduced:
        print(
            "sig-ops cloudsql-drill: FAILED — the clone does not reproduce the "
            "source at T (see the per-table rows / watermark / sqitch fields).",
            file=sys.stderr,
        )
        return 1
    print("sig-ops cloudsql-drill: OK — exact append-only parity at the restore point.")
    return 0


def _cmd_sqitch_rehearsal(args: argparse.Namespace) -> int:
    """P34.24b: the clone-rehearsal reads + record assembly."""
    import os

    from .cloudsql_drill import DrillNameError
    from .sqitch_rehearsal import (
        DEFAULT_SAMPLE_INTERVAL_S,
        assert_rehearsal_target,
        build_record,
        parse_deploy_log,
        plan_line_hashes,
        sample_loop,
        snapshot,
    )

    def _emit(payload: dict) -> int:
        text = json.dumps(payload, indent=2, sort_keys=True)
        print(text)
        if args.out:
            with open(args.out, "w", encoding="utf-8") as fh:
                fh.write(text + "\n")
            print(f"sig-ops sqitch-rehearsal: -> {args.out}", file=sys.stderr)
        return 0

    if args.action in {"snapshot", "sample"}:
        try:
            instance = assert_rehearsal_target(args.instance or "")
        except DrillNameError as exc:
            print(f"sig-ops sqitch-rehearsal: REFUSED — {exc}", file=sys.stderr)
            return 42
        dsn = os.environ.get("SIG_REHEARSAL_DSN", "").strip()
        if not dsn:
            print(
                "sig-ops sqitch-rehearsal: SIG_REHEARSAL_DSN must be set "
                "(env only — a DSN on argv leaks into the process list).",
                file=sys.stderr,
            )
            return 2
        if args.action == "snapshot":
            from .sqitch_rehearsal import _connect

            with _connect(dsn) as conn:
                snap = snapshot(conn)
            snap["instance"] = instance
            return _emit(snap)
        if not args.out or not args.stop_file:
            print(
                "sig-ops sqitch-rehearsal: sample needs --out and --stop-file",
                file=sys.stderr,
            )
            return 2
        n = sample_loop(
            dsn,
            args.out,
            args.stop_file,
            interval_s=(args.interval_ms or 250) / 1000.0
            if args.interval_ms
            else DEFAULT_SAMPLE_INTERVAL_S,
            deadline_s=args.deadline_s or 4 * 3600,
        )
        print(
            f"sig-ops sqitch-rehearsal: {n} samples -> {args.out}",
            file=sys.stderr,
        )
        return 0

    if args.action == "record":
        needed = ("meta", "pre", "post", "samples", "deploy_log")
        missing = [n for n in needed if getattr(args, n.replace("-", "_")) is None]
        if missing or not args.out:
            print(
                f"sig-ops sqitch-rehearsal: record needs --meta --pre --post "
                f"--samples --deploy-log --out (missing: {missing or ['--out']})",
                file=sys.stderr,
            )
            return 2

        def _load_json(p: str) -> Any:
            with open(p, encoding="utf-8") as fh:
                return json.load(fh)

        def _load_jsonl(p: str) -> list[Any]:
            with open(p, encoding="utf-8") as fh:
                return [json.loads(line) for line in fh if line.strip()]

        with open(args.deploy_log, encoding="utf-8") as fh:
            deploy_log = parse_deploy_log(fh)
        meta = _load_json(args.meta)
        deploy = {**(meta.pop("deploy", {}) or {}), **deploy_log}
        verify = _load_json(args.verify) if args.verify else None
        source = _load_json(args.source) if args.source else None
        record = build_record(
            meta=meta,
            pre=_load_json(args.pre),
            post=_load_json(args.post),
            samples=_load_jsonl(args.samples),
            deploy=deploy,
            verify=verify,
            source=source,
            sample_interval_s=float(meta.get("sample_interval_s") or 0.25),
        )
        return _emit(record)

    # plan-hashes — the C-10 evidence pair (working tree vs base)
    if not args.plan:
        print(
            "sig-ops sqitch-rehearsal: plan-hashes needs --plan <path>",
            file=sys.stderr,
        )
        return 2
    with open(args.plan, encoding="utf-8") as fh:
        hashes = plan_line_hashes(fh.read())
    if args.base_plan:
        with open(args.base_plan, encoding="utf-8") as fh:
            base = plan_line_hashes(fh.read())
        hashes["plan_l44_52_base_sha256"] = base["plan_l44_52_sha256"]
        hashes["plan_l44_52_byte_identical"] = (
            base["plan_l44_52_sha256"] == hashes["plan_l44_52_sha256"]
        )
        hashes["plan_base_sha256"] = base["plan_sha256"]
    return _emit(hashes)


def _cmd_disposition(args: argparse.Namespace) -> int:
    """P34.26: the ADR-124 allow verb (record) + the flagged-org census."""
    import os

    from psycopg import sql

    from . import dispositions as disp

    def _dsn() -> str | None:
        value = os.environ.get(args.dsn_env, "").strip()
        if not value:
            print(
                f"sig-ops disposition: {args.dsn_env} must be set "
                "(env only — a DSN on argv leaks into the process list).",
                file=sys.stderr,
            )
            return None
        return value

    def _emit(payload: dict) -> int:
        text = json.dumps(payload, indent=2, sort_keys=True)
        print(text)
        if args.out:
            with open(args.out, "w", encoding="utf-8") as fh:
                fh.write(text + "\n")
            print(f"sig-ops disposition: -> {args.out}", file=sys.stderr)
        return 0

    if args.action == "record":
        if not args.allow:
            print(
                "sig-ops disposition record: --allow is required "
                "(only 'allow' is supported; the flag keeps intent explicit).",
                file=sys.stderr,
            )
            return 2
        if not args.from_list:
            print(
                "sig-ops disposition record: --from <sig.disposition-list/1> is required.",
                file=sys.stderr,
            )
            return 2
        try:
            disp.validate_actor_fields(
                authority=args.authority or "", decided_by=args.decided_by or ""
            )
        except disp.DispositionListError as exc:
            print(f"sig-ops disposition record: REFUSED — {exc}", file=sys.stderr)
            return 2
        try:
            lst = disp.load_disposition_list_file(args.from_list)
        except (OSError, json.JSONDecodeError, disp.DispositionListError) as exc:
            print(f"sig-ops disposition record: bad --from file — {exc}", file=sys.stderr)
            return 2
        dsn = _dsn()
        if dsn is None:
            return 2
        mode = "apply" if args.apply else "dry-run"
        # Verify on the live spine first (reads only) — the plan is printed
        # before any write so a refusal is always visible with its reason.
        with disp._connect(dsn) as conn:
            row = conn.execute(disp.REGISTRY_PRESENT_SQL).fetchone()
            if row is None or not row[0]:
                print(
                    "sig-ops disposition record: REFUSED — "
                    "publication_disposition is not deployed on this spine "
                    "(the ADR-124 registry lands with the Round-10 schema).",
                    file=sys.stderr,
                )
                return 2
            verdicts = disp.plan_allows(conn, lst.entries)
            if args.apply:
                # One transaction: every verified allow lands or none does.
                try:
                    with conn.transaction():
                        applied = disp.apply_allows(
                            conn,
                            verdicts,
                            authority=str(args.authority),
                            decided_by=str(args.decided_by),
                        )
                except Exception as exc:
                    print(
                        f"sig-ops disposition record: apply failed — {exc}",
                        file=sys.stderr,
                    )
                    return 1
                verdicts = applied
        return _emit(
            disp.build_plan(
                lst,
                verdicts,
                mode=mode,
                authority=str(args.authority),
                decided_by=str(args.decided_by),
            )
        )

    if args.action == "census":
        if not args.out_dir:
            print(
                "sig-ops disposition census: --out-dir <dir> is required.",
                file=sys.stderr,
            )
            return 2
        dsn = _dsn()
        if dsn is None:
            return 2
        with disp._connect_readonly(dsn) as conn:
            if args.role:
                # Least privilege: the hosted leg reads as the SELECT-only
                # public role; SET ROLE is pinned for the session.
                conn.execute(sql.SQL("SET ROLE {}").format(sql.Identifier(args.role)))
            result = disp.run_census(conn)
        paths = disp.write_census(result, args.out_dir, spine_name=str(args.spine))
        for name, path in paths.items():
            print(f"sig-ops disposition census: {name} -> {path}", file=sys.stderr)
        return _emit(
            disp.census_record(
                result,
                spine_name=str(args.spine),
                generated_at="(see CENSUS.md / census.json)",
            )
        )

    return 2


def _cmd_keepalive_check(args: argparse.Namespace) -> int:
    from .alerts import alert_exit_code
    from .observe import verify_keepalive

    result = verify_keepalive(
        repo_root=_REPO_ROOT,
        data_source=args.data_source,
        export_dir=args.export_dir,
    )
    print(json.dumps(result.as_json(), indent=2, sort_keys=True))
    if result.ok:
        print("sig-ops keepalive-check: OK — the dormant-scheduler keepalive verifies.")
        return 0
    fired = _fire_alert(
        "keepalive",
        "critical",
        "keepalive verification FAILED — the degraded rebuild or its scheduler "
        "wiring is broken (SIG-GOV-021, RISK-P0-12)",
        detail=result.as_json(),
    )
    print(
        "sig-ops keepalive-check: FAILED — recorded alert fired (kind=keepalive).",
        file=sys.stderr,
    )
    return alert_exit_code(fired)


def _cmd_probe(args: argparse.Namespace) -> int:
    from .alerts import alert_exit_code
    from .observe import ProbeLog, probe_stack, prune_jsonl

    config = _observability_config(args.config)
    results = probe_stack(
        dsn=default_dsn(),
        api_url=default_api_url(),
        static_url=default_static_url(),
        curation_url=default_curation_url(),
    )
    log = ProbeLog(_probe_log_path())
    for result in results:
        log.append(result)
    dropped = prune_jsonl(log.path, config.retention())
    for result in results:
        print(json.dumps(result.as_json(), sort_keys=True))
    if dropped:
        print(f"  (retention: pruned {dropped} probe rows)", file=sys.stderr)
    down = [r for r in results if not r.ok]
    if down and args.alert:
        fired = None
        for result in down:
            fired = _fire_alert(
                "probe",
                "critical",
                f"service {result.service} is DOWN ({result.detail or 'unreachable'})",
                detail=result.as_json(),
            )
        return alert_exit_code(fired)
    return 0 if not down else 1


# --- P26.1 / OPS.2: scheduled live operations ---------------------------------


def _gcs_bucket(bucket_arg: str | None) -> GcsBucket | None:
    """The configured restricted-bucket handle, or None when unconfigured."""
    from .gcs import GcsBucket

    name = bucket_arg or os.environ.get("SIG_OPS_GCS_BUCKET", "").strip()
    return GcsBucket(name) if name else None


def _cmd_probe_hosted(args: argparse.Namespace) -> int:
    from .alerts import alert_exit_code
    from .gcs import GcsError
    from .observe import ProbeLog, prune_jsonl
    from .scheduled import (
        RELEASE_PROBE_KINDS,
        load_cadence_external,
        probe_hosted,
        resolve_targets,
        upload_sweep,
    )

    config = _observability_config(None)

    # P35.2 (G1-02a): probe targets out of the image — the declared-bundle
    # source wins over the baked copy, so a cadence edit takes effect at the
    # next bundle publish, never an image roll (SIG-OPS-005). --cadence stays
    # a deliberate local override; provenance rides the sweep record.
    cadence, cadence_src = load_cadence_external(args.cadence)
    print(f"  cadence source: {cadence_src}")
    specs = {s.name: s for s in cadence.probe_targets}
    resolved, skipped = resolve_targets(cadence)
    targets: list[tuple[str, str, str]] = [(name, specs[name].kind, url) for name, url in resolved]
    for extra in args.extra_target:
        if "=" not in extra:
            print(f"--extra-target must be NAME=URL (got {extra!r})", file=sys.stderr)
            return 2
        name, url = extra.split("=", 1)
        targets.append((name.strip(), "http", url.strip()))
    for name in skipped:
        print(
            f"  ! probe target {name!r} skipped — URL not resolvable (env unset)",
            file=sys.stderr,
        )
    if not targets:
        print("probe-hosted: no targets resolved — nothing probed (config gap)", file=sys.stderr)
        return 2

    results = probe_hosted(targets, specs=specs)
    # Local bounded log (the OBS.1 shape) — always, even before any upload.
    log = ProbeLog(_probe_log_path())
    for result in results:
        log.append(result)
    dropped = prune_jsonl(log.path, config.retention())
    for result in results:
        print(json.dumps(result.as_json(), sort_keys=True))
    if dropped:
        print(f"  (retention: pruned {dropped} probe rows)", file=sys.stderr)

    # The durable record: one new timestamped object per sweep (WORM).
    gcs = _gcs_bucket(args.gcs_bucket)
    if gcs is None:
        print(
            "  ! no GCS bucket configured (--gcs-bucket / SIG_OPS_GCS_BUCKET) — "
            "sweep recorded locally only",
            file=sys.stderr,
        )
    else:
        try:
            name = upload_sweep(gcs, cadence.probe_gcs_prefix, results, results[0].ts)
            print(f"  sweep stored: gs://{gcs.bucket}/{name}")
        except GcsError as exc:
            print(f"  ! sweep upload FAILED (recorded locally): {exc}", file=sys.stderr)
            return 7
    down = [r for r in results if not r.ok]
    if down and args.alert:
        kinds = {name: kind for name, kind, _url in targets}
        fired = None
        for result in down:
            # The declared trigger point (P35.58 P1) wins the severity;
            # undeclared targets page critical, as before.
            spec = specs.get(result.service)
            severity = (spec.trigger if spec else "") or "critical"
            if kinds.get(result.service) == "http-absent":
                # P34.10: a failed absence probe means the denied route is
                # PRESENT (or the origin unreachable) — word it accordingly.
                message = (
                    f"denied route probe {result.service} is RED on a public origin "
                    f"({result.detail or 'route present'})"
                )
            elif kinds.get(result.service) in RELEASE_PROBE_KINDS:
                message = (
                    f"release-posture probe {result.service} is RED "
                    f"({result.detail or 'check failed'})"
                )
            else:
                message = (
                    f"hosted target {result.service} is DOWN ({result.detail or 'unreachable'})"
                )
            fired = _fire_alert("probe-hosted", severity, message, detail=result.as_json())
        return alert_exit_code(fired)
    return 0 if not down else 1


def _cmd_probe_history(args: argparse.Namespace) -> int:
    from .gcs import GcsError
    from .observe import ProbeLog
    from .scheduled import (
        fold_probe_history,
        load_cadence,
        read_sweep_rows,
    )

    cadence = load_cadence(args.cadence)
    if args.local:
        rows = ProbeLog(Path(args.local)).read()
        origin = args.local
    else:
        gcs = _gcs_bucket(args.gcs_bucket)
        if gcs is None:
            print(
                "probe-history: no GCS bucket configured (--gcs-bucket / "
                "SIG_OPS_GCS_BUCKET) and no --local log given",
                file=sys.stderr,
            )
            return 2
        try:
            rows = read_sweep_rows(gcs, cadence.probe_gcs_prefix)
        except GcsError as exc:
            print(f"probe-history: GCS read failed: {exc}", file=sys.stderr)
            return 1
        origin = f"gs://{gcs.bucket}/{cadence.probe_gcs_prefix}/"
    summaries = fold_probe_history(rows, last=args.last)
    if not summaries:
        print(f"probe-history: no stored sweeps under {origin}")
        return 0
    print(f"probe-history over {origin} (last-{args.last} p95):")
    print("| target | probes | ok | uptime % | latest | latest state | p95 ms |")
    print("|---|---|---|---|---|---|---|")
    for s in summaries:
        print(
            f"| {s.target} | {s.probes} | {s.ok} | "
            f"{s.uptime_pct if s.uptime_pct is not None else '—'} | {s.latest_ts} | "
            f"{'healthy' if s.latest_ok else 'DOWN'} | "
            f"{s.p95_ms if s.p95_ms is not None else '—'} |"
        )
    return 0


def _cmd_slo_readout(args: argparse.Namespace) -> int:
    """The monthly 99.5 % error-budget readout (P35.2 / SIG-OPS-007).

    Generated from stored ops/probes sweeps (GCS or --local files) — never
    hand-written (SIG-ENG-042: a readout that evaluated nothing fails rather
    than printing a green).
    """
    from .alerting import (
        render_slo_readout,
        slo_report,
    )
    from .gcs import GcsError
    from .observe import ProbeLog
    from .scheduled import load_cadence, read_sweep_rows

    rows: list[dict[str, object]] = []
    origin = ""
    if args.local:
        for path in args.local:
            rows.extend(r.as_json() for r in ProbeLog(Path(path)).read())
        origin = ",".join(args.local)
    else:
        cadence = load_cadence(args.cadence)
        gcs = _gcs_bucket(args.gcs_bucket)
        if gcs is None:
            print(
                "slo-readout: no GCS bucket configured (--gcs-bucket / "
                "SIG_OPS_GCS_BUCKET) and no --local log given",
                file=sys.stderr,
            )
            return 2
        try:
            probe_rows = read_sweep_rows(gcs, cadence.probe_gcs_prefix)
        except GcsError as exc:
            print(f"slo-readout: GCS read failed: {exc}", file=sys.stderr)
            return 1
        rows.extend(r.as_json() for r in probe_rows)
        origin = f"gs://{gcs.bucket}/{cadence.probe_gcs_prefix}/"
    report = slo_report(rows, month=args.month, objective_pct=args.objective)
    out = (
        Path(args.out)
        if args.out
        else _REPO_ROOT / "docs" / "build" / "reports" / f"slo-{args.month}.md"
    )
    out.parent.mkdir(parents=True, exist_ok=True)
    text = render_slo_readout(report)
    if not report.gate_ok:
        # The report still writes — a measured-nothing month is recorded, but
        # the run fails (never a green artifact on zero evaluation).
        out.write_text(text, encoding="utf-8")
        print(
            f"slo-readout: measured nothing over {origin} — "
            f"offered={report.offered} evaluated=0 (SIG-ENG-042); "
            f"readout recorded at {out}",
            file=sys.stderr,
        )
        return 3
    out.write_text(text, encoding="utf-8")
    print(
        f"slo-readout: {args.month} over {origin} — "
        f"offered={report.offered} evaluated={report.evaluated} → {out}"
    )
    for r in report.results:
        print(
            f"  {r.name}: {r.status} "
            + ("(no rows)" if r.uptime_pct is None else f"({r.uptime_pct:.3f}%)")
        )
    return 0


def _cmd_observe_gate(args: argparse.Namespace) -> int:
    """SIG-ENG-042: the scheduled observability sweep fails on a no-op run."""
    from .alerting import measured_gate, parse_measured_counts

    try:
        text = Path(args.counts).read_text(encoding="utf-8")
    except OSError as exc:
        print(
            f"observe-gate: counts file unreadable ({exc}) — measured nothing "
            "is provable: FAIL (SIG-ENG-042)",
            file=sys.stderr,
        )
        return 1
    ok, report = measured_gate(parse_measured_counts(text))
    print(f"observe-gate: {report}")
    return 0 if ok else 1


def _cloudsql_dsn_from_parts() -> str | None:
    """The Cloud SQL unix-socket DSN from the job's ``SIG_PG_*`` env parts (HG-09).

    The password arrives from Secret Manager as ``$SIG_PG_PASSWORD``; it is never a
    command-line argument. ``None`` when the parts are absent (a local shell).
    """
    user = os.environ.get("SIG_PG_USER", "")
    db = os.environ.get("SIG_PG_DB", "")
    conn = os.environ.get("SIG_CLOUDSQL_CONNECTION", "")
    password = os.environ.get("SIG_PG_PASSWORD", "")
    if user and db and conn:
        return f"postgresql://{user}:{password}@/{db}?host=/cloudsql/{conn}"
    return None


def _cmd_backfill_run_completions(args: argparse.Namespace) -> int:
    """P31.2 / ADR-109: append completions for the WORM run rows that prove one."""
    import psycopg
    from connectors.runner import CONNECTOR_FOR_SOURCE
    from psycopg import sql

    from .run_completion import backfill_run_completions, read_worm_rows
    from .scheduled import load_cadence

    dsn = args.dsn or os.environ.get("SIG_STAGING_DSN") or _cloudsql_dsn_from_parts()
    if not dsn:
        print("backfill-run-completions: needs --dsn / SIG_STAGING_DSN / SIG_PG_* parts")
        return 2
    gcs = _gcs_bucket(args.gcs_bucket)
    if gcs is None:
        print("backfill-run-completions: needs --gcs-bucket / SIG_OPS_GCS_BUCKET (the WORM rows)")
        return 2
    prefix = args.prefix or load_cadence(args.cadence).runs_gcs_prefix
    rows = read_worm_rows(gcs, prefix, connector_for_source=CONNECTOR_FOR_SOURCE)
    with psycopg.connect(dsn, autocommit=True) as conn:
        if args.role:
            # Least privilege (ADR-103): the materialize role may INSERT completions
            # and read the public tier, nothing else.
            conn.execute(sql.SQL("SET ROLE {}").format(sql.Identifier(args.role)))
        report = backfill_run_completions(conn, rows, dry_run=args.dry_run)
    print(json.dumps(report.as_json(), indent=2, sort_keys=True))
    return 0


def _cmd_backfill_run_reports(args: argparse.Namespace) -> int:
    """P35.32 / J3 §3.3 item 1 + K10 §18: one typed report row per execution.

    Appends ``ingest_run_report`` rows for every WORM run row (linked by the
    P31.2 matcher — live URI, backfill basis, or ``unmatched:<reason>``) and
    for the repo-pinned live-run records (``link_basis='repo_record'``,
    ``clock_basis='git_only'``). INSERT-only; every re-run is +0 under the
    ``backfilled_from`` unique key. Prints the read-back reconcile.
    """
    import psycopg
    from connectors.runner import CONNECTOR_FOR_SOURCE
    from psycopg import sql

    from .run_report import (
        backfill_run_reports,
        read_repo_records,
        read_worm_docs,
        reconcile_run_reports,
    )
    from .scheduled import load_cadence

    dsn = args.dsn or os.environ.get("SIG_STAGING_DSN") or _cloudsql_dsn_from_parts()
    if not dsn:
        print("backfill-run-reports: needs --dsn / SIG_STAGING_DSN / SIG_PG_* parts")
        return 2
    gcs = _gcs_bucket(args.gcs_bucket)
    if gcs is None:
        print("backfill-run-reports: needs --gcs-bucket / SIG_OPS_GCS_BUCKET (the WORM rows)")
        return 2
    prefix = args.prefix or load_cadence(args.cadence).runs_gcs_prefix
    docs = read_worm_docs(gcs, prefix)
    records = read_repo_records(args.repo_records)
    with psycopg.connect(dsn, autocommit=True) as conn:
        if args.role:
            conn.execute(sql.SQL("SET ROLE {}").format(sql.Identifier(args.role)))
        report = backfill_run_reports(
            conn,
            docs,
            records,
            dry_run=args.dry_run,
            connector_for_source=CONNECTOR_FOR_SOURCE,
        )
        out = report.to_dict()
        out["reconcile"] = reconcile_run_reports(conn)
    print(json.dumps(out, indent=2, sort_keys=True))
    return 0


def _cmd_scheduled_readback(args: argparse.Namespace) -> int:
    """P34.39a / D-P31.4-1: the read-only post-run read-back of a scheduled run.

    Every gather is a read. Before the fire (or before the trigger's
    ``lastAttemptTime`` + a finished execution) the leg is *queued* — exit
    ``scheduled_readback.READBACK_QUEUED`` (42) with the re-run prompt, never a
    fabricated green.
    """
    from datetime import UTC, date, datetime

    from .scheduled import load_cadence
    from .scheduled_readback import capture_baseline, run_readback

    cadence = load_cadence(args.cadence)
    batch = next((b for b in cadence.batches if b.id == args.batch), None)
    if batch is None:
        print(f"scheduled-readback: no [[batches]] row with id {args.batch!r}")
        return 2
    try:
        run_date = date.fromisoformat(args.date)
    except ValueError:
        print("scheduled-readback: --date must be YYYY-MM-DD", file=sys.stderr)
        return 2
    if args.now:
        try:
            now = datetime.fromisoformat(str(args.now).replace("Z", "+00:00"))
        except ValueError:
            print("scheduled-readback: --now must be ISO-8601", file=sys.stderr)
            return 2
        if now.tzinfo is None:
            now = now.replace(tzinfo=UTC)
    else:
        now = datetime.now(UTC)
    project = args.project or os.environ.get("SIG_GCP_PROJECT", "").strip()
    region = args.region or os.environ.get("SIG_GCP_REGION", "").strip() or "us-central1"
    fixtures_dir = Path(args.fixtures_dir) if args.fixtures_dir else None
    if args.write_baseline is None and not project and fixtures_dir is None:
        print(
            "scheduled-readback: needs --project / SIG_GCP_PROJECT "
            "(or --fixtures-dir for a recorded replay)",
            file=sys.stderr,
        )
        return 2
    dsn = args.dsn or os.environ.get("SIG_STAGING_DSN") or _cloudsql_dsn_from_parts()
    bucket_name = args.gcs_bucket or os.environ.get("SIG_OPS_GCS_BUCKET", "").strip() or None

    if args.write_baseline:
        doc = capture_baseline(
            batch=batch,
            run_date=run_date,
            now=now,
            project=project or "unknown",
            region=region,
            dsn=dsn,
            api_url=args.api_url,
        )
        text = json.dumps(doc, indent=2, sort_keys=True, default=str)
        out = Path(args.write_baseline)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text + "\n", encoding="utf-8")
        print(text)
        return 0

    try:
        report, code = run_readback(
            batch=batch,
            run_date=run_date,
            now=now,
            project=project,
            region=region,
            bucket_name=bucket_name,
            dsn=dsn,
            api_url=args.api_url,
            baseline_path=Path(args.baseline) if args.baseline else None,
            fixtures_dir=fixtures_dir,
        )
    except ValueError as bad:
        print(f"scheduled-readback: {bad}", file=sys.stderr)
        return 2
    text = json.dumps(report, indent=2, sort_keys=True, default=str)
    print(text)
    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text + "\n", encoding="utf-8")
    return code


def _cmd_scheduled_firstfire(args: argparse.Namespace) -> int:
    """P34.39b: the read-only first-fire wave / peel-on monitoring legs.

    Every gather is a read. Before the leg's window opens the leg is *queued*
    — exit ``scheduled_firstfire.FIRSTFIRE_QUEUED`` (42) with the re-run
    prompt, never a fabricated green. The legs never re-execute a job, never
    cancel an execution, and never block a GATE.
    """
    from datetime import UTC, datetime

    from .scheduled import load_cadence
    from .scheduled_firstfire import LEGS, fleet_from_cadence, run_firstfire

    cadence = load_cadence(args.cadence)
    fleet = fleet_from_cadence(cadence)
    if args.leg not in LEGS:
        print(f"scheduled-firstfire: --leg must be one of {', '.join(LEGS)}", file=sys.stderr)
        return 2
    if args.now:
        try:
            now = datetime.fromisoformat(str(args.now).replace("Z", "+00:00"))
        except ValueError:
            print("scheduled-firstfire: --now must be ISO-8601", file=sys.stderr)
            return 2
        if now.tzinfo is None:
            now = now.replace(tzinfo=UTC)
    else:
        now = datetime.now(UTC)
    project = args.project or os.environ.get("SIG_GCP_PROJECT", "").strip()
    region = args.region or os.environ.get("SIG_GCP_REGION", "").strip() or "us-central1"
    fixtures_dir = Path(args.fixtures_dir) if args.fixtures_dir else None
    if not project and fixtures_dir is None:
        print(
            "scheduled-firstfire: needs --project / SIG_GCP_PROJECT "
            "(or --fixtures-dir for a recorded replay)",
            file=sys.stderr,
        )
        return 2
    dsn = args.dsn or os.environ.get("SIG_STAGING_DSN") or _cloudsql_dsn_from_parts()
    bucket_name = args.gcs_bucket or os.environ.get("SIG_OPS_GCS_BUCKET", "").strip() or None

    try:
        report, code = run_firstfire(
            leg=args.leg,
            fleet=fleet,
            now=now,
            project=project,
            region=region,
            bucket_name=bucket_name,
            dsn=dsn,
            fixtures_dir=fixtures_dir,
            known_schedulers=[cadence.probe_scheduler],
        )
    except ValueError as bad:
        print(f"scheduled-firstfire: {bad}", file=sys.stderr)
        return 2
    text = json.dumps(report, indent=2, sort_keys=True, default=str)
    print(text)
    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text + "\n", encoding="utf-8")
    return code


def _cmd_scheduled_ingest(args: argparse.Namespace) -> int:
    from .alerts import utcnow
    from .scheduled import (
        latest_sweep_cursor,
        load_cadence,
        run_object_uri,
        scheduled_ingest,
        store_run_report,
        store_run_row,
    )

    cadence = load_cadence(args.cadence)
    if bool(args.source) == bool(args.batch):
        print("scheduled-ingest: exactly one of --source / --batch is required")
        return 2
    members: list[str] = []
    if args.batch:
        batch = next((b for b in cadence.batches if b.id == args.batch), None)
        if batch is None:
            print(f"scheduled-ingest: no [[batches]] row with id {args.batch!r}")
            return 2
        members = list(batch.members)
    else:
        members = [args.source]
    dsn = args.dsn or os.environ.get("SIG_STAGING_DSN")
    if args.sink == "pg" and not dsn:
        dsn = _cloudsql_dsn_from_parts()
    if args.sink == "pg" and not dsn:
        print("scheduled-ingest: --sink pg needs --dsn / SIG_STAGING_DSN / SIG_PG_* parts")
        return 2
    from connectors.sinks import resolve_commit_chunk_size

    if args.target_limit is not None and args.target_limit < 1:
        print("scheduled-ingest: --target-limit must be >= 1")
        return 2
    try:
        commit_chunk_size = resolve_commit_chunk_size(args.commit_chunk_size)
    except ValueError as bad:
        print(f"scheduled-ingest: invalid commit chunk size: {bad}")
        return 2
    local_dir = Path(os.environ.get("SIG_RUN_LOG", str(_STATE_DIR / "runs")))
    # P31.4 / ADR-111: the capture store. A hosted job mounts the restricted bucket
    # and points SIG_CAPTURE_DIR into it, so captures survive the execution and a
    # restart can re-process them; unset, captures stay under the local state dir.
    capture_dir = Path(os.environ.get("SIG_CAPTURE_DIR") or str(_STATE_DIR / "captures"))
    gcs = _gcs_bucket(args.gcs_bucket)
    exit_code = 0
    for source in members:
        # P31.2 / ADR-109: the WORM object name is fixed by the start time, so the
        # execution's completion row can name the run row written just below.
        started = utcnow()
        run_uri = (
            run_object_uri(gcs.bucket, cadence.runs_gcs_prefix, source, started)
            if gcs is not None
            else None
        )
        # P37.11 / ADR-236: the SAM.gov sweep's persisted rotating cursor — the
        # prior run row seeds this run's resume offset so a budget below the
        # keyword count pages coverage across windows (never restart-at-0).
        seed_cursor = (
            latest_sweep_cursor(
                prefix=cadence.runs_gcs_prefix,
                source=source,
                gcs=gcs,
                local_dir=local_dir,
            )
            if source == "sam_gov"
            else None
        )
        row = scheduled_ingest(
            source,
            sink_kind=args.sink,
            dsn=dsn,
            capture_dir=capture_dir,
            commit_chunk_size=commit_chunk_size,
            now=started,
            run_record_uri=run_uri,
            logical_run=_logical_run_for(cadence, source, started, args),
            target_limit=args.target_limit,
            code_commit=os.environ.get("SIG_CODE_COMMIT", "").strip() or None,
            sweep_cursor=seed_cursor,
            wacz=bool(args.wacz),
        )
        written = store_run_row(row, prefix=cadence.runs_gcs_prefix, gcs=gcs, local_dir=local_dir)
        print(json.dumps(row.as_json(), sort_keys=True))
        for where, loc in written.items():
            print(f"  run row stored ({where}): {loc}")
        # P35.32 / J3 §3.3 item 1: one typed report row per execution,
        # appended after the WORM row lands. Never fatal — a report miss is
        # loud, and the backfill mints the row from the WORM object.
        if dsn:
            try:
                report_id = store_run_report(row, dsn=dsn)
                if report_id:
                    print(f"  run report appended: {report_id}")
            except Exception as exc:  # noqa: BLE001 — audit miss is loud, not fatal
                print(
                    f"  ! run report append failed: {type(exc).__name__}: {exc}",
                    file=sys.stderr,
                )
        if row.exit_code:
            exit_code = exit_code or row.exit_code
    if gcs is None:
        print(
            "  ! no GCS bucket configured — run row recorded locally only",
            file=sys.stderr,
        )
    return exit_code


def _cmd_replay_ingest(args: argparse.Namespace) -> int:
    """P31.6 / ADR-113: the asserting replay over persisted captures."""
    from connectors.runner import replay_ingest
    from connectors.sinks import resolve_commit_chunk_size

    from .alerts import utcnow
    from .scheduled import RunRow, load_cadence, run_object_uri, store_run_row

    dsn = args.dsn or os.environ.get("SIG_STAGING_DSN") or _cloudsql_dsn_from_parts()
    if not dsn:
        print("replay-ingest: needs --dsn / SIG_STAGING_DSN / SIG_PG_* parts")
        return 2
    try:
        commit_chunk_size = resolve_commit_chunk_size(args.commit_chunk_size)
    except ValueError as bad:
        print(f"replay-ingest: invalid commit chunk size: {bad}")
        return 2
    capture_dir = Path(os.environ.get("SIG_CAPTURE_DIR") or str(_STATE_DIR / "captures"))
    gcs = _gcs_bucket(args.gcs_bucket)
    cadence = load_cadence(args.cadence)
    local_dir = Path(os.environ.get("SIG_RUN_LOG", str(_STATE_DIR / "runs")))
    started = utcnow()
    t0 = time.monotonic()
    run_uri = (
        run_object_uri(gcs.bucket, cadence.runs_gcs_prefix, args.source, started)
        if gcs is not None
        else None
    )
    outcome = "ok"
    exit_code = 0
    detail = ""
    run_id = ""
    claims = 0
    try:
        report = replay_ingest(
            args.source,
            dsn=dsn,
            capture_dir=capture_dir,
            run_ids=list(args.run_id or []) or None,
            code_commit=os.environ.get("SIG_CODE_COMMIT", "").strip() or "unknown",
            run_record_uri=run_uri,
            commit_chunk_size=commit_chunk_size,
            replay_key=args.replay_key,
        )
        run_id = report.run_id or ""
        claims = report.claims_inserted
        outcome = report.status
        parts = [
            f"replayed {report.captures_replayed}/{report.captures_considered} captures",
            f"inserted {report.claims_inserted} / duplicate {report.claims_duplicate}",
            f"replay_of={','.join(report.replayed_from_runs) or 'none'}",
        ]
        if report.detail:
            parts.append(report.detail)
        detail = "; ".join(parts)
    except Exception as exc:  # noqa: BLE001 - the outcome IS the exception class
        outcome, exit_code = "error", 1
        detail = f"{type(exc).__name__}: {exc}"
    row = RunRow(
        kind="replay-ingest",
        source=args.source,
        mode="replay",
        outcome=outcome,
        exit_code=exit_code,
        started_at=started,
        duration_seconds=time.monotonic() - t0,
        claims_added=claims,
        detail=detail,
        ingest_run_id=run_id,
    )
    written = store_run_row(row, prefix=cadence.runs_gcs_prefix, gcs=gcs, local_dir=local_dir)
    print(json.dumps(row.as_json(), sort_keys=True))
    for where, loc in written.items():
        print(f"  run row stored ({where}): {loc}")
    return exit_code


def _logical_run_for(
    cadence: CadenceConfig, source: str, started: str, args: argparse.Namespace
) -> str | None:
    """The run's logical-run key (P31.4 / ADR-111), or ``None`` when it never resumes.

    ``--logical-run`` pins the key; ``--no-resume`` disables resume; otherwise the
    key is the source's cadence window (``ops.cadence_window``). A source with no
    cadence row has no window, so it never resumes.
    """
    from datetime import datetime

    from .cadence_window import CronError, cron_for_source, logical_run_key

    if args.no_resume or args.sink != "pg":
        return None
    if args.logical_run:
        return str(args.logical_run)
    cron = cron_for_source(cadence, source)
    if cron is None:
        return None
    try:
        return logical_run_key(source, cron, datetime.fromisoformat(started.replace("Z", "+00:00")))
    except CronError as bad:
        # An unparseable cron costs only the resume, never the run.
        print(f"  ! {source}: no logical run ({bad}); running without resume", file=sys.stderr)
        return None


def _cmd_roll_jobs(args: argparse.Namespace) -> int:
    """Roll jobs onto a pinned digest (P31.4 / ADR-111); plan-only unless --apply."""
    from .job_roll import (
        JobPlan,
        RollError,
        apply_roll,
        gcloud_cli,
        plan_roll,
        resolve_digest,
        roll_record,
    )
    from .scheduled import load_cadence

    project = args.project or os.environ.get("SIG_GCP_PROJECT", "")
    region = args.region or os.environ.get("SIG_GCP_REGION", "us-central1")
    if not project:
        print("roll-jobs: --project / SIG_GCP_PROJECT is required")
        return 2
    bucket = (
        args.capture_bucket
        if args.capture_bucket is not None
        else os.environ.get("SIG_OPS_GCS_BUCKET", "")
    ) or None
    jobs = list(args.job)
    if not jobs:
        cadence = load_cadence(args.cadence)
        jobs = [
            cadence.probe_job,
            *(s.job for s in cadence.sources),
            *(b.job for b in cadence.batches),
        ]
    jobs = [j for j in dict.fromkeys(jobs) if j not in set(args.exclude)]
    # The identity pin (P34.42b): --service-account EMAIL applies one SA to every
    # rolled job; --service-account class resolves each job's declared class SA
    # from ops/iam_identities.toml — fail-closed on an unmapped job so a roll
    # never silently reverts a job to the default compute SA.
    service_accounts: dict[str, str] | None = None
    if args.service_account == "class":
        from . import iam_identities as _iam

        decl = _iam.load_declaration()
        job_map = _iam.resolve_job_map(decl, _iam.load_cadence(args.cadence))
        class_sa = {c.name: c.service_account for c in decl.job_classes}
        unmapped = [j for j in jobs if j not in job_map]
        if unmapped:
            print(f"roll-jobs: jobs with no declared class in iam_identities.toml: {unmapped}")
            return 2
        service_accounts = {
            j: f"{class_sa[job_map[j]]}@{project}.iam.gserviceaccount.com" for j in jobs
        }
    elif args.service_account:
        service_accounts = {j: args.service_account for j in jobs}
    plans: list[JobPlan] = []
    digest = ""
    failed: str | None = None
    try:
        digest = resolve_digest(args.image, project=project, gcloud=gcloud_cli)
        plans = plan_roll(
            jobs,
            digest,
            project=project,
            region=region,
            gcloud=gcloud_cli,
            capture_bucket=bucket,
            service_accounts=service_accounts,
        )
        for plan in plans:
            store = " + capture store" if plan.add_capture_store else ""
            sa = f" as {plan.service_account}" if plan.service_account else ""
            print(f"{plan.job}: {plan.before_image} ({plan.before_digest}) -> {digest}{store}{sa}")
        if args.apply:
            apply_roll(
                plans,
                project=project,
                region=region,
                gcloud=gcloud_cli,
                capture_bucket=bucket,
                allow_unresolved_rollback=args.allow_unresolved_rollback,
            )
    except RollError as exc:
        failed = str(exc)
    finally:
        # Always write the record: a roll that failed part-way still names every
        # job's rollback digest and which updates ran.
        if args.record and plans:
            record = roll_record(
                plans, image_ref=args.image, image_digest=digest, applied=args.apply
            )
            Path(args.record).write_text(json.dumps(record, indent=2, sort_keys=True) + "\n")
    if failed is not None:
        print(f"roll-jobs: {failed}")
        return 1
    verified = sum(1 for p in plans if p.after_image_verified == digest)
    outcome = f"rolled, {verified} verified" if args.apply else "planned (no --apply)"
    print(f"roll-jobs: {len(plans)} job(s) {outcome}")
    return 0


def _monitoring_defs_dir(args: argparse.Namespace) -> Path:
    if args.defs:
        return Path(args.defs)
    return Path(__file__).resolve().parents[2] / "monitoring"


def _monitoring_defs_live(project: str) -> dict[str, list]:
    """Read the live alert set — list verbs only, never a mutating call."""
    from .job_roll import RollError, gcloud_cli

    def _list(args: list[str]) -> list:
        out = gcloud_cli([*args, f"--project={project}", "--format=json"])
        return json.loads(out)

    try:
        return {
            "channels": _list(["beta", "monitoring", "channels", "list"]),
            "uptime_checks": _list(["monitoring", "uptime", "list-configs"]),
            "policies": _list(["alpha", "monitoring", "policies", "list"]),
        }
    except RollError as exc:
        print(f"monitoring-defs verify: live read failed: {exc}", file=sys.stderr)
        raise


def _cmd_monitoring_defs(args: argparse.Namespace) -> int:
    """The committed alert set: list / render / verify (P34.4)."""
    from .monitoring_defs import (
        DefsError,
        format_findings,
        infer_project,
        load_definitions,
        load_live_dir,
        render_policy_body,
        verify_definitions,
        verify_exit_code,
    )

    defs_dir = _monitoring_defs_dir(args)
    try:
        defs = load_definitions(defs_dir)
    except DefsError as exc:
        print(f"monitoring-defs: {exc}", file=sys.stderr)
        return 2
    cmd = args.monitoring_defs_command
    if cmd == "list":
        for d in defs:
            print(f"{d.kind}/{d.slug} apply={d.apply} id={d.rid or '-'} {d.display_name}")
        return 0
    project = args.project or os.environ.get("SIG_GCP_PROJECT", "")
    if cmd == "render":
        if not project:
            print(
                "monitoring-defs render: --project / SIG_GCP_PROJECT is required",
                file=sys.stderr,
            )
            return 2
        for d in defs:
            if d.slug == args.slug:
                print(json.dumps(render_policy_body(d, project), indent=2, sort_keys=True))
                return 0
        print(f"monitoring-defs render: no policy def slug {args.slug!r}", file=sys.stderr)
        return 2
    if cmd == "render-uptime":
        if not project:
            print(
                "monitoring-defs render-uptime: --project / SIG_GCP_PROJECT is required",
                file=sys.stderr,
            )
            return 2
        from .alerting import DefRenderError, uptime_create_args, uptime_update_args

        for d in defs:
            if d.slug == args.slug:
                if d.kind != "uptime":
                    print(
                        f"monitoring-defs render-uptime: {args.slug!r} is a "
                        f"{d.kind} def, not uptime",
                        file=sys.stderr,
                    )
                    return 2
                try:
                    body = json.loads(json.dumps(d.body).replace("{project}", project))
                    argv = (
                        uptime_update_args(body, args.check_id, project)
                        if args.check_id
                        else uptime_create_args(body, project)
                    )
                except DefRenderError as exc:
                    print(f"monitoring-defs render-uptime: {exc}", file=sys.stderr)
                    return 2
                print(json.dumps(argv))
                return 0
        print(
            f"monitoring-defs render-uptime: no uptime def slug {args.slug!r}",
            file=sys.stderr,
        )
        return 2
    if cmd == "verify":
        if args.live and not project:
            print(
                "monitoring-defs verify --live: --project / SIG_GCP_PROJECT is required",
                file=sys.stderr,
            )
            return 2
        try:
            live = _monitoring_defs_live(project) if args.live else load_live_dir(args.from_state)
        except Exception as exc:
            print(f"monitoring-defs verify: {exc}", file=sys.stderr)
            return 2
        if not project:
            project = infer_project(live)
        if not project:
            print(
                "monitoring-defs verify: --project / SIG_GCP_PROJECT required "
                "(the capture carries no projects/<id>/ name to infer it from)",
                file=sys.stderr,
            )
            return 2
        findings = verify_definitions(defs, live, project)
        print(format_findings(findings))
        return verify_exit_code(findings)
    print("monitoring-defs: a subcommand is required (list|render|verify)", file=sys.stderr)
    return 2


def _cmd_sink_bench(args: argparse.Namespace) -> int:
    """Time real-source PgClaimSink passes (P31.3 / ADR-110, the hosted measurement)."""
    import tempfile

    import psycopg
    from connectors.runner import RunMode, run_source
    from connectors.sinks import resolve_commit_chunk_size
    from connectors.stages import registered_connectors
    from db.claim_sink import DEFAULT_COMMIT_CHUNK_SIZE, record_resightings
    from db.sink_bench import run_pass

    if args.passes < 1:
        print("sink-bench: --passes must be >= 1")
        return 2
    dsn = args.dsn or os.environ.get("SIG_STAGING_DSN") or _cloudsql_dsn_from_parts()
    if not dsn:
        print("sink-bench: needs --dsn / SIG_STAGING_DSN / SIG_PG_* parts")
        return 2
    chunk = resolve_commit_chunk_size(args.commit_chunk_size) or DEFAULT_COMMIT_CHUNK_SIZE
    started = time.perf_counter()
    with tempfile.TemporaryDirectory() as captures:
        # The fetch is the scheduled path's: live gate first, then the politeness
        # layer. The memory sink asserts nothing, so the timed passes below are the
        # only writes.
        report = run_source(
            args.source, mode=RunMode.LIVE, sink_kind="memory", capture_dir=Path(captures)
        )
    fetch_seconds = time.perf_counter() - started
    version = getattr(registered_connectors()[report.connector], "version", "1.0.0")
    print(
        json.dumps(
            {
                "phase": "fetch",
                "source": args.source,
                "connector": report.connector,
                "records": len(report.claims),
                "captures": len(report.captures),
                "seconds": round(fetch_seconds, 3),
            },
            sort_keys=True,
        ),
        flush=True,
    )
    with psycopg.connect(dsn, autocommit=True) as conn:
        for n in range(args.passes):
            result = run_pass(
                conn,
                report.claims,
                label=f"pass-{n + 1}",
                connector_name=report.connector,
                connector_version=str(version),
                code_commit=args.code_commit,
                commit_chunk_size=chunk,
                source_id=args.source,
                # P31.7 / ADR-R9-RESIGHT: the bench exercises the production sink
                # path, which now appends a re-sighting link per duplicate claim —
                # so its +0 pass is also the bounded claim_evidence growth measure.
                sink_kwargs={"on_duplicates": record_resightings},
            )
            print(result.as_json(), flush=True)
    return 0


def _cmd_cadence(args: argparse.Namespace) -> int:
    from .live_diff import lint_cadence_crons, pin_lint, retire_trigger_lint, retired_lint
    from .scheduled import load_cadence, unscheduled_live_sources

    cadence = load_cadence(args.cadence)
    print(
        f"probes: job={cadence.probe_job} scheduler={cadence.probe_scheduler} "
        f"cron={cadence.probe_schedule!r} → gs://<restricted>/{cadence.probe_gcs_prefix}/"
    )
    for spec in cadence.probe_targets:
        print(f"  target {spec.name} ({spec.kind})")
    print(f"runs → gs://<restricted>/{cadence.runs_gcs_prefix}/<source>/<date>/<ts>.json")
    print("scheduled sources:")
    for s in cadence.sources:
        marker = " (existing — verify only)" if s.existing else ""
        print(f"  {s.source:38s} {s.cadence:8s} {s.cron:12s} {s.job} ← {s.scheduler}{marker}")
    if cadence.batches:
        print("scheduled batches (P26.16 GL-GATE-07):")
        for b in cadence.batches:
            print(
                f"  {b.id:38s} {b.cadence:8s} {b.cron:12s} {b.job} ← {b.scheduler}"
                f"  [{len(b.members)} members]"
            )
    if cadence.maintenance:
        print("maintenance rows (P35.1a — triggers reconcile PAUSED, never enabled):")
        for m in cadence.maintenance:
            print(f"  {m.id:38s} {m.cadence:8s} {m.cron:12s} state={m.state} ← {m.scheduler}")
    if cadence.manual_jobs:
        print("declared-manual jobs (no trigger expected):")
        for mj in cadence.manual_jobs:
            print(f"  {mj.job}")
    if cadence.retired_jobs:
        print("retired jobs (P35.1b sweep — declared absent):")
        for rj in cadence.retired_jobs:
            print(f"  {rj.job}")
    if cadence.live_diff is not None:
        ld = cadence.live_diff
        print(f"live-diff trigger: {ld.scheduler} cron={ld.cron!r} → {ld.job} {ld.args!r}")
    if cadence.dispatcher is not None:
        disp = cadence.dispatcher
        print(
            f"dispatcher: {disp.scheduler} cron={disp.cron!r} → {disp.job} "
            f"(sa_class={disp.sa_class})"
        )
    if cadence.retire_triggers:
        counts: dict[str, int] = {}
        for r in cadence.retire_triggers:
            counts[r.disposition] = counts.get(r.disposition, 0) + 1
        summary = ", ".join(f"{k}={v}" for k, v in sorted(counts.items()))
        print(f"retire list (P35.1c): {len(cadence.retire_triggers)} names ({summary})")
    missing = unscheduled_live_sources(cadence)
    failed = False
    if missing:
        print(
            "UNSCHEDULED live-target sources (loadable, in live_targets.toml, no "
            f"cadence row): {', '.join(missing)}",
            file=sys.stderr,
        )
        failed = True
    lint = (
        lint_cadence_crons(cadence)
        + pin_lint(cadence)
        + retired_lint(cadence)
        + retire_trigger_lint(cadence)
    )
    if lint:
        print("cadence lint FAILED:", file=sys.stderr)
        for problem in lint:
            print(f"  {problem}", file=sys.stderr)
        failed = True
    if args.check:
        if failed:
            return 1
        print(
            "cadence check OK — every loadable live-target source has a cadence row; "
            "cron semantics + pin schema lint clean"
        )
    return 1 if (failed and args.check) else 0


def _cmd_live_diff(args: argparse.Namespace) -> int:
    from .alerts import alert_exit_code
    from .live_diff import (
        LiveDiffError,
        build_declared_bundle,
        execute,
        upload_run_row,
    )
    from .scheduled import load_cadence

    if args.emit_declared:
        # The reconcile's publish leg: print the declaration bundle on stdout;
        # scheduled-ops.sh pipes it to `gcloud storage cp - gs://…`.
        cadence = load_cadence(args.cadence)
        print(json.dumps(build_declared_bundle(cadence), sort_keys=True))
        return 0

    mode = "from-state" if args.from_state else "live"
    try:
        row, code = execute(
            mode=mode,
            declared_source=args.declared,
            cadence_file=args.cadence,
            state_source=args.from_state,
            project=args.project,
            region=args.region,
        )
    except LiveDiffError as exc:
        print(f"live-diff: {exc}", file=sys.stderr)
        return 2

    rec = row.as_json()
    payload = rec["fetch_record"] if isinstance(rec["fetch_record"], dict) else {}
    findings = payload.get("findings") or []
    print(json.dumps(payload, indent=2, sort_keys=True))
    if findings:
        print("DRIFT:", file=sys.stderr)
        for f in findings:
            print(f"  {f['class']} {f['name']}: {f['detail']}", file=sys.stderr)

    gcs = _gcs_bucket(args.gcs_bucket)
    if gcs is None:
        print(
            "  ! no GCS bucket configured (--gcs-bucket / SIG_OPS_GCS_BUCKET) — "
            "run row not uploaded",
            file=sys.stderr,
        )
    else:
        try:
            cadence = load_cadence(args.cadence)
            written = upload_run_row(row, cadence, gcs=gcs)
            print(f"  run row stored: {written.get('gcs', '')}")
        except Exception as exc:  # noqa: BLE001 - surfaced, never hidden
            print(f"  ! run-row upload FAILED (row kept in stdout): {exc}", file=sys.stderr)
            return 7
    if code == 1 and args.alert:
        fired = _fire_alert(
            "live-diff",
            "alarm",
            f"repo-vs-live drift: {len(findings)} finding(s) — "
            "see ops/runs/_live-diff/ for the full row",
            detail={"findings": findings},
        )
        return alert_exit_code(fired)
    return code


def _cmd_dispatch_due(args: argparse.Namespace) -> int:
    """P35.1c: the hourly due dispatcher — evaluate, enqueue, record."""
    from .dispatcher import (
        DispatcherError,
        _parse_instant,
        dispatch_due,
        load_dispatcher_cadence,
    )
    from .scheduled import store_run_row

    try:
        cadence = load_dispatcher_cadence(declared_source=args.declared, cadence_file=args.cadence)
        now = _parse_instant(args.at) if args.at else None
        since = _parse_instant(args.since) if args.since else None
    except DispatcherError as exc:
        print(f"dispatch-due: {exc}", file=sys.stderr)
        return 2

    row, code = dispatch_due(
        cadence,
        now=now,
        since=since,
        execute=not args.dry_run,
        project=args.project,
        region=(args.region or os.environ.get("SIG_GCP_REGION", "").strip() or "us-central1"),
    )
    rec = row.as_json()
    payload = rec["fetch_record"] if isinstance(rec["fetch_record"], dict) else {}
    print(json.dumps(payload, indent=2, sort_keys=True))

    local_dir = Path(os.environ.get("SIG_RUN_LOG", str(_STATE_DIR / "runs")))
    gcs = _gcs_bucket(args.gcs_bucket)
    try:
        written = store_run_row(
            row,
            prefix=cadence.runs_gcs_prefix,
            gcs=gcs,
            local_dir=local_dir,
        )
        # stdout stays a clean JSON payload — storage notices ride stderr so
        # `sig-ops dispatch-due | jq` never sees trailing prose.
        for where, loc in written.items():
            print(f"  run row stored ({where}): {loc}", file=sys.stderr)
    except Exception as exc:  # noqa: BLE001 - surfaced, never hidden
        print(f"  ! run-row store FAILED (row kept in stdout): {exc}", file=sys.stderr)
        return code or 7
    if gcs is None:
        print(
            "  ! no GCS bucket configured (--gcs-bucket / SIG_OPS_GCS_BUCKET) — "
            "run row recorded locally only",
            file=sys.stderr,
        )
    return code


def _cmd_alerts(args: argparse.Namespace) -> int:
    from .alerts import AlertLedger
    from .observe import prune_jsonl

    ledger = AlertLedger(_alert_ledger_path())
    if args.prune:
        config = _observability_config(args.config)
        dropped = prune_jsonl(ledger.path, config.retention())
        if dropped:
            print(f"  (retention: pruned {dropped} alert rows)", file=sys.stderr)
    rows = ledger.read()
    if args.limit:
        rows = rows[-args.limit :]
    if not rows:
        print("no alerts recorded")
        return 0
    for row in rows:
        print(json.dumps(row, sort_keys=True))
    return 0


def _cmd_alert(args: argparse.Namespace) -> int:
    alert = _fire_alert(args.kind, args.severity, args.message)
    print(
        f"recorded alert: {alert.severity} {alert.kind} at {alert.ts} "
        f"(ledger {_alert_ledger_path()})"
    )
    return 0


def _cmd_alert_serve(args: argparse.Namespace) -> int:
    from .alerts import serve_alert_receiver

    port = args.port or int(os.environ.get("PORT") or 8080)
    serve_alert_receiver(port)
    return 0


def _cmd_ar_cleanup(args: argparse.Namespace) -> int:
    from datetime import UTC, datetime

    from .ar_cleanup import (
        CleanupPolicyError,
        evaluate,
        load_policy,
        merge_live_referenced,
        normalize_docker_images,
    )

    try:
        policies = load_policy(args.policy)
        digests: list[str] = []
        digests_path = getattr(args, "digests", None)
        if digests_path:
            digests = [
                ln.strip()
                for ln in Path(digests_path).read_text(encoding="utf-8").splitlines()
                if ln.strip() and not ln.startswith("#")
            ]
        policies = merge_live_referenced(policies, digests)
        if args.ar_cleanup_command == "merged-policy":
            print(json.dumps(policies, indent=2))
            return 0
        if args.ar_cleanup_command == "candidates":
            raw = json.loads(Path(args.images).read_text(encoding="utf-8"))
            versions = normalize_docker_images(raw)
            if args.now:
                now = datetime.fromisoformat(args.now.replace("Z", "+00:00"))
            else:
                now = datetime.now(UTC)
            print(json.dumps(evaluate(policies, versions, now=now), indent=2))
            return 0
        raise SystemExit("ar-cleanup needs a subcommand (merged-policy|candidates)")
    except (CleanupPolicyError, OSError, json.JSONDecodeError) as exc:
        print(f"ar-cleanup: {exc}", file=sys.stderr)
        return 64


def _cmd_dashboard(args: argparse.Namespace) -> int:
    from .alerts import AlertLedger
    from .egress import EgressConfig, build_report
    from .observe import (
        ProbeLog,
        compute_uptime,
        prune_jsonl,
        render_dashboard,
        verify_keepalive,
    )

    config_path = args.config or (_COMPOSE_FILE.parent / "config.toml")
    config = _observability_config(config_path)
    log = ProbeLog(_probe_log_path())
    ledger = AlertLedger(_alert_ledger_path())
    prune_jsonl(log.path, config.retention())
    prune_jsonl(ledger.path, config.retention())
    records = log.read()
    budgets = compute_uptime(
        records, window_days=config.window_days, target_pct=config.uptime_target_pct
    )
    latest = {r.service: r for r in records}  # last write wins per service
    egress = build_report(EgressConfig.from_toml(config_path), args.usage_gb).as_json()
    keepalive = verify_keepalive(repo_root=_REPO_ROOT) if args.verify_keepalive else None
    text = render_dashboard(
        budgets=budgets,
        latest=latest,
        alerts=ledger.read(),
        egress=egress,
        keepalive=keepalive,
        window_days=config.window_days,
        target_pct=config.uptime_target_pct,
    )
    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text, encoding="utf-8")
        print(f"dashboard written to {out}")
    else:
        print(text, end="")
    return 0


def _git_head() -> str:
    """The worktree's commit — recorded on the report's input identity."""
    try:
        out = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=str(_REPO_ROOT),
            capture_output=True,
            text=True,
            check=True,
        )
        return out.stdout.strip()
    except Exception:
        return "unknown"


def _read_id_file(path: str | None) -> set[str]:
    """A newline-delimited claim-id file (targeted set / population selection)."""
    if not path:
        return set()
    return {
        ln.strip()
        for ln in Path(path).read_text(encoding="utf-8").splitlines()
        if ln.strip() and not ln.strip().startswith("#")
    }


def _cmd_evidence_audit(args: argparse.Namespace) -> int:
    """``sig-ops evidence-audit`` — the offline read-only audit (P32.6)."""
    from . import evidence_audit as ea

    if args.input_json:
        units, watermark, eligible = ea.load_input_json(args.input_json)
        input_source = f"input-json:{args.input_json}"
    else:
        dsn = args.dsn or default_dsn()
        try:
            import psycopg  # lazy — only the live-read path needs the driver
        except ImportError:
            print("evidence-audit: psycopg unavailable", file=sys.stderr)
            return 2
        # The session is enforced read-only at the libpq level: the audit can
        # never mutate the spine, even through a code path bug.
        conn = psycopg.connect(dsn, options="-c default_transaction_read_only=on")
        from db.evidence_audit import load_audit_input

        ids = _read_id_file(args.claim_ids)
        load = load_audit_input(conn, claim_ids=sorted(ids) if ids else None)
        units = ea.units_from_rows(load.rows, load.marks, load.eligible_claim_ids)
        watermark = load.watermark
        input_source = "dsn(read-only)"
        if args.dump_input:
            from db.evidence_audit import dump_rows

            dump_rows(args.dump_input, load)
            print(f"evidence-audit: input rows dumped to {args.dump_input}")

    probe: ea.CaptureProbe
    if args.capture_dir:
        from evidence.ocfl import OcflStore
        from evidence.storage import LocalFileStore

        probe = ea.OcflCaptureProbe(
            OcflStore(LocalFileStore(str(args.capture_dir))),
            root_desc=str(args.capture_dir),
        )
    else:
        probe = ea.NULL_PROBE

    adjudications = None
    if args.adjudications:
        adjudications = {
            str(k): str(v)
            for k, v in json.loads(Path(args.adjudications).read_text(encoding="utf-8")).items()
        }

    report = ea.run_audit(
        units,
        probe,
        seed=str(args.seed),
        sample_size=int(args.sample),
        boundary=args.roll_boundary or ea.DEFAULT_ROLL_BOUNDARY,
        targeted_ids=_read_id_file(args.targeted),
        adjudications=adjudications,
        watermark=watermark,
        input_source=input_source,
        code_commit=_git_head(),
        generated_at=None,  # deterministic output; the run ledger records wall time
        byte_budget=args.byte_budget or ea.PILOT_BYTE_BUDGET,
    )
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    report.write(out / "audit_report.json")
    (out / "AUDIT_REPORT.md").write_text(ea.render_audit_markdown(report), encoding="utf-8")
    census = report.census
    print(
        "evidence-audit: "
        f"{census['claims']} claims, {len(report.strata)} strata, "
        f"{report.input['sampled']} sampled — "
        f"support_all={report.adjudication['support_all']}, "
        f"yield={report.adjudication['adjudication_yield']} "
        f"→ {out}/audit_report.json"
    )
    return 0


def _cmd_recovery_plan(args: argparse.Namespace) -> int:
    """``sig-ops recovery-plan`` — the dry-run-only recovery planner (P32.6)."""
    from . import recovery_plan as rp

    report = rp.load_report(args.audit)
    applied: set[str] = set()
    if args.applied:
        applied = _read_id_file(args.applied)
    repairs = None
    if args.repairs:
        repairs = json.loads(Path(args.repairs).read_text(encoding="utf-8"))
    plan = rp.build_recovery_plan(
        report,
        applied_digests=applied,
        repair_instructions=repairs,
        withhold_unverifiable_public=not args.no_withhold_unverifiable,
        free_storage_bytes=args.free_storage_bytes,
        generated_at=None,  # deterministic output
    )
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    plan.write(out / "recovery_plan.json")
    paths = rp.write_live_packet(plan, report, out)
    # The applier's resume file: the digests this plan proposed.
    (out / "plan_digests.txt").write_text("\n".join(rp.plan_digests(plan)) + "\n", encoding="utf-8")
    print(
        "recovery-plan: "
        f"{plan.totals['actions']} actions "
        f"({plan.totals['proposed']} proposed, {plan.totals['already_applied']} "
        f"already-applied, {plan.totals['deferred_ambiguous']} deferred-ambiguous, "
        f"{plan.totals['unrecoverable']} unrecoverable, "
        f"{plan.totals['restricted']} restricted, "
        f"{plan.totals['digest_mismatch']} digest-mismatch), "
        f"{plan.totals['batches']} batch(es) "
        f"→ {out}/recovery_plan.json + {paths['markdown'].name}"
    )
    return 0


def _cmd_recovery_apply(args: argparse.Namespace) -> int:
    """``sig-ops recovery-apply`` — the bounded apply (P32.22)."""
    from . import recovery_apply as ra

    plan = json.loads(Path(args.plan).read_text(encoding="utf-8"))
    audit = json.loads(Path(args.audit).read_text(encoding="utf-8"))

    # --- reconcile + report the scope WITHOUT writing (the default) ---------
    selection = ra.select_actions(
        plan,
        batches=[b.strip() for b in (args.batches or "").split(",") if b.strip()] or None,
        kinds=[k.strip() for k in (args.kinds or "").split(",") if k.strip()] or None,
        claim_ids=sorted(_read_id_file(args.claims)) or None,
        max_actions=args.max_actions,
    )
    problems = ra.reconcile_apply(plan, audit, selection)
    if problems:
        for p in problems:
            print(f"recovery-apply: REFUSED — {p}", file=sys.stderr)
        return 3
    if not args.apply:
        print(
            "recovery-apply (dry reconcile): "
            f"{len(selection.actions)} proposed actions selected "
            f"({len(selection.excluded)} excluded by scope/status), "
            f"batches {list(selection.batches)} — re-run with --apply to execute"
        )
        return 0
    if not args.execution_id or not args.authority:
        print(
            "recovery-apply: --apply requires --execution-id and --authority "
            "(the operator authorization the receipts + dispositions record)",
            file=sys.stderr,
        )
        return 2

    dsn = args.dsn or os.environ.get("SIG_STAGING_DSN") or _cloudsql_dsn_from_parts()
    if not dsn:
        print("recovery-apply: needs --dsn / SIG_STAGING_DSN / SIG_PG_* parts", file=sys.stderr)
        return 2
    try:
        import psycopg
    except ImportError:
        print("recovery-apply: psycopg unavailable", file=sys.stderr)
        return 2

    probe = None
    if args.capture_dir:
        from evidence.ocfl import OcflStore
        from evidence.storage import LocalFileStore

        from . import evidence_audit as ea

        probe = ea.OcflCaptureProbe(
            OcflStore(LocalFileStore(str(args.capture_dir))),
            root_desc=str(args.capture_dir),
        )

    conn = psycopg.connect(dsn, autocommit=True)
    try:
        report = ra.execute_bounded_apply(
            conn,
            plan,
            audit,
            execution_id=str(args.execution_id),
            authority=str(args.authority),
            decided_by=args.decided_by,
            adjudicator=args.adjudicator,
            probe=probe,
            batches=[b.strip() for b in (args.batches or "").split(",") if b.strip()] or None,
            kinds=[k.strip() for k in (args.kinds or "").split(",") if k.strip()] or None,
            claim_ids=sorted(_read_id_file(args.claims)) or None,
            max_actions=args.max_actions,
            code_commit=_git_head(),
            role=args.role or None,
            verify_rerun=bool(args.verify_rerun),
            rematerialize=bool(args.rematerialize),
            generated_at=None,
        )
    except ra.ApplyScopeError as exc:
        print(f"recovery-apply: REFUSED — {exc}", file=sys.stderr)
        conn.rollback()
        conn.close()
        return 3
    if args.out:
        out = Path(args.out)
        paths = ra.write_report(report, out)
        shadow = ra.build_provisional_vs_shadow(code_commit=_git_head())
        (out / "PROVISIONAL_VS_SHADOW.json").write_text(
            json.dumps(shadow, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        (out / "PROVISIONAL_VS_SHADOW.md").write_text(
            ra.render_shadow_markdown(shadow), encoding="utf-8"
        )
        ra.write_apply_return_pass(out, apply_report=report, snapshot=None)
        print(f"recovery-apply: report + packet written under {paths['report'].parent}")
    conn.commit()
    conn.close()
    counts = report["counts"]
    print(
        f"recovery-apply: {report['status']} — {counts.get('applied', 0)} applied, "
        f"{counts.get('conflict_existing', 0)} already-bound, "
        f"{counts.get('skipped', 0)} skipped, {len(report['failures'])} failed "
        f"(+0 rerun verified: {report.get('rerun', {}).get('plus_zero')})"
    )
    return 0 if report["status"] == "complete" else 3


def _cmd_recovery_freeze(args: argparse.Namespace) -> int:
    """``sig-ops recovery-freeze`` — the unpublished HUMAN-H4 snapshot frame."""
    from . import recovery_apply as ra

    apply_report = json.loads(Path(args.apply_report).read_text(encoding="utf-8"))
    plan = json.loads(Path(args.plan).read_text(encoding="utf-8"))
    audit = json.loads(Path(args.audit).read_text(encoding="utf-8"))

    dsn = args.dsn or os.environ.get("SIG_STAGING_DSN") or _cloudsql_dsn_from_parts()
    if not dsn:
        print("recovery-freeze: needs --dsn / SIG_STAGING_DSN / SIG_PG_* parts", file=sys.stderr)
        return 2
    try:
        import psycopg
    except ImportError:
        print("recovery-freeze: psycopg unavailable", file=sys.stderr)
        return 2

    probe = None
    if args.capture_dir:
        from evidence.ocfl import OcflStore
        from evidence.storage import LocalFileStore

        from . import evidence_audit as ea

        probe = ea.OcflCaptureProbe(
            OcflStore(LocalFileStore(str(args.capture_dir))),
            root_desc=str(args.capture_dir),
        )

    adjudications = None
    if args.adjudications:
        adjudications = {
            str(k): str(v)
            for k, v in json.loads(Path(args.adjudications).read_text(encoding="utf-8")).items()
        }
    # The snapshot re-loads the audited population READ-ONLY.
    conn = psycopg.connect(dsn, options="-c default_transaction_read_only=on")
    snapshot = ra.freeze_snapshot(
        conn,
        apply_report=apply_report,
        plan=plan,
        audit=audit,
        probe=probe,
        seed=args.seed,
        sample_size=int(args.sample or 0),
        targeted_ids=_read_id_file(args.targeted),
        adjudications=adjudications,
        code_commit=_git_head(),
        sqitch_head=args.sqitch_head,
        out_dir=args.out,
    )
    conn.close()
    print(
        f"recovery-freeze: snapshot {snapshot['snapshot_digest'][:20]}… — "
        "frozen_unpublished, provisional preview (the HUMAN-H4 frame; "
        "P32.23a owns the release candidate)"
    )
    return 0


def _cmd_recovery_fixture_seed(args: argparse.Namespace) -> int:
    """``sig-ops recovery-fixture-seed`` — seed a deployed TEST spine from the
    committed P32.6 fixture packet (deterministic uuid5 mapping; idempotent)."""
    from . import recovery_fixture as rf

    dsn = args.dsn or os.environ.get("SIG_STAGING_DSN") or _cloudsql_dsn_from_parts()
    if not dsn:
        print(
            "recovery-fixture-seed: needs --dsn / SIG_STAGING_DSN / SIG_PG_* parts",
            file=sys.stderr,
        )
        return 2
    try:
        import psycopg
    except ImportError:
        print("recovery-fixture-seed: psycopg unavailable", file=sys.stderr)
        return 2
    conn = psycopg.connect(dsn)
    try:
        id_map = rf.seed_fixture_spine(conn, args.fixture)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    if args.out:
        out = Path(args.out)
        out.mkdir(parents=True, exist_ok=True)
        (out / "id_map.json").write_text(
            json.dumps(id_map, indent=2, sort_keys=True, default=str) + "\n",
            encoding="utf-8",
        )
        rf.write_remapped_fixtures(id_map, out)
    print(
        f"recovery-fixture-seed: {len(id_map['claims'])} claims, "
        f"{len(id_map['captures'])} captures, {len(id_map['runs'])} runs seeded "
        f"from {args.fixture}"
    )
    return 0


def _cmd_release_candidate(args: argparse.Namespace) -> int:
    """``sig-ops release-candidate`` — the unpublished P32.23a candidate."""
    from . import release_candidate as rc

    snapshot = json.loads(Path(args.snapshot).read_text(encoding="utf-8"))
    plan = json.loads(Path(args.plan).read_text(encoding="utf-8")) if args.plan else None
    audit = json.loads(Path(args.audit).read_text(encoding="utf-8")) if args.audit else None
    apply_report = (
        json.loads(Path(args.apply_report).read_text(encoding="utf-8"))
        if args.apply_report
        else None
    )
    shadow = json.loads(Path(args.shadow).read_text(encoding="utf-8")) if args.shadow else None
    dossier_packets = [json.loads(Path(p).read_text(encoding="utf-8")) for p in args.dossier_packet]

    dsn = args.dsn or os.environ.get("SIG_STAGING_DSN") or _cloudsql_dsn_from_parts()
    if not dsn:
        print(
            "release-candidate: needs --dsn / SIG_STAGING_DSN / SIG_PG_* parts",
            file=sys.stderr,
        )
        return 2
    try:
        import psycopg
    except ImportError:
        print("release-candidate: psycopg unavailable", file=sys.stderr)
        return 2

    conn = psycopg.connect(dsn)
    try:
        manifest = rc.run_candidate(
            conn,
            snapshot=snapshot,
            out_dir=args.out,
            plan=plan,
            audit=audit,
            apply_report=apply_report,
            shadow_report=shadow,
            registry_dir=args.registry,
            as_of=args.as_of,
            role=args.role or None,
            dossier_packets=dossier_packets,
            code_commit=_git_head(),
            sqitch_head=args.sqitch_head,
            renderer_revision=_git_head(),
        )
        conn.commit()
    except rc.CandidateError as exc:
        conn.rollback()
        print(f"release-candidate: REFUSED [{exc.code}] {exc}", file=sys.stderr)
        return 3
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    c = manifest["candidate"]
    print(
        f"release-candidate: identity {str(c['identity_digest'])[:24]}… — "
        f"pub {manifest['release']['publication_id']} staged unpublished, "
        f"materialization +0={manifest['materialization']['plus_zero']}, "
        f"pointer unchanged={manifest['publication_pointer']['unchanged']} "
        f"({args.out})"
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    """Run the `ops` CLI. Returns a process exit code."""
    parser = build_parser()
    raw = list(sys.argv[1:] if argv is None else argv)
    if raw and raw[0] == "exec-host":
        from . import exec_host

        return exec_host.main(raw[1:])
    if raw and raw[0] == "db-login":
        from . import db_logins

        return db_logins.main(raw[1:])
    if raw and raw[0] == "intake-op":
        from . import intake_operation

        return intake_operation.main(raw[1:])
    if raw and raw[0] == "map-acceptance":
        from . import map_acceptance

        return map_acceptance.main(raw[1:])
    if raw and raw[0] == "explore-acceptance":
        from . import explore_acceptance

        return explore_acceptance.main(raw[1:])
    if raw and raw[0] == "transparency-acceptance":
        from . import transparency_acceptance

        return transparency_acceptance.main(raw[1:])
    if raw and raw[0] == "capstone-advocate":
        from . import capstone_advocate

        return capstone_advocate.main(raw[1:])
    if raw and raw[0] == "capstone-journalist":
        from . import capstone_journalist

        return capstone_journalist.main(raw[1:])
    if raw and raw[0] == "capstone-organizer":
        from . import capstone_organizer

        return capstone_organizer.main(raw[1:])
    if raw and raw[0] == "capstone-consolidated":
        from . import capstone_consolidated

        return capstone_consolidated.main(raw[1:])
    if raw and raw[0] == "at-rest":
        from . import at_rest_audit

        return at_rest_audit.main(raw[1:])
    if raw and raw[0] == "quality":
        from . import quality

        return quality.main(raw[1:])
    if raw and raw[0] == "rdc":
        from . import rdc

        return rdc.main(raw[1:])
    if raw and raw[0] == "parser-canary":
        from . import parser_canary

        return parser_canary.main(raw[1:])
    if raw and raw[0] == "held-out":
        from . import held_out_relevance

        return held_out_relevance.main(raw[1:])
    if raw and raw[0] == "release-rehearsal":
        from . import release_rehearsal

        return release_rehearsal.main(raw[1:])
    if raw and raw[0] == "restricted-replica":
        from . import restricted_replica

        return restricted_replica.main(raw[1:])
    if raw and raw[0] == "pg-export-copy":
        from . import pg_export_copy

        return pg_export_copy.main(raw[1:])
    if raw and raw[0] == "security-baseline":
        from . import security_baseline

        return security_baseline.main(raw[1:])
    if raw and raw[0] == "restricted-access":
        from . import restricted_access

        return restricted_access.main(raw[1:])
    if raw and raw[0] == "basemap":
        from . import basemap

        return basemap.main(raw[1:])
    args = parser.parse_args(argv)
    if args.command == "up":
        return _cmd_up(args)
    if args.command == "status":
        return _cmd_status(args)
    if args.command == "down":
        return _cmd_down(args)
    if args.command == "seed":
        return _cmd_seed(args)
    if args.command == "dossier-packet":
        return _cmd_dossier_packet(args)
    if args.command == "dossier-packet-tulsa":
        return _cmd_dossier_packet_tulsa(args)
    if args.command == "dossier-packet-san-diego":
        return _cmd_dossier_packet_san_diego(args)
    if args.command == "dossier-live-pass":
        return _cmd_dossier_live_pass(args)
    if args.command == "dossier-part-viii-clear":
        return _cmd_dossier_part_viii_clear(args)
    if args.command == "seed-correct":
        return _cmd_seed_correct(args)
    if args.command == "egress-report":
        return _cmd_egress_report(args)
    if args.command == "swh-save":
        return _cmd_swh_save(args)
    if args.command == "degraded":
        return _cmd_degraded(args)
    if args.command == "deploy":
        return _cmd_deploy(args)
    if args.command == "publish-web":
        return _cmd_publish_web(args)
    if args.command == "mirror-push":
        return _cmd_mirror_push(args)
    if args.command == "republish-probe":
        return _cmd_republish_probe(args)
    if args.command == "post-cutover-probe":
        return _cmd_post_cutover_probe(args)
    if args.command == "conf-gen-probe":
        return _cmd_conf_gen_probe(args)
    if args.command == "sentinel-scan":
        return _cmd_sentinel_scan(args)
    if args.command == "claim-marker-scan":
        return _cmd_claim_marker_scan(args)
    if args.command == "probe-sweep":
        return _cmd_probe_sweep(args)
    if args.command == "probe-registry":
        return _cmd_probe_registry(args)
    if args.command == "backup-drill":
        return _cmd_backup_drill(args)
    if args.command == "cloudsql-drill":
        return _cmd_cloudsql_drill(args)
    if args.command == "sqitch-rehearsal":
        return _cmd_sqitch_rehearsal(args)
    if args.command == "disposition":
        return _cmd_disposition(args)
    if args.command == "keepalive-check":
        return _cmd_keepalive_check(args)
    if args.command == "probe":
        return _cmd_probe(args)
    if args.command == "probe-hosted":
        return _cmd_probe_hosted(args)
    if args.command == "probe-history":
        return _cmd_probe_history(args)
    if args.command == "slo-readout":
        return _cmd_slo_readout(args)
    if args.command == "observe-gate":
        return _cmd_observe_gate(args)
    if args.command == "scheduled-ingest":
        return _cmd_scheduled_ingest(args)
    if args.command == "replay-ingest":
        return _cmd_replay_ingest(args)
    if args.command == "cadence":
        return _cmd_cadence(args)
    if args.command == "acq-generate":
        from . import acq_gen

        acq_tail: list[str] = []
        for flag, value in (
            ("--plan", args.plan),
            ("--candidates", args.candidates),
            ("--plan-rows", args.plan_rows),
            ("--emit-sources", args.emit_sources),
            ("--emit-targets", args.emit_targets),
            ("--emit-cadence", args.emit_cadence),
            ("--emit-dispositions", args.emit_dispositions),
            ("--emit-manifest", args.emit_manifest),
        ):
            if value is not None:
                acq_tail += [flag, str(value)]
        for rid in args.row:
            acq_tail += ["--row", rid]
        for fam in args.family:
            acq_tail += ["--family", fam]
        if args.check:
            acq_tail.append("--check")
        return acq_gen.main(acq_tail)
    if args.command == "coverage-delta":
        from . import coverage_delta

        cd_tail = ["--format", args.format]
        for flag, value in (
            ("--baseline", args.baseline),
            ("--current", args.current),
            ("--expected", args.expected),
            ("--plan", args.plan),
            ("--candidates", args.candidates),
            ("--from-source-coverage", args.from_source_coverage),
        ):
            if value is not None:
                cd_tail += [flag, str(value)]
        if args.fail_on_unexplained:
            cd_tail.append("--fail-on-unexplained")
        return coverage_delta.main(cd_tail)
    if args.command == "wave-verify":
        from . import wave_verify

        wv_tail = ["--require", args.require]
        for flag, value in (
            ("--plan", args.plan),
            ("--candidates", args.candidates),
            ("--cadence", args.cadence),
            ("--shadow", args.shadow),
            ("--live-runs", args.live_runs),
            ("--er-summary", args.er_summary),
            ("--coverage", args.coverage),
            ("--release", args.release),
        ):
            if value is not None:
                wv_tail += [flag, str(value)]
        for sid in args.source:
            wv_tail += ["--source", sid]
        for sid in args.expect_permitted:
            wv_tail += ["--expect-permitted", sid]
        if args.json:
            wv_tail.append("--json")
        return wave_verify.main(wv_tail)
    if args.command == "live-diff":
        return _cmd_live_diff(args)
    if args.command == "status-publish":
        from .status_publish import run_status_publish

        return run_status_publish(args)
    if args.command == "watch-publish":
        from .watch_publish import run_watch_publish

        return run_watch_publish(args)
    if args.command == "release-cadence":
        from .release_cadence import run_release_cadence

        return run_release_cadence(args)
    if args.command == "dispatch-due":
        return _cmd_dispatch_due(args)
    if args.command == "backfill-run-completions":
        return _cmd_backfill_run_completions(args)
    if args.command == "backfill-run-reports":
        return _cmd_backfill_run_reports(args)
    if args.command == "scheduled-readback":
        return _cmd_scheduled_readback(args)
    if args.command == "scheduled-firstfire":
        return _cmd_scheduled_firstfire(args)
    if args.command == "sink-bench":
        return _cmd_sink_bench(args)
    if args.command == "roll-jobs":
        return _cmd_roll_jobs(args)
    if args.command == "alerts":
        return _cmd_alerts(args)
    if args.command == "alert":
        return _cmd_alert(args)
    if args.command == "alert-serve":
        return _cmd_alert_serve(args)
    if args.command == "ar-cleanup":
        return _cmd_ar_cleanup(args)
    if args.command == "monitoring-defs":
        return _cmd_monitoring_defs(args)
    if args.command == "dashboard":
        return _cmd_dashboard(args)
    if args.command == "evidence-audit":
        return _cmd_evidence_audit(args)
    if args.command == "recovery-plan":
        return _cmd_recovery_plan(args)
    if args.command == "recovery-apply":
        return _cmd_recovery_apply(args)
    if args.command == "recovery-freeze":
        return _cmd_recovery_freeze(args)
    if args.command == "recovery-fixture-seed":
        return _cmd_recovery_fixture_seed(args)
    if args.command == "release-candidate":
        return _cmd_release_candidate(args)
    if args.command == "release-serve":
        return _cmd_release_serve(args)
    if args.command == "renamed-routes":
        from . import renamed_routes

        argv_tail = ["--out", args.out]
        if getattr(args, "dry_run", False):
            argv_tail.append("--dry-run")
        return renamed_routes.main(argv_tail)
    if args.command == "lb-map":
        from . import lb_routes

        argv_tail = [args.map_command]
        for opt in ("live", "project", "declaration", "out"):
            v = getattr(args, opt, None)
            if v is not None:
                argv_tail += [f"--{opt}", str(v)]
        return lb_routes.main(argv_tail)
    if args.command == "iam":
        from . import iam_identities

        argv_tail = [args.iam_command]
        if args.iam_command == "plan":
            if args.declaration is not None:
                argv_tail += ["--declaration", str(args.declaration)]
            if args.cadence is not None:
                argv_tail += ["--cadence", str(args.cadence)]
            argv_tail += ["--leg", args.leg]
            if args.project is not None:
                argv_tail += ["--project", str(args.project)]
            if args.region is not None:
                argv_tail += ["--region", str(args.region)]
            if args.json:
                argv_tail += ["--json"]
        elif args.iam_command == "diff":
            argv_tail += ["--state-dir", args.state_dir, "--project", args.project]
            argv_tail += ["--leg", args.leg]
            if args.compute_sa is not None:
                argv_tail += ["--compute-sa", str(args.compute_sa)]
            if args.declaration is not None:
                argv_tail += ["--declaration", str(args.declaration)]
            if args.cadence is not None:
                argv_tail += ["--cadence", str(args.cadence)]
        else:
            argv_tail += ["--pre", args.pre, "--post", args.post]
        return iam_identities.main(argv_tail)
    if args.command == "web-conf":
        from . import web_conf

        argv_tail = ["--out-dir", args.out_dir]
        if args.api_base is not None:
            argv_tail += ["--api-base", args.api_base]
        if args.release_label is not None:
            argv_tail += ["--release-label", args.release_label]
        if args.release_pub is not None:
            argv_tail += ["--release-pub", args.release_pub]
        if args.conf_gen is not None:
            argv_tail += ["--conf-gen", args.conf_gen]
        return web_conf.main(argv_tail)
    if args.command == "route-compare":
        from . import route_compare

        argv_tail = [args.rc_command]
        if args.rc_command == "capture":
            argv_tail += ["--base", args.base, "--out", args.out]
            if args.allowlist is not None:
                argv_tail += ["--allowlist", args.allowlist]
        else:
            argv_tail += ["--a", args.a, "--b", args.b]
        return route_compare.main(argv_tail)
    if args.command == "journey-verify":
        return _cmd_journey_verify(args)
    if args.command == "journey-intake":
        return _cmd_journey_intake(args)
    if args.command == "release-publish":
        return _cmd_release_publish(args)
    if args.command == "release":
        return _cmd_release(args)
    if args.command == "deletion":
        return _cmd_deletion(args)
    if args.command == "composed-verify":
        return _cmd_composed_verify(args)
    if args.command == "roll-gate":
        from . import roll_gate

        return roll_gate.main(["--inputs", args.inputs] + (["--out", args.out] if args.out else []))
    if args.command == "wave-a-gate":
        from . import wave_a

        return wave_a.gate_main(
            ["--inputs", args.inputs] + (["--out", args.out] if args.out else [])
        )
    if args.command == "wave-a-plan":
        from . import wave_a

        return wave_a.plan_main(["--json"] if args.json else [])
    if args.command == "wave-b-gate":
        from . import wave_b

        return wave_b.gate_main(
            ["--inputs", args.inputs] + (["--out", args.out] if args.out else [])
        )
    if args.command == "wave-b-plan":
        from . import wave_b

        return wave_b.plan_main(["--json"] if args.json else [])
    if args.command == "wave-c-gate":
        from . import wave_c

        return wave_c.gate_main(
            ["--inputs", args.inputs] + (["--out", args.out] if args.out else [])
        )
    if args.command == "wave-c-plan":
        from . import wave_c

        return wave_c.plan_main(["--json"] if args.json else [])
    if args.command == "wave-d-gate":
        from . import wave_d

        return wave_d.gate_main(
            ["--inputs", args.inputs] + (["--out", args.out] if args.out else [])
        )
    if args.command == "wave-d-plan":
        from . import wave_d

        return wave_d.plan_main(["--json"] if args.json else [])
    if args.command == "acceptance-sweep":
        from . import acceptance

        tail: list[str] = []
        if args.check:
            tail.append("--check")
        if args.inputs:
            tail += ["--inputs", args.inputs]
        if args.map_path:
            tail += ["--map", args.map_path]
        if args.at:
            tail += ["--at", args.at]
        if args.handle_list:
            tail += ["--handle-list", args.handle_list]
        if args.record_out:
            tail += ["--record-out", args.record_out]
        if args.sitemap_url:
            tail += ["--sitemap-url", args.sitemap_url]
        tail += ["--max-pages", str(args.max_pages)]
        for opt, vals in (
            ("--site-url", args.site_url),
            ("--api-url", args.api_url),
            ("--tile-url", args.tile_url),
            ("--export-dir", args.export_dir),
            ("--tiles-dir", args.tiles_dir),
            ("--build-dir", args.build_dir),
        ):
            for v in vals:
                tail += [opt, v]
        if args.cadence:
            tail += ["--cadence", args.cadence]
        if args.listing_file:
            tail += ["--listing-file", args.listing_file]
        if args.reads_file:
            tail += ["--reads-file", args.reads_file]
        return acceptance.main(tail)
    if args.command == "acceptance-sweep-11b":
        from . import acceptance_11b

        tail = []
        if args.check:
            tail.append("--check")
        if args.inputs:
            tail += ["--inputs", args.inputs]
        if args.map_path:
            tail += ["--map", args.map_path]
        if args.at:
            tail += ["--at", args.at]
        if args.routes_file:
            tail += ["--routes-file", args.routes_file]
        if args.site_base:
            tail += ["--site-base", args.site_base]
        if args.record_out:
            tail += ["--record-out", args.record_out]
        if args.network_url:
            tail += ["--network-url", args.network_url]
        if args.reads_file:
            tail += ["--reads-file", args.reads_file]
        for opt, vals in (
            ("--release-url", args.release_url),
            ("--search-url", args.search_url),
            ("--withdrawal-alias", args.withdrawal_alias),
            ("--dossier", args.dossier),
            ("--tile-url", args.tile_url),
            ("--parity", args.parity),
            ("--disclosure", args.disclosure),
        ):
            for v in vals:
                tail += [opt, v]
        return acceptance_11b.main(tail)
    if args.command == "acceptance-sweep-11c":
        from . import acceptance_11c

        tail = []
        if args.check:
            tail.append("--check")
        if args.inputs:
            tail += ["--inputs", args.inputs]
        if args.map_path:
            tail += ["--map", args.map_path]
        if args.at:
            tail += ["--at", args.at]
        if args.routes_file:
            tail += ["--routes-file", args.routes_file]
        if args.site_base:
            tail += ["--site-base", args.site_base]
        if args.record_out:
            tail += ["--record-out", args.record_out]
        if args.network_url:
            tail += ["--network-url", args.network_url]
        if args.reads_file:
            tail += ["--reads-file", args.reads_file]
        for opt, vals in (
            ("--release-url", args.release_url),
            ("--route", args.route),
            ("--budget", args.budget),
            ("--label-page", args.label_page),
            ("--changelog-url", args.changelog_url),
            ("--mirror-url", args.mirror_url),
            ("--search-url", args.search_url),
            ("--search-resolve", args.search_resolve),
            ("--ratelimit-url", args.ratelimit_url),
            ("--withdrawal-alias", args.withdrawal_alias),
            ("--dossier", args.dossier),
            ("--tile-url", args.tile_url),
            ("--parity", args.parity),
            ("--disclosure", args.disclosure),
        ):
            for v in vals:
                tail += [opt, v]
        return acceptance_11c.main(tail)
    parser.print_help()
    return 0


def _cmd_release_serve(args: argparse.Namespace) -> int:
    from . import release_serving

    if args.serve_command == "apply":
        return release_serving.main_apply(args.registry, args.staged)
    if args.serve_command == "check":
        return release_serving.main_check(args.registry, args.route)
    return 2


def _cmd_journey_verify(args: argparse.Namespace) -> int:
    from . import journey_verify

    portfolio = journey_verify.run_portfolio(
        candidate_dir=args.candidate,
        out_dir=args.out,
        intake_proof=args.intake_proof,
        renderer_revision=args.renderer,
    )
    summary = portfolio["summary"]
    counts = summary["counts"]
    print(
        f"sig-ops journey-verify: verdict={portfolio['verdict']} "
        f"(checks={summary['total']}: {counts['pass']} pass, "
        f"{counts['verified_by_test']} verified-by-test, "
        f"{counts['deferred']} deferred, {counts['not_applicable']} n/a, "
        f"{counts['fail']} fail)"
    )
    for check in portfolio["checks"]:
        if check["status"] == "fail":
            print(
                f"  FAIL {check['id']}: {check['detail']}\n"
                f"       owner={check['owner']} landing={check['landing']}"
            )
    return 0 if portfolio["verdict"] == "pass" else 1


def _cmd_release(args: argparse.Namespace) -> int:
    """P35.53 (REL-03a): dispatch one `sig-ops release <verb>` — the module
    owns the lock/journal/store; this wrapper owns the exit code."""
    from . import release_pipeline

    try:
        result = release_pipeline.run_verb(args)
    except release_pipeline.PipelineError as exc:
        print(
            f"sig-ops release {args.release_command}: REFUSED [{exc.code}] — {exc}", file=sys.stderr
        )
        return 3 if exc.code == "lock-held" else 2
    verb = args.release_command
    if verb == "status":
        print(
            f"sig-ops release status: state={result['state']} "
            f"history={' → '.join(result['history']) or '—'} "
            f"(events={result['events']}, lock_held={result['lock_held']})"
        )
        if result.get("latest"):
            print(f"  latest: {result['latest'].get('publication_id')}")
        if result.get("event"):
            print(f"  event: {result['event']}")
        return 0
    parts = [f"sig-ops release {verb}"]
    if result.get("dry_run"):
        parts.append("DRY-RUN (no write — pass --apply)")
        for step in result.get("plan") or []:
            parts.append(f"  plan: {step}")
    else:
        parts.append("applied")
    if result.get("publication_id"):
        parts.append(f"pub={result['publication_id']}")
    if result.get("event"):
        parts.append(f"event={result['event']}")
    for key in ("label", "verdict", "class", "t0"):
        if result.get(key):
            parts.append(f"{key}={result[key]}")
    print(
        ": ".join(parts) if verb == "status" else "\n".join([parts[0] + ": " + " ".join(parts[1:])])
    )
    return 0


def _deletion_stores(args: argparse.Namespace) -> dict:
    """Bind the three object surfaces an order may name — each only when the
    option/env names it (an absent binding refuses at execute/verify, never
    guesses)."""
    from . import release_pipeline

    stores: dict = {}
    mapping = (
        ("evidence_objects", args.evidence_store, "SIG_EVIDENCE_STORE"),
        ("restricted_objects", args.restricted_store, "SIG_RESTRICTED_STORE"),
        ("derived_artifacts", args.artifact_store, "SIG_DERIVED_STORE"),
    )
    for kind, opt, env in mapping:
        uri = opt or os.environ.get(env)
        if uri:
            stores[kind] = release_pipeline.open_store(uri)
    return stores


def _cmd_deletion(args: argparse.Namespace) -> int:
    """P37.71 (WV-06/WV-11): the operator-only true-deletion verb family."""
    from . import operator_deletion as od
    from . import probe_run, release_pipeline

    registry_uri = args.registry or os.environ.get("SIG_RELEASE_REGISTRY")
    if not registry_uri:
        print("sig-ops deletion: --registry (or SIG_RELEASE_REGISTRY) is required", file=sys.stderr)
        return 2
    registry = release_pipeline.open_store(registry_uri)
    stores = _deletion_stores(args)
    try:
        order = od.load_order(args.order)
        if args.deletion_command == "plan":
            plan = od.plan_deletion(order, stores)
            print(json.dumps(plan, indent=2, sort_keys=True))
            return 0
        if args.deletion_command == "execute":
            out = od.execute_deletion(
                order,
                registry=registry,
                authority=args.authority,
                stores=stores,
                dsn=args.dsn or os.environ.get("SIG_SPINE_DSN"),
            )
            print(
                f"sig-ops deletion execute: applied order={out['order_id']} "
                f"operation={out['operation']} "
                f"tombstone={out['tombstone']['tombstone_id']} "
                f"decision_entry={out['decision_entry']['decision_id']}"
            )
            return 0
        if args.deletion_command == "verify":

            def _claim_absent(dsn: str, claim_id: str) -> bool:
                import psycopg

                with psycopg.connect(dsn) as c:
                    row = c.execute(
                        "SELECT 1 FROM claim WHERE claim_id = %s", (claim_id,)
                    ).fetchone()
                return row is None

            dsn = args.dsn or os.environ.get("SIG_SPINE_DSN")
            record = od.verify_deletion(
                order,
                stores=stores,
                dsn=dsn,
                claim_absent_fn=_claim_absent if dsn else None,
            )
            if args.record_out:
                from pathlib import Path

                digest = probe_run.write_record(record, Path(args.record_out))
                print(
                    f"sig-ops deletion verify: overall={record['overall']} "
                    f"(record {args.record_out} sha256:{digest[:16]}…)"
                )
            else:
                print(json.dumps(record, indent=2, sort_keys=True))
            return 0 if record["overall"] == "pass" else 1
    except release_pipeline.PipelineError as exc:
        print(
            f"sig-ops deletion {args.deletion_command}: REFUSED [{exc.code}] — {exc}",
            file=sys.stderr,
        )
        return 2
    except Exception as exc:  # noqa: BLE001 - a delete path fails LOUD
        print(f"sig-ops deletion {args.deletion_command}: FAILED — {exc}", file=sys.stderr)
        return 1
    return 2


def _cmd_release_publish(args: argparse.Namespace) -> int:
    from . import release_publish_verify

    proof = release_publish_verify.run(
        candidate_dir=args.candidate,
        out_dir=args.out,
        prior_export_dir=args.prior_export,
        gate_readout=args.gate_readout,
    )
    counts = proof["counts"]
    subject = proof.get("subject") or {}
    print(
        f"sig-ops release-publish: verdict={proof['verdict']} "
        f"(checks={proof['total_checks']}: {counts['pass']} pass, "
        f"{counts['fail']} fail, {counts['deferred']} deferred, "
        f"{counts['not_applicable']} n/a)"
    )
    if subject.get("posture"):
        print(f"  posture: {subject['posture']}")
    for check in proof["checks"]:
        if check["status"] == "fail":
            print(
                f"  FAIL {check['id']}: {check['detail']}\n"
                f"       owner={check['owner']} landing={check['landing']}"
            )
    return 0 if proof["verdict"] == "pass" else 1


def _cmd_composed_verify(args: argparse.Namespace) -> int:
    from . import composed_verify

    try:
        proof = composed_verify.run_composed_verification(
            args.dsn or default_dsn(),
            out_dir=args.out,
            renderer_revision=args.renderer,
        )
    except Exception as exc:  # noqa: BLE001 - an unusable DSN fails LOUD
        print(
            f"sig-ops composed-verify: UNAVAILABLE — {type(exc).__name__}: {exc}", file=sys.stderr
        )
        return 1
    n_checks = sum(len(leg["checks"]) for leg in proof["legs"])
    n_ok = sum(1 for leg in proof["legs"] for c in leg["checks"] if c["ok"])
    print(
        f"sig-ops composed-verify: verdict={proof['verdict']} "
        f"({n_ok}/{n_checks} checks) publication={proof['release'].get('publication_id')}"
    )
    for leg in proof["legs"]:
        for c in leg["checks"]:
            if not c["ok"]:
                print(f"  FAIL {leg['leg']}::{c['check']}: {c['detail']}", file=sys.stderr)
    return 0 if proof["verdict"] == "pass" else 1


def _cmd_journey_intake(args: argparse.Namespace) -> int:
    from . import journey_verify

    if not args.publication:
        print("journey-intake: --publication is required (the cited release id)", file=sys.stderr)
        return 2
    proof = journey_verify.run_intake_journey(
        dsn=args.dsn or default_dsn(),
        publication_id=args.publication,
        record_key_value=args.record,
        report_key=args.key,
    )
    body = json.dumps(proof, indent=2, sort_keys=True, default=str)
    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(body + "\n")
        print(f"sig-ops journey-intake: proof at {out}")
    else:
        print(body)
    failed = [s for s in proof["steps"] if not s.get("ok")]
    for step in failed:
        print(f"  FAIL {step['step']}: {step['detail']}", file=sys.stderr)
    return 0 if not failed else 1
