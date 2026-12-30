# SPDX-License-Identifier: Apache-2.0
# Copyright (C) 2026 The SIG project. Code is Apache-2.0; data and documentation
# carry per-artifact licences — see LICENSE and docs/2_canonical_design_spec.md §42.
"""The read-only quality harness — the P34.44a probe runner (SIG-CONF-006/007/008/013).

`exports.quality` owns the ruleset: the registry, the ratchet engine and the
record shapes. This module owns the *runner*: for a placement it selects the
registry's checks, runs each implemented evaluator — spine evaluators over a
READ-ONLY connection (the audit login's posture: ``default_transaction_read_only``,
a 60 s statement timeout; the harness opens one transaction and never writes),
or file scans over a release/build directory — and emits the
``sig.quality-report/1`` + ``sig.probe-run/1`` records.

A registered check whose evaluation seam does not exist yet (the replay seam,
the lineage/collapse seams, the procurement surfaces) reports
``not_evaluable`` with the seam named — never a pass, never a silent skip
(SIG-ENG-042 / B4 G11). P34.44b adds the run surface on top of this runner:
the in-container ``nightly`` verb (the ``sig-quality-probe`` job's command —
window-suppressed, record-emitting, alerting on failure), the ``baseline``
verb (the L2 reproduction + baseline proposal leg), and the ``job`` surface
that renders the declaration ``ops/quality_probe.toml``.
"""

from __future__ import annotations

import csv
import json
import os
import re
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from exports.quality import (
    CheckOutcome,
    CheckRegistry,
    Measurement,
    QualityCheck,
    baseline_established_outcome,
    build_probe_run,
    build_quality_report,
    evaluate_check,
    load_registry,
)

# ---------------------------------------------------------------------------
# The evaluator contract

#: A check evaluator: given the run context it measures the spine/files and
#: returns a Measurement. It NEVER writes; a DB evaluator runs under the
#: read-only session the runner opens.
Evaluator = Callable[["EvalContext"], Measurement]


@dataclass(frozen=True)
class EvalContext:
    """What the runner hands an evaluator for one run."""

    conn: Any = None  # psycopg connection (read-only session) or a test stub
    scan_dir: Path | None = None  # release/build dir for file scans (R/P checks)
    #: The agent-review records dir (docs/build/reports/agent-review) — the
    #: S-placement GQ-22 probe reads its appended sig.agent-review/1 JSONL.
    agent_review_dir: Path | None = None
    sample_percent: float | None = None  # TABLESAMPLE percent for B2 checks
    sample_seed: int = 42  # the REPEATABLE seed — always recorded
    #: ADR-260 (GQ-20): the candidate's TX-14 ``transparency/changes/index.json``
    #: — when unset, the one ``r/*/transparency/changes/index.json`` under
    #: ``scan_dir`` is used (none or several → not_evaluable).
    changes_index: Path | None = None
    #: ADR-265 (GQ-20): the promoted release's own R ``quality-report.json``.
    previous_report: Path | None = None
    #: ADR-260 (GQ-20): the release registry — a ``release_pipeline.Store``
    #: (read only; ``read``/``list`` are the only calls made).
    registry_store: Any = None


# ---------------------------------------------------------------------------
# DB evaluators — the M-placement spine checks implemented by this ticket.
# Each is a bounded SELECT-only probe. The aggregate numbers come back in
# `detail` so the report carries the evidence, not just the metric.


def _rows(conn: Any, sql: str, params: tuple = ()) -> list[Mapping[str, Any]]:
    cur = conn.execute(sql, params)
    cols = [d.name if hasattr(d, "name") else d[0] for d in cur.description]
    return [dict(zip(cols, r, strict=False)) for r in cur.fetchall()]


def _not_evaluable(check_id: str, reason: str) -> Measurement:
    return Measurement(check_id=check_id, offered=0, evaluated=0, not_evaluable_reason=reason)


def _claim_block(ctx: EvalContext) -> str:
    """The sampled claim relation for the heavy B2 census checks."""
    if ctx.sample_percent is not None:
        return (
            f"claim TABLESAMPLE SYSTEM ({float(ctx.sample_percent)}) "
            f"REPEATABLE ({int(ctx.sample_seed)})"
        )
    return "claim"


def eval_gq03(ctx: EvalContext) -> Measurement:
    """GQ-03 — exact current repeats of (subject, predicate, value, source)."""
    sql = f"""
        WITH cur AS (
          SELECT c.subject_id, c.predicate_id,
                 coalesce(c.value_text, c.value_num::text, c.value_geom::text,
                          c.value_json::text) AS val, ea.source_id
          FROM {_claim_block(ctx)} c
          JOIN claim_evidence ce ON ce.claim_id = c.claim_id
          JOIN evidence_capture ec ON ec.capture_id = ce.capture_id
          JOIN evidence_artifact ea ON ea.artifact_id = ec.artifact_id
          WHERE upper_inf(c.sys_period)
        ), dup AS (
          SELECT count(*) AS members
          FROM cur GROUP BY subject_id, predicate_id, val, source_id
          HAVING count(*) > 1
        )
        SELECT (SELECT count(*) FROM cur) AS total,
               coalesce((SELECT sum(members) FROM dup), 0) AS duplicate_members
    """
    r = _rows(ctx.conn, sql)[0]
    total, dup = int(r["total"]), int(r["duplicate_members"])
    return Measurement(
        check_id="GQ-03",
        offered=total,
        evaluated=total,
        measured=(dup / total) if total else None,
        sampled=ctx.sample_percent is not None,
        detail={
            "duplicate_members": dup,
            "sample_percent": ctx.sample_percent,
            "seed": ctx.sample_seed if ctx.sample_percent is not None else None,
        },
    )


def eval_gq05(ctx: EvalContext) -> Measurement:
    """GQ-05 — key stability: subjects whose point moved > 0.0005° between a
    source's latest two runs (L3 §3.1). A source with one run is honestly
    not-yet-comparable; zero comparable subjects is reported, not hidden."""
    rows = _rows(
        ctx.conn,
        """
        SELECT ea.source_id, c.subject_id, c.ingest_run_id AS run_id,
               max(CASE WHEN c.predicate_id = 'camera_latitude'
                        THEN c.value_num END) AS lat,
               max(CASE WHEN c.predicate_id = 'camera_longitude'
                        THEN c.value_num END) AS lon
        FROM claim c
        JOIN claim_evidence ce ON ce.claim_id = c.claim_id
        JOIN evidence_capture ec ON ec.capture_id = ce.capture_id
        JOIN evidence_artifact ea ON ea.artifact_id = ec.artifact_id
        WHERE upper_inf(c.sys_period)
          AND c.predicate_id IN ('camera_latitude', 'camera_longitude')
        GROUP BY ea.source_id, c.subject_id, c.ingest_run_id
        """,
    )
    order = {
        str(r["run_id"]): i
        for i, r in enumerate(
            _rows(
                ctx.conn,
                "SELECT run_id FROM ingest_run ORDER BY finished_at NULLS LAST, run_id",
            )
        )
    }
    by_source: dict[str, dict[str, dict[str, tuple[float, float]]]] = {}
    for r in rows:
        if r["lat"] is None or r["lon"] is None:
            continue
        by_source.setdefault(str(r["source_id"]), {}).setdefault(str(r["run_id"]), {})[
            str(r["subject_id"])
        ] = (float(r["lat"]), float(r["lon"]))
    compared = moved = offered = 0
    skipped_sources: list[str] = []
    for source_id, per_run in by_source.items():
        runs = sorted(per_run, key=lambda k: order.get(k, 1 << 30))
        # subjects in the latest run are the offered population — a source
        # with one run offers them but cannot evaluate them (honest count)
        offered += len(per_run[runs[-1]])
        if len(runs) < 2:
            skipped_sources.append(source_id)
            continue
        latest, previous = per_run[runs[-1]], per_run[runs[-2]]
        for subject, (lat, lon) in latest.items():
            prev = previous.get(subject)
            if prev is None:
                continue
            compared += 1
            if abs(lat - prev[0]) > 0.0005 or abs(lon - prev[1]) > 0.0005:
                moved += 1
    return Measurement(
        check_id="GQ-05",
        offered=offered,
        evaluated=compared,
        measured=(moved / compared) if compared else 0.0,
        detail={
            "moved": moved,
            "sources_compared": len(by_source) - len(skipped_sources),
            "sources_single_run": skipped_sources,
        },
    )


#: The seed publisher blocklist for GQ-07 — the publisher-as-operator strings
#: L2 M23 counted. The check's fixing row (P35.26) owns the real catalog; the
#: seed keeps the mechanical scan honest ("publisher strings are blocklisted").
PUBLISHER_BLOCKLIST: tuple[re.Pattern[str], ...] = tuple(
    re.compile(p, re.IGNORECASE)
    for p in (
        r"\bflock\b",
        r"\bmotorola\b",
        r"\bvigilant\b",
        r"\bgenetec\b",
        r"\brekor\b",
        r"\bneology\b",
        r"\bplatefinder\b",
    )
)


def eval_gq07(ctx: EvalContext) -> Measurement:
    """GQ-07 — camera_operator is an organization entity or the literal
    'unknown'; publisher strings violate."""
    rows = _rows(
        ctx.conn,
        """
        SELECT c.claim_id, c.value_text, c.object_entity, e.entity_type
        FROM claim c
        LEFT JOIN entity e ON e.entity_id = c.object_entity
        WHERE c.predicate_id = 'camera_operator' AND upper_inf(c.sys_period)
        """,
    )
    violations = publisher_hits = 0
    for r in rows:
        if r["object_entity"] is not None:
            if r["entity_type"] != "organization":
                violations += 1
            continue
        text = str(r["value_text"] or "")
        if text.strip().lower() == "unknown":
            continue
        violations += 1
        if any(p.search(text) for p in PUBLISHER_BLOCKLIST):
            publisher_hits += 1
    return Measurement(
        check_id="GQ-07",
        offered=len(rows),
        evaluated=len(rows),
        measured=violations,
        detail={
            "violations": violations,
            "publisher_blocklist_hits": publisher_hits,
        },
    )


def eval_gq11(ctx: EvalContext) -> Measurement:
    """GQ-11 — undeclared copying: source-layer pairs where > 50 % of the
    smaller layer's distinct points sit within 1 m of the other layer's.
    No declared-lineage seam exists yet, so every overlap counts as undeclared
    — matching L2's "at least 11 inferred, 0 declared"."""
    pairs = _rows(
        ctx.conn,
        """
        WITH pts AS (
          SELECT DISTINCT ea.source_id, c.subject_id, c.value_geom
          FROM claim c
          JOIN claim_evidence ce ON ce.claim_id = c.claim_id
          JOIN evidence_capture ec ON ec.capture_id = ce.capture_id
          JOIN evidence_artifact ea ON ea.artifact_id = ec.artifact_id
          WHERE upper_inf(c.sys_period) AND c.value_geom IS NOT NULL
        ), layers AS (
          SELECT source_id, count(DISTINCT subject_id) AS n
          FROM pts GROUP BY source_id
        ), pairlist AS (
          SELECT a.source_id AS a_src, b.source_id AS b_src,
                 a.n AS a_n, b.n AS b_n
          FROM layers a JOIN layers b ON a.source_id < b.source_id
        ), overlap AS (
          SELECT a.source_id AS a_src, b.source_id AS b_src,
                 count(DISTINCT a.subject_id) AS a_within,
                 count(DISTINCT b.subject_id) AS b_within
          FROM pts a JOIN pts b
            ON a.source_id < b.source_id
           AND ST_DWithin(a.value_geom::geography, b.value_geom::geography, 1.0)
          GROUP BY a.source_id, b.source_id
        )
        SELECT p.a_src, p.b_src, p.a_n, p.b_n,
               coalesce(o.a_within, 0) AS a_within,
               coalesce(o.b_within, 0) AS b_within
        FROM pairlist p
        LEFT JOIN overlap o ON o.a_src = p.a_src AND o.b_src = p.b_src
        """,
    )
    violating = []
    for r in pairs:
        smaller = min(int(r["a_n"]), int(r["b_n"]))
        covered = int(r["a_within"]) if int(r["a_n"]) <= int(r["b_n"]) else int(r["b_within"])
        if smaller and covered > 0.5 * smaller:
            violating.append((r["a_src"], r["b_src"]))
    return Measurement(
        check_id="GQ-11",
        offered=len(pairs),
        evaluated=len(pairs),
        measured=len(violating),
        detail={
            "violating_pairs": violating,
            "declared_lineage": "no lineage seam in schema — every overlap is undeclared (P35.25)",
        },
    )


