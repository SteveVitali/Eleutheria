# SPDX-License-Identifier: Apache-2.0
# Copyright (C) 2026 The SIG project. Code is Apache-2.0; data and documentation
# carry per-artifact licences — see LICENSE and docs/2_canonical_design_spec.md §42.
"""Plain-CLI entry point for the `exports` stage (SIG-ENG-013).

Every pipeline stage MUST be invocable as a plain CLI. P02.3 adds `provo`, which
serialises a PROV-O lineage document (§21.6). P14.2 adds `build`, which builds a
versioned, licence-computed bulk-export release (§38) from a JSON build request,
writes every artifact + the manifest to an output directory, and optionally performs a
dry-run Zenodo deposit (concept + version DOIs). With no sub-command the CLI prints help
and exits 0 (the SIG-ENG-013 skeleton contract).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime
from pathlib import Path
from typing import cast

from . import __version__


def build_parser() -> argparse.ArgumentParser:
    """Return the argument parser for the `exports` stage."""
    parser = argparse.ArgumentParser(
        prog="sig-exports",
        description="SIG exports stage.",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
    )
    subparsers = parser.add_subparsers(dest="command")

    provo = subparsers.add_parser(
        "provo",
        help="Serialise an ingest-run lineage batch as PROV-O (SIG-INGEST-016).",
    )
    provo.add_argument(
        "lineage_json",
        help="Path to a lineage JSON document (see exports.provo.Lineage fields).",
    )
    provo.add_argument(
        "--format",
        default="turtle",
        help="rdflib serialisation format (turtle, nt, json-ld). Default: turtle.",
    )

    build = subparsers.add_parser(
        "build",
        help="Build a versioned, licence-computed bulk-export release (SIG-EXPORT-*).",
    )
    build.add_argument(
        "request_json",
        nargs="?",
        default=None,
        help="Path to an export build-request JSON (see exports.bundle_io fields). "
        "Optional when --jurisdiction is given (a jurisdiction request is built in-code).",
    )
    build.add_argument(
        "--jurisdiction",
        default=None,
        help="Build a jurisdiction release from the committed slice (P21.4): the licence "
        "compartments (ODbL osm_physical + CC-BY sig_graph) AND web/dossiers.json — the "
        "web-shaped dossier bundle the static site is built from (SIG_DATA_SOURCE=export).",
    )
    build.add_argument(
        "--from-spine",
        action="store_true",
        help="Build the REAL national export by reading the shaped spine (P27.4): every "
        "public-surface artifact to the frozen P27.1 contracts, licence-compartmented + "
        "gate-checked. Mutually exclusive with request_json/--jurisdiction; requires --dsn.",
    )
    build.add_argument(
        "--dsn",
        default=None,
        help="PostgreSQL DSN for the spine (required with --from-spine) — OMIT the password "
        "(libpq reads PGPASSWORD from the environment). Read-only: the export runs in a "
        "READ ONLY session (REPEATABLE READ snapshot over shaping + the supplementary reads).",
    )
    build.add_argument(
        "--as-of",
        default=None,
        help="Logical as-of label for the spine snapshot (default: the UTC build time).",
    )
    build.add_argument(
        "--belief",
        default=None,
        help="Assertion-time belief instant to pin the read to (ISO-8601; §9.4). Default: current.",
    )
    build.add_argument(
        "--replay",
        default=None,
        metavar="REASON",
        help="With --from-spine: declare a Class-S rebuild of a historical "
        "snapshot (required for a typed --as-of on an earlier UTC day; forces "
        "environment=replay so the build can never mint a fresh live-class id).",
    )
    build.add_argument(
        "--emergency",
        default=None,
        metavar="REASON",
        help="With --from-spine: the emergency-takedown reason that lifts the "
        "AR-3 frozen-window refusal (recorded on the run).",
    )
    build.add_argument(
        "--window-exception",
        default=None,
        metavar="REF",
        help="With --from-spine (ADR-263): a scoped, operator-signed AR-3 window "
        "exception, exactly 'ADR-NNN @ YYYY-MM-DDTHH:MMZ' (the governing ADR + its "
        "signed GATE DECISIONS row, e.g. 'ADR-263 @ 2026-12-06T23:17Z'). Lifts ONLY "
        "the monthly batch window — never the daily 03:00–06:30Z band — and is "
        "recorded on the run. Not a takedown: --emergency stays reserved for those.",
    )
    build.add_argument(
        "--environment",
        default=None,
        choices=["production", "staging", "fixture", "replay"],
        help="With --from-spine: the declared environment (default production; "
        "--replay forces replay). Rides the export manifest into the v2 descriptor.",
    )
    build.add_argument(
        "--skip-host-clock-check",
        action="store_true",
        help="With --from-spine: skip the remote-Date host-clock sanity check "
        "(the skip is declared on the run, never silent).",
    )
    build.add_argument(
        "--host-clock-url",
        default=None,
        help="With --from-spine: the HTTPS endpoint whose Date header the host "
        "clock is checked against (default: release_identity.HOST_CLOCK_URL).",
    )
    build.add_argument(
        "--note",
        default="",
        help='Free-text provenance note (e.g. "OSM land in flight — provisional as-of").',
    )
    build.add_argument(
        "--out",
        required=True,
        help="Output directory the release artifacts + manifest are written to.",
    )
    build.add_argument(
        "--zenodo-dry-run",
        action="store_true",
        help="Perform an offline (deterministic) Zenodo deposit and print the DOIs.",
    )
    build.add_argument(
        "--store",
        help="Object-store provider:bucket for a distribution plan (e.g. cloudflare-r2:sig). "
        "A metered-egress provider fails the build (SIG-EXPORT-008).",
    )
    build.add_argument("--base-url", default="", help="Object-store base URL for the plan.")
    build.add_argument("--cdn-url", default="", help="CDN base URL for the plan.")
    build.add_argument(
        "--dossier-packets",
        action="append",
        default=None,
        help="With --from-spine: a sig.dossier-packet/1 JSON path (repeatable); "
        "the reviewed research-dossier portfolio is composed and emitted as "
        "web/research_dossiers.json (P32.17, SIG-DOS-001/002).",
    )
    build.add_argument(
        "--boundary-pack",
        help="With --from-spine: a staged sig.boundary-pack/1 directory "
        "(P35.17). Placement runs only when both --boundary-pack and "
        "--jurisdiction-registry are given; the pack is re-verified and "
        "cross-bound to the registry before any record is placed "
        "(P35.19 / placement@1, K4 §4.4 — a failed check refuses the export).",
    )
    build.add_argument(
        "--jurisdiction-registry",
        help="With --from-spine: the sig.jurisdiction-registry/1 document "
        "derived from the boundary pack (P35.17). Required with "
        "--boundary-pack.",
    )
    build.add_argument(
        "--boundary-spec",
        help="With --from-spine: the sig.boundary-pack/1 spec TOML the "
        "registry/placement layer vocabulary is read from (defaults to the "
        "committed exports/data/boundary_pack.toml).",
    )
    build.add_argument(
        "--diagnostic-collect-errors",
        action="store_true",
        help="With --from-spine (D-P37.68d-3): a DIAGNOSTIC build that records each "
        "failing stage / dossier / compartment and continues instead of failing fast. "
        "The export is marked (a DIAGNOSTIC file + manifest 'diagnostic': true), is "
        "never signed, and every release/cut/publish path refuses it; the error list "
        "+ stage timings land in diagnostic-report/errors.json (counts only, no row data). "
        "Exits 4 when any error was collected, 0 when none.",
    )

    deposit = subparsers.add_parser(
        "deposit",
        help="Deposit a built export to Zenodo (SIG-EXPORT-002). --dry-run is the default.",
    )
    deposit.add_argument("--in", dest="in_dir", required=True, help="A built export directory.")
    deposit.add_argument(
        "--sandbox",
        action="store_true",
        help="Target sandbox.zenodo.org (a REAL sandbox deposit unless --dry-run); needs "
        "SIG_ZENODO_SANDBOX_TOKEN. Without --sandbox/--production the deposit is "
        "always offline (dry-run).",
    )
    deposit.add_argument(
        "--production",
        action="store_true",
        help="Target zenodo.org (a REAL production deposit — irreversible); needs "
        "SIG_ZENODO_TOKEN and is an operator action only (OP-19 / HG-07 / OM-20 — "
        "never pre-authorised). Conflicts with --sandbox.",
    )
    deposit.add_argument(
        "--dry-run",
        action="store_true",
        help="Force an offline deterministic deposit (FakeZenodoTransport); no network.",
    )
    deposit.add_argument(
        "--deposits-md",
        default="docs/build/reports/DEPOSITS.md",
        help="The append-only deposit ledger to record the DOIs in.",
    )

    package = subparsers.add_parser(
        "deposit-package",
        help="Assemble the Zenodo production deposit package — openly licensed "
        "compartments only (P37.55, D-J3-9; the manual publish is OP-19).",
    )
    package.add_argument("--in", dest="in_dir", required=True, help="A built export directory.")
    package.add_argument(
        "--out",
        dest="out_dir",
        required=True,
        help="The package directory to write (filtered manifest + digests + descriptor).",
    )
    package.add_argument(
        "--report",
        default=None,
        help="Write the sig.deposit-package/1 accounting JSON here.",
    )

    tiles = subparsers.add_parser(
        "tiles",
        help=(
            "Render a GeoJSON layer to PMTiles, or 'verify' a built export's "
            "tiles (sig.map-tiles/2)."
        ),
    )
    tiles.add_argument(
        "verb",
        nargs="?",
        choices=["verify"],
        help="'verify' runs the sig.map-tiles/2 checks over a built export dir (ADR-156).",
    )
    tiles.add_argument(
        "--in",
        dest="in_geojson",
        help="Render: input GeoJSON export. Verify: the built export directory.",
    )
    tiles.add_argument("--out", help="Render: output PMTiles path.")
    tiles.add_argument("--layer", default="devices", help="Vector layer id (default: devices).")
    tiles.add_argument(
        "--license", default="ODbL-1.0", help="Layer SPDX licence (default ODbL-1.0)."
    )

    torrent = subparsers.add_parser(
        "torrent",
        help="Produce a .torrent for a bulk artifact (pure-Python bencode, SIG-EXPORT-009).",
    )
    torrent.add_argument("--in", dest="in_file", required=True, help="The artifact to seed.")
    torrent.add_argument(
        "--out", default=None, help="Output .torrent path (default: <in>.torrent)."
    )
    torrent.add_argument(
        "--tracker", action="append", default=[], help="Announce URL (repeatable; may be omitted)."
    )

    audit = subparsers.add_parser(
        "audit",
        help="Read-only public-surface data & rights audit over the spine (P27.1, LAUNCH.1).",
    )
    audit.add_argument(
        "--dsn",
        required=True,
        help="PostgreSQL DSN for the spine, e.g. postgresql://sig@127.0.0.1:5433/sig — OMIT the "
        "password (libpq reads PGPASSWORD from the environment; secrets never on the command line "
        "or in a recorded file). Read-only: the audit runs in a READ ONLY session.",
    )
    audit.add_argument(
        "--as-of",
        default=None,
        help="Logical as-of label for the snapshot (default: the UTC generation time). The verb "
        "also records generated_at; both are printed so a snapshot states which spine state it is.",
    )
    audit.add_argument(
        "--note",
        default="",
        help='Free-text provenance note (e.g. "OSM land in flight — provisional snapshot").',
    )
    audit.add_argument(
        "--json-out", default=None, help="Write the deterministic JSON audit to this path."
    )
    audit.add_argument(
        "--markdown-out",
        default=None,
        help="Write the Markdown audit (PUBLIC_SURFACE_AUDIT.md body) to this path.",
    )
    audit.add_argument(
        "--settled",
        action="store_true",
        help="Label the snapshot SETTLED (P30.1): assert ONLY after the land the audit waited on "
        "has completed and been verified; drops the in-flight caveat, keeps as-of + denominators.",
    )
    audit.add_argument(
        "--format",
        choices=("json", "markdown"),
        default="json",
        help="What to print to stdout (default: json).",
    )

    shape = subparsers.add_parser(
        "shape",
        help="Compute-on-read export data-shaping over the spine (P27.3, LAUNCH.3): "
        "point geometry, jurisdiction grouping, observation-level dedup framing, and "
        "coverage aggregates — the shaped dataset P27.4 emits from. Read-only.",
    )
    shape.add_argument(
        "--dsn",
        required=True,
        help="PostgreSQL DSN for the spine — OMIT the password (libpq reads "
        "PGPASSWORD from the environment; secrets never on the command line or in a "
        "recorded file). Read-only: shaping runs in a READ ONLY session.",
    )
    shape.add_argument(
        "--as-of",
        default=None,
        help="Logical as-of label for the snapshot (default: the UTC generation time).",
    )
    shape.add_argument(
        "--note",
        default="",
        help='Free-text provenance note (e.g. "OSM land in flight — provisional").',
    )
    shape.add_argument(
        "--out",
        required=True,
        help="Directory the shaped dataset is written to (sites.geojson, sites.json, "
        "jurisdictions.json, coverage.json, sources.json, sharing_edges.json, "
        "manifest.json). This is the shaped intermediate, not the export bundle.",
    )

    downloads = subparsers.add_parser(
        "downloads", help="Downloads-center integrity: verify an export dir."
    )
    dsub = downloads.add_subparsers(dest="verb", required=True)
    dver = dsub.add_parser("verify", help="Verify SHA256SUMS + minisig over an export dir.")
    dver.add_argument("--in", dest="indir", required=True)

    push = subparsers.add_parser(
        "push",
        help="Upload a built export to an S3-compatible store under content-hash keys.",
    )
    push.add_argument("--in", dest="in_dir", required=True, help="A built export directory.")
    push.add_argument("--store", required=True, help="s3://bucket or provider:bucket target.")
    push.add_argument(
        "--endpoint-url", default=None, help="S3-compatible endpoint (SIG_OBJECT_STORE_URL)."
    )
    push.add_argument(
        "--provider",
        default="cloudflare-r2",
        help="Egress provider for the SIG-EXPORT-008 gate (default cloudflare-r2, zero-egress).",
    )

    raw_arch = subparsers.add_parser(
        "raw-archive",
        help="P37.36 (TX-12 / SIG-TRANSP-020): the raw-ok archive lane — "
        "build raw/<multihash> objects + raw/index.json for raw-ok sources "
        "after the Part VIII byte screen.",
    )
    rasub = raw_arch.add_subparsers(dest="verb", required=True)
    rab = rasub.add_parser("build", help="Build the raw archive over a capture set.")
    rab.add_argument("--captures", required=True, help="JSONL of capture rows.")
    rab.add_argument("--lanes", required=True, help="JSON map source_id → {lane, part_viii_class}.")
    rab.add_argument(
        "--bytes", dest="bytes_dir", required=True, help="Directory of digest-named byte objects."
    )
    rab.add_argument(
        "--declaration",
        default=None,
        help="sig.at-rest-audit-decl/1 TOML (default ops/at_rest_audit.toml).",
    )
    rab.add_argument("-o", "--out", required=True, help="Output dir for raw/ + raw/index.json.")

    release = subparsers.add_parser(
        "release",
        help="P32.13 (SIG-FIND-001/002): immutable release namespaces, record "
        "routes, validation, activation, rollback, withdrawals, and the legacy "
        "historical-selector resolver — OFFLINE tooling only; publication "
        "stays with GATE-G3.",
    )
    rsub = release.add_subparsers(dest="release_command", required=True)

    rbuild = rsub.add_parser("build", help="Build an immutable release from an export dir.")
    rbuild.add_argument("--export-dir", required=True)
    rbuild.add_argument("--out", required=True)
    rbuild.add_argument(
        "--schema-version",
        type=int,
        choices=[1, 2],
        default=2,
        help="The descriptor schema to emit (P35.12: v2 is the release "
        "identity contract; v1 stays buildable for parity/replay).",
    )
    rbuild.add_argument(
        "--renderer-revision",
        default=None,
        help="(v1 descriptors only) the renderer code revision (a git sha) "
        "bound into the descriptor — an intentional identity input, never "
        "auto-detected. v2 carries one code identity (code.commit).",
    )
    rbuild.add_argument(
        "--labels-registry",
        default=None,
        help="(v2) the release-registry root holding labels.json — the human "
        "label is allocated under its lock (sig-YYYY-MM-DD.N).",
    )
    rbuild.add_argument(
        "--label",
        default=None,
        help="(v2) a pre-allocated sig-YYYY-MM-DD.N label — validated against "
        "the snapshot date, never trusted (the label date is the data date).",
    )
    rbuild.add_argument(
        "--environment",
        default=None,
        choices=["production", "staging", "fixture", "replay"],
        help="(v2) the declared environment (default: the export manifest's, else fixture).",
    )
    rbuild.add_argument(
        "--boundaries-root",
        default=None,
        help="(v2) the JUR-01 jurisdiction-boundaries content root (recorded, "
        "may be declared-empty until row 297 supplies it).",
    )
    rbuild.add_argument(
        "--built-at",
        default=None,
        help="(v2) override the build instant — replay/test seam only; the "
        "real path stamps its own clock (ISO-8601).",
    )
    rbuild.add_argument(
        "--disclosures-toml",
        default=None,
        help="(v2) a sig.disclosures/1 TOML to digest into the descriptor "
        "(default: ops/disclosures.toml).",
    )
    rbuild.add_argument("--page-size", type=int, default=50)
    rbuild.add_argument(
        "--changes-against",
        default=None,
        help="(P36.67 / TX-14) the previous activated release to diff "
        "against — a built release dir, a registry root (the latest "
        "pointer resolves the previous publication), or a staged tree. "
        "Absent: the first release's baseline (every record added).",
    )
    rbuild.add_argument(
        "--previous-publication",
        default=None,
        help="the previous release's publication id when --changes-against "
        "cannot resolve it unambiguously.",
    )
    rbuild.add_argument(
        "--previous-export-dir",
        default=None,
        help="the previous release's export dir (its transparency/sources.json "
        "drives the per-source added/retired/newly-failing/lane-changed "
        "classes; absent → the honest not_evaluable source section).",
    )

    rval = rsub.add_parser("validate", help="Re-verify a built release's integrity manifest.")
    rval.add_argument("--release", required=True)

    ract = rsub.add_parser(
        "activate", help="Validate + stage + flip the latest pointer (idempotent)."
    )
    ract.add_argument("--registry", required=True)
    ract.add_argument("--release", required=True)

    rprom = rsub.add_parser(
        "promote",
        help="P35.12 (SIG-REL-002): the promotion gate — activate ONLY a "
        "complete sig.publication-descriptor/2 candidate on a clean, pushed "
        "tree; every refusal is named, nothing partial activates.",
    )
    rprom.add_argument("--registry", required=True)
    rprom.add_argument("--release", required=True)
    rprom.add_argument(
        "--repo",
        default=None,
        help="The checkout whose tree/commit the live probes read (default: "
        "the repo this source tree sits in).",
    )

    rlab = rsub.add_parser(
        "label-allocate",
        help="P35.12 (SIG-REL-001): allocate the next sig-YYYY-MM-DD.N label "
        "under the registry lock (the date derives from --as-of).",
    )
    rlab.add_argument("--registry", required=True)
    rlab.add_argument(
        "--as-of",
        required=True,
        help="The snapshot.as_of_world instant the label's date derives from.",
    )
    rlab.add_argument(
        "--environment",
        default=None,
        choices=["production", "staging", "fixture", "replay"],
    )

    rback = rsub.add_parser(
        "rollback", help="Flip the latest pointer to an earlier activated release."
    )
    rback.add_argument("--registry", required=True)
    rback.add_argument("--publication", required=True)

    rwith = rsub.add_parser(
        "withdraw",
        help="Append a P32.5 disposition row to the withdrawal registry and "
        "re-apply the barrier to the staged tree.",
    )
    rwith.add_argument("--registry", required=True)
    rwith.add_argument(
        "--target-kind",
        required=True,
        choices=["entity", "claim", "artifact", "release_artifact"],
    )
    rwith.add_argument("--target-id", required=True)
    rwith.add_argument(
        "--disposition",
        required=True,
        choices=["allow", "withhold", "restrict", "withdraw"],
    )
    rwith.add_argument(
        "--reason",
        required=True,
        choices=[
            "pending_publication_review",
            "withheld_after_review",
            "rights_withdrawal",
            "safety_withdrawal",
            "policy_restriction",
            "suppressed",
        ],
    )
    rwith.add_argument("--authority", required=True)
    rwith.add_argument(
        "--decided-at",
        default=None,
        help="Replay/migration input only — an already-recorded instant; a "
        "fresh write stamps its own time.",
    )
    rwith.add_argument("--evidence-claim-id", default=None)

    rapply = rsub.add_parser(
        "apply-withdrawals",
        help="Re-apply the current withdrawal registry to a staged tree.",
    )
    rapply.add_argument("--registry", required=True)
    rapply.add_argument("--staged", required=True)

    rres = rsub.add_parser(
        "resolve",
        help="Resolve a legacy ?as_of_world=&as_of_belief=&ruleset= selector to "
        "a real activated release — or an honest invalid/unavailable/ambiguous.",
    )
    rres.add_argument("--registry", required=True)
    rres.add_argument("--as-of-world", default=None)
    rres.add_argument("--as-of-belief", default=None)
    rres.add_argument("--ruleset", default=None)
    rres.add_argument("--path", default=None, help="Optional record path to map.")

    rcheck = rsub.add_parser(
        "check-access",
        help="The serving barrier check for one route (current dispositions).",
    )
    rcheck.add_argument("--registry", required=True)
    rcheck.add_argument("--route", required=True)

    rmeas = rsub.add_parser(
        "measure",
        help="Build + measure generation/storage cost over a real export dir.",
    )
    rmeas.add_argument("--export-dir", required=True)
    rmeas.add_argument("--out", required=True)
    rmeas.add_argument("--renderer-revision", required=True)

    rcat = rsub.add_parser(
        "catalog",
        help="P32.14: emit the sig.publication-catalog/1 JSON the web layer "
        "reads (web/releases.json) — activated publications + compartments, "
        "so the static search/browse surface can pin a real release.",
    )
    rcat.add_argument("--registry", required=True)
    rcat.add_argument("--out", required=True, help="Destination web/releases.json path.")

    dossier = subparsers.add_parser(
        "dossier-portfolio",
        help="P32.17 (SIG-DOS-001/002): compose reviewed sig.dossier-packet/1 "
        "records into the sig.dossier-portfolio/1 artifact — the "
        "evidence-complete research dossiers with the fact-to-capture ledger, "
        "search log, completion checklist, rubric gate and release validation — "
        "written to <out>/web/research_dossiers.json plus a print/PDF HTML per "
        "dossier. A release-invalid dossier exits non-zero (fail closed).",
    )
    dossier.add_argument(
        "--packet",
        action="append",
        required=True,
        help="A sig.dossier-packet/1 JSON file; repeat for every dossier.",
    )
    dossier.add_argument("--out", required=True, help="Output directory.")

    quality = subparsers.add_parser(
        "quality",
        help="P34.44a (SIG-CONF-006/007, ADR-154): the versioned quality-check "
        "registry — validate it, and diff a change under the ratchet rules.",
    )
    qsub = quality.add_subparsers(dest="quality_command", required=True)
    qval = qsub.add_parser(
        "validate",
        help="Validate quality_checks.toml (SIG-CONF-006); --manifest checks "
        "that every fixing row resolves to a manifest ticket.",
    )
    qval.add_argument("--registry", default=None, help="registry path (default: bundled)")
    qval.add_argument("--manifest", default=None, help="00_MANIFEST.md path")
    qdiff = qsub.add_parser(
        "diff",
        help="The ratchet's ruleset diff (SIG-CONF-007): baselines move only "
        "toward thresholds; loosenings need --adr; a ratchet→enforce flip is "
        "legal only when --ticket is the check's fixing row.",
    )
    qdiff.add_argument("--old", required=True, help="registry TOML before the change")
    qdiff.add_argument("--new", required=True, help="registry TOML after the change")
    qdiff.add_argument("--ticket", required=True, help="the manifest row landing the change")
    qdiff.add_argument(
        "--adr",
        action="append",
        default=[],
        help="a new-ADR id the change cites (repeatable) — required for loosenings",
    )
    qbase = qsub.add_parser(
        "apply-baselines",
        help="P34.44b (SIG-CONF-006/007): set ratchet baselines from a "
        "sig.quality-baseline/1 (or sig.quality-report/1) record — measured "
        "values only, provenance-stamped, re-diffed against the ratchet "
        "rules so a loosening can never be written",
    )
    qbase.add_argument(
        "--report",
        required=True,
        help="a sig.quality-baseline/1 record (preferred) or a bare sig.quality-report/1",
    )
    qbase.add_argument("--registry", default=None, help="registry path (default: bundled)")
    qbase.add_argument(
        "--run-id",
        default=None,
        help="stamped as baseline_run (default: the record's run_id)",
    )
    qbase.add_argument(
        "--date",
        required=True,
        help="YYYY-MM-DD stamped as baseline_at — from `date -u` (OM-04)",
    )
    qbase.add_argument(
        "--ticket",
        default="P34.44b",
        help="the manifest row landing the apply (default P34.44b)",
    )
    qbase.add_argument(
        "--adr",
        action="append",
        default=["ADR-205"],
        help="ADR ids the apply cites (default ADR-205 — the baseline semantics ADR); repeatable",
    )
    qbase.add_argument("--manifest", default=None, help="00_MANIFEST.md path (fixing-row check)")
    qbase.add_argument(
        "--write",
        action="store_true",
        help="write the registry in place (default: print the proposal + the diff check only)",
    )
    qbase.add_argument(
        "--out",
        default=None,
        help="write the new registry here instead of in place",
    )
    qpage = qsub.add_parser(
        "page",
        help="P37.45 (SIG-CONF-011): emit the sig.quality-page/1 artifact "
        "(web/quality.json) — the whole registry declaration plus a bound "
        "sig.quality-report/1 (or its named absence).",
    )
    qpage.add_argument(
        "--report", default=None, help="a sig.quality-report/1 JSON (omit → report_absence)"
    )
    qpage.add_argument("--out", required=True, help="where to write quality.json")
    qpage.add_argument("--target", default=None, help="what the bound report measured")
    qpage.add_argument("--generated-at", default=None, help="ISO-UTC stamp (default: now)")

    boundaries = subparsers.add_parser(
        "boundaries",
        help="P35.17 (K4 §4.2/§3.1/§5.4, ADR-160): the GeoParquet boundary "
        "pack, the sig.jurisdiction-registry/1 export surface, and lookup@1 — "
        "fail-closed on the ingestion gate; a fixture build records "
        "gate.mode=fixture-bypass in the pack manifest.",
    )
    bsub = boundaries.add_subparsers(dest="boundaries_command", required=True)
    bbuild = bsub.add_parser(
        "build",
        help="Convert the captured boundary inputs into the GeoParquet pack + "
        "sig.boundary-pack/1 manifest (refuses while any layer's source is "
        "not ingestion_permitted — the HG-03 flips are the operator's act).",
    )
    bbuild.add_argument(
        "--spec",
        default=None,
        help="the sig.boundary-pack/1 spec (default: the bundled data/boundary_pack.toml)",
    )
    bbuild.add_argument(
        "--inputs",
        required=True,
        help="the captured boundary files dir (each declared layer's `file` resolves here)",
    )
    bbuild.add_argument("--out", required=True, help="the pack output dir")
    bbuild.add_argument(
        "--sources-toml",
        default=None,
        help="the source registry the gate check reads (default: the committed connectors one)",
    )
    bbuild.add_argument(
        "--fixture",
        action="store_true",
        help="declare the inputs as stand-ins, not captured evidence — skips "
        "the ingestion-gate check and records gate.mode=fixture-bypass in the manifest",
    )
    breg = bsub.add_parser(
        "registry",
        help="Derive the sig.jurisdiction-registry/1 document from a verified pack.",
    )
    breg.add_argument("--pack", required=True, help="the built pack dir (verified first)")
    breg.add_argument(
        "--spec",
        default=None,
        help="the sig.boundary-pack/1 spec (default: the bundled data/boundary_pack.toml)",
    )
    breg.add_argument("--out", required=True, help="the jurisdictions.json output path")
    bver = bsub.add_parser(
        "verify",
        help="Re-verify a built pack: re-hash every layer file + recompute boundaries_root.",
    )
    bver.add_argument("--pack", required=True)
    broot = bsub.add_parser(
        "root", help="Print a verified pack's boundaries_root (the descriptor-v2 value)."
    )
    broot.add_argument("--pack", required=True)
    bstage = bsub.add_parser(
        "stage",
        help="Stage a built pack into <export>/inputs/boundary-pack/ (the "
        "restricted-export-input seam the descriptor's boundaries_root derives from).",
    )
    bstage.add_argument("--pack", required=True)
    bstage.add_argument("--export-dir", required=True)
    blook = bsub.add_parser("lookup", help="Run lookup@1 (K4 §5.4) against a built registry.")
    blook.add_argument("--registry", required=True, help="the sig.jurisdiction-registry/1 file")
    blook.add_argument("--name", required=True)
    blook.add_argument(
        "--level",
        default=None,
        choices=["country", "state_province", "county", "municipality"],
    )
    blook.add_argument("--within", default=None, help="restrict to this jkey's subtree")
    bval = bsub.add_parser(
        "validate", help="Validate a built registry's structural invariants (fail closed)."
    )
    bval.add_argument("--registry", required=True)

    fig = subparsers.add_parser(
        "figure",
        help="Static figure kit (P36.27 FIG-01a + P36.28 FIG-01b, ADR-157): "
        "render a build-time figure — map/locator/sprite (geography) or "
        "network/ego/chart (graphs, charts, legends).",
    )
    fig.add_argument(
        "verb",
        choices=["map", "locator", "sprite", "network", "ego", "chart"],
        help="map: a sig.figure-kit-geo/1 document → SVG + sig.figure-geo-meta/1; "
        "locator: a context/focus outline document → the locator SVG; "
        "sprite: an entries list → the index-sprite SVG + sig.figure-index-sprite/1; "
        "network|ego: a sig.figure-kit-graph/1 document → wide SVG + "
        "sig.figure-graph-meta/1 (the narrow variant is in the metadata); "
        "chart: a sig.figure-kit-chart/1 document → wide SVG + "
        "sig.figure-chart-meta/1.",
    )
    fig.add_argument("--in", dest="in_file", required=True, help="the figure spec JSON")
    fig.add_argument("--out", required=True, help="the wide .svg output path")
    fig.add_argument(
        "--out-narrow",
        default=None,
        help="also write the narrow-variant .svg here (network/ego/chart only)",
    )
    fig.add_argument(
        "--meta",
        default=None,
        help="write the figure metadata JSON (figure-geo-meta, figure-graph-meta, "
        "figure-chart-meta or the sprite index)",
    )
    fig.add_argument(
        "--standalone",
        action="store_true",
        help="wrap the figure in the standalone-download document (the P36.19 "
        "style-block variant served under the dedicated SVG policy)",
    )

    bench = subparsers.add_parser(
        "search-benchmark",
        help="P36.32 (R11-K13-SRCH-02): the sig.search-benchmark/1 harness — "
        "dev / release / held-out modes over a built release dir. Held-out "
        "mode verifies the supplied object against the committed descriptor "
        "sha256 and never reads a mismatched blob.",
    )
    bench.add_argument("--release", required=True, help="the built release dir")
    bench.add_argument(
        "--queries",
        default=None,
        help="a sig.search-benchmark-queries/1 file (default: the committed dev set)",
    )
    bench.add_argument(
        "--mode",
        choices=["dev", "release", "held-out"],
        default="release",
        help="dev/release run the committed or given query set; held-out "
        "verifies + adapts the sealed set (the acceptance row's leg).",
    )
    bench.add_argument(
        "--held-out",
        default=None,
        help="held-out mode: the sealed set object bytes — verified against "
        "the committed descriptor sha256, never read otherwise",
    )
    bench.add_argument(
        "--descriptor",
        default=None,
        help="held-out mode: the committed sig.held-out-relevance-descriptor/1 "
        "(default: docs/build/reports/p36.79-held-out-relevance/descriptor.json)",
    )
    bench.add_argument(
        "--generated-at",
        default=None,
        help="stamp the report's generated_at (ISO-8601) — the caller's clock",
    )

    acc = subparsers.add_parser(
        "search-acceptance",
        help="P36.71 (R11-K13-SRCH-07): the sig.search-acceptance/1 battery — "
        "dev + held-out benchmarks, seal verify, thresholds, index bytes and "
        "the A1/J2 journey legs over a built release dir.",
    )
    acc.add_argument("--release", required=True, help="the built release dir")
    acc.add_argument(
        "--queries",
        default=None,
        help="the dev sig.search-benchmark-queries/1 file (default: the committed dev set)",
    )
    acc.add_argument(
        "--held-out",
        default=None,
        help="the sealed set object bytes — sha256-verified against the "
        "committed descriptor, never read otherwise (B-28 = b)",
    )
    acc.add_argument(
        "--emit-held-out",
        action="store_true",
        help="derive the sealed bytes via `python -m ops held-out emit` into a "
        "temp dir (the acceptance row's sanctioned read; deleted after use)",
    )
    acc.add_argument(
        "--descriptor",
        default=None,
        help="the committed sig.held-out-relevance-descriptor/1 (default: the repo one)",
    )
    acc.add_argument(
        "--billing",
        default=None,
        help="a billing readout JSON for the SIG-UI-081 cost leg (absent → deferred)",
    )
    acc.add_argument(
        "--posture",
        default="local",
        help="the measured posture named on the report (default: local)",
    )
    acc.add_argument(
        "--enforce",
        action="store_true",
        help="exit 4 when any declared threshold is unmet (the verify leg's mode)",
    )
    acc.add_argument("--out", default=None, help="write the report JSON here (default: stdout)")
    acc.add_argument(
        "--generated-at",
        default=None,
        help="stamp the report's generated_at (ISO-8601) — the caller's clock",
    )

    return parser


def _run_provo(path: str, fmt: str) -> int:
    from .provo import export_lineage
    from .provo_io import lineage_from_json

    with open(path, encoding="utf-8") as fh:
        lineage = lineage_from_json(json.load(fh))
    sys.stdout.write(export_lineage(lineage, fmt=fmt))
    return 0


def _jurisdiction_request(jurisdiction: str) -> dict[str, object]:
    """The in-code export build-request for a jurisdiction (P21.4, fixture-backed).

    Two licence compartments: the OSM-derived physical device layer (ODbL 1.0, its
    OWN separate compartment — §42, HG-02, included in exports with attribution +
    share-alike) and the SIG graph (CC-BY-4.0). No green sources → fixture values.
    P24.6 (JURIS.2) adds the France slice — same compartment discipline: the
    arrêté-derived rows ride ODbL (the RAA's recorded licence, share-alike), the
    SIG graph rows ride CC-BY, and the DECP-derived content stays OUT of the
    published bundle while its rights are UNDETERMINED (the export gate fails
    closed in the second jurisdiction too — recorded as a gap, never bypassed).
    """
    if jurisdiction == "france":
        return _france_request()
    if jurisdiction != "okc":
        raise ValueError(
            f"no jurisdiction export request for {jurisdiction!r} (buildable: 'okc', 'france')"
        )
    return {
        "build_spec": {
            "as_of_snapshot": "2026-08-20",
            "as_of_belief": "2026-08-20",
            "ruleset_version": "resolver-ruleset-2026.07",
            "resolver_version": "p08.1/1.0.0",
        },
        "rights": [
            {
                "source_id": "osm",
                "spdx": "ODbL-1.0",
                "attribution": "© OpenStreetMap contributors, ODbL 1.0 (share-alike)",
                "redistributable": True,
                "derivative_permitted": True,
                "terms_url": "https://opendatacommons.org/licenses/odbl/1-0/",
                "retrieval_date": "2026-08-20",
            },
            {
                "source_id": "sig",
                "spdx": "CC-BY-4.0",
                "attribution": "© SIG",
                "redistributable": True,
                "derivative_permitted": True,
                "terms_url": "https://creativecommons.org/licenses/by/4.0/",
                "retrieval_date": "2026-08-20",
            },
        ],
        "tables": [
            {
                "name": "devices",
                "kind": "geo",
                "compartment": "osm_physical",
                "rows": [
                    {
                        "source_id": "osm",
                        "data": {
                            "subject_id": "sig:asset:okc-pole-1",
                            "geometry": {"type": "Point", "coordinates": [-97.5164, 35.4676]},
                            "jurisdiction": "Oklahoma City, Oklahoma",
                        },
                    }
                ],
            },
            {
                "name": "claims",
                "kind": "tabular",
                "rows": [
                    {
                        "source_id": "sig",
                        "data": {
                            "subject_id": "sig:deployment:okc-okcpd-flock",
                            "predicate_id": "claimed_device_count",
                            "value_low": 190,
                            "value_high": 299,
                            "resolution_status": "UNRESOLVED",
                        },
                    }
                ],
            },
        ],
    }


def _france_request() -> dict[str, object]:
    """The France (Gex, Ain — vidéoprotection) export build-request (P24.6, JURIS.2).

    Same licence-compartment discipline as OKC: the arrêté-derived rows carry
    ``raa_prefectures`` rights (ODbL-1.0 as recorded in the registry — share-alike,
    so they sit in the ODbL compartment, never merged with the graph), and the
    SIG graph rows carry ``sig`` (CC-BY-4.0). The DECP marché is deliberately
    ABSENT: its rights are UNDETERMINED (Licence Ouverte 2.0 is outside the
    accepted SPDX set pending HG-03 review), so the export gate would fail closed
    on any row citing it — the honest posture is a recorded gap, not a row.
    Fixture-backed, deterministic, byte-reproducible — no live fetch.
    """
    return {
        "build_spec": {
            "as_of_snapshot": "2026-09-13",
            "as_of_belief": "2026-09-13",
            "ruleset_version": "resolver-ruleset-2026.07",
            "resolver_version": "p08.1/1.0.0",
        },
        "rights": [
            {
                "source_id": "raa_prefectures",
                "spdx": "ODbL-1.0",
                "attribution": "Recueils des actes administratifs des préfectures, "
                "ODbL 1.0 (share-alike)",
                "redistributable": True,
                "derivative_permitted": True,
                "terms_url": "https://opendatacommons.org/licenses/odbl/1-0/",
                "retrieval_date": "2026-09-13",
            },
            {
                "source_id": "sig",
                "spdx": "CC-BY-4.0",
                "attribution": "© SIG",
                "redistributable": True,
                "derivative_permitted": True,
                "terms_url": "https://creativecommons.org/licenses/by/4.0/",
                "retrieval_date": "2026-09-13",
            },
        ],
        "tables": [
            {
                "name": "legal_instruments",
                "kind": "tabular",
                "rows": [
                    {
                        "source_id": "raa_prefectures",
                        "data": {
                            "subject_id": "legal_instrument:france:raa:arrete-01-2026-0451",
                            "external_id": "arrete-01-2026-0451",
                            "instrument_type": "fr.arrete_prefectoral",
                            "abstract_instrument_type": "prefectoral_order",
                            "enacting_body": "Préfecture de l'Ain",
                            "jurisdiction": "01",
                            "citation": "Code de la sécurité intérieure, art. L251-1 à L255-1",
                            "effective_from": "2026-02-01",
                            "sunset_date": "2031-02-01",  # future-ok: real-world: recorded sunset
                            "sunset_date_derived": True,
                        },
                    }
                ],
            },
            {
                "name": "claims",
                "kind": "tabular",
                "rows": [
                    {
                        "source_id": "sig",
                        "data": {
                            "subject_id": "sig:deployment:france-gex-videoprotection",
                            "predicate_id": "authorization_state",
                            "value": "authorized",
                            "resolution_status": "RESOLVED",
                            "note": "Arrêté préfectoral 01-2026-0451 — cinq ans, renouvelable.",
                        },
                    },
                    {
                        "source_id": "sig",
                        "data": {
                            "subject_id": "jurisdiction:france",
                            "predicate_id": "acquisition_method",
                            "value": "fr.cada",
                            "resolution_status": "RESOLVED",
                            "note": "CADA — never us.foia (SIG-ONTO-068).",
                        },
                    },
                    {
                        "source_id": "sig",
                        "data": {
                            "subject_id": "sig:deployment:france-gex-videoprotection",
                            "predicate_id": "contract_value",
                            "value": None,
                            "absence": "UNRESOLVED",
                            "note": "DECP marché 2025kazvs0000000 exists (link posture); its "
                            "rights are UNDETERMINED — excluded from the published "
                            "export until the HG-03 review resolves the licence (§42 "
                            "fail-closed). The claim stays in the spine.",
                        },
                    },
                ],
            },
        ],
    }


def _run_build(
    request_path: str | None,
    out_dir: str,
    zenodo_dry_run: bool,
    store: str | None,
    base_url: str,
    cdn_url: str,
    jurisdiction: str | None = None,
) -> int:
    from .bundle import build_bundle
    from .bundle_io import build_request_from_json
    from .distribution import ObjectStore

    if jurisdiction is not None:
        doc: dict[str, object] = _jurisdiction_request(jurisdiction)
    else:
        if request_path is None:
            print("sig-exports build: request_json is required unless --jurisdiction is given")
            return 2
        with open(request_path, encoding="utf-8") as fh:
            doc = json.load(fh)
    build_spec, tables, rights, crosswalk = build_request_from_json(doc)
    object_store: ObjectStore | None = None
    if store:
        provider, _, bucket = store.partition(":")
        object_store = ObjectStore(provider=provider, bucket=bucket)
    bundle = build_bundle(
        build_spec,
        tables,
        rights,
        crosswalk=crosswalk,
        store=object_store,
        base_url=base_url,
        cdn_url=cdn_url,
    )

    # P31.15 (ADR-R9-TILES): a jurisdiction release also carries the ODbL layer's
    # REAL per-compartment tile archive — rendered through the same
    # render_compartment_sites_pmtiles the spine export uses (tippecanoe when
    # present, else the deterministic pure-Python encoder), at
    # web/tiles/<compartment>-sites.pmtiles and registered in the manifest so the
    # web build discovers it from manifest.json alone (getCompartmentTileSources).
    # The archive rides in the bundle's artifact bytes → write_to materialises it
    # byte-identically. The ODbL licence + OSM attribution ride in the tile
    # metadata (§42) — the OSM layer stays its separate compartment.
    tile_summary: dict[str, object] | None = None
    if jurisdiction is not None:
        from dataclasses import replace as _replace
        from pathlib import Path as _P

        from .formats import FORMATS
        from .manifest import Artifact, canonical_json, tiles_index_document
        from .spine_export import _SIG_SPDX, _WEB_COMPARTMENT
        from .tiles import (
            ODBL_ATTRIBUTION,
            render_compartment_sites_pmtiles,
            tiles_index_entry,
        )

        geojson_bytes = bundle.artifact_bytes.get("osm_physical/devices.geojson")
        if geojson_bytes is not None:
            rendered = render_compartment_sites_pmtiles("osm_physical", geojson_bytes, "ODbL-1.0")
            # P35.52 (sig.map-tiles/2, ADR-156): content-hash name + index.json.
            tile_path = f"web/tiles/osm_physical-sites.{rendered.sha256[:8]}.pmtiles"
            bundle.artifact_bytes[tile_path] = rendered.data
            index_bytes = canonical_json(
                tiles_index_document(
                    [
                        tiles_index_entry(
                            compartment="osm_physical",
                            path=tile_path,
                            license_id="ODbL-1.0",
                            attribution=ODBL_ATTRIBUTION,
                            rendered=rendered,
                            source="osm_physical/devices.geojson",
                        )
                    ]
                )
            )
            bundle.artifact_bytes["web/tiles/index.json"] = index_bytes
            tile_artifact = Artifact.of(
                name=Path(tile_path).name,
                path=tile_path,
                media_type=FORMATS["pmtiles"].media_type,
                compartment="osm_physical",
                license="ODbL-1.0",
                data=rendered.data,
            )
            index_artifact = Artifact.of(
                name="index.json",
                path="web/tiles/index.json",
                media_type="application/json",
                compartment=_WEB_COMPARTMENT,
                license=_SIG_SPDX,
                data=index_bytes,
            )
            bundle = _replace(
                bundle,
                manifest=_replace(
                    bundle.manifest,
                    artifacts=bundle.manifest.artifacts + (tile_artifact, index_artifact),
                ),
            )
            tile_summary = {
                "path": str(_P(out_dir) / tile_path),
                "renderer": rendered.renderer,
                "license": "ODbL-1.0",
            }
    bundle.write_to(out_dir)

    summary: dict[str, object] = {
        "release_id": build_spec.release_id(),
        "concept_id": build_spec.concept_id(),
        "artifact_count": len(bundle.manifest.artifacts),
        "licenses": sorted(bundle.manifest.licenses()),
        "out_dir": out_dir,
    }

    # A jurisdiction release also emits the web-shaped dossier bundle the static
    # site reads under SIG_DATA_SOURCE=export (LD-V08). It is JSON derived from the
    # committed slice + the resolver — the same /v1 dossier contract the fixtures
    # carry — so `web/` builds identically from fixtures or from the export.
    if jurisdiction is not None:
        import os

        from .web_dossier import build_web_dossiers

        dossiers = build_web_dossiers(jurisdiction)
        web_dir = os.path.join(out_dir, "web")
        os.makedirs(web_dir, exist_ok=True)
        with open(os.path.join(web_dir, "dossiers.json"), "w", encoding="utf-8") as fh:
            json.dump(dossiers, fh, indent=2, ensure_ascii=False)
        summary["jurisdiction"] = jurisdiction
        summary["dossiers"] = [d["slug"] for d in dossiers]
        summary["web_dossiers_path"] = os.path.join(web_dir, "dossiers.json")

        # The §7 contribution-back leverage metric (P21.7, ADR-069): replay the
        # recorded OSM changeset feed and emit web/leverage.json so the site's
        # /contribution-back page reads the (fixture-replayed) attributions in
        # `export` mode. Fixtures-only — no live OSM poll — and it stores only
        # changeset id + comment (no OSM usernames, Part VIII §0.7). Absent fixtures
        # → a zeroed metric (never fabricate a count we did not measure, §3.1).
        from pathlib import Path as _Path

        from tasks.contribution import LeverageLedger
        from tasks.osm_feed import DEFAULT_FIXTURE_GLOB, leverage_metric_json, pull_files

        repo_root = _Path(__file__).resolve().parents[3]
        fixture_paths = sorted(repo_root.glob(DEFAULT_FIXTURE_GLOB))
        ledger = pull_files(fixture_paths).ledger if fixture_paths else LeverageLedger()
        leverage = leverage_metric_json(ledger)
        with open(os.path.join(web_dir, "leverage.json"), "w", encoding="utf-8") as fh:
            json.dump(leverage, fh, indent=2, sort_keys=True)
        summary["web_leverage_path"] = os.path.join(web_dir, "leverage.json")

        if tile_summary is not None:
            summary["tiles"] = tile_summary
    if zenodo_dry_run:
        from .zenodo import FakeZenodoTransport, deposit_release

        deposition = deposit_release(
            bundle.manifest,
            bundle.artifact_bytes,
            FakeZenodoTransport(),
            evidence_artifacts=bundle.evidence_artifacts,
        )
        summary["zenodo"] = deposition.as_json()
    sys.stdout.write(json.dumps(summary, indent=2, sort_keys=True) + "\n")
    return 0


def _run_build_from_spine(
    dsn: str,
    out_dir: str,
    *,
    as_of: str | None,
    belief: str | None,
    note: str,
    dossier_packets: list[dict[str, object]] | None = None,
    replay: str | None = None,
    emergency: str | None = None,
    window_exception: str | None = None,
    environment: str | None = None,
    skip_host_clock_check: bool = False,
    host_clock_url: str | None = None,
    boundary_pack: str | None = None,
    jurisdiction_registry: str | None = None,
    boundary_spec: str | None = None,
    diagnostic_collect_errors: bool = False,
) -> int:
    """Build the real national export from the shaped spine (P27.4, read-only).

    Opens a single ``REPEATABLE READ READ ONLY`` snapshot (``run_spine_export``),
    shapes + reads the supplementary sets inside it, licence-slices every site, and
    writes the compartmented bundle + the ten P27.1 web-contract JSONs + per-compartment
    PMTiles + PROV-O lineage + the loud exclusions report. Never mutates the spine.

    P35.12 / SIG-REL-003: this operator path is where the G3 §3.3 clock
    guards bind — T0 read once, the AR-3 frozen-window refusal, the
    host-clock sanity check and the as-of/belief clock rules (future
    refuses; an earlier-day as-of requires --replay, which forces
    environment=replay → a Class-S build, never a fresh live-class one).
    """
    from datetime import UTC, datetime

    import psycopg

    from .audit import redact_dsn
    from .placement import PlacementError
    from .release_identity import (
        ClockGuardError,
        assert_not_frozen,
        check_as_of_clock,
        host_clock_report,
        parse_instant,
    )
    from .spine_export import run_spine_export

    # T0 is read exactly once here and shared by every guard + the build.
    t0 = datetime.now(UTC)
    if replay:
        environment = "replay"
    environment = environment or "production"
    from .diagnostic import ErrorCollector, write_report

    # D-P37.68d-3: disabled (the default) the collector is fully transparent.
    collector = ErrorCollector(enabled=diagnostic_collect_errors)
    try:
        assert_not_frozen(t0, emergency=emergency, window_exception=window_exception)
        check_as_of_clock(as_of, t0, replay=replay)
        check_as_of_clock(belief, t0, replay=replay)
    except ClockGuardError as e:
        print(f"sig-exports build: refused — {e}")
        return 4
    if skip_host_clock_check:
        host_clock: dict[str, object] = {"skipped": True, "reason": "--skip-host-clock-check"}
    else:
        try:
            host_clock = dict(host_clock_report(t0, url=host_clock_url or "https://www.google.com"))
        except ClockGuardError as e:
            print(f"sig-exports build: refused — {e}")
            return 4

    belief_instant = None
    if belief:
        belief_instant = parse_instant(belief)
    if emergency:
        note = f"[emergency: {emergency}] {note}".strip()
    if window_exception:
        note = f"[window-exception: {window_exception}] {note}".strip()

    spine_label = redact_dsn(dsn)
    # A diagnostic export is never signed — it can never be a release input.
    signing = not collector.enabled and bool(os.environ.get("SIG_RELEASE_MINISIGN_SECRET"))
    conn = psycopg.connect(dsn, autocommit=True)
    export = None
    try:
        try:
            # Diagnostic mode: a failure in an unguarded stage still ends in the
            # report (below) rather than a bare traceback.
            with collector.guard("run_spine_export"):
                export = run_spine_export(
                    conn,
                    download_signing=signing,
                    as_of=as_of,
                    belief=belief_instant,
                    note=note,
                    spine_label=spine_label,
                    dossier_packets=dossier_packets,
                    generated_at=t0,
                    environment=environment,
                    replay=replay,
                    boundary_pack=boundary_pack,
                    jurisdiction_registry=jurisdiction_registry,
                    boundary_spec=boundary_spec,
                    collector=collector,
                )
        except PlacementError as e:
            # P35.19: an unverified/inconsistent boundary input refuses the
            # export — the same fail-closed posture as the clock guards.
            print(f"sig-exports build: refused — {e}")
            return 4
    finally:
        conn.close()

    if not collector.enabled:
        assert export is not None
        secret = os.environ.get("SIG_RELEASE_MINISIGN_SECRET") or None
        export.write_to(out_dir, signing_secret_b64=secret)
        summary = {
            "out_dir": out_dir,
            "spine_label": spine_label,
            "environment": environment,
            "replay": replay,
            "host_clock": host_clock,
            **export.summary(),
        }
        sys.stdout.write(json.dumps(summary, indent=2, sort_keys=True) + "\n")
        return 0

    # D-P37.68d-3 diagnostic mode: write what was built (marker first), then
    # the report; only the error list, timings and counts come back.
    summary = {
        "out_dir": out_dir,
        "spine_label": spine_label,
        "environment": environment,
        "diagnostic": True,
    }
    if export is not None:
        with collector.stage("write_to"), collector.guard("write_to"):
            export.write_to(out_dir, signing_secret_b64=None)
        with collector.guard("summary"):
            # counts only — never the (national-scale) artifact path list
            full = export.summary()
            summary.update(
                {k: full[k] for k in ("artifact_count", "excluded_slices", "excluded_rows")}
            )
            summary["web_artifact_count"] = len(full["web_artifacts"])
    report = collector.to_report(as_of=as_of or t0.strftime("%Y-%m-%dT%H:%M:%SZ"))
    report_path = write_report(out_dir, report)
    summary["diagnostic_report"] = str(report_path)
    summary["error_count"] = report["error_count"]
    summary["error_counts"] = report["error_counts"]
    sys.stdout.write(json.dumps(summary, indent=2, sort_keys=True) + "\n")
    return 4 if report["error_count"] else 0


def _run_deposit(
    in_dir: str, sandbox: bool, production: bool, dry_run: bool, deposits_md: str
) -> int:
    """Deposit a built export to Zenodo (SIG-EXPORT-002).

    - no ``--sandbox``/``--production`` → always an offline dry-run
      (FakeZenodoTransport, production-shaped DOIs).
    - ``--sandbox --dry-run`` → offline dry-run with the sandbox (``10.5072``) prefix.
    - ``--sandbox`` (no ``--dry-run``) → a REAL sandbox deposit; needs
      ``SIG_ZENODO_SANDBOX_TOKEN`` — absent, exit 4 (``gate pending: HG-07``), write nothing.
    - ``--production`` (no ``--dry-run``) → a REAL production deposit — irreversible,
      an operator action only (OP-19 / HG-07 / OM-20); needs ``SIG_ZENODO_TOKEN``
      — absent, exit 4 (``gate pending: OP-19``), write nothing.
    """
    import datetime

    from .deposits import DepositRecord, append_record
    from .zenodo import (
        ZENODO_PRODUCTION_PREFIX,
        ZENODO_SANDBOX_PREFIX,
        FakeZenodoTransport,
        ZenodoHttpTransport,
        ZenodoTransport,
        deposit_export_dir,
    )

    if sandbox and production:
        print(
            "sig-exports deposit: --sandbox and --production are mutually exclusive.",
            file=sys.stderr,
        )
        return 2

    live_sandbox = sandbox and not dry_run
    live_production = production and not dry_run
    token = None
    if live_sandbox:
        token = os.environ.get("SIG_ZENODO_SANDBOX_TOKEN")
        if not token:
            print(
                "sig-exports deposit: gate pending: HG-07 — SIG_ZENODO_SANDBOX_TOKEN not set; "
                "no Zenodo account credential available. Wrote nothing.",
                file=sys.stderr,
            )
            return 4
    if live_production:
        token = os.environ.get("SIG_ZENODO_TOKEN")
        if not token:
            print(
                "sig-exports deposit: gate pending: OP-19 — SIG_ZENODO_TOKEN not set; "
                "the production deposit is an operator action (HG-07, OM-20 — "
                "never pre-authorised). Wrote nothing.",
                file=sys.stderr,
            )
            return 4

    extra: dict[str, bytes] = {}
    for extra_name in ("CITATION.cff", "sbom.cdx.json"):
        # Repo-root files that travel with every deposit (§38.2).
        for base in (".", os.path.dirname(os.path.abspath(in_dir))):
            candidate = os.path.join(base, extra_name)
            if os.path.exists(candidate):
                with open(candidate, "rb") as fh:
                    extra[extra_name] = fh.read()
                break

    transport: ZenodoTransport
    if live_sandbox:
        assert token is not None
        transport = ZenodoHttpTransport(token=token, sandbox=True)
        environment = "sandbox"
    elif live_production:
        assert token is not None
        transport = ZenodoHttpTransport(token=token, sandbox=False)
        environment = "production"
    else:
        prefix = ZENODO_SANDBOX_PREFIX if sandbox else ZENODO_PRODUCTION_PREFIX
        transport = FakeZenodoTransport(prefix=prefix)
        environment = "sandbox-dry-run" if sandbox else "dry-run"

    deposition = deposit_export_dir(in_dir, transport, extra_files=extra)

    import json as _json

    with open(os.path.join(in_dir, "manifest.json"), encoding="utf-8") as fh:
        release_id = str(_json.load(fh)["release_id"])
    record = DepositRecord(
        release_id=release_id,
        environment=environment,
        deposition=deposition,
        when=datetime.date.today(),
    )
    existing = None
    if os.path.exists(deposits_md):
        with open(deposits_md, encoding="utf-8") as fh:
            existing = fh.read()
    os.makedirs(os.path.dirname(deposits_md) or ".", exist_ok=True)
    with open(deposits_md, "w", encoding="utf-8") as fh:
        fh.write(append_record(existing, record))

    sys.stdout.write(
        json.dumps(
            {
                "environment": environment,
                "release_id": release_id,
                "concept_doi": deposition.concept_doi,
                "version_doi": deposition.version_doi,
                "files": list(deposition.files),
                "deposits_md": deposits_md,
            },
            indent=2,
            sort_keys=True,
        )
        + "\n"
    )
    return 0


def _run_deposit_package(in_dir: str, out_dir: str, report_path: str | None) -> int:
    """Assemble the Zenodo production deposit package (P37.55, D-J3-9).

    Offline, deterministic modulo file order: the package is bytes on disk —
    the manual publish is the operator's (OP-19).
    """
    import datetime

    from .deposit_package import DepositPackageError, build_deposit_package

    generated_at = datetime.datetime.now(datetime.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        report = build_deposit_package(in_dir, out_dir, generated_at=generated_at)
    except DepositPackageError as exc:
        print(f"sig-exports deposit-package: refused — {exc}", file=sys.stderr)
        return 2
    doc = report.as_json()
    if report_path:
        os.makedirs(os.path.dirname(report_path) or ".", exist_ok=True)
        with open(report_path, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(doc, indent=2, sort_keys=True) + "\n")
    sys.stdout.write(json.dumps(doc, indent=2, sort_keys=True) + "\n")
    return 0


def _run_tiles(args: object) -> int:
    from .spine_export import _SIG_ATTRIBUTION
    from .tiles import ODBL_ATTRIBUTION, render_pmtiles_file

    verb = getattr(args, "verb", None)
    if verb == "verify":
        in_dir = getattr(args, "in_geojson", None)
        if not in_dir:
            print("sig-exports tiles verify: --in <export dir> is required")
            return 2
        from .manifest import canonical_json
        from .tile_verify import verify_export_tiles

        report = verify_export_tiles(Path(in_dir))
        report_path = Path(in_dir) / "reports" / "tiles_verify.json"
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_bytes(canonical_json(report))
        archive_count = len(cast("list[object]", report.get("archives") or []))
        sys.stdout.write(
            json.dumps(
                {
                    "report": str(report_path),
                    "verdict": report["verdict"],
                    "archives": archive_count,
                }
            )
            + "\n"
        )
        return 0 if report["verdict"] == "pass" else 1

    in_geojson, out = getattr(args, "in_geojson", None), getattr(args, "out", None)
    if not in_geojson or not out:
        print("sig-exports tiles: --in and --out are required to render")
        return 2
    layer = str(getattr(args, "layer", "devices"))
    license_id = str(getattr(args, "license", "ODbL-1.0"))
    # The licence's own attribution — ODbL carries the OSM notice (§42.3); a
    # non-ODbL layer carries SIG's (P31.15: the CLI honours --license end-to-end).
    attribution = ODBL_ATTRIBUTION if license_id == "ODbL-1.0" else _SIG_ATTRIBUTION
    renderer = render_pmtiles_file(
        in_geojson, out, layer_name=layer, license_id=license_id, attribution=attribution
    )
    sys.stdout.write(
        json.dumps({"out": out, "renderer": renderer, "layer": layer, "license": license_id}) + "\n"
    )
    return 0


def _run_torrent(in_file: str, out: str | None, trackers: list[str]) -> int:
    from .torrent import infohash_v1, make_torrent

    with open(in_file, "rb") as fh:
        data = fh.read()
    out_path = out or (in_file + ".torrent")
    name = os.path.basename(in_file)
    torrent_bytes = make_torrent(data, name, announce_list=trackers, comment="SIG bulk export")
    with open(out_path, "wb") as fh:
        fh.write(torrent_bytes)
    sys.stdout.write(
        json.dumps({"out": out_path, "name": name, "infohash": infohash_v1(torrent_bytes)}) + "\n"
    )
    return 0


def _run_shape(dsn: str, as_of: str | None, note: str, out_dir: str) -> int:
    """Run compute-on-read shaping and write the shaped dataset files (P27.3).

    Read-only: ``run_shaping`` sets ``default_transaction_read_only`` — the
    session cannot mutate the spine. The artifacts here are the *shaped
    intermediate* P27.4's bundle builder consumes, not the export bundle itself.
    """
    import psycopg

    from .audit import redact_dsn
    from .shaping import run_shaping

    spine_label = redact_dsn(dsn)
    conn = psycopg.connect(dsn, autocommit=True)
    try:
        dataset = run_shaping(conn, as_of=as_of, note=note, spine_label=spine_label)
    finally:
        conn.close()

    os.makedirs(out_dir, exist_ok=True)

    def _write(name: str, payload: dict) -> str:
        path = os.path.join(out_dir, name)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(payload, indent=2, sort_keys=True) + "\n")
        return path

    written = {
        "sites_geojson": _write("sites.geojson", dataset.to_geojson()),
        "sites": _write("sites.json", {"sites": [s.as_json() for s in dataset.sites]}),
        "jurisdictions": _write(
            "jurisdictions.json",
            {"jurisdictions": [j.as_json() for j in dataset.jurisdictions]},
        ),
        "coverage": _write(
            "coverage.json",
            {
                "metrics": list(dataset.coverage_metrics),
                "aggregates": [a.as_json() for a in dataset.aggregates],
            },
        ),
        "sources": _write(
            "sources.json",
            {
                "sources": [s.as_json() for s in dataset.sources],
                "freshness_rows": [s.freshness_row() for s in dataset.sources],
            },
        ),
        "sharing_edges": _write(
            "sharing_edges.json",
            {"sharing_edges": [e.as_json() for e in dataset.sharing_edges]},
        ),
        "manifest": _write(
            "manifest.json",
            {
                "schema_version": dataset.schema_version,
                "as_of": dataset.as_of,
                "generated_at": dataset.generated_at,
                "spine_label": dataset.spine_label,
                "note": dataset.note,
                "spine_watermark": dataset.spine_watermark,
                "observation_level": True,
                "totals": dataset.to_json()["totals"],
                "provenance": dataset.provenance,
            },
        ),
    }
    sys.stdout.write(
        json.dumps(
            {
                "out_dir": out_dir,
                "written": written,
                "as_of": dataset.as_of,
                "spine_watermark": dataset.spine_watermark,
                "totals": dataset.to_json()["totals"],
            },
            indent=2,
            sort_keys=True,
        )
        + "\n"
    )
    return 0


def _run_push(in_dir: str, store: str, endpoint_url: str | None, provider: str) -> int:
    from .distribution import ObjectStore
    from .push import build_s3_client, push_export_dir, push_summary

    # Accept both s3://bucket and provider:bucket.
    if store.startswith("s3://"):
        bucket = store[len("s3://") :].split("/", 1)[0]
    else:
        provider, _, bucket = store.partition(":")
    obj_store = ObjectStore(provider=provider, bucket=bucket)
    client = build_s3_client(obj_store, endpoint_url=endpoint_url)
    results = push_export_dir(in_dir, obj_store, client)
    sys.stdout.write(
        json.dumps(dict(push_summary(results, obj_store)), indent=2, sort_keys=True) + "\n"
    )
    return 0


def _run_audit(
    dsn: str,
    as_of: str | None,
    note: str,
    json_out: str | None,
    markdown_out: str | None,
    fmt: str,
    settled: bool = False,
) -> int:
    """Run the read-only public-surface audit and emit deterministic JSON + Markdown (P27.1)."""
    import psycopg

    from .audit import redact_dsn, run_audit

    spine_label = redact_dsn(dsn)
    # autocommit=True + an explicit `SET TRANSACTION READ ONLY` in run_audit: the connection
    # cannot mutate the spine (append-only invariant held trivially; no INSERT/UPDATE/DELETE).
    conn = psycopg.connect(dsn, autocommit=True)
    try:
        audit = run_audit(conn, as_of=as_of, note=note, spine_label=spine_label, settled=settled)
    finally:
        conn.close()

    if json_out:
        os.makedirs(os.path.dirname(json_out) or ".", exist_ok=True)
        with open(json_out, "w", encoding="utf-8") as fh:
            fh.write(audit.to_json_str())
    if markdown_out:
        os.makedirs(os.path.dirname(markdown_out) or ".", exist_ok=True)
        with open(markdown_out, "w", encoding="utf-8") as fh:
            fh.write(audit.to_markdown())

    if fmt == "markdown":
        sys.stdout.write(audit.to_markdown())
    else:
        sys.stdout.write(audit.to_json_str())
    return 0


def _load_packets(paths: list[str] | None) -> list[dict[str, object]]:
    """Load `sig.dossier-packet/1` JSON files for the dossier-portfolio surface."""
    packets: list[dict[str, object]] = []
    for path in paths or []:
        with open(path, encoding="utf-8") as fh:
            packets.append(json.load(fh))
    return packets


def _run_dossier_portfolio(packet_paths: list[str], out_dir: str) -> int:
    """Compose the reviewed dossier packets → the portfolio artifact + print HTML.

    Fails closed: a packet that does not validate, or a dossier whose release
    validation reports violations, exits non-zero with the reasons on stderr —
    an unsupported affirmative claim or a hidden conflict can never be written
    to a web artifact silently (SIG-DOS-001/002).
    """
    import os

    from .research_dossier import (
        build_dossier,
        build_portfolio,
        render_dossier_print_html,
        render_portfolio_json,
        validate_packet,
    )

    packets = _load_packets(packet_paths)
    bad = [
        (p, validate_packet(pk))
        for p, pk in zip(packet_paths, packets, strict=False)
        if validate_packet(pk)
    ]
    if bad:
        for path, problems in bad:
            print(f"{path}: invalid packet — {'; '.join(problems)}", file=sys.stderr)
        return 2

    dossiers = [build_dossier(p) for p in packets]
    invalid = [d for d in dossiers if not d["release"]["valid"]]
    if invalid:
        # Fail closed (SIG-DOS-001/002): a release-invalid dossier is never
        # written into a web artifact — the violations go to stderr so the
        # reviewer sees exactly which fail-closed rule tripped.
        for d in invalid:
            for v in d["release"]["violations"]:
                print(
                    f"{d['dossier_id']} {v.get('question')}: {v['code']} — {v['detail']}",
                    file=sys.stderr,
                )
        return 4

    web_dir = os.path.join(out_dir, "web")
    print_dir = os.path.join(web_dir, "research_dossier")
    os.makedirs(print_dir, exist_ok=True)
    portfolio = build_portfolio(packets)
    with open(os.path.join(web_dir, "research_dossiers.json"), "wb") as fh:
        fh.write(render_portfolio_json(portfolio))
    for d in dossiers:
        slug = str((d.get("subject") or {}).get("slug") or d["dossier_id"])
        with open(os.path.join(print_dir, f"{slug}.print.html"), "w", encoding="utf-8") as fh:
            fh.write(render_dossier_print_html(d))

    summary = {
        "out_dir": out_dir,
        "research_dossiers": [
            {
                "dossier_id": d["dossier_id"],
                "rubric": d["completeness"]["total"],
                "mechanical_complete": d["completeness"]["mechanical_complete"],
                "pilot_complete": d["completeness"]["pilot_complete"],
                "release_valid": d["release"]["valid"],
            }
            for d in dossiers
        ],
        **portfolio["summary"],
    }
    sys.stdout.write(json.dumps(summary, indent=2, sort_keys=True) + "\n")
    return 4 if invalid else 0


def main(argv: list[str] | None = None) -> int:
    """Run the `exports` CLI. Returns a process exit code."""
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "provo":
        return _run_provo(args.lineage_json, args.format)
    if args.command == "downloads":
        import json as _json

        from .downloads import verify_downloads

        if args.verb == "verify":
            report = verify_downloads(args.indir)
            print(_json.dumps(report, indent=2, sort_keys=True))
            if report["failures"]:
                return 3
            return 0 if report["signed"] else 4

    if args.command == "raw-archive":
        if args.verb == "build":
            import json as _j
            import tomllib as _t
            from pathlib import Path as _P

            from evidence.screen import declaration_from_table

            from .raw_archive import build_archive

            captures = [
                _j.loads(line)
                for line in _P(args.captures).read_text().splitlines()
                if line.strip()
            ]
            lanes = _j.loads(_P(args.lanes).read_text())
            decl_path = (
                _P(args.declaration)
                if args.declaration
                else _P(__file__).resolve().parents[3] / "ops" / "at_rest_audit.toml"
            )
            decl = declaration_from_table(_t.loads(decl_path.read_text()), source=str(decl_path))
            bdir = _P(args.bytes_dir)

            def _read(digest: str) -> bytes | None:
                for name in (digest, f"{digest}.bin"):
                    p = bdir / name
                    if p.is_file():
                        return p.read_bytes()
                return None

            result = build_archive(
                captures,
                lanes=lanes,
                read_bytes=_read,
                decl=decl,
                out_dir=args.out,
            )
            print(
                _j.dumps(
                    {
                        "objects": len(result.entries),
                        "skipped": len(result.skipped),
                        "reserialisations": len(result.reserialisations),
                    },
                    sort_keys=True,
                )
            )
            return 0

    if args.command == "build":
        if args.from_spine:
            if args.request_json is not None or args.jurisdiction is not None:
                print(
                    "sig-exports build: --from-spine is mutually exclusive with "
                    "request_json / --jurisdiction"
                )
                return 2
            if not args.dsn:
                print("sig-exports build: --dsn is required with --from-spine")
                return 2
            if (args.boundary_pack is None) != (args.jurisdiction_registry is None):
                print(
                    "sig-exports build: --boundary-pack and "
                    "--jurisdiction-registry must be given together "
                    "(placement@1 never runs on a half-staged input set)"
                )
                return 2
            if args.boundary_spec is not None and args.boundary_pack is None:
                print(
                    "sig-exports build: --boundary-spec is only meaningful "
                    "with --boundary-pack + --jurisdiction-registry"
                )
                return 2
            packets = _load_packets(args.dossier_packets)
            return _run_build_from_spine(
                args.dsn,
                args.out,
                as_of=args.as_of,
                belief=args.belief,
                note=args.note,
                dossier_packets=packets or None,
                replay=args.replay,
                emergency=args.emergency,
                window_exception=args.window_exception,
                environment=args.environment,
                skip_host_clock_check=args.skip_host_clock_check,
                host_clock_url=args.host_clock_url,
                boundary_pack=args.boundary_pack,
                jurisdiction_registry=args.jurisdiction_registry,
                boundary_spec=args.boundary_spec,
                diagnostic_collect_errors=args.diagnostic_collect_errors,
            )
        if args.diagnostic_collect_errors:
            print("sig-exports build: --diagnostic-collect-errors is only valid with --from-spine")
            return 2
        if args.dsn is not None:
            print("sig-exports build: --dsn is only valid with --from-spine")
            return 2
        if args.dossier_packets:
            print("sig-exports build: --dossier-packets is only valid with --from-spine")
            return 2
        if (
            args.boundary_pack is not None
            or args.jurisdiction_registry is not None
            or args.boundary_spec is not None
        ):
            print(
                "sig-exports build: --boundary-pack/--jurisdiction-registry/"
                "--boundary-spec are only valid with --from-spine"
            )
            return 2
        return _run_build(
            args.request_json,
            args.out,
            args.zenodo_dry_run,
            args.store,
            args.base_url,
            args.cdn_url,
            jurisdiction=args.jurisdiction,
        )
    if args.command == "dossier-portfolio":
        return _run_dossier_portfolio(args.packet, args.out)
    if args.command == "deposit":
        return _run_deposit(
            args.in_dir, args.sandbox, args.production, args.dry_run, args.deposits_md
        )
    if args.command == "deposit-package":
        return _run_deposit_package(args.in_dir, args.out_dir, args.report)
    if args.command == "tiles":
        return _run_tiles(args)
    if args.command == "torrent":
        return _run_torrent(args.in_file, args.out, args.tracker)
    if args.command == "audit":
        return _run_audit(
            args.dsn,
            args.as_of,
            args.note,
            args.json_out,
            args.markdown_out,
            args.format,
            args.settled,
        )
    if args.command == "shape":
        return _run_shape(args.dsn, args.as_of, args.note, args.out)
    if args.command == "push":
        return _run_push(args.in_dir, args.store, args.endpoint_url, args.provider)
    if args.command == "release":
        return _run_release(args)
    if args.command == "quality":
        return _run_quality(args)
    if args.command == "boundaries":
        return _run_boundaries(args)
    if args.command == "figure":
        return _run_figure(args)
    if args.command == "search-benchmark":
        return _run_search_benchmark(args)
    if args.command == "search-acceptance":
        return _run_search_acceptance(args)
    parser.print_help()
    return 0


def _run_search_benchmark(args: argparse.Namespace) -> int:
    """The P36.32 benchmark leg — offline; the held-out digest is the
    only sealed-set surface this reads (B-28 = b)."""
    from . import search_benchmark as sb
    from .search_index_v2 import SearchIndexV2Error
    from .search_query_v2 import SearchEngineV2

    queries_path = args.queries
    if queries_path is None:
        queries_path = Path(__file__).resolve().parent / "data" / "search_dev_queries.json"
    try:
        qset = sb.load_query_set(queries_path)
        if args.mode == "held-out":
            if not args.held_out:
                print("sig-exports search-benchmark: --held-out is required")
                return 2
            desc = sb.load_held_out_descriptor(args.descriptor)
            doc = sb.verify_held_out_blob(Path(args.held_out).read_bytes(), desc)
            engine = SearchEngineV2.open_release(args.release)
            try:
                report = sb.run_benchmark(
                    lambda q: engine.search(sb.engine_params(q)),
                    sb.adapt_held_out_queries(doc),
                    mode="held-out",
                    set_id=desc.get("set_id"),
                    release={
                        "publication_id": engine.publication_id,
                        "label": engine.release_label,
                        "as_of_world": engine.as_of_world,
                    },
                    held_out_descriptor=desc,
                    generated_at=args.generated_at,
                )
            finally:
                engine.close()
        else:
            report = sb.run_release_benchmark(
                args.release,
                qset,
                mode=args.mode,
                generated_at=args.generated_at,
            )
    except sb.SearchBenchmarkError as e:
        print(f"sig-exports search-benchmark: {e.code} — {e.detail}")
        return 4
    except SearchIndexV2Error as e:
        print(f"sig-exports search-benchmark: {e.code} — {e.detail}")
        return 4
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0


def _run_search_acceptance(args: argparse.Namespace) -> int:
    """The P36.71 acceptance leg — offline; the sealed blob is digest-
    verified, never read otherwise, and never written to the tree."""
    import subprocess
    import tempfile

    from . import search_acceptance as sa
    from . import search_benchmark as sb
    from .search_index_v2 import SearchIndexV2Error
    from .search_query_v2 import SearchQueryV2Error

    blob: bytes | None = None
    tmpdir: tempfile.TemporaryDirectory[str] | None = None
    try:
        if args.held_out:
            blob = Path(args.held_out).read_bytes()
        elif args.emit_held_out:
            tmpdir = tempfile.TemporaryDirectory(prefix="sig-heldout-")
            tmp = Path(tmpdir.name) / "set.json"
            r = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "ops",
                    "held-out",
                    "emit",
                    "--out",
                    str(tmp),
                ],
                capture_output=True,
                text=True,
            )
            if r.returncode != 0 or not tmp.is_file():
                print(
                    "sig-exports search-acceptance: held_out_emit — "
                    f"`python -m ops held-out emit` failed: {r.stderr.strip()[:300]}"
                )
                return 4
            blob = tmp.read_bytes()
        desc = sb.load_held_out_descriptor(args.descriptor)
        billing = None
        if args.billing:
            billing = json.loads(Path(args.billing).read_text(encoding="utf-8"))
        report = sa.run_acceptance(
            args.release,
            dev_queries=args.queries,
            held_out_blob=blob,
            descriptor=desc,
            billing=billing,
            generated_at=args.generated_at,
            posture=str(args.posture or "local"),
        )
    except sb.SearchBenchmarkError as e:
        print(f"sig-exports search-acceptance: {e.code} — {e.detail}")
        return 4
    except (SearchIndexV2Error, SearchQueryV2Error) as e:
        print(f"sig-exports search-acceptance: {e.code} — {e.detail}")
        return 4
    finally:
        if tmpdir is not None:
            tmpdir.cleanup()  # the sealed bytes leave no trace
    out = json.dumps(report, indent=2, sort_keys=True)
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(out + "\n", encoding="utf-8")
    else:
        print(out)
    if args.enforce and report["verdict"] != "pass":
        print(
            f"sig-exports search-acceptance: verdict {report['verdict']} — "
            f"unmet: {', '.join(report['unmet']) or 'none'}",
            file=sys.stderr,
        )
        return 4
    return 0


def _json_outline(doc: object) -> tuple[tuple[tuple[float, float], ...], ...]:
    """JSON rings → the figure kit's ``Outline`` (lists of ``[lon, lat]``)."""
    if not isinstance(doc, (list, tuple)):
        raise ValueError("outline is not a list of rings")
    return tuple(
        tuple((float(p[0]), float(p[1])) for p in ring)
        for ring in doc  # type: ignore[union-attr]
    )


def _run_figure(args: argparse.Namespace) -> int:
    """The P36.27 static-figure verbs — all offline; a malformed spec or a
    figure that cannot meet its contract refuses on stdout (never a partial
    emission — SIG-ENG-042)."""
    from . import figures as fig

    try:
        spec_doc = json.loads(Path(args.in_file).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        print(f"sig-exports figure: cannot read spec — {e}")
        return 4
    try:
        narrow_svg: str | None = None
        if args.verb == "map":
            map_result = fig.build_map_figure(fig.spec_from_dict(spec_doc))
            svg = map_result.svg
            meta = map_result.to_json()
        elif args.verb in ("network", "ego", "chart"):
            static_result = (
                fig.build_chart(fig.chart_spec_from_dict(spec_doc))
                if args.verb == "chart"
                else (fig.build_network_figure if args.verb == "network" else fig.build_ego_figure)(
                    fig.graph_spec_from_dict(spec_doc)
                )
            )
            svg = static_result.svg
            narrow_svg = static_result.svg_narrow
            meta = static_result.to_json()
            meta["svg_narrow_bytes"] = len(narrow_svg.encode("utf-8"))
        elif args.verb == "locator":
            svg = fig.build_locator(
                _json_outline(spec_doc["context_outline"]),
                _json_outline(spec_doc["focus_outline"]),
                str(spec_doc["context_name"]),
                str(spec_doc["focus_name"]),
            )
            meta = {"schema": "sig.figure-locator-meta/1"}
        else:
            entries = [
                fig.SpriteEntry(str(e["jkey"]), _json_outline(e["outline"]))
                for e in spec_doc["entries"]
            ]
            svg, meta = fig.build_index_sprite(entries)
        if args.standalone:
            svg = fig.standalone_document(svg)
            if narrow_svg is not None:
                narrow_svg = fig.standalone_document(narrow_svg)
    except fig.FigureKitError as e:
        print(f"sig-exports figure {args.verb}: refused — {e}")
        return 4
    except (KeyError, TypeError, ValueError) as e:
        print(f"sig-exports figure {args.verb}: malformed spec — {e}")
        return 4
    Path(args.out).write_text(svg, encoding="utf-8")
    if args.out_narrow:
        if narrow_svg is None:
            print(f"sig-exports figure {args.verb}: --out-narrow has no narrow variant")
            return 4
        Path(args.out_narrow).write_text(narrow_svg, encoding="utf-8")
    if args.meta:
        Path(args.meta).write_text(
            json.dumps(meta, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
    print(json.dumps({"verb": args.verb, "out": args.out, "bytes": len(svg.encode("utf-8"))}))
    return 0


def _run_release(args: argparse.Namespace) -> int:
    """The P32.13 release verbs — all offline; non-zero exits carry the
    refusal reason on stdout (never a partial/silent success)."""
    from . import release as rel

    verb = args.release_command
    if verb == "build":
        try:
            build = rel.build_release(
                args.export_dir,
                args.out,
                renderer_revision=args.renderer_revision,
                descriptor_version=args.schema_version,
                page_size=args.page_size,
                environment=args.environment,
                label=args.label,
                labels_registry=args.labels_registry,
                built_at=args.built_at,
                boundaries_root=args.boundaries_root,
                disclosures_path=Path(args.disclosures_toml) if args.disclosures_toml else None,
                previous_release=args.changes_against,
                previous_publication_id=args.previous_publication,
                previous_export_dir=args.previous_export_dir,
            )
        except rel.ReleaseError as e:
            print(f"sig-exports release build: refused — {e}")
            return 4
        print(json.dumps(build.report, indent=2))
        return 0
    if verb == "validate":
        report = rel.validate_release(args.release)
        print(
            json.dumps(
                {
                    "publication_id": report.publication_id,
                    "state": report.state,
                    "failures": report.failures,
                    "artifacts_checked": report.artifacts_checked,
                },
                indent=2,
            )
        )
        return 0 if report.state == "complete" else 4
    if verb == "activate":
        try:
            act = rel.activate(args.registry, args.release)
        except rel.ReleaseError as e:
            print(f"sig-exports release activate: refused — {e}")
            return 4
        print(json.dumps(act, indent=2))
        return 0
    if verb == "promote":
        from .release_identity import ClockGuardError, LabelRegistryError

        # The live tree/push probes default to the repo this source tree sits
        # in — the machine the operator runs the gate on.
        repo = Path(args.repo) if args.repo else Path(__file__).resolve().parents[3]
        try:
            act = rel.promote(args.registry, args.release, repo_root=repo)
        except (rel.ReleaseError, ClockGuardError, LabelRegistryError) as e:
            print(f"sig-exports release promote: refused — {e}")
            return 4
        print(json.dumps(act, indent=2))
        return 0
    if verb == "label-allocate":
        from .release_identity import LabelRegistryError, allocate_label

        try:
            label = allocate_label(Path(args.registry), args.as_of, environment=args.environment)
        except LabelRegistryError as e:
            print(f"sig-exports release label-allocate: refused — {e}")
            return 4
        print(label)
        return 0
    if verb == "rollback":
        try:
            out = rel.rollback(args.registry, args.publication)
        except rel.ReleaseError as e:
            print(f"sig-exports release rollback: refused — {e}")
            return 4
        print(json.dumps(out, indent=2))
        return 0
    if verb == "withdraw":
        from policy.eligibility import (
            Disposition,
            ReasonCategory,
            TargetKind,
            new_disposition,
        )

        decided = datetime.fromisoformat(args.decided_at) if args.decided_at else None
        rec = new_disposition(
            target_kind=TargetKind(args.target_kind),
            target_id=args.target_id,
            disposition=Disposition(args.disposition),
            reason_category=ReasonCategory(args.reason),
            authority=args.authority,
            decided_at=decided,
            evidence_claim_id=args.evidence_claim_id,
        )
        rel.record_withdrawal(args.registry, [rec])
        print(f"recorded {args.disposition} on {args.target_kind}:{args.target_id}")
        return 0
    if verb == "apply-withdrawals":
        registry = rel.ReleaseRegistry(Path(args.registry))
        staged = Path(args.staged)
        latest_pub = (registry.latest() or {}).get("publication_id")
        # P35.13: the tombstones this verb rewrites carry the CURRENT
        # release's §6.1 stamp — a mutable page always names the release it
        # answers for.
        stamp = (
            rel.load_mutable_stamp(staged / f"releases/{latest_pub}/release.json")
            if latest_pub
            else None
        )
        out = rel.apply_withdrawals(staged, registry.withdrawals(), stamp=stamp)
        print(json.dumps(out, indent=2))
        return 0
    if verb == "resolve":
        out = rel.resolve_selector(
            args.registry,
            as_of_world=args.as_of_world,
            as_of_belief=args.as_of_belief,
            ruleset=args.ruleset,
            path=args.path,
        )
        print(json.dumps(out, indent=2))
        code = {
            "current": 0,
            "redirect": 0,
            "invalid": 2,
            "unavailable": 4,
            "ambiguous": 3,
        }
        return code.get(str(out.get("status")), 5)
    if verb == "check-access":
        out = rel.route_access(args.registry, args.route)
        print(json.dumps(out, indent=2))
        return 0 if out.get("permitted") else 4
    if verb == "measure":
        out = rel.measure_build(
            args.export_dir,
            args.out,
            renderer_revision=args.renderer_revision,
        )
        print(json.dumps(out, indent=2))
        return 0
    if verb == "catalog":
        # P32.14: the catalog the web data layer reads — activated
        # publications + compartments, emitted from the registry. An
        # un-activated registry emits the honest empty catalog.
        registry = rel.ReleaseRegistry(Path(args.registry))
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        from .manifest import canonical_json as _cj

        out_path.write_bytes(_cj(registry.catalog()) + b"\n")
        print(f"wrote {out_path}")
        return 0
    return 2


def _manifest_rows(path: str | None) -> set[str]:
    """The ticket ids declared by the manifest (``NNN_Px.y__name.md`` rows)."""
    import re

    manifest = Path(path) if path else _repo_root() / "docs/tickets/00_MANIFEST.md"
    return set(re.findall(r"\d+_(P\d+\.\d+[a-z]?)__", manifest.read_text(encoding="utf-8")))


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[3]


def _run_boundaries(args: argparse.Namespace) -> int:
    """The P35.17 boundary-pack / jurisdiction-registry verbs — all offline;
    fail-closed exits carry the refusal reason on stdout."""
    from . import boundary_pack as bp
    from . import jurisdictions as jr

    verb = args.boundaries_command
    spec_path = getattr(args, "spec", None)
    if verb == "build":
        try:
            spec = bp.load_spec(spec_path or bp.PACK_SPEC_RESOURCE_PATH)
            manifest = bp.build_pack(
                spec,
                args.inputs,
                args.out,
                sources_toml=args.sources_toml,
                fixture_inputs=args.fixture,
            )
        except bp.BoundaryPackError as e:
            print(f"sig-exports boundaries build: refused — {e}")
            return 4
        print(
            json.dumps(
                {
                    "pack_id": manifest["pack_id"],
                    "boundaries_root": manifest["boundaries_root"],
                    "layers": len(manifest["layers"]),
                    "gate": manifest["gate"]["mode"],
                },
                indent=2,
            )
        )
        return 0
    if verb == "registry":
        try:
            spec = bp.load_spec(spec_path or bp.PACK_SPEC_RESOURCE_PATH)
            doc = jr.build_registry(spec, args.pack)
            jr.write_registry(doc, args.out)
        except (bp.BoundaryPackError, ValueError) as e:
            print(f"sig-exports boundaries registry: refused — {e}")
            return 4
        print(
            json.dumps(
                {
                    "schema": doc["schema"],
                    "rows": len(doc["rows"]),
                    "boundaries_root": doc["boundary_pack"]["boundaries_root"],
                },
                indent=2,
            )
        )
        return 0
    if verb == "verify":
        failures = bp.verify_pack(args.pack)
        if failures:
            print(json.dumps({"pack": args.pack, "failures": failures}, indent=2))
            return 4
        print(json.dumps({"pack": args.pack, "failures": []}, indent=2))
        return 0
    if verb == "root":
        try:
            manifest = bp.read_manifest(args.pack)
            failures = bp.verify_pack(args.pack)
            if failures:
                raise bp.BoundaryPackError("\n  ".join(failures))
        except bp.BoundaryPackError as e:
            print(f"sig-exports boundaries root: refused — {e}")
            return 4
        print(manifest["boundaries_root"])
        return 0
    if verb == "stage":
        try:
            failures = bp.verify_pack(args.pack)
            if failures:
                raise bp.BoundaryPackError("\n  ".join(failures))
            dest = bp.copy_pack(args.pack, args.export_dir)
        except bp.BoundaryPackError as e:
            print(f"sig-exports boundaries stage: refused — {e}")
            return 4
        print(json.dumps({"staged": str(dest)}, indent=2))
        return 0
    if verb == "lookup":
        try:
            doc = jr.read_registry(args.registry)
            hits = jr.lookup(doc["rows"], args.name, level=args.level, within=args.within)
        except (bp.BoundaryPackError, ValueError) as e:
            print(f"sig-exports boundaries lookup: refused — {e}")
            return 4
        print(json.dumps({"rules": jr.LOOKUP_RULESET, "candidates": hits}, indent=2))
        return 0
    if verb == "validate":
        try:
            doc = jr.read_registry(args.registry)
        except bp.BoundaryPackError as e:
            print(f"sig-exports boundaries validate: refused — {e}")
            return 4
        print(json.dumps({"schema": doc["schema"], "rows": len(doc["rows"])}, indent=2))
        return 0
    return 2


def _run_quality(args: argparse.Namespace) -> int:
    """The P34.44a registry verbs — validate / diff (offline, read-only)."""
    import dataclasses

    from . import quality as q

    if args.quality_command == "validate":
        try:
            registry = q.load_registry(args.registry, known_rows=_manifest_rows(args.manifest))
        except (q.RegistryError, FileNotFoundError) as e:
            print(f"sig-exports quality validate: {e}")
            return 4
        print(
            json.dumps(
                {
                    "schema": q.SCHEMA,
                    "version": registry.version,
                    "checks": len(registry.checks),
                    "digest": registry.digest,
                },
                indent=2,
            )
        )
        return 0
    if args.quality_command == "page":
        report = json.loads(Path(args.report).read_text(encoding="utf-8")) if args.report else None
        registry = q.load_registry()
        doc = q.build_quality_page(
            registry,
            report,
            generated_at=args.generated_at,
            target=args.target,
        )
        errors = q.quality_page_lint_errors(doc)
        if errors:
            print("sig-exports quality page: " + "; ".join(errors), file=sys.stderr)
            return 4
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(doc, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        print(f"wrote {out}")
        return 0
    if args.quality_command == "diff":
        try:
            known = _manifest_rows(None)
            old = q.load_registry(args.old, known)
            new = q.load_registry(args.new, known)
        except (q.RegistryError, FileNotFoundError) as e:
            print(f"sig-exports quality diff: {e}")
            return 4
        violations = q.diff_registry(old, new, ticket=args.ticket, adr_ids=tuple(args.adr))
        print(
            json.dumps(
                {
                    "version": "sig.quality-diff/1",
                    "ticket": args.ticket,
                    "violations": [dataclasses.asdict(v) for v in violations],
                },
                indent=2,
            )
        )
        return 4 if violations else 0
    if args.quality_command == "apply-baselines":
        doc = json.loads(Path(args.report).read_text(encoding="utf-8"))
        registry_path = args.registry or q.DEFAULT_REGISTRY_PATH
        registry_text = Path(registry_path).read_text(encoding="utf-8")
        known = _manifest_rows(args.manifest)
        old = q.load_registry(registry_path, known)
        # The proposal is recomputed from the record's own reports — the
        # record is evidence, the registry + ratchet rules are the arbiter.
        if doc.get("version") == q.BASELINE_VERSION:
            reports = dict(doc.get("reports") or {})
        elif doc.get("version") == q.REPORT_VERSION:
            reports = {str(doc.get("placement") or "M"): doc}
        else:
            print(
                f"sig-exports quality apply-baselines: record version "
                f"{doc.get('version')!r} is neither {q.BASELINE_VERSION} "
                f"nor {q.REPORT_VERSION}",
                file=sys.stderr,
            )
            return 4
        proposal = q.baseline_proposal(old, reports)
        run_id = args.run_id or str(doc.get("run_id") or "")
        if not run_id:
            print(
                "sig-exports quality apply-baselines: --run-id required (the record carries none)",
                file=sys.stderr,
            )
            return 4
        try:
            new_text = q.apply_baselines(
                registry_text,
                proposal,
                run_id=run_id,
                at=args.date,
                ticket=args.ticket,
                adr_ids=tuple(args.adr or ()),
                known_rows=known,
            )
        except q.RegistryError as e:
            print(f"sig-exports quality apply-baselines: refused — {e}", file=sys.stderr)
            return 4
        changing = [r for r in proposal if r.get("proposed") is not None]
        print(
            json.dumps(
                {
                    "version": "sig.quality-baseline-apply/1",
                    "run_id": run_id,
                    "baseline_at": args.date,
                    "ticket": args.ticket,
                    "adrs": list(args.adr or []),
                    "checks_rebased": [
                        {
                            "check": r["check"],
                            "old": r.get("baseline_old"),
                            "new": r["proposed"],
                            "state": r["state"],
                        }
                        for r in changing
                    ],
                    "untouched": [r["check"] for r in proposal if r.get("proposed") is None],
                },
                indent=2,
            )
        )
        if args.out:
            Path(args.out).write_text(new_text, encoding="utf-8")
            print(f"wrote {args.out}", file=sys.stderr)
        elif args.write:
            Path(registry_path).write_text(new_text, encoding="utf-8")
            print(f"wrote {registry_path}", file=sys.stderr)
        else:
            print(
                "dry-run: re-run with --write (or --out) to apply — "
                "the diff check above already passed",
                file=sys.stderr,
            )
        return 0
    return 2