def eval_gq13(ctx: EvalContext) -> Measurement:
    """GQ-13 — contradiction recall: current resolutions whose considered
    claims disagree (two or more distinct values) must be contested or carry
    dissent. (Distinct literal values is the documented seed approximation of
    'beyond the predicate tolerance'.)"""
    rows = _rows(
        ctx.conn,
        """
        SELECT r.resolution_id, r.contradiction_state,
               cardinality(r.dissenting_claims) AS dissent_n,
               count(DISTINCT coalesce(c.value_text, c.value_num::text)) AS distinct_vals
        FROM resolution r
        JOIN claim c ON c.claim_id = ANY(r.considered_claims)
        WHERE upper_inf(r.sys_period)
        GROUP BY r.resolution_id, r.contradiction_state, r.dissenting_claims
        """,
    )
    contested_population = [r for r in rows if int(r["distinct_vals"]) >= 2]
    violations = sum(
        1
        for r in contested_population
        if r["contradiction_state"] == "uncontested" and int(r["dissent_n"]) == 0
    )
    return Measurement(
        check_id="GQ-13",
        offered=len(rows),
        evaluated=len(contested_population),
        measured=violations,
        detail={
            "resolutions_with_disagreement": len(contested_population),
            "violations": violations,
            "approximation": "distinct literal values ≈ beyond predicate tolerance",
        },
    )


def eval_gq15(ctx: EvalContext) -> Measurement:
    """GQ-15 — published/live edges carry observed or valid time (or an
    explicit kind), none begin at the epoch, and no (from, to, kind) has live
    duplicates. 'Undated' = no observed_at AND a fully unbounded valid_period
    AND no explicit valid_from_kind beyond the 'unknown' default."""
    rows = _rows(
        ctx.conn,
        """
        SELECT relationship_id, from_entity, to_entity, edge_type,
               observed_at IS NOT NULL AS has_observed,
               (lower_inf(valid_period) AND upper_inf(valid_period)) AS undated,
               valid_from_kind,
               lower(valid_period) = '1970-01-01T00:00:00Z'::timestamptz AS epoch_start
        FROM relationship WHERE upper_inf(sys_period)
        """,
    )
    undated = epoch = 0
    groups: dict[tuple, int] = {}
    for r in rows:
        if r["undated"] and not r["has_observed"] and r["valid_from_kind"] == "unknown":
            undated += 1
        if r["epoch_start"]:
            epoch += 1
        key = (str(r["from_entity"]), str(r["to_entity"]), str(r["edge_type"]))
        groups[key] = groups.get(key, 0) + 1
    duplicates = sum(n - 1 for n in groups.values() if n > 1)
    violations = undated + epoch + duplicates
    return Measurement(
        check_id="GQ-15",
        offered=len(rows),
        evaluated=len(rows),
        measured=violations,
        detail={"undated": undated, "epoch_start": epoch, "duplicate_edges": duplicates},
    )


#: GQ-18 walks ``claim`` in primary-key order, this many rows per statement —
#: the national census does not fit one statement under ``sig_audit``'s 60 s
#: cap (SQLSTATE 57014, D-P37.65a-35), and the cap is never raised for a check.
GQ18_BATCH_CLAIMS = 50_000


def eval_gq18(ctx: EvalContext) -> Measurement:
    """GQ-18 — per-source share of current claims bound to a byte-bearing
    capture with a locator; the metric is the worst source's share.

    A claim's source is its earliest capture's; a claim with no capture is
    ``(unbound)``. The census is complete: it is split into key ranges, never
    sampled, and each range is its own statement."""
    totals: dict[str, int] = {}
    bound: dict[str, int] = {}
    low = "00000000-0000-0000-0000-000000000000"
    statements = 0
    while True:
        edge = _rows(
            ctx.conn,
            """
            SELECT claim_id FROM claim
            WHERE claim_id > %s::uuid
            ORDER BY claim_id OFFSET %s LIMIT 1
            """,
            (low, GQ18_BATCH_CLAIMS - 1),
        )
        high = str(edge[0]["claim_id"]) if edge else "ffffffff-ffff-ffff-ffff-ffffffffffff"
        rows = _rows(
            ctx.conn,
            """
            WITH src AS (
              SELECT ce.claim_id,
                     (array_agg(ea.source_id ORDER BY ec.retrieved_at, ea.source_id))[1]
                       AS source_id,
                     bool_or(ec.byte_size > 0 AND ea.stable_locator IS NOT NULL) AS bound
              FROM claim_evidence ce
              JOIN evidence_capture ec ON ec.capture_id = ce.capture_id
              JOIN evidence_artifact ea ON ea.artifact_id = ec.artifact_id
              WHERE ce.claim_id > %s::uuid AND ce.claim_id <= %s::uuid
              GROUP BY ce.claim_id
            )
            SELECT coalesce(s.source_id, '(unbound)') AS source_id,
                   count(*) AS total,
                   count(*) FILTER (WHERE s.bound) AS bound
            FROM claim c
            LEFT JOIN src s ON s.claim_id = c.claim_id
            WHERE upper_inf(c.sys_period)
              AND c.claim_id > %s::uuid AND c.claim_id <= %s::uuid
            GROUP BY coalesce(s.source_id, '(unbound)')
            """,
            (low, high, low, high),
        )
        statements += 1
        for r in rows:
            source = str(r["source_id"])
            totals[source] = totals.get(source, 0) + int(r["total"])
            bound[source] = bound.get(source, 0) + int(r["bound"])
        if not edge:
            break
        low = high
    per_source = {s: bound[s] / totals[s] for s in sorted(totals)}
    return Measurement(
        check_id="GQ-18",
        offered=sum(totals.values()),
        evaluated=sum(totals.values()),
        measured=min(per_source.values()) if per_source else None,
        detail={
            "per_source_share": per_source,
            "metric": "worst-source share",
            "claim_ranges": statements,
        },
    )


def eval_gq19(ctx: EvalContext) -> Measurement:
    """GQ-19 — upstream count reconciliation (SIG-CONF-009 / C11): the share
    of recorded reconciliation pairs classified ``unexplained`` (the writer
    assigns that class only above the 1 % threshold, so the share is the
    check's fail-rate).

    The recording surface is ``ingest_run_report.upstream_reconciliation``
    (P35.34 — per-target pairs from the FetchRecord's declared upstream
    counts plus the run-level pair). The check stays ``report`` mode —
    promotion to ``enforce`` is CONF-01's placement decision, not this
    evaluator's. A spine without the P35.34 column, or with zero recorded
    pairs, is honestly not_evaluable — never a pass.
    """
    try:
        rows = _rows(
            ctx.conn,
            """
            SELECT report_id, source_id, upstream_reconciliation
            FROM ingest_run_report
            WHERE upstream_reconciliation IS NOT NULL
            """,
        )
    except Exception:  # noqa: BLE001 — the pre-P35.34 spine answers honestly
        return _not_evaluable(
            "GQ-19",
            "ingest_run_report.upstream_reconciliation is not deployed on this spine",
        )
    offered = evaluated = in_range = explained = unexplained = not_eval_pairs = 0
    offenders: list[dict[str, Any]] = []
    for row in rows:
        rec = row.get("upstream_reconciliation")
        pairs = rec.get("pairs") if isinstance(rec, Mapping) else None
        for pair in pairs or []:
            if not isinstance(pair, Mapping):
                continue
            offered += 1
            cls = str(pair.get("classification") or "")
            if cls == "unexplained":
                unexplained += 1
                if len(offenders) < 25:
                    offenders.append(
                        {
                            "report_id": str(row.get("report_id")),
                            "source_id": row.get("source_id"),
                            "target": pair.get("target"),
                            "difference_pct": pair.get("difference_pct"),
                        }
                    )
            elif cls == "explained":
                explained += 1
            elif cls == "in_range":
                in_range += 1
            else:
                not_eval_pairs += 1
            if cls in ("in_range", "explained", "unexplained"):
                evaluated += 1
    return Measurement(
        check_id="GQ-19",
        offered=offered,
        evaluated=evaluated,
        measured=(unexplained / evaluated) if evaluated else None,
        detail={
            "reports_with_reconciliation": len(rows),
            "in_range": in_range,
            "explained": explained,
            "unexplained": unexplained,
            "not_evaluable_pairs": not_eval_pairs,
            "unexplained_sample": offenders,
        },
    )


def eval_gq21(ctx: EvalContext) -> Measurement:
    """GQ-21 — accountability join rate: share of deployment entities with an
    operator claim (the procurement-buyer half joins when its surface lands)."""
    r = _rows(
        ctx.conn,
        """
        SELECT count(*) AS deployments,
               count(*) FILTER (WHERE EXISTS (
                   SELECT 1 FROM claim c
                   WHERE c.subject_id = e.entity_id
                     AND c.predicate_id = 'camera_operator'
                     AND upper_inf(c.sys_period)
               )) AS with_operator
        FROM entity e WHERE e.entity_type = 'deployment'
        """,
    )[0]
    total, bound = int(r["deployments"]), int(r["with_operator"])
    # P37.46a (R11-CONF-13): the second half — operators that are also
    # procurement buyers. An org entity joins when it is the object of a
    # camera_operator claim AND of a buyer claim (the crosswalk lanes'
    # identifier assertions are what let distinct rows share one entity).
    buyers = _rows(
        ctx.conn,
        """
        SELECT count(DISTINCT op.object_entity) AS joined
        FROM claim op
        WHERE op.predicate_id = 'camera_operator'
          AND op.object_entity IS NOT NULL
          AND upper_inf(op.sys_period)
          AND EXISTS (
              SELECT 1 FROM claim b
              WHERE b.predicate_id = 'buyer'
                AND b.object_entity = op.object_entity
                AND upper_inf(b.sys_period)
          )
        """,
    )[0]
    joined = int(buyers["joined"])
    return Measurement(
        check_id="GQ-21",
        offered=total,
        evaluated=total,
        measured=(bound / total) if total else None,
        detail={
            "deployments_with_operator": bound,
            "operators_also_buyers": joined,
        },
    )


#: Inferential tiers whose auto-write is locked (GQ-24): tiers 3g (across
#: independent lineages), 4g and 5g outright, plus any 1g label that is not a
#: namespace join — ``1g:shared_upstream_ref`` IS the namespace variant (a
#: deterministic upstream-reference join, not identity inference) and stays
#: legal. New 1g labels fail closed into the locked set.
_NAMESPACE_1G_LABELS: frozenset[str] = frozenset({"1g:shared_upstream_ref"})
#: Ruleset v3 (P35.46) renamed the inferential tiers ``P3:``/``P4:``/``P5:``;
#: its ``C1:``/``C2:`` labels are recorded derivations, not inferences. Any
#: other ``P`` tier fails closed. The SQL count below uses the same pattern.
_INFERENTIAL_TIER_PATTERN = r"^([345]g|1g|P[0-9]+):"
_INFERENTIAL_TIER_RE = re.compile(_INFERENTIAL_TIER_PATTERN)


def _is_inferential_tier(tier_label: str) -> bool:
    """A tier label naming an identity inference (never the namespace join)."""
    return bool(_INFERENTIAL_TIER_RE.match(tier_label)) and (tier_label not in _NAMESPACE_1G_LABELS)


def eval_gq24(ctx: EvalContext) -> Measurement:
    """GQ-24 — the inferential auto-write lock: auto-written same-device
    decisions in any identity-inference tier while no B5 evaluation certifies
    that tier.

    P34.45 scoping. The spine is append-only: a superseded run's auto_write
    rows can never be deleted, so the violation set is the LATEST completed
    execution's run — what a reader resolves today. Inferential auto_writes
    recorded under superseded runs are still *detected* and disclosed
    (``historical_inferential_auto_writes``), never silently excused. And a
    zero is never vacuous (SIG-ENG-042): with no completed execution or a
    latest run carrying no inferential-tier decisions the measurement reports
    ``evaluated=0`` and the ratchet's vacuous-pass guard fails it.
    """
    latest = _rows(
        ctx.conn,
        """
        SELECT run_key FROM camera_site_execution
        ORDER BY completed_at DESC, execution_id DESC LIMIT 1
        """,
    )
    latest_run = str(latest[0]["run_key"]) if latest else None
    rows = _rows(
        ctx.conn,
        """
        SELECT match_id, match_tier, tier_label, run_key
        FROM camera_site_match
        WHERE disposition = 'auto_write' AND decided_by = 'auto'
        """,
    )
    violations = sum(
        1
        for r in rows
        if latest_run is not None
        and str(r["run_key"]) == latest_run
        and _is_inferential_tier(str(r["tier_label"]))
    )
    historical = sum(
        1
        for r in rows
        if str(r["run_key"]) != latest_run and _is_inferential_tier(str(r["tier_label"]))
    )
    # The evaluated population is the latest run's inferential-tier decision
    # set — 0 violations over 0 inferential decisions is not a pass.
    inferential_decisions = (
        int(
            _rows(
                ctx.conn,
                """
                SELECT count(*) AS n FROM camera_site_match
                WHERE run_key = %s AND tier_label ~ %s AND NOT tier_label = ANY(%s)
                """,
                (latest_run, _INFERENTIAL_TIER_PATTERN, sorted(_NAMESPACE_1G_LABELS)),
            )[0]["n"]
        )
        if latest_run is not None
        else 0
    )
    return Measurement(
        check_id="GQ-24",
        offered=inferential_decisions,
        evaluated=inferential_decisions,
        measured=violations if inferential_decisions else None,
        detail={
            "latest_run_key": latest_run,
            "inferential_decisions_latest_run": inferential_decisions,
            "inferential_auto_writes_latest_run": violations,
            "historical_inferential_auto_writes": historical,
            "auto_write_total": len(rows),
        },
    )


# ---------------------------------------------------------------------------
# File-scan evaluators — the R/P placement halves of GQ-14 and GQ-27.

_UUID_RE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
    r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)


def _sorted_listing(directory: Path) -> list[tuple[str, bool]] | None:
    """One directory's ``(name, is_real_dir)`` entries in name order — or
    None when it cannot be listed (``rglob`` skipped an unreadable or
    missing directory the same way). ``is_dir(follow_symlinks=False)``: a
    symlinked directory is a leaf, never descended — ``Path.rglob``'s
    Python 3.12 behaviour."""
    try:
        with os.scandir(directory) as it:
            return sorted((e.name, e.is_dir(follow_symlinks=False)) for e in it)
    except OSError:
        return None


def _walk_sorted(root: Path, keep: Callable[[str], bool]) -> Iterator[Path]:
    """Every non-directory entry under ``root`` whose name ``keep`` accepts,
    in exactly the order ``sorted(root.rglob(pattern))`` gave them
    (D-P37.65a-25 / V15 at release scale).

    ``sorted`` over ``Path`` objects compares their parts lists, which is a
    depth-first walk with each directory's entries sorted by bare name — a
    directory's subtree ranks at its own name, before any longer sibling
    name it prefixes (``a/…`` before ``a-x``, ``a.json``). Lazy and
    iterative: only the open directories' listings are resident — O(depth
    x fan-out) names — never the whole-tree sorted list of ~1.3 M ``Path``
    objects the old ``sorted(rglob(...))`` scans materialised per check.
    Symlinks and other non-directories are yielded as files (``rglob``
    yielded them too; a broken one still raises on read, as before); a real
    directory is walked, never handed back as a candidate file."""
    listing = _sorted_listing(root)
    if listing is None:
        return
    stack: list[tuple[Path, Iterator[tuple[str, bool]]]] = [(root, iter(listing))]
    while stack:
        parent, entries = stack[-1]
        nxt = next(entries, None)
        if nxt is None:
            stack.pop()
            continue
        name, is_dir = nxt
        if is_dir:
            sub = _sorted_listing(parent / name)
            if sub is not None:
                stack.append((parent / name, iter(sub)))
        elif keep(name):
            yield parent / name


def _iter_jsonl_lines(path: Path) -> Iterator[str]:
    """``path.read_text(encoding="utf-8").splitlines()`` streamed: the file
    is read one physical line at a time (universal newlines, as
    ``read_text`` decodes), and each line is re-split with ``splitlines`` so
    the extra boundaries it honours (``\\x0b``, ``\\x1c``, ``\\u2028`` …)
    split exactly as before."""
    with path.open(encoding="utf-8") as fh:
        for physical in fh:
            yield from physical.splitlines()


#: The published record index each built compartment carries
#: (``r/<pub>/c/<comp>/records.index.jsonl`` — one row per published record,
#: ``entity_id`` + the ``label`` its record page, search index and map popup
#: show). The built release tree carries no ``sites.jsonl``: that is the
#: export bundle's shape, the release build's *input* (ADR-262 passes the
#: release tree as ``--scan-dir``).
_RECORD_INDEX_NAME = "records.index.jsonl"


def _gq14_candidate(name: str) -> bool:
    if name.endswith(".jsonl"):
        return name in ("sites.jsonl", _RECORD_INDEX_NAME) or (
            "node" in name or "network" in name or "edge" in name
        )
    # the published network-graph node tables (``graph/<view>/nodes.<comp>.csv``)
    return name.startswith("nodes.") and name.endswith(".csv")


def _iter_node_csv_rows(path: Path) -> Iterator[dict[str, Any]]:
    """A published graph node table's rows as ``{entity_id, label}`` — the
    node id is the row's identity, ``label`` the text the graph draws."""
    with path.open(encoding="utf-8", newline="") as fh:
        for row in csv.DictReader(fh):
            node_id = str(row.get("node_id") or "").strip()
            if node_id:
                yield {"entity_id": node_id, "label": row.get("label")}


def _iter_site_rows(scan_dir: Path) -> Iterable[tuple[Path, dict[str, Any]]]:
    """Every sites/node row under the scan dir: an export bundle's
    ``<comp>/sites.jsonl`` plus any ``*nodes*.jsonl``/``*network*.jsonl``
    artifact, and a built release tree's per-compartment published record
    index (``records.index.jsonl``) and network-graph node tables
    (``nodes.<comp>.csv``). Streams: a lazy sorted walk and line-at-a-time
    reads (D-P37.65a-25)."""
    for path in _walk_sorted(scan_dir, _gq14_candidate):
        if path.suffix == ".csv":
            for node in _iter_node_csv_rows(path):
                yield path, node
            continue
        for line in _iter_jsonl_lines(path):
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(row, dict) and "entity_id" in row:
                yield path, row


def eval_gq14(ctx: EvalContext) -> Measurement:
    """GQ-14 — no published node/site is labelled by its UUID, and no site
    ships unlabeled (the ≤ 5 % tolerance half rides the check's threshold)."""
    if ctx.scan_dir is None:
        return _not_evaluable("GQ-14", "no scan dir — the R placement needs a release dir")
    offered = violations = uuid_labels = unlabeled = 0
    seen_any = False
    for _path, row in _iter_site_rows(ctx.scan_dir):
        seen_any = True
        offered += 1
        label = str(row.get("label") or "").strip()
        if _UUID_RE.match(label):
            uuid_labels += 1
            violations += 1
        elif not label:
            unlabeled += 1
            violations += 1
    if not seen_any:
        return _not_evaluable("GQ-14", f"no sites/nodes artifacts under {ctx.scan_dir}")
    return Measurement(
        check_id="GQ-14",
        offered=offered,
        evaluated=offered,
        measured=violations,
        detail={"uuid_labels": uuid_labels, "unlabeled": unlabeled},
    )


#: Claim-marker phrases GQ-27 gates on — a B5-word is a published claim of
#: human verification and is legal only next to a B5 completion marker
#: (P34.45 adds bare "verified" to the L3 list).
_CLAIM_PHRASES = ("human-verified", "independently reviewed", "verified", "certified")
#: Case-insensitive: SIG-CONF-001 quotes the phrase as "Human-verified", and a
#: heading's "Verified" is the same claim as a sentence's "verified".
_CLAIM_RE = re.compile(r"\b(?:" + "|".join(map(re.escape, _CLAIM_PHRASES)) + r")\b", re.IGNORECASE)

#: A claim phrase directly negated is a disclosure of absence, never a claim
#: of human verification — J3 §5.2's verbatim unreviewed wording "Not yet
#: independently reviewed" (``exports.provenance_panel.NOT_YET_REVIEWED``,
#: rendered on every record page's provenance panel), "not human-verified",
#: "has not been verified". The same reading as the DR-C3-03 claim-marker
#: scan's declared ``safe`` patterns (``ops/sentinels.toml``) and as GQ-27's
#: own "unverified" (which ``\b`` never matches). Only the words between the
#: negator and the phrase listed here may intervene, so "not only verified"
#: or "no doubt verified" stay claims.
_NEGATED_TAIL_RE = re.compile(
    r"(?:\b(?:not|never|no|without)|n't)"
    r"(?:\s+(?:yet|ever|been|being|independently|externally|human|formally))*\s+$",
    re.IGNORECASE,
)
#: How far back a negator is looked for (the longest intervening run above).
_NEGATION_WINDOW = 48


def _claim_phrases(text: str) -> list[str]:
    """The claim phrases in ``text`` that assert verification — every
    ``_CLAIM_RE`` match not directly negated."""
    return [
        m.group(0)
        for m in _CLAIM_RE.finditer(text)
        if not _NEGATED_TAIL_RE.search(text[max(0, m.start() - _NEGATION_WINDOW) : m.start()])
    ]


#: The context a published quality figure's statement must carry (the GQ-27
#: statement): its n, population, source-mix digest, ruleset and window. Each
#: field may live on the figure object or be inherited from an enclosing
#: object in the same document (a report-level ruleset/window applies to the
#: figures it wraps) — except ``n``, which is the figure's own denominator
#: and is never inherited. Aliases cover the shapes our own report records
#: emit (evaluation rows, probe reports, dossier stats).
_FIGURE_CONTEXT: dict[str, tuple[str, ...]] = {
    "n": ("n", "denominator", "drawn", "sample_n", "offered"),
    "population": ("population", "population_note", "target_population", "frame_population"),
    "source_mix_digest": (
        "source_mix_digest",
        "provenance_digest",
        "provenance_counts",
        "source_mix",
    ),
    "ruleset": (
        "ruleset",
        "ruleset_digest",
        "ruleset_version",
        "rules_version",
        "design_digest",
    ),
    "window": ("window", "as_of", "sys_period", "scope", "completed_at"),
}
#: Keys whose numeric value is always a quality/evaluation figure.
_FIGURE_KEYS = {"measured", "precision", "recall", "f1"}
_BASIS_KEYS = ("basis_class", "basis")
#: ``value`` is every record's generic number slot (a dossier's "Publishable
#: subjects" count, a per-source record count) — a numeric ``value`` is a
#: quality/evaluation figure only when its object says it is one: it names
#: a metric/measure/estimand/check, a ``name`` or a basis class, its id is a
#: metric name, or
#: it sits inside a quality/evaluation document (``_QUALITY_DOC_RE`` over the
#: document's schema/version/report tag).
_METRIC_MARKER_KEYS = ("metric", "measure", "estimand", "check_id", "name", *_BASIS_KEYS)
_METRIC_NAMES = frozenset(
    {"precision", "recall", "f1", "f1_score", "accuracy", "agreement", "kappa", "error_rate"}
)
_QUALITY_DOC_RE = re.compile(r"evaluation|quality", re.IGNORECASE)
_DOC_TAG_KEYS = ("schema", "version", "report")


def _is_number(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _is_quality_figure(obj: Mapping[str, Any], in_quality_doc: bool) -> bool:
    """Does this object publish a quality/evaluation figure?"""
    if any(_is_number(obj.get(k)) for k in _FIGURE_KEYS):
        return True
    if not _is_number(obj.get("value")):
        return False
    if in_quality_doc or any(str(obj.get(k) or "").strip() for k in _METRIC_MARKER_KEYS):
        return True
    return str(obj.get("id") or "").strip().lower() in _METRIC_NAMES


def _scan_quality_figures(
    obj: Any, path: Path, hits: list[str], ctx: Mapping[str, str] | None = None
) -> None:
    """Walk a JSON tree: every object that publishes a quality/evaluation
    figure (a numeric value under a metric-ish key) must name exactly one
    basis class and carry the figure context (n, population, source-mix
    digest, ruleset, window — on the figure or inherited); claim phrases need
    a B5 marker in the same object."""
    scope = dict(ctx or {})
    if isinstance(obj, dict):
        if "quality_doc" not in scope and any(
            isinstance(obj.get(k), str) and _QUALITY_DOC_RE.search(obj[k]) for k in _DOC_TAG_KEYS
        ):
            scope["quality_doc"] = "doc"
        # context fields this object contributes to the figures inside it —
        # its own keys, and those of a report-level ``scope`` block (the
        # mechanical evaluation report declares its ruleset and source mix
        # once there, for every estimand it wraps)
        holders = [obj]
        if isinstance(obj.get("scope"), dict):
            holders.append(obj["scope"])
        for field, aliases in _FIGURE_CONTEXT.items():
            if field == "n" or field in scope:
                continue  # n is per-figure; an ancestor's n is not this figure's
            for a in aliases:
                if any(a in h and h[a] not in (None, "", [], {}) for h in holders):
                    scope.setdefault(field, a)
                    break
        if "basis" not in scope:
            for k in _BASIS_KEYS:
                if str(obj.get(k) or "").strip():
                    scope["basis"] = k
                    break
        basis = str(obj.get("basis_class") or obj.get("basis") or "")
        claims = any(_claim_phrases(v) for v in obj.values() if isinstance(v, str))
        if claims and "B5" not in basis:
            hits.append(f"{path}: claim phrase without a B5 marker")
        if _is_quality_figure(obj, "quality_doc" in scope):
            basis_values = {
                str(obj[k]).strip() for k in _BASIS_KEYS if str(obj.get(k) or "").strip()
            }
            if len(basis_values) > 1:
                hits.append(f"{path}: quality figure names more than one basis class")
            elif not basis_values and "basis" not in scope:
                hits.append(f"{path}: quality figure without a basis class")
            own_scope = dict(scope)
            for a in _FIGURE_CONTEXT["n"]:
                if a in obj and obj[a] not in (None, "", [], {}):
                    own_scope["n"] = a
                    break
            missing = sorted(f for f in _FIGURE_CONTEXT if f not in own_scope)
            if missing:
                hits.append(f"{path}: quality figure missing context {missing}")
        for v in obj.values():
            _scan_quality_figures(v, path, hits, scope)
    elif isinstance(obj, list):
        for v in obj:
            _scan_quality_figures(v, path, hits, ctx)


def eval_gq27(ctx: EvalContext) -> Measurement:
    """GQ-27 — the basis-label/claim-marker rule over build output: JSON
    records and prose under the scan dir. (B4 G10's own disposition is the
    human gate's; this is the mechanical scan it consumes.)"""
    if ctx.scan_dir is None:
        return _not_evaluable("GQ-27", "no scan dir — the P/R placement needs build output")
    # Bounded memory (D-P37.65a-25): a lazy sorted walk, and only the first
    # ``_GQ27_VIOLATION_SAMPLE`` hit strings are kept — the count is exact.
    hits: list[str] = []
    hit_count = 0
    scanned = 0

    def _keep(found: list[str]) -> None:
        nonlocal hit_count
        hit_count += len(found)
        room = _GQ27_VIOLATION_SAMPLE - len(hits)
        if room > 0:
            hits.extend(found[:room])

    for path in _walk_sorted(ctx.scan_dir, _gq27_candidate):
        if path.suffix == ".json":
            try:
                doc = json.loads(path.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, UnicodeDecodeError):
                continue
            scanned += 1
            found: list[str] = []
            _scan_quality_figures(doc, path, found)
            _keep(found)
        elif path.suffix in (".md", ".txt", ".html"):
            try:
                text = path.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                continue
            scanned += 1
            if "B5" not in text:
                _keep([f"{path}: '{c}' without a B5 marker" for c in _claim_phrases(text)])
    if scanned == 0:
        return _not_evaluable("GQ-27", f"nothing to scan under {ctx.scan_dir}")
    return Measurement(
        check_id="GQ-27",
        offered=scanned,
        evaluated=scanned,
        measured=hit_count,
        detail={"violations": hits, "violation_count": hit_count},
    )


#: How many GQ-27 violation strings the report carries (the count is exact).
_GQ27_VIOLATION_SAMPLE = 50
_GQ27_SUFFIXES = frozenset({".json", ".md", ".txt", ".html"})


def _gq27_candidate(name: str) -> bool:
    """``Path(name).suffix in _GQ27_SUFFIXES`` without building the Path —
    ``PurePath.suffix``'s rule: the text from the last dot, when that dot is
    neither the first nor the last character."""
    i = name.rfind(".")
    return 0 < i < len(name) - 1 and name[i:] in _GQ27_SUFFIXES


def eval_gq10(ctx: EvalContext) -> Measurement:
    """GQ-10 — duplicate accounting (P35.47 / SIG-CONF-005): published site
    rows equal records after derivation-collapse, measured as the dossier
    inflation ratio (published rows over the interval's upper bound — the
    lineage-root count the dep's bound computation emits).

    The scan reads the release's own published accounting — never a second
    derivation: the keyed dossier docs' ``rollup.dossier_inflation_vs_
    lineage_roots`` and the dossier-sources docs' ``totals`` twin. ``offered``
    = the dossier docs found; ``evaluated`` = those whose interval evaluated
    (a ``not_evaluable`` block is reported, never coerced); ``measured`` = the
    WORST dossier ratio (``lower_is_better`` against the ≤ 1.02 ratchet — a
    per-dossier miss is surfaced, never averaged away). The sites-row scan
    supplies the rest of the check's statement in ``detail``: one row per
    record (copies nested, never excess rows), the interval published, and
    same-layer co-located records classed ``multi_view``, not duplicates.
    """
    if ctx.scan_dir is None:
        return _not_evaluable("GQ-10", "no scan dir — the R placement needs a release dir")

    offered = evaluated = 0
    ratios: dict[str, float] = {}
    skipped: list[str] = []
    # A lazy sorted walk, never the whole-tree sorted list (D-P37.65a-25).
    for path in _walk_sorted(ctx.scan_dir, lambda name: name.endswith(".json")):
        if path.name == "index.json" or "dossier" not in str(path):
            continue
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            continue
        if not isinstance(doc, dict):
            continue
        inflation = (doc.get("rollup") or {}).get("dossier_inflation_vs_lineage_roots") or (
            doc.get("totals") or {}
        ).get("dossier_inflation_vs_lineage_roots")
        if not isinstance(inflation, dict):
            continue
        offered += 1
        measured_ratio = inflation.get("measured")
        if isinstance(measured_ratio, (int, float)) and not isinstance(measured_ratio, bool):
            evaluated += 1
            ratios[str(path.relative_to(ctx.scan_dir))] = float(measured_ratio)
        else:
            skipped.append(str(path.relative_to(ctx.scan_dir)))

    # The sites-row half of the statement: one row per post-collapse record
    # (a copy never emits its own row — ``copies[]`` carries it), every row
    # carrying the dedup fields, and the multi-view classification visible.
    site_rows = 0
    with_copies = with_possible = with_multi_view = missing_fields = 0
    for _path, row in _iter_site_rows(ctx.scan_dir):
        if "site_id" not in row and "copies" not in row:
            continue  # a non-sites row (nodes/edges artifacts)
        site_rows += 1
        for field in ("site_id", "copies", "possible_duplicates", "multi_view"):
            if field not in row:
                missing_fields += 1
                break
        if isinstance(row.get("copies"), list) and row["copies"]:
            with_copies += 1
        if isinstance(row.get("possible_duplicates"), list) and row["possible_duplicates"]:
            with_possible += 1
        if isinstance(row.get("multi_view"), list) and row["multi_view"]:
            with_multi_view += 1

    if offered == 0 and site_rows == 0:
        return _not_evaluable(
            "GQ-10",
            f"no dossier inflation blocks or dedup-stamped site rows under {ctx.scan_dir}",
        )
    if evaluated == 0:
        return _not_evaluable(
            "GQ-10",
            f"{offered} dossier docs scanned, none carried an evaluated "
            f"inflation measure (skipped: {skipped[:5]})",
        )
    worst = max(ratios.items(), key=lambda kv: (kv[1], kv[0]))
    return Measurement(
        check_id="GQ-10",
        offered=offered,
        evaluated=evaluated,
        measured=worst[1],
        detail={
            "worst_dossier": worst[0],
            "per_dossier_ratios": dict(sorted(ratios.items())),
            "skipped_not_evaluable": skipped,
            "site_rows": site_rows,
            "rows_with_copies": with_copies,
            "rows_with_possible_duplicates": with_possible,
            "rows_with_multi_view": with_multi_view,
            "rows_missing_dedup_fields": missing_fields,
        },
    )


def eval_gq22(ctx: EvalContext) -> Measurement:
    """GQ-22 — topical-relevance precision over the agent-review lane's
    sampled records (P35.48 / SIG-CONF-002; L3 §3.2/§4.3).

    B3 agent review — ``mode = "report"``, warn-only ``>= 0.9``, never gates.
    The measure reads the appended ``sig.agent-review/1`` JSONL under the
    agent-review records dir (never a ``human_eval_*`` table): ``offered`` =
    packet items in the ``procurement_edges`` stratum — GQ-22's
    procurement/agenda/grant population; ``evaluated`` = items with both
    blind contexts' verdicts recorded; ``measured`` = the share whose two
    verdicts agree ``relevant`` — agent consensus, never "correct". A
    disagreement routes to the S4 queue and counts *against* the share, never
    for it. Same-family agreement is correlated by construction (B-31): this
    is agreement between two AI runs, never accuracy.
    """
    if ctx.agent_review_dir is None:
        return _not_evaluable(
            "GQ-22",
            "no agent-review records dir — the S placement reads docs/build/reports/agent-review",
        )
    verdicts: dict[str, list[str]] = {}
    scanned = 0
    for path in sorted(ctx.agent_review_dir.rglob("*.jsonl")):
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except UnicodeDecodeError:
            continue
        for line in lines:
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(row, dict) or row.get("version") != "sig.agent-review/1":
                continue
            scanned += 1
            if row.get("stratum") == "procurement_edges":
                verdicts.setdefault(str(row.get("item_id")), []).append(str(row.get("verdict")))
    if scanned == 0:
        return _not_evaluable(
            "GQ-22", f"no sig.agent-review/1 records under {ctx.agent_review_dir}"
        )
    evaluated = {i: v for i, v in verdicts.items() if len(v) >= 2}
    relevant = sum(1 for v in evaluated.values() if all(x == "relevant" for x in v))
    return Measurement(
        check_id="GQ-22",
        offered=len(verdicts),
        evaluated=len(evaluated),
        measured=(relevant / len(evaluated)) if evaluated else None,
        sampled=True,
        detail={
            "procurement_items": len(verdicts),
            "paired_items": len(evaluated),
            "consensus_relevant": relevant,
            "records_scanned": scanned,
            "basis_label": "agent review",
            "wording": (
                "agent review — agent consensus is agreement between two AI "
                "runs, never accuracy; B3 report-only"
            ),
        },
    )


# ---------------------------------------------------------------------------
# GQ-20 — the first-release baseline (ADR-260)

#: The TX-14 changes index, relative to ``r/<pub>/`` (exports.release_changes).
CHANGES_INDEX_REL = "transparency/changes/index.json"
CHANGES_INDEX_SCHEMA = "sig.release-changes/1"

#: Registry catalog states that mean "was promoted at some point". An entry
#: with no ``state`` at all is the older exports-layout catalog, which lists
#: a publication only when it is activated — it counts too.
_PROMOTED_STATES = frozenset({"promoted", "superseded", "rolled-back-from", "withdrawn-whole"})

#: The owed evaluator every non-first-release GQ-20 run names (ADR-260).
GQ20_FAIL_CLOSED = "GQ-20 fails closed without both sides of the release diff (ADR-260, ADR-265)"


def locate_changes_index(ctx: EvalContext) -> tuple[Path | None, str]:
    """The candidate's changes index: ``ctx.changes_index`` when set, else
    the single ``r/*/transparency/changes/index.json`` under the scan dir.
    Returns ``(path, "")`` or ``(None, why)``."""
    if ctx.changes_index is not None:
        if not Path(ctx.changes_index).is_file():
            return None, f"changes index {ctx.changes_index} is absent"
        return Path(ctx.changes_index), ""
    if ctx.scan_dir is None:
        return None, "no changes index and no scan dir to find one under"
    found = sorted(Path(ctx.scan_dir).glob(f"r/*/{CHANGES_INDEX_REL}"))
    if not found:
        return None, f"no r/*/{CHANGES_INDEX_REL} under {ctx.scan_dir}"
    if len(found) > 1:
        return None, (
            f"{len(found)} changes indexes under {ctx.scan_dir} — ambiguous; "
            "name the candidate's with --changes-index"
        )
    return found[0], ""


def _registry_json(store: Any, name: str) -> tuple[Any, str]:
    body = store.read(name)
    if body is None:
        return None, ""
    try:
        return json.loads(body), ""
    except ValueError:
        return None, f"{name} is unreadable"


def registry_promoted_publications(store: Any, candidate: str) -> tuple[dict[str, Any], str]:
    """Every publication other than ``candidate`` that the release registry
    records as promoted, from each place promotion is written: the journal's
    ``promoted`` events, the conf generations' pointers and promoted map,
    ``registry/latest.json`` and ``registry/catalog.json``. Read only.

    Returns ``(evidence, error)``; a non-empty ``error`` means the registry
    cannot attest the count (an unreadable object, or a store holding no
    journal event for the candidate — not the registry it was built through)."""
    from . import release_conf as rc
    from . import release_pipeline as rp

    promoted: set[str] = set()
    sources: dict[str, list[str]] = {}

    def _add(source: str, pub: Any) -> None:
        p = str(pub or "")
        if p and p != candidate:
            promoted.add(p)
            sources.setdefault(source, []).append(p)

    evidence: dict[str, Any] = {"store": str(store.describe())}
    events = rp.list_events(store)
    unreadable = [str(e.get("object")) for e in events if e.get("schema") == "unreadable"]
    if unreadable:
        return evidence, f"journal event(s) unreadable: {unreadable[:3]}"
    candidate_events = [e for e in events if e.get("publication_id") == candidate]
    evidence["candidate_journal_events"] = len(candidate_events)
    if not candidate_events:
        return evidence, (
            f"the registry journal holds no event for the candidate {candidate} — "
            "not the registry this candidate was built through"
        )
    for e in events:
        if e.get("verb") == "promoted":
            _add("journal", e.get("publication_id"))
    gen = rc.current_generation(store)
    evidence["conf_generation"] = gen
    for g in range(1, gen + 1):
        doc = rc.read_generation(store, g)
        if doc and doc.get("_unreadable"):
            return evidence, f"conf generation {g} latest.json is unreadable"
        if doc:
            _add("conf", doc.get("publication_id"))
    if gen:
        for p in sorted(rc.read_promoted_map(store, gen)):
            _add("conf", p)
    latest, err = _registry_json(store, "registry/latest.json")
    if err:
        return evidence, err
    if isinstance(latest, dict):
        _add("latest", latest.get("publication_id"))
    catalog, err = _registry_json(store, "registry/catalog.json")
    if err:
        return evidence, err
    if isinstance(catalog, dict):
        for e in catalog.get("entries") or catalog.get("publications") or []:
            if isinstance(e, dict) and (
                e.get("state") is None or str(e.get("state")) in _PROMOTED_STATES
            ):
                _add("catalog", e.get("publication_id"))
    evidence["promoted"] = sorted(promoted)
    evidence["promoted_publications"] = len(promoted)
    evidence["sources"] = {k: sorted(set(v)) for k, v in sorted(sources.items())}
    return evidence, ""


def _previous_check_rows(path: Path | None, previous: str) -> tuple[dict[str, Any], str]:
    """The promoted release's own R report, as ``{check id: row}`` — refused
    unless its target names that publication."""
    if path is None:
        return {}, "no quality report of the previous release (--previous-report)"
    try:
        report = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return {}, f"previous quality report {path} unreadable: {exc}"
    if not isinstance(report, dict) or previous not in str(report.get("target") or ""):
        return {}, f"previous quality report {path} is not a report on {previous}"
    return {str(r.get("id")): r for r in report.get("checks") or []}, ""


def _gq20_release_diff(
    ctx: EvalContext, index: Mapping[str, Any], candidate: str, index_signal: Mapping[str, Any]
) -> tuple[Measurement | None, str]:
    """GQ-20 on a second or later release (ADR-265). Retention is strict:
    ``(previous_records - removed) / previous_records`` — a ``superseded``
    or ``withdrawn`` record id counts as lost. The diffed release must be
    the one the registry serves."""
    from . import release_pipeline as rp

    previous = str((index.get("previous") or {}).get("publication_id") or "")
    if ctx.registry_store is None:
        return None, "no release registry to attest the promoted release (--registry)"
    registry, err = registry_promoted_publications(ctx.registry_store, candidate)
    if err:
        return None, f"registry signal unattestable: {err}"
    try:
        served = rp.promoted_publication(ctx.registry_store)
    except rp.PipelineError as exc:
        return None, f"registry signal unattestable: {exc}"
    if not previous or previous != served:
        return None, f"the diff is against {previous or 'nothing'}, the registry serves {served}"
    raw = index.get("totals")
    totals: Mapping[str, Any] = raw if isinstance(raw, dict) else {}
    counts = [totals.get(k) for k in ("previous_records", "records", "added", "removed")]
    if any(type(n) is not int or n < 0 for n in counts):
        return None, "the changes index carries no usable totals"
    before, now, added, removed = (int(n or 0) for n in counts)
    if before == 0 or before - removed != now - added:
        return None, (
            f"the changes index totals do not reconcile: {before} - {removed} removed "
            f"against {now} - {added} added"
        )
    dossiers = index.get("dossiers")
    if not isinstance(dossiers, dict) or type(dossiers.get("unexplained")) is not int:
        return None, "the changes index carries no per-dossier deltas"
    _, why = _previous_check_rows(ctx.previous_report, previous)
    if why:
        return None, why
    return (
        Measurement(
            check_id="GQ-20",
            offered=before,
            evaluated=before,
            measured=(before - removed) / before,
            detail={
                "basis": "release-diff",
                "previous": previous,
                "dossiers": dict(dossiers),
                "signals": {"changes_index": dict(index_signal), "registry": registry},
            },
        ),
        "",
    )


def _with_check_deltas(outcomes: list[CheckOutcome], ctx: EvalContext) -> list[CheckOutcome]:
    """GQ-20's "per-check deltas carried": every other check of this run
    beside its value in the previous release's report."""
    out = []
    for o in outcomes:
        if o.check_id == "GQ-20" and o.detail.get("basis") == "release-diff":
            rows, _ = _previous_check_rows(ctx.previous_report, str(o.detail["previous"]))
            deltas = {
                c.check_id: {
                    "previous": rows.get(c.check_id, {}).get("measured"),
                    "previous_outcome": rows.get(c.check_id, {}).get("outcome"),
                    "measured": c.measured,
                    "outcome": c.outcome,
                }
                for c in outcomes
                if c.check_id != "GQ-20"
            }
            o = replace(o, detail={**o.detail, "check_deltas": deltas})
        out.append(o)
    return out


def evaluate_gq20(check: QualityCheck, ctx: EvalContext) -> CheckOutcome:
    """GQ-20 (release diff). A first release passes under ADR-260 — as
    ``basis = "baseline-established"`` — only when BOTH signals hold: the
    candidate's changes index says ``baseline: true`` / ``previous: null``,
    AND the registry records zero promoted publications. A later release is
    measured against the promoted one (``_gq20_release_diff``, ADR-265).
    Every other case (an absent or unreadable index, an unattestable
    registry, the signals disagreeing) is ``not_evaluable``, which fails the
    enforce gate closed."""

    def _ne(why: str) -> CheckOutcome:
        return evaluate_check(check, _not_evaluable("GQ-20", f"{why}; {GQ20_FAIL_CLOSED}"))

    path, why = locate_changes_index(ctx)
    if path is None:
        return _ne(why)
    try:
        index = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return _ne(f"changes index {path} unreadable: {exc}")
    if not isinstance(index, dict) or index.get("schema") != CHANGES_INDEX_SCHEMA:
        return _ne(f"changes index {path} is not {CHANGES_INDEX_SCHEMA}")
    raw_release = index.get("release")
    release: dict[str, Any] = raw_release if isinstance(raw_release, dict) else {}
    candidate = str(release.get("publication_id") or "")
    index_signal = {
        "path": str(path),
        "schema": index.get("schema"),
        "publication_id": candidate or None,
        "baseline": index.get("baseline"),
        "previous": index.get("previous"),
        "totals": index.get("totals"),
    }
    if index.get("baseline") is False and isinstance(index.get("previous"), dict):
        measured, why = _gq20_release_diff(ctx, index, candidate, index_signal)
        if measured is None:
            return _ne(why)
        outcome = evaluate_check(check, measured)
        unexplained = measured.detail["dossiers"]["unexplained"]
        if outcome.outcome == "pass" and unexplained:
            outcome = replace(
                outcome,
                outcome="fail",
                reason=f"{unexplained} dossier delta(s) beyond 5 % are not explained",
            )
        return outcome
    if index.get("baseline") is not True or index.get("previous") is not None:
        return _ne(
            f"changes index contradicts itself (baseline: {index.get('baseline')!r}, "
            f"previous: {index.get('previous')!r})"
        )
    if not candidate:
        return _ne(f"changes index {path} names no candidate publication_id")
    if ctx.registry_store is None:
        return _ne("no release registry to attest zero promoted publications (--registry)")
    reg_signal, err = registry_promoted_publications(ctx.registry_store, candidate)
    if err:
        return _ne(f"registry signal unattestable: {err}")
    if reg_signal["promoted_publications"] != 0:
        return _ne(
            "signals disagree: the changes index says baseline but the registry records "
            f"{reg_signal['promoted_publications']} promoted publication(s) "
            f"{reg_signal['promoted'][:3]} — a lost baseline fails closed"
        )
    raw_totals = index.get("totals")
    totals: dict[str, Any] = raw_totals if isinstance(raw_totals, dict) else {}
    return baseline_established_outcome(
        check,
        reason=(
            "first release — baseline established (ADR-260): the changes index "
            "says baseline: true and the registry records 0 promoted publications; "
            f"{totals.get('records', 0)} record(s), all added; no retention figure "
            "is asserted"
        ),
        detail={"signals": {"changes_index": index_signal, "registry": reg_signal}},
    )


# ---------------------------------------------------------------------------
# The evaluator table + the runner

#: Checks whose seams do not exist yet — registered, honestly reported as
#: not_evaluable with the seam's owner named (never silently skipped).
SEAM_DEFERRALS: dict[str, str] = {
    "GQ-02": "the identity machinery landed with P35.22 (the shared "
    "evidence.claim_identity digest — re-order/re-page/unchanged re-observations "
    "re-bind, never re-mint — plus the claim-minting-diff harness over "
    "ingest_claim_reconcile.csv); the check itself needs the rotating-source "
    "capture-replay telemetry leg — the nightly probe runs replays and counts "
    "inserts (queued live work, P34.44b job)",
    "GQ-06": "the subject/entity typing census lands with PKG-11/PKG-07 (P35.14/P35.15)",
    "GQ-08": "the R placement consumes the release-verify V9 point checks "
    "(REL-04b / P35.58, after PKG-06b)",
    "GQ-09": "the dossier-key scheme split lands with PKG-06a (P35.17/P35.18)",
    "GQ-12": "the lineage/independence-class seam lands with CONF-04 (P35.25)",
    "GQ-16": "the one-resolved join consumes the V6 coverage check (P35.20a/b)",
    "GQ-17": "the R placement consumes the V8 attribution check (P34.21a/b)",
    # ADR-260: GQ-20 dispatches to evaluate_gq20 (the first-release
    # baseline); every other case is not_evaluable naming this seam.
    "GQ-20": "the release diff — the full id-retention evaluator is owed "
    "before the second release (D-P37.65a-34, ADR-260)",
    "GQ-23": "collapse tiers do not exist yet (CONF-07a / P35.46)",
    "GQ-25": "collapse/cluster comparisons need CONF-07a (P35.46)",
    "GQ-26": "ER metamorphic re-runs ride the regression corpus (P35.23)",
}

#: The implemented evaluators, keyed by the placements they serve. A check's
#: other placements (I sink hooks, V*-consumed R gates, S scheduled probes)
#: are named by the registry; the runner evaluates the placements that read
#: the spine or a scan dir.
SPINE_EVALUATORS: dict[str, Evaluator] = {
    "GQ-03": eval_gq03,
    "GQ-05": eval_gq05,
    "GQ-07": eval_gq07,
    "GQ-11": eval_gq11,
    "GQ-13": eval_gq13,
    "GQ-15": eval_gq15,
    "GQ-18": eval_gq18,
    "GQ-19": eval_gq19,
    "GQ-21": eval_gq21,
    "GQ-24": eval_gq24,
}

FILE_EVALUATORS: dict[str, Evaluator] = {
    "GQ-10": eval_gq10,
    "GQ-14": eval_gq14,
    "GQ-22": eval_gq22,
    "GQ-27": eval_gq27,
}


def select_evaluators(check: QualityCheck, placement: str) -> Evaluator | None:
    """The evaluator a check runs under this placement — or None when the
    placement is not probe-evaluated (I-placement sink hooks are the ingest
    pipeline's, not this runner's)."""
    if check.check_id in FILE_EVALUATORS and placement in check.placement:
        return FILE_EVALUATORS[check.check_id]
    if check.check_id in SPINE_EVALUATORS and placement in check.placement:
        return SPINE_EVALUATORS[check.check_id]
    return None


#: The connection-detail shapes an evaluator error's text may carry — a
#: libpq ``key=value`` conninfo field, a URI, the quoted server/socket/host a
#: connection failure names, or a bare address. Each is replaced by
#: ``<redacted>`` before the text reaches a report row.
_ERROR_REDACTIONS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"\b(?:password|passfile|host|hostaddr|port|user|dbname|service|"
        r"sslkey|sslcert|sslrootcert|sslpassword)\s*=\s*(?:'(?:[^'\\]|\\.)*'|\S+)",
        re.IGNORECASE,
    ),
    re.compile(r"\b[a-z][a-z0-9+.-]*://\S+", re.IGNORECASE),
    re.compile(r'\b(?:server at|server on socket|socket|host)\s+"[^"]*"', re.IGNORECASE),
    re.compile(r"/cloudsql/\S+"),
    re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}(?::\d+)?\b"),
    re.compile(r"\[?[0-9A-Fa-f]*::[0-9A-Fa-f:]*\]?(?=[\s,;)\]]|$)"),
)

#: The longest error text a report row carries (the class + SQLSTATE always fit).
_ERROR_TEXT_MAX = 240


def _sanitize_error_text(text: str) -> str:
    """One line of an evaluator error, with every connection detail and
    every env-secret value removed (HG-09) — the reason a report row may
    carry. Never a DSN, a password, a host or a socket path."""
    from .alerts import scrub_secrets

    line = next((ln.strip() for ln in text.splitlines() if ln.strip()), "")
    line = scrub_secrets(line)
    for pattern in _ERROR_REDACTIONS:
        line = pattern.sub("<redacted>", line)
    if len(line) > _ERROR_TEXT_MAX:
        line = line[: _ERROR_TEXT_MAX - 1] + "…"
    return line


def _evaluator_error(check_id: str, exc: Exception, ctx: EvalContext) -> Measurement:
    """The honest non-result for a check whose evaluator raised (a DB error,
    a statement timeout, a missing grant, a lost connection, an unreadable
    file): ``not_evaluable`` naming the exception class, its SQLSTATE when the
    server reported one, and a sanitized message. ADR-204's vocabulary is
    unchanged — the row can never pass, and an ``enforce`` row fails the
    release gate closed exactly as any other ``not_evaluable`` does.

    The spine session is left usable for the next check: the runner's own
    connection is autocommit (``connect_readonly``), so a failed statement
    ends its own transaction; a caller-owned non-autocommit connection whose
    transaction the error aborted is rolled back so the next check starts on
    a fresh one rather than on ``InFailedSqlTransaction``."""
    cls = type(exc)
    name = cls.__qualname__
    if cls.__module__ != "builtins":
        name = f"{cls.__module__}.{name}"
    diag = getattr(exc, "diag", None)
    sqlstate = getattr(exc, "sqlstate", None) or getattr(diag, "sqlstate", None)
    # A server-reported error's primary message is the server's own text
    # (never the client's conninfo); a client-side one is str(exc), scrubbed.
    primary = getattr(diag, "message_primary", None)
    message = _sanitize_error_text(str(primary) if primary else str(exc))
    _recover_session(ctx.conn)
    code = f" (SQLSTATE {sqlstate})" if sqlstate else ""
    return Measurement(
        check_id=check_id,
        offered=0,
        evaluated=0,
        not_evaluable_reason=(
            f"evaluator raised {name}{code}: {message or 'no message'} — not evaluated; "
            "the run continued (an enforce check that cannot evaluate fails closed, ADR-204)"
        ),
        detail={
            "evaluator_error": {
                "class": name,
                "sqlstate": str(sqlstate) if sqlstate else None,
                "message": message,
            }
        },
    )


def _recover_session(conn: Any) -> None:
    """Leave a caller-owned connection usable after a failed check: roll back
    a transaction the error aborted (psycopg ``TransactionStatus.INERROR``).
    A no-op on the runner's autocommit session, a closed/lost connection, or
    a stub without ``info``; a failed rollback is left for the next check to
    report as its own ``not_evaluable``."""
    status = getattr(getattr(conn, "info", None), "transaction_status", None)
    if status is None or getattr(conn, "closed", False):
        return
    try:
        from psycopg.pq import TransactionStatus

        if status == TransactionStatus.INERROR:
            conn.rollback()
    except Exception:  # noqa: BLE001 — the next check reports a dead session itself
        return


def _run_evaluator(check_id: str, evaluator: Evaluator, ctx: EvalContext) -> Measurement:
    """Run one evaluator, containing its failure to its own row: an
    exception becomes that check's ``not_evaluable`` (``_evaluator_error``)
    and the run goes on to the remaining checks and writes its report. Only
    ``Exception`` is contained — an interrupt or exit still ends the run, and
    no report is written for it."""
    try:
        return evaluator(ctx)
    except Exception as exc:  # noqa: BLE001 — contained per check, reported honestly
        return _evaluator_error(check_id, exc, ctx)


def run_quality_probe(
    ctx: EvalContext,
    *,
    placement: str = "M",
    target: str = "spine",
    registry: CheckRegistry | None = None,
    generated_at: Any = None,
) -> dict[str, Any]:
    """Evaluate every registry check the placement selects and return the
    ``sig.quality-report/1`` record. Read-only end to end: the caller owns the
    connection and opens it read-only (see ``connect_readonly``); a check with
    no implemented evaluator records ``not_evaluable`` naming its seam."""
    reg = registry or load_registry()
    outcomes = []
    for check in reg.checks:
        evaluator = select_evaluators(check, placement)
        if placement not in check.placement:
            continue  # the placement doesn't run this check
        if check.check_id == "GQ-20":
            try:
                outcomes.append(evaluate_gq20(check, ctx))  # ADR-260
            except Exception as exc:  # noqa: BLE001 — contained per check
                outcomes.append(evaluate_check(check, _evaluator_error(check.check_id, exc, ctx)))
            continue
        if check.check_id in SEAM_DEFERRALS:
            m = _not_evaluable(check.check_id, SEAM_DEFERRALS[check.check_id])
        elif evaluator is None:
            m = _not_evaluable(
                check.check_id,
                f"no evaluator for placement {placement} — "
                f"lands with {', '.join(check.fixing) or 'the check owner'}",
            )
        elif check.check_id in SPINE_EVALUATORS and ctx.conn is None:
            m = _not_evaluable(check.check_id, "no spine connection")
        elif check.check_id == "GQ-22":
            m = (
                _run_evaluator(check.check_id, evaluator, ctx)
                if ctx.agent_review_dir is not None
                else _not_evaluable(check.check_id, "no agent-review records dir")
            )
        elif check.check_id in FILE_EVALUATORS and ctx.scan_dir is None:
            m = _not_evaluable(check.check_id, "no scan dir")
        else:
            m = _run_evaluator(check.check_id, evaluator, ctx)
        outcomes.append(evaluate_check(check, m))
    return build_quality_report(
        reg,
        _with_check_deltas(outcomes, ctx),
        placement=placement,
        target=target,
        generated_at=generated_at,
    )


def evaluator_errors(report: dict[str, Any]) -> dict[str, str]:
    """``{check id: reason}`` for every row whose evaluator raised in this
    run (``detail.evaluator_error`` — see ``_evaluator_error``)."""
    out: dict[str, str] = {}
    for row in report.get("checks", []):
        detail = row.get("detail")
        if isinstance(detail, Mapping) and detail.get("evaluator_error"):
            out[str(row["id"])] = str(row.get("reason", ""))
    return out


def probe_run_record(report: dict[str, Any]) -> dict[str, Any]:
    """The ``sig.probe-run/1`` envelope for a quality report."""
    return build_probe_run(report)


def connect_readonly(dsn: str) -> Any:
    """Open a spine connection in the audit posture (SIG-CONF-008): read-only
    transactions, a 60 s statement timeout — the same session shape the
    ``sig_audit`` login enforces server-side."""
    import psycopg

    conn = psycopg.connect(
        dsn,
        autocommit=True,
        options="-c default_transaction_read_only=on -c statement_timeout=60000",
    )
    conn.execute("SET default_transaction_read_only = on")
    conn.execute("SET statement_timeout = '60s'")
    return conn


def _stage_text(path: Path, text: str) -> Path:
    """Write ``text`` to a hidden sibling temp file, flushed and fsynced —
    the first half of an atomic write (``os.replace`` is the second)."""
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        with tmp.open("w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return tmp


def _atomic_write_text(path: Path, text: str) -> None:
    """Write-then-rename: a reader (V15, the baseline leg) sees the previous
    file or the complete new one, never a truncated record — a run killed
    mid-write leaves at most a hidden ``.<name>.<pid>.tmp`` behind (any
    other failure removes it)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    staged = _stage_text(path, text)
    try:
        os.replace(staged, path)
    except BaseException:
        staged.unlink(missing_ok=True)
        raise


def write_records(report: dict[str, Any], out: Path) -> dict[str, str]:
    """Write ``quality-report.json`` + ``probe-run.json`` under ``out``.

    Atomic per file: both records are staged as complete temp files first,
    then renamed into place (the report — what V15 consumes — first). A
    process killed before the renames leaves the previous records (or none)
    untouched; neither path ever holds a partial record."""
    out.mkdir(parents=True, exist_ok=True)
    report_path = out / "quality-report.json"
    probe_path = out / "probe-run.json"
    staged_report = _stage_text(report_path, json.dumps(report, indent=2, sort_keys=True) + "\n")
    try:
        staged_probe = _stage_text(
            probe_path, json.dumps(probe_run_record(report), indent=2, sort_keys=True) + "\n"
        )
    except BaseException:
        staged_report.unlink(missing_ok=True)
        raise
    try:
        os.replace(staged_report, report_path)
        os.replace(staged_probe, probe_path)
    except BaseException:
        staged_report.unlink(missing_ok=True)
        staged_probe.unlink(missing_ok=True)
        raise
    return {"report": str(report_path), "probe_run": str(probe_path)}


# ---------------------------------------------------------------------------
# The P34.44b run surface — the nightly probe job, its records, and the
# L2 baseline leg (SIG-CONF-006/007/009, ADR-154/205).

#: The restricted-bucket prefix each nightly run's two records land under —
#: inside the conditioned ``ops/probes/`` objectCreator scope the job's
#: identity holds (ops/iam_identities.toml).
PROBE_PREFIX_DEFAULT = "ops/probes/quality/"

#: The baseline leg's records — the same conditioned scope.
BASELINE_PREFIX_DEFAULT = "ops/probes/quality-baseline/"

#: The alert kind stamped on a nightly run's recorded alert (ADR-077's
#: ledger + the sig-alerts channel, P34.4 / SIG-OPS-006).
QUALITY_ALERT_KIND = "quality-probe"

#: The fetch caps on ``baseline --release-prefix``: the current release's
#: public objects, bounded — a runaway listing never becomes an unbounded
#: download.
RELEASE_MAX_OBJECTS = 2000
RELEASE_MAX_BYTES = 64 * 2**20


def _object_stamp(generated_at: str) -> str:
    """``2026-01-02T03:04:05Z`` → the object-name-safe ``2026-01-02/2026-01-02T03-04-05Z``."""
    return f"{generated_at[:10]}/{generated_at.replace(':', '-')}"


def suppressed_probe_record(
    *, reason: str, generated_at: str, job: str = "", target: str = "hosted-spine"
) -> dict[str, Any]:
    """A suppressed run's ``sig.probe-run/1`` — the window guard fired before
    any connection opened (the contract's off-peak/batch-window promise is
    itself part of the recorded evidence)."""
    return {
        "version": "sig.probe-run/1",
        "generated_at": generated_at,
        "probe": "sig-quality",
        "placement": "M",
        "target": target,
        "job": job,
        "suppressed": reason,
        "checks": [],
        "overall": "suppressed",
    }


def error_probe_record(
    *, reason: str, generated_at: str, job: str = "", target: str = "hosted-spine"
) -> dict[str, Any]:
    """A failed run's ``sig.probe-run/1`` — the run could not produce a
    report (a refused connection, a fetch failure); the record still lands
    so a missing record is never mistaken for a pass."""
    return {
        "version": "sig.probe-run/1",
        "generated_at": generated_at,
        "probe": "sig-quality",
        "placement": "M",
        "target": target,
        "job": job,
        "checks": [{"name": "run", "outcome": "fail", "reason": reason}],
        "overall": "fail",
        "error": reason,
    }


def upload_records(bucket: Any, prefix: str, report: dict[str, Any]) -> dict[str, str]:
    """Write a run's two records as NEW timestamped objects under ``prefix``
    (WORM-shaped — never rewritten). ``bucket`` is a ``GcsBucket``-shaped
    object (injectable in tests)."""
    stamp = _object_stamp(str(report["generated_at"]))
    names = {
        "report": f"{prefix}{stamp}-quality-report.json",
        "probe_run": f"{prefix}{stamp}-probe-run.json",
    }
    bucket.put_object(
        names["report"],
        (json.dumps(report, indent=2, sort_keys=True) + "\n").encode("utf-8"),
        content_type="application/json",
    )
    bucket.put_object(
        names["probe_run"],
        (json.dumps(probe_run_record(report), indent=2, sort_keys=True) + "\n").encode("utf-8"),
        content_type="application/json",
    )
    return names


def upload_probe_record(bucket: Any, prefix: str, record: dict[str, Any]) -> str:
    """Write a suppressed/error ``sig.probe-run/1`` as a new object."""
    name = f"{prefix}{_object_stamp(str(record['generated_at']))}-probe-run.json"
    bucket.put_object(
        name,
        (json.dumps(record, indent=2, sort_keys=True) + "\n").encode("utf-8"),
        content_type="application/json",
    )
    return name


def nightly_dsn(env: dict[str, str]) -> str:
    """The spine conninfo for the in-container run: the explicit DSN env
    wins, else the Cloud SQL socket + the mounted ``sig_audit`` credential.
    Empty when neither is available — the caller then runs file checks only
    (spine checks report ``not_evaluable``, never a pass)."""
    explicit = (env.get("SIG_QUALITY_DSN") or env.get("SIG_DB_DSN") or "").strip()
    if explicit:
        return explicit
    conn = env.get("SIG_CLOUDSQL_CONNECTION", "").strip()
    password = env.get("SIG_AUDIT_PASSWORD", "")
    if not conn or not password:
        return ""
    db = env.get("SIG_PG_DB", "sig").strip() or "sig"
    return f"host=/cloudsql/{conn} dbname={db} user=sig_audit password={password}"


def fetch_release(
    bucket: Any,
    prefix: str,
    dest: Path,
    *,
    max_objects: int = RELEASE_MAX_OBJECTS,
    max_bytes: int = RELEASE_MAX_BYTES,
) -> dict[str, Any]:
    """Fetch the public release's objects under ``prefix`` into ``dest`` —
    read-only, bounded, deterministic order. ``bucket`` is a
    ``GcsBucket``-shaped object (injectable). Returns the fetch accounting
    the baseline record carries."""
    names = sorted(bucket.list_objects(prefix))
    written = 0
    total = 0
    truncated = len(names) > max_objects
    for name in names[:max_objects]:
        rel = name[len(prefix) :] if name.startswith(prefix) else name
        if not rel or rel.endswith("/") or ".." in rel.split("/"):
            continue
        body = bucket.get_object(name)
        if total + len(body) > max_bytes:
            truncated = True
            break
        target = dest / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(body)
        written += 1
        total += len(body)
    return {
        "objects_seen": len(names),
        "objects_written": written,
        "bytes": total,
        "truncated": truncated,
    }


def _fire_quality_alert(
    message: str,
    *,
    detail: dict[str, Any] | None = None,
    severity: str = "critical",
    kind: str = QUALITY_ALERT_KIND,
    ledger: Any = None,
    notifiers: Any = None,
) -> Any:
    """Record the alert, then fan out to every configured sink — the record
    never depends on delivery (ADR-077; P34.4's channel)."""
    from .alerts import Alert, AlertLedger, fire, notifiers_from_env

    alert = Alert.create(kind, severity, message, detail=detail)
    if ledger is None:
        ledger = AlertLedger(Path(os.environ.get("SIG_ALERT_LOG", ".sig/ops/alerts.jsonl")))
    if notifiers is None:
        notifiers = notifiers_from_env()
    fire(alert, ledger=ledger, notifiers=notifiers)
    return alert


def _parse_gs_uri(uri: str) -> tuple[str, str]:
    """``gs://<bucket>/<prefix>/`` → (bucket, prefix); anything else refuses."""
    m = re.match(r"^gs://([a-z0-9._-]+)/(.+)$", uri.strip())
    if not m:
        raise ValueError(f"release prefix {uri!r} must be a gs://<bucket>/<prefix>/ URI")
    return m.group(1), m.group(2)


def _open_registry(registry: str) -> Any:
    """The release registry as a read-only ``release_pipeline.Store`` (the
    existing abstraction — no new network code); ``None`` when unset."""
    if not registry:
        return None
    from .release_pipeline import open_store

    return open_store(registry)


def _iso_now() -> str:
    from datetime import UTC, datetime

    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def main(argv: list[str] | None = None) -> int:
    """``sig-ops quality`` — the P34.44a/b harness surface (offline/read-only)."""
    import argparse
    import sys

    parser = argparse.ArgumentParser(
        prog="sig-ops quality",
        description=(
            "P34.44a/b (SIG-CONF-006/007/008/013): run the read-only quality "
            "probe for a placement and emit sig.quality-report/1 + "
            "sig.probe-run/1 records. DB checks run under a read-only "
            "session; file checks scan a release/build dir. `nightly` is the "
            "sig-quality-probe job's in-container command (window-suppressed, "
            "record-emitting, alerting); `baseline` is the L2 reproduction "
            "leg; `job` renders the ops/quality_probe.toml declaration."
        ),
    )
    sub = parser.add_subparsers(dest="quality_command", required=True)
    p_run = sub.add_parser("run", help="evaluate the registry checks selected by a placement")
    p_run.add_argument(
        "--placement",
        default="M",
        choices=sorted("IMRPS"),
        help="I ingest/sink · M nightly spine probe · R release gate · "
        "P pull request · S scheduled public probe (default M)",
    )
    p_run.add_argument(
        "--dsn",
        default=os.environ.get("SIG_DB_DSN", ""),
        help="PostgreSQL DSN — opened read-only; empty skips spine checks "
        "(they report not_evaluable, never a pass)",
    )
    p_run.add_argument(
        "--scan-dir",
        default=None,
        help="release/build dir for the file-scan checks (GQ-14, GQ-27)",
    )
    p_run.add_argument(
        "--changes-index",
        default=None,
        help="GQ-20 (ADR-260): the candidate's r/<pub>/transparency/changes/"
        "index.json (default: the one under --scan-dir)",
    )
    p_run.add_argument(
        "--previous-report",
        default=None,
        help="GQ-20 (ADR-265): the promoted release's own R quality-report.json; "
        "a later release is not_evaluable without it",
    )
    p_run.add_argument(
        "--registry",
        default=os.environ.get("SIG_RELEASE_REGISTRY", ""),
        help="GQ-20 (ADR-260): the release registry (local dir or gs://<bucket>; "
        "env SIG_RELEASE_REGISTRY) — read only, to attest zero promoted "
        "publications; empty leaves GQ-20 not_evaluable",
    )
    p_run.add_argument(
        "--agent-review-dir",
        default=None,
        help="agent-review records dir for the S-placement GQ-22 probe "
        "(default: docs/build/reports/agent-review)",
    )
    p_run.add_argument(
        "--sample-percent",
        type=float,
        default=None,
        help="TABLESAMPLE percent for the B2 heavy checks (recorded)",
    )
    p_run.add_argument("--seed", type=int, default=42, help="the REPEATABLE seed")
    p_run.add_argument("--target", default="spine", help="what was measured")
    p_run.add_argument(
        "--out",
        default=None,
        help="write quality-report.json + probe-run.json under this dir",
    )
    p_run.add_argument("--emit", action="store_true", help="print both records as JSON")
    p_gate = sub.add_parser(
        "gate",
        help="the release-V15 hook (SIG-CONF-007): consume a "
        "sig.quality-report/1 and emit the gate verdict — standalone now, "
        "joins the V15 suite with P35.58",
    )
    p_gate.add_argument("--report", required=True, help="a quality-report JSON")

    # --- P34.44b: the nightly job's in-container verb ---------------------
    p_nightly = sub.add_parser(
        "nightly",
        help="the sig-quality-probe job's command (P34.44b): suppress inside "
        "the contract's windows, run the M placement read-only, write both "
        "records under the restricted prefix, alert on failure",
    )
    p_nightly.add_argument(
        "--dsn",
        default=None,
        help="PostgreSQL DSN (default: SIG_QUALITY_DSN / SIG_DB_DSN, else the "
        "Cloud SQL socket + SIG_AUDIT_PASSWORD)",
    )
    p_nightly.add_argument("--scan-dir", default=None, help="file checks' scan dir")
    p_nightly.add_argument("--target", default="hosted-spine", help="what was measured (recorded)")
    p_nightly.add_argument(
        "--bucket",
        default=os.environ.get("SIG_OPS_GCS_BUCKET", ""),
        help="restricted bucket the records upload to (default: SIG_OPS_GCS_BUCKET; "
        "empty = local only)",
    )
    p_nightly.add_argument(
        "--prefix",
        default=os.environ.get("SIG_QUALITY_PROBE_PREFIX", PROBE_PREFIX_DEFAULT),
        help="bucket-relative record prefix (default: SIG_QUALITY_PROBE_PREFIX)",
    )
    p_nightly.add_argument(
        "--job-name",
        default=os.environ.get("SIG_QUALITY_JOB_NAME", "sig-quality-probe"),
        help="the job name stamped on the records",
    )
    p_nightly.add_argument("--out", default=None, help="local dir for the records")
    p_nightly.add_argument("--emit", action="store_true", help="print the probe-run JSON")
    p_nightly.add_argument(
        "--no-alert",
        action="store_true",
        help="record only — never fire the alert channel",
    )
    p_nightly.add_argument(
        "--now",
        default=None,
        help="ISO-UTC timestamp for the window guard (default: now — the test "
        "hook only; a live run always reads the clock)",
    )
    p_nightly.add_argument("--sample-percent", type=float, default=None)
    p_nightly.add_argument("--seed", type=int, default=42)

    # --- P34.44b: the L2 baseline leg --------------------------------------
    p_base = sub.add_parser(
        "baseline",
        help="the L2 baseline run (P34.44b): every M + R check once over the "
        "hosted spine + the current public release files, emitting the "
        "sig.quality-baseline/1 record + the ratchet-baseline proposal",
    )
    p_base.add_argument("--dsn", default=None, help="PostgreSQL DSN (as nightly)")
    p_base.add_argument("--scan-dir", default=None, help="staged release files")
    p_base.add_argument(
        "--release-prefix",
        default=os.environ.get("SIG_BASELINE_RELEASE_PREFIX", ""),
        help="gs://<bucket>/<prefix>/ the current public release's objects "
        "live under — fetched read-only + bounded (SIG_BASELINE_RELEASE_PREFIX)",
    )
    p_base.add_argument(
        "--fetch-dir",
        default=None,
        help="where --release-prefix objects are staged (default: <out>/release-scan)",
    )
    p_base.add_argument("--target", default="hosted-spine", help="what was measured (recorded)")
    p_base.add_argument("--run-id", default=None, help="the run id (default: baseline-<stamp>)")
    p_base.add_argument(
        "--out",
        default=None,
        help="dir for the baseline record + the two reports (required for a "
        "local run; the leg then commits the counts summary)",
    )
    p_base.add_argument(
        "--bucket",
        default=os.environ.get("SIG_OPS_GCS_BUCKET", ""),
        help="restricted bucket the baseline record uploads to (default: "
        "SIG_OPS_GCS_BUCKET; empty = local only)",
    )
    p_base.add_argument(
        "--prefix",
        default=os.environ.get("SIG_BASELINE_PREFIX", BASELINE_PREFIX_DEFAULT),
        help="bucket-relative record prefix",
    )
    p_base.add_argument("--emit", action="store_true", help="print the baseline JSON")
    p_base.add_argument("--sample-percent", type=float, default=None)
    p_base.add_argument("--seed", type=int, default=42)

    # --- P34.44b: the job declaration surface ------------------------------
    p_job = sub.add_parser(
        "job",
        help="the sig-quality-probe declaration surface (P34.44b): plan, "
        "render, verify-describe, verify-trigger, window — offline verbs "
        "ops/gcp/quality-probe.sh drives",
    )
    job_sub = p_job.add_subparsers(dest="job_command", required=True)
    p_jp = job_sub.add_parser("plan", help="print the validated declaration (offline)")
    p_jp.add_argument("--declaration", default=None)
    p_jr = job_sub.add_parser("render", help="render the whole mutation set as argv JSON (offline)")
    p_jr.add_argument("--declaration", default=None)
    p_jr.add_argument("--image", required=True, help="digest-pinned image ref")
    p_jr.add_argument("--project", default=os.environ.get("SIG_GCP_PROJECT", "<SIG_GCP_PROJECT>"))
    p_jr.add_argument("--region", default=os.environ.get("SIG_GCP_REGION", "us-central1"))
    p_jr.add_argument(
        "--env",
        dest="env_pairs",
        action="append",
        default=[],
        help="NAME=value for a declared plain env var (repeatable)",
    )
    p_jd = job_sub.add_parser(
        "verify-describe",
        help="judge a recorded `run jobs describe --format=json`",
    )
    p_jd.add_argument("--declaration", default=None)
    p_jd.add_argument("--describe", required=True)
    p_jd.add_argument("--project", default=os.environ.get("SIG_GCP_PROJECT", ""))
    p_jt = job_sub.add_parser(
        "verify-trigger",
        help="judge a recorded `scheduler jobs describe --format=json`",
    )
    p_jt.add_argument("--declaration", default=None)
    p_jt.add_argument("--describe", required=True)
    p_jt.add_argument("--project", default=os.environ.get("SIG_GCP_PROJECT", ""))
    p_jt.add_argument("--region", default=os.environ.get("SIG_GCP_REGION", "us-central1"))
    p_jw = job_sub.add_parser(
        "window",
        help="the leg's clock guard: exit 0 when the window is open, 42 when "
        "queued (before-earliest / quiet band / batch window)",
    )
    p_jw.add_argument("--earliest", default="", help="ISO-UTC lower bound")
    p_jw.add_argument("--now", default=None, help="ISO-UTC (default: now)")

    args = parser.parse_args(argv)
    if args.quality_command == "gate":
        from exports.quality import run_release_gate

        report = json.loads(Path(args.report).read_text(encoding="utf-8"))
        try:
            verdict = run_release_gate(report)
        except Exception as e:  # noqa: BLE001 — refuse loudly, never silent
            print(f"sig-ops quality gate: refused — {e}", file=sys.stderr)
            return 4
        print(json.dumps(verdict, indent=2, sort_keys=True))
        return 0 if verdict["verdict"] == "pass" else 4
    if args.quality_command == "run":
        conn = None
        if args.dsn:
            conn = connect_readonly(args.dsn)
        ctx = EvalContext(
            conn=conn,
            scan_dir=Path(args.scan_dir) if args.scan_dir else None,
            agent_review_dir=(
                Path(args.agent_review_dir)
                if args.agent_review_dir
                else (Path("docs/build/reports/agent-review") if args.placement == "S" else None)
            ),
            sample_percent=args.sample_percent,
            sample_seed=args.seed,
            changes_index=Path(args.changes_index) if args.changes_index else None,
            previous_report=Path(args.previous_report) if args.previous_report else None,
            registry_store=_open_registry(args.registry),
        )
        report = run_quality_probe(ctx, placement=args.placement, target=args.target)
        if args.out:
            paths = write_records(report, Path(args.out))
            print(f"wrote {paths['report']} + {paths['probe_run']}")
        if args.emit:
            print(json.dumps(probe_run_record(report), indent=2, sort_keys=True))
        summary = report["summary"]
        print(
            f"sig-ops quality: {args.placement} → {summary['overall']} "
            f"({report['totals']['evaluated']}/{report['totals']['offered']} "
            f"evaluated; enforce failures {summary['enforce_failures']}; "
            f"regressions {summary['ratchet_regressions']}; "
            f"not_evaluable {summary['not_evaluable']})",
            file=sys.stderr,
        )
        for check_id, why in sorted(evaluator_errors(report).items()):
            print(f"sig-ops quality: {check_id} not evaluated — {why}", file=sys.stderr)
        if conn is not None:
            conn.close()
        if summary["overall"] == "fail":
            return 4
        if summary["overall"] == "partial":
            return 3
        return 0

    if args.quality_command == "nightly":
        from datetime import UTC, datetime

        from .quality_job import suppression_reason

        now = datetime.now(UTC)
        if args.now:
            now = datetime.fromisoformat(str(args.now).replace("Z", "+00:00")).astimezone(UTC)
        generated = now.strftime("%Y-%m-%dT%H:%M:%SZ")
        reason = suppression_reason(now)
        if reason is not None:
            # The window contract is enforced in-container too: a run inside
            # the quiet band or the batch window records `suppressed` and
            # exits 0 — never a probe, never a silent no-op.
            record = suppressed_probe_record(
                reason=reason,
                generated_at=generated,
                job=args.job_name,
                target=args.target,
            )
            if args.bucket:
                from .gcs import GcsBucket

                name = upload_probe_record(GcsBucket(args.bucket), args.prefix, record)
                print(
                    f"sig-quality-probe suppressed ({reason}): gs://{args.bucket}/{name}",
                    file=sys.stderr,
                )
            else:
                print(f"sig-quality-probe suppressed ({reason})", file=sys.stderr)
            if args.out:
                out = Path(args.out)
                out.mkdir(parents=True, exist_ok=True)
                _atomic_write_text(
                    out / "probe-run.json", json.dumps(record, indent=2, sort_keys=True) + "\n"
                )
            if args.emit:
                print(json.dumps(record, indent=2, sort_keys=True))
            return 0
        try:
            env = dict(os.environ)
            dsn = args.dsn if args.dsn is not None else nightly_dsn(env)
            conn = connect_readonly(dsn) if dsn else None
            ctx = EvalContext(
                conn=conn,
                scan_dir=Path(args.scan_dir) if args.scan_dir else None,
                sample_percent=args.sample_percent,
                sample_seed=args.seed,
            )
            report = run_quality_probe(ctx, placement="M", target=args.target)
            report["job"] = args.job_name
            if conn is not None:
                conn.close()
        except Exception as e:  # noqa: BLE001 — a failed run is recorded, never silent
            from .alerts import scrub_secrets

            reason = scrub_secrets(str(e))  # never a secret value in the record
            record = error_probe_record(
                reason=reason,
                generated_at=generated,
                job=args.job_name,
                target=args.target,
            )
            if args.bucket:
                try:
                    from .gcs import GcsBucket

                    upload_probe_record(GcsBucket(args.bucket), args.prefix, record)
                except Exception as up:  # noqa: BLE001 — surfaced, still alerts
                    print(f"record upload failed after the run failed: {up}", file=sys.stderr)
            print(f"sig-quality-probe run failed: {reason}", file=sys.stderr)
            if not args.no_alert:
                fired = _fire_quality_alert(
                    f"sig-quality-probe {args.target}: run failed — {reason}",
                    detail={"target": args.target, "job": args.job_name, "error": reason},
                )
                from .alerts import alert_exit_code

                return alert_exit_code(fired)
            return 4
        # A completed run: write both records, then the verdict decides.
        if args.bucket:
            from .gcs import GcsBucket

            names = upload_records(GcsBucket(args.bucket), args.prefix, report)
            print(f"records → gs://{args.bucket}/{names['report']}", file=sys.stderr)
        if args.out:
            paths = write_records(report, Path(args.out))
            print(f"wrote {paths['report']} + {paths['probe_run']}", file=sys.stderr)
        if args.emit:
            print(json.dumps(probe_run_record(report), indent=2, sort_keys=True))
        summary = report["summary"]
        print(
            f"sig-quality-probe: M → {summary['overall']} "
            f"(enforce failures {summary['enforce_failures']}; "
            f"ratchet regressions {summary['ratchet_regressions']}; "
            f"not_evaluable {summary['not_evaluable']})",
            file=sys.stderr,
        )
        if summary["overall"] == "fail" and not args.no_alert:
            fired = _fire_quality_alert(
                f"sig-quality-probe {args.target}: {summary['overall']} — "
                f"enforce failures {summary['enforce_failures']}, "
                f"ratchet regressions {summary['ratchet_regressions']}",
                detail={
                    "target": args.target,
                    "job": args.job_name,
                    "summary": summary,
                    "evaluator_errors": evaluator_errors(report),
                },
            )
            from .alerts import alert_exit_code

            return alert_exit_code(fired)
        if summary["class_s_trigger"] and summary["overall"] != "fail" and not args.no_alert:
            # The engine's alert band breached on an otherwise-clean run —
            # a recorded "alarm" the operator sees (the class-S trigger is the
            # registry's own alert semantics, never paged critical).
            _fire_quality_alert(
                f"sig-quality-probe {args.target}: alert band breach "
                f"(overall {summary['overall']})",
                detail={
                    "target": args.target,
                    "job": args.job_name,
                    "summary": summary,
                },
                severity="alarm",
            )
        errored = evaluator_errors(report)
        if errored and not args.no_alert:
            # A check whose evaluator raised used to abort the run into an
            # error probe-run + a critical alert; the run now completes and
            # writes its report, and the fault stays exactly as loud.
            fired = _fire_quality_alert(
                f"sig-quality-probe {args.target}: evaluator error in {sorted(errored)} "
                f"(overall {summary['overall']})",
                detail={
                    "target": args.target,
                    "job": args.job_name,
                    "evaluator_errors": errored,
                    "summary": summary,
                },
            )
            from .alerts import alert_exit_code

            return alert_exit_code(fired)
        if summary["overall"] == "fail":
            return 4
        if summary["overall"] == "partial":
            return 3
        return 0

    if args.quality_command == "baseline":
        import tempfile

        from exports.quality import build_baseline_record

        generated = _iso_now()
        run_id = args.run_id or f"baseline-{generated}"
        env = dict(os.environ)
        dsn = args.dsn if args.dsn is not None else nightly_dsn(env)
        out_dir = Path(args.out) if args.out else Path(tempfile.mkdtemp(prefix="sig-baseline-"))
        out_dir.mkdir(parents=True, exist_ok=True)
        scan_dir = Path(args.scan_dir) if args.scan_dir else None
        fetch: dict[str, Any] | None = None
        if scan_dir is None and args.release_prefix:
            bucket_name, rel_prefix = _parse_gs_uri(args.release_prefix)
            dest = Path(args.fetch_dir) if args.fetch_dir else out_dir / "release-scan"
            from .gcs import GcsBucket

            fetch = fetch_release(GcsBucket(bucket_name), rel_prefix, dest)
            scan_dir = dest
            print(
                f"release fetch: {fetch['objects_written']}/"
                f"{fetch['objects_seen']} objects ({fetch['bytes']} bytes"
                f"{' — TRUNCATED at the caps' if fetch['truncated'] else ''})",
                file=sys.stderr,
            )
        conn = connect_readonly(dsn) if dsn else None
        ctx = EvalContext(
            conn=conn,
            scan_dir=scan_dir,
            sample_percent=args.sample_percent,
            sample_seed=args.seed,
        )
        reg = load_registry()
        report_m = run_quality_probe(ctx, placement="M", target=args.target, registry=reg)
        report_r = run_quality_probe(ctx, placement="R", target=args.target, registry=reg)
        if conn is not None:
            conn.close()
        record = build_baseline_record(
            registry=reg,
            reports={"M": report_m, "R": report_r},
            target=args.target,
            run_id=run_id,
            fetch=fetch,
        )
        record_path = out_dir / "quality-baseline.json"
        _atomic_write_text(record_path, json.dumps(record, indent=2, sort_keys=True) + "\n")
        _atomic_write_text(
            out_dir / "quality-report-M.json",
            json.dumps(report_m, indent=2, sort_keys=True) + "\n",
        )
        _atomic_write_text(
            out_dir / "quality-report-R.json",
            json.dumps(report_r, indent=2, sort_keys=True) + "\n",
        )
        print(f"wrote {record_path} (+ quality-report-M/R.json)", file=sys.stderr)
        if args.bucket:
            from .gcs import GcsBucket

            stamp = _object_stamp(generated)
            name = f"{args.prefix}{stamp}-baseline.json"
            GcsBucket(args.bucket).put_object(
                name,
                (json.dumps(record, indent=2, sort_keys=True) + "\n").encode("utf-8"),
                content_type="application/json",
            )
            print(f"baseline record → gs://{args.bucket}/{name}", file=sys.stderr)
        if args.emit:
            print(json.dumps(record, indent=2, sort_keys=True))
        counts = record["counts"]
        print(
            f"quality baseline {run_id}: {counts['measured']}/{counts['ratchet_checks']} "
            f"ratchet checks measured; {counts['baselined']} pending→baselined, "
            f"{counts['tightened']} tightened, {counts['regressions']} regressions, "
            f"{counts['findings']} findings",
            file=sys.stderr,
        )
        # The leg's follow-up: `sig-exports quality apply-baselines --report
        # <this record>` rewrites the registry from the proposal (the ratchet
        # diff re-checks the result — a loosening cannot be written).
        return 0 if counts["measured"] > 0 else 3

    if args.quality_command == "job":
        from . import quality_job as qj

        try:
            decl = qj.load_declaration(getattr(args, "declaration", None))
        except ValueError as e:
            print(str(e), file=sys.stderr)
            return 2
        if args.job_command == "plan":
            import dataclasses

            print(
                json.dumps(
                    {"schema": qj.SCHEMA, **dataclasses.asdict(decl)},
                    indent=2,
                    sort_keys=True,
                )
            )
            return 0
        if args.job_command == "render":
            env_values: dict[str, str] = {}
            for pair in args.env_pairs:
                if "=" not in pair:
                    print(f"job render: --env {pair!r} must be NAME=value", file=sys.stderr)
                    return 2
                k, v = pair.split("=", 1)
                env_values[k] = v
            try:
                plan = qj.render(
                    decl,
                    project=args.project,
                    region=args.region,
                    image=args.image,
                    env_values=env_values,
                )
            except ValueError as e:
                print(str(e), file=sys.stderr)
                return 2
            print(json.dumps(plan, indent=2, sort_keys=True))
            return 0
        if args.job_command == "verify-describe":
            describe = json.loads(Path(args.describe).read_text(encoding="utf-8"))
            diffs = qj.verify_describe(decl, describe, project=args.project)
            if diffs:
                for d in diffs:
                    print(f"DRIFT: {d}", file=sys.stderr)
                return 4
            print("verify-describe OK — the job posture matches the declaration")
            return 0
        if args.job_command == "verify-trigger":
            describe = json.loads(Path(args.describe).read_text(encoding="utf-8"))
            diffs = qj.verify_trigger(decl, describe, project=args.project, region=args.region)
            if diffs:
                for d in diffs:
                    print(f"DRIFT: {d}", file=sys.stderr)
                return 4
            print("verify-trigger OK — the trigger matches the declaration")
            return 0
        if args.job_command == "window":
            from datetime import UTC, datetime

            now = datetime.now(UTC)
            if args.now:
                now = datetime.fromisoformat(str(args.now).replace("Z", "+00:00")).astimezone(UTC)
            reason = qj.leg_window_reason(now, earliest=args.earliest)
            if reason is not None:
                print(f"QUEUED ({reason}): the leg runs inside its contract window only")
                return 42
            print("window open")
            return 0
        return 2
    return 2


__all__ = [
    "BASELINE_PREFIX_DEFAULT",
    "CHANGES_INDEX_REL",
    "GQ20_FAIL_CLOSED",
    "PROBE_PREFIX_DEFAULT",
    "QUALITY_ALERT_KIND",
    "EvalContext",
    "Evaluator",
    "FILE_EVALUATORS",
    "PUBLISHER_BLOCKLIST",
    "SEAM_DEFERRALS",
    "SPINE_EVALUATORS",
    "connect_readonly",
    "error_probe_record",
    "evaluate_gq20",
    "fetch_release",
    "locate_changes_index",
    "nightly_dsn",
    "probe_run_record",
    "registry_promoted_publications",
    "run_quality_probe",
    "suppressed_probe_record",
    "upload_probe_record",
    "upload_records",
    "write_records",
]
