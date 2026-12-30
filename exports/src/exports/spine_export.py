# SPDX-License-Identifier: Apache-2.0
# Copyright (C) 2026 The SIG project. Code is Apache-2.0; data and documentation
# carry per-artifact licences — see LICENSE and docs/2_canonical_design_spec.md §42.
"""The spine-backed national export bundle (P27.4, LAUNCH.4).

`sig-exports build --from-spine --dsn <dsn>` reads the shaped spine (P27.3) and
emits a real, national export bundle — replacing the hardcoded okc/france fixture
requests — carrying every artifact the ten public surfaces consume, to the frozen
P27.1 contracts, so the static site is the real graph "by construction" (§38.1,
SIG-EXPORT-012).

The invariants this module never relaxes (all inherited from §38/§42):

* **Read, never mutate.** :func:`run_spine_export` opens a single
  ``REPEATABLE READ READ ONLY`` snapshot, runs shaping AND the supplementary reads
  inside it, and closes it — no ``value_geom``/``resolution`` write, no
  ``UPDATE``/``DELETE`` anywhere.
* **Licence compartments never merged; the gate fails closed.** Every site is
  licence-sliced per ``(source, rights_id)`` pair, each slice's observation
  envelope recomputed from *that source's own* observations (never a silent
  cross-source merge), and placed in the compartment its own computed licence
  declares. A refused record (``UNDETERMINED`` / non-redistributable /
  derivative-forbidden / recorded-exclusion) is dropped **loudly** into the
  exclusions report, never co-mingled. :func:`exports.compartments.assert_separated`
  holds by construction (each compartment file is one licence), so the ODbL layer
  ships physically apart from the CC-BY graph (SIG-EXPORT-005 / §42.3).
* **Every row carries rights provenance (SIG-EXPORT-006).** The bundle rows go
  through :func:`exports.compartments.enrich_rows`, stamping each with its
  downstream attribution/provenance obligation.
* **Never a bare total (§32).** Coverage metrics carry named denominators and
  ``is_population_total: false`` (they come straight from the P27.3 shaping layer,
  which owns that invariant).
* **Honest absence.** A public surface whose spine tables are empty emits ``[]`` /
  a zeroed report — never a fabricated row.

The pure assembler :func:`build_spine_export` builds the :class:`SpineExport` from
an already-shaped :class:`~exports.shaping.ShapedDataset` plus (optionally) the
parsed shaping claims and the supplementary raw reads — unit-testable with no
database. :func:`run_spine_export` is the thin executor that opens the snapshot.
"""

from __future__ import annotations

import gzip
import json
import sys
import time
import uuid
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from db.dispositions import (
    artifact_eligible_sql,
    claim_eligible_sql,
    eligible_claim_ids,
    eligible_entity_ids,
    entity_eligible_sql,
)
from db.occurrences import BELIEF_NOW, BELIEF_PARAM, claim_source_cte
from inference.accountability import read_materialized_accountability_links
from inference.marking import mark_inferred
from inference.materialize import read_materialized_coverage
from policy.labels import (
    KINDS,
    LABEL_BASES,
    URL_TYPES,
    EntityLabel,
    LabelFacts,
    derive_label,
    hash4,
    kind_for,
    resolve_disambiguators,
)
from policy.licensing import (
    LicenseIncompatibilityError,
    compute_export_license,
    export_refusal_reason,
)
from policy.licensing import _registry as _license_registry
from policy.licensing import (
    license_url as policy_license_url,
)
from policy.procurement_relevance import (
    INPUT_PREDICATES,
    NoticeRelevance,
    ReviewedVocabulary,
    classify_notice,
    is_notice_subject,
    load_reviewed_vocabulary,
    relevance_doc,
)
from policy.procurement_relevance import (
    SCHEMA as PROCUREMENT_RELEVANCE_SCHEMA,
)
from policy.rights import RightsRecord
from policy.slug_history import (
    ENTITY_SLUG_HISTORY_SCHEMA,
    check_unique_labels,
    freeze_hashes,
    history_doc,
    merge_history,
)
from policy.source_aliases import resolve_public_text
from policy.transparency import TRANSPARENCY_SOURCE_VIEW_COLUMNS, LaneDecision, iso_utc
from reconcile.materialize import (
    classify_access_kind,
    read_materialized_contradictions,
    read_materialized_edges,
    read_materialized_resolutions,
)
from resolution.camera_sites_pg import read_resolved_site_runs
from resolution.partner_identity import natural_person_signal
from tasks.catalog import catalog as _task_catalog
from tasks.contribution import LeverageLedger
from tasks.osm_feed import ingest_changesets, leverage_metric_json, parse_changesets
from tasks.routing import load_gap_routing, load_task_codes
from tasks.vocabulary import Disposition

from policy import disclosure as policy_disclosure
from policy import withdrawals as policy_withdrawals

from . import (
    analytics,
    dedup,
    dossier_keys,
    dossier_sources,
    entity_page,
    graph_overview,
    lifecycle_timeline,
    mech_eval,
    provo,
    source_licences,
    task_export,
)
from . import claim_views as _claim_views
from . import column_registry as CR
from . import compartments as C
from . import placement as _placement
from . import (
    quality as _quality,
)
from . import statements as _stmt
from .audit import _LATEST_DECISION_CTE
from .bundle import Bundle, build_bundle
from .diagnostic import ErrorCollector
from .jurisdictions import jurisdiction_slug
from .manifest import (
    PUBLICATION_BASIS,
    TILES_INDEX_SCHEMA,
    Artifact,
    BuildSpec,
    Manifest,
    canonical_json,
    sha256_hex,
    tiles_index_document,
)
from .shaping import (
    ENVELOPE_CONFLICTED,
    ENVELOPE_RESOLVED,
    ENVELOPE_UNREPORTED,
    LAT_PREDICATE,
    LON_PREDICATE,
    SHAPING_SCHEMA_VERSION,
    SHARING_DEGREE_PREDICATES,
    ShapedDataset,
    ShapedSite,
    ShapingClaim,
    SharingEdge,
    parse_shaping_claims,
    shape_sites,
)
from .tiles import (
    RenderedTiles,
    render_compartment_sites_pmtiles,
    tiles_index_entry,
)
from .transparency import (
    _UNSET,
    SOURCE_RIGHTS_COLUMNS,
    _lane_map,
    _registry_lane_decision,
    emit_transparency_artifacts,
    load_source_registry,
)
from .transparency import TRANSPARENCY_QUERIES as _TRANSPARENCY_QUERIES
from .transparency import (
    _rows as _tuples_to_dicts,
)
from .watch import SCHEMA_WATCH, WATCH_QUERIES, build_watch_payload

#: The SIG-original derived record: coverage/jurisdiction/freshness/dossier framings
#: are SIG's own analytical expression, published CC-BY-4.0 (SIG-LIC-005). The
#: licence-bearing GEOMETRY (sites) is sliced per source instead — this record only
#: governs the derived aggregate/framing tables.
_SIG_SOURCE_ID = "sig"
_SIG_SPDX = "CC-BY-4.0"
_SIG_ATTRIBUTION = "© The SIG project — CC-BY-4.0"
_SIG_TERMS_URL = "https://creativecommons.org/licenses/by/4.0/"

#: Where the web-consumption JSON bytes live inside the bundle (the static site is
#: built from these — the same posture as the P21.4 ``web/dossiers.json``).
_WEB_DIR = "web"
_WEB_COMPARTMENT = "web"
_META_COMPARTMENT = "metadata"

#: The twelve dossier sections (§39.2). Order is the canonical render order.
_DOSSIER_SECTIONS: tuple[str, ...] = (
    "at_a_glance",
    "what_is_deployed",
    "cost_and_expiry",
    "who_else_can_see",
    "configuration_and_retention",
    "usage",
    "where_the_hardware_is",
    "policy",
    "accountability_events",
    "timeline",
    "what_we_dont_know",
    "how_we_know_this",
)


# --------------------------------------------------------------------------- #
# Supplementary read-only query set (compat-guarded like shaping._queries_for) #
# --------------------------------------------------------------------------- #

#: The supplementary read-only SELECTs run inside the caller's shaping snapshot.
#: Each is keyed on a table that a pre-P27.2 / partial spine may not have, so every
#: one is guarded by ``to_regclass`` before it runs; a missing table is honest
#: absence (an empty surface), never a fabricated row.
#: The predicates ``policy.labels`` reads as label candidates (K2 §3.2). The
#: ``label_facts`` query selects the first publishable value per
#: (subject, predicate) for exactly this set — no other claim text leaves the
#: spine for labelling.
_LABEL_FACT_PREDICATES: tuple[str, ...] = (
    "agency_name",
    "asset_operator",
    "asset_type",
    "award_date",
    "bill_external_id",
    "bill_identifier",
    "bill_jurisdiction",
    "bill_session",
    "bill_status",
    "bill_status_date",
    "bill_title",
    "buyer",
    "camera_name",
    "camera_operator",
    "camera_roadway",
    "citation",
    "content_term",
    "contract_signed_date",
    "country",
    "description",
    "effective_from",
    "enacting_body",
    "event_date",
    "event_epistemic_status",
    "event_organizations",
    "event_type",
    "external_id",
    "filed_date",
    "funder",
    "funding_program_name",
    "instrument_type",
    "jurisdiction",
    "legal_name",
    "manufacturer",
    "matched_keyword",
    "meeting_date",
    "name",
    "notice_type",
    "operator_stated",
    "ordinance_citation",
    "organization_identifier",
    "organization_legal_name",
    "place_of_performance",
    "platform",
    "platform_name",
    "posted_date",
    "procurement_state",
    "program_name",
    "recipient",
    "recipient_name",
    "records_response_status",
    "request_date",
    "response_date",
    "response_status",
    "seller",
    "serial_number",
    "service_name",
    "session",
    "signed_date",
    "source_name",
    "status",
    "target_agency",
    "technology",
    "title",
    "vendor",
)

#: P36.30 (K2 GX-04): the notice-family predicates the procurement
#: relevance rule reads — the closed ``policy.procurement_relevance``
#: input set (ONE vocabulary: the query never hand-lists its own names).
_NOTICE_RELEVANCE_PREDICATES: tuple[str, ...] = INPUT_PREDICATES

#: P36.41 (K2 GX-05a): the SQL-side page-kind candidate set — organisations
#: (``organization`` row or ``organisation``/``organization`` type/prefix),
#: agencies (``agency:``/``department:`` subject keys) and registry portals
#: (``platform:`` subject keys). Mirrors ``policy.labels``' ``kind_for``
#: inputs; the emitted page kinds are the label registry's own resolution —
#: this is a read bound, never a re-derivation of the kind decision.
_PAGE_ENTITY_SQL: str = (
    "SELECT e.entity_id FROM entity e"
    "  LEFT JOIN organization o ON o.entity_id = e.entity_id"
    "  WHERE o.entity_id IS NOT NULL"
    "     OR e.entity_type IN ('organisation','organization')"
    "     OR EXISTS (SELECT 1 FROM entity_identifier ei"
    "         WHERE ei.entity_id = e.entity_id"
    "           AND ei.scheme = 'sig.connector.subject'"
    "           AND (ei.value LIKE 'agency:%' OR ei.value LIKE 'department:%'"
    "                OR ei.value LIKE 'platform:%'"
    "                OR ei.value LIKE 'organization:%'"
    "                OR ei.value LIKE 'organisation:%'"
    # P37.22 (K2 GX-05b): the contract-B page kinds' subject-key families —
    # the same prefixes ``policy.labels._KIND_PREFIXES`` resolves to
    # notice/contract/grant/bill/policy/event (``request:``/``foia:``/
    # ``atlas:`` stay outside the 05b row).
    "                OR ei.value LIKE 'procurement\\_notice:%' ESCAPE '\\'"
    "                OR ei.value LIKE 'notice:%'"
    "                OR ei.value LIKE 'contract:%' OR ei.value LIKE 'award:%'"
    "                OR ei.value LIKE 'grant:%' OR ei.value LIKE 'bill:%'"
    "                OR ei.value LIKE 'policy:%' OR ei.value LIKE 'ordinance:%'"
    "                OR ei.value LIKE 'statute:%' OR ei.value LIKE 'regulation:%'"
    "                OR ei.value LIKE 'event:%' OR ei.value LIKE 'meeting:%'"
    "                OR ei.value LIKE 'agenda:%'))"
)

EXPORT_QUERIES: dict[str, tuple[str, str]] = {
    # (guard-table, SELECT). source_registry names — node labels + PROV agents.
    "source_names": (
        "source_registry",
        "SELECT source_id, name FROM source_registry ORDER BY source_id",
    ),
    # entity_identifier labels — sharing-edge partner display names.
    # P32.5/ADR-124 (D-P31.5-2): a withheld/review-pending entity contributes NO
    # label — {PUB_ENTITY_GATE} is the shared selector (``true`` pre-P32.5).
    "entity_labels": (
        "entity_identifier",
        "SELECT ei.entity_id::text, ei.scheme, ei.value FROM entity_identifier ei"
        " WHERE {PUB_ENTITY_GATE} ORDER BY ei.entity_id, ei.scheme",
    ),
    # research_task rows (§39.7) — the research queue surface. The trailing
    # trigger_kind/trigger_ref (P29.2) cite what made each task's detector fire (the
    # materialized contradiction/coverage/relationship); a pre-P29.2 spine lacks the
    # columns, so the query raises and fetch_export_raw degrades it to [] honestly.
    "research_tasks": (
        "research_task",
        "SELECT rt.task_id::text, rt.task_type, rt.subject_id::text, rt.jurisdiction_id::text,"
        "       rt.priority, rt.status, rt.disposition, rt.closing_condition,"
        "       rt.detector_version, rt.trigger_kind, rt.trigger_ref, rt.generated_at,"
        # P37.35 (RQ-02): the task's recorded predicate set — NULL pre-change.
        "       rt.predicate_ids"
        "  FROM research_task rt"
        # P32.5/ADR-124: a task about a withheld subject does not surface on the
        # public research queue — the subject still exists on the spine for
        # authorized review (the task's own disposition field is unchanged).
        " WHERE {PUB_TASK_GATE} ORDER BY rt.priority DESC, rt.task_id",
    ),
    # publishable evidence_artifact metadata (§39.6) — the evidence surface. Bytes
    # never travel; sealed captures stay metadata-only (§17.5).
    # P34.20 (K8 NEW-6 / SIG-EVUI-D08): the /evidence/ interim artifact list
    # groups the published artifacts by source, so the row carries the registry
    # name plus the capture class the honest label turns on — a `synthetic`
    # capture renders as "run record — SIG did not store this document"
    # (SIG-EVUI-D04), never as a capture. `upstream_url` is the source's own
    # link ONLY where the artifact's effective rights (P27.2/ADR-095 latest
    # decision) are redistributable — the S-6 scrub, emitted as data the page
    # labels as a recorded claim, never as a stored capture. P32.5/ADR-124:
    # the shared {PUB_ARTIFACT_GATE} — a withheld artifact never lists.
    "evidence_artifacts": (
        "evidence_artifact",
        "{EFFECTIVE}" + "SELECT ea.artifact_id::text, ea.source_id, ea.title, ea.artifact_type,"
        "       ea.stable_locator, ea.primary_or_secondary, ea.capture_status,"
        "       ea.published_at_edtf, sr.name AS source_name,"
        "       (SELECT ec.capture_classification FROM evidence_capture ec"
        "          WHERE ec.artifact_id = ea.artifact_id"
        "          ORDER BY ec.retrieved_at DESC, ec.capture_id"
        "          LIMIT 1) AS capture_classification,"
        "       CASE WHEN rr.redistributable = 'yes'"
        "            THEN COALESCE(ea.url, CASE WHEN ea.stable_locator ~ '^https?://'"
        "                                 THEN ea.stable_locator END)"
        "            ELSE NULL END AS upstream_url,"
        # P36.51 (R11-K13-TX-08b / K8 §4.2, SIG-EVUI-004): the anchor page's
        # capture HISTORY — one object per recorded evidence_capture row of the
        # artifact (metadata only — bytes never travel, §17.5; the page marks
        # sealed rows metadata-only by their storage_tier).
        "       (SELECT json_agg(json_build_object("
        "         'capture_id', ec.capture_id::text,"
        "         'retrieved_at', ec.retrieved_at::text,"
        "         'content_digest', ec.content_digest,"
        "         'digest_blake3', ec.digest_blake3,"
        "         'byte_size', ec.byte_size,"
        "         'media_type', ec.media_type,"
        "         'http_status', ec.http_status,"
        "         'capture_method', ec.capture_method,"
        "         'storage_tier', ec.storage_tier,"
        "         'capture_classification', ec.capture_classification,"
        "         'redaction_applied', ec.redaction_applied,"
        "         'parent_capture_id', ec.parent_capture_id::text)"
        "         ORDER BY ec.retrieved_at, ec.capture_id)"
        "          FROM evidence_capture ec"
        "         WHERE ec.artifact_id = ea.artifact_id) AS captures,"
        # P37.30 (R11-K13-WX-05 / K7 §5.7, F-485): the §17.6 disappearance
        # event — a recommender retrievability input (an observed disappearance
        # ranks the artifact's live document as link_rotted; the stored capture
        # stays the record, SIG-EVID-013). Additive column 13: a pre-P37.30 row
        # shape degrades to ``disappeared_observed_at=None``.
        "       ea.disappeared_observed_at::text"
        "  FROM evidence_artifact ea"
        "  LEFT JOIN source_registry sr ON sr.source_id = ea.source_id"
        "  LEFT JOIN latest_decision ld"
        "         ON ld.source_id = ea.source_id AND ld.prior_rights_id = ea.rights_id"
        "  JOIN rights_record rr ON rr.rights_id = COALESCE(ld.rights_id, ea.rights_id)"
        " WHERE ea.sensitivity_tier = 0 AND ea.capture_status = 'captured'"
        "   AND {PUB_ARTIFACT_GATE}"
        " ORDER BY ea.artifact_id",
    ),
    # correction claims (§39.8) — new rows with revises_claim / retraction_of; the
    # prior value stays citable at its belief-time (history never rewritten).
    # P32.16a (SIG-FIND-008): the entry now names BOTH assertions — oc is the
    # superseded/retracted claim the entry revises — and previous_value /
    # previous_belief_date populate only when the prior row itself is publicly
    # eligible (tier 0 + current policy). A gated prior yields
    # previous_withheld=true — the safe tombstone, never a leak.
    "corrections": (
        "claim",
        "SELECT c.claim_id::text, c.subject_id::text, c.predicate_id, c.raw_value,"
        "       c.correction_reason, c.revises_claim::text, c.retraction_of::text,"
        "       lower(c.sys_period), oc.claim_id::text, oc.raw_value,"
        "       lower(oc.sys_period),"
        "       (oc.claim_id IS NOT NULL AND oc.sensitivity_tier = 0"
        "        AND {OLD_CLAIM_GATE}) AS old_eligible"
        "  FROM claim c"
        "  LEFT JOIN claim oc ON oc.claim_id = COALESCE(c.revises_claim, c.retraction_of)"
        " WHERE (c.revises_claim IS NOT NULL OR c.retraction_of IS NOT NULL)"
        "   AND c.sensitivity_tier = 0 AND upper_inf(c.sys_period)"
        # P32.5/ADR-124: a currently-withheld claim does not surface as a public
        # correction entry (its history stays on the spine; access is gated).
        "   AND {PUB_CLAIM_GATE}"
        " ORDER BY c.claim_id",
    ),
    # publishable tier-0 claims with the §10.4-§10.6 epistemic axes — the input
    # the web/analytics/provenance.json evidence-tier (W4..W0, §10.6) producer
    # weights (P31.14 / ADR-R9-ANALYTICS). Effective rights apply, so a licence-
    # refused claim never pads the "How we know this" distribution.
    "claim_weights": (
        "claim",
        "{EFFECTIVE}"
        + "SELECT c.claim_id::text, cs.source_id, c.predicate_id, c.source_reliability,"
        "       c.claim_directness, c.artifact_integrity, c.observed_at, rr.spdx_expression"
        "  FROM claim c"
        "  LEFT JOIN claim_source cs ON cs.claim_id = c.claim_id"
        "  LEFT JOIN latest_decision ld"
        "         ON ld.source_id = cs.source_id AND ld.prior_rights_id = c.rights_id"
        "  JOIN rights_record rr ON rr.rights_id = COALESCE(ld.rights_id, c.rights_id)"
        " WHERE c.sensitivity_tier = 0"
        "   AND upper_inf(c.sys_period)"
        "   AND rr.redistributable = 'yes'"
        # P32.5/ADR-124: a currently-withheld claim never pads the evidence-tier
        # distribution — the same selector as every other surface.
        "   AND {PUB_CLAIM_GATE}"
        " ORDER BY c.claim_id",
    ),
    # P32.13 (SIG-FIND-002): claim → capture → artifact bindings for every
    # publishable claim that backs a released site row — the evidence-anchor
    # backbone of the released record routes. The artifact side carries the
    # shared ARTIFACT eligibility gate (the SQL twin of ``access_decision``):
    # a withheld artifact loses its public bindings exactly as it loses its
    # route. Claims themselves reach this join already gated (the shaping
    # ``{PUB_CLAIM_GATE}`` selected the claim set the sites were built from).
    # P34.49/ADR-185: a capture under a current `seal` record loses its public
    # binding exactly as a withheld artifact does — the {CAPTURE_SEAL_GATE}
    # twin of the deny-set consult, never a second rule.
    "evidence_bindings": (
        "claim_evidence",
        "SELECT ce.claim_id::text, ce.capture_id::text, ec.artifact_id::text, ce.role"
        "  FROM claim_evidence ce"
        "  JOIN evidence_capture ec ON ce.capture_id = ec.capture_id"
        "  JOIN evidence_artifact ea ON ec.artifact_id = ea.artifact_id"
        " WHERE ea.sensitivity_tier = 0"
        "   AND {PUB_ARTIFACT_GATE}"
        "   AND {CAPTURE_SEAL_GATE}"
        " ORDER BY ce.claim_id, ce.capture_id",
    ),
    # P35.36 (R11-K13-TX-08a / J3 §5.1–5.2, SIG-TRANSP-011): the binding DETAIL
    # the ``sig.statement/1`` statements rows and the provenance panel read —
    # the same claim→capture→artifact eligibility join as ``evidence_bindings``
    # (the shared artifact gate + the capture-seal gate) widened with the P32.2
    # binding columns (``binding_status`` — the four-state source), the
    # capture's scrubbed locators, the artifact's upstream URL (scrubbed
    # downstream through S-6 — never emitted raw) and the extraction identity.
    # Guarded on ``claim_evidence`` like its sibling: a pre-P32.2 spine degrades
    # to [] and statements carry ``not_recorded`` binding state — honest
    # absence, never a guessed ``legacy_synthetic``.
    "claim_binding_detail": (
        "claim_evidence",
        "SELECT ce.claim_id::text, ce.capture_id::text, ec.artifact_id::text, ce.role,"
        "       ce.binding_status, ce.bound_at::text, ce.extractor_version,"
        "       ec.retrieved_at::text, ec.content_digest, ec.byte_size, ec.media_type,"
        "       ec.storage_tier, ec.capture_classification, ec.retrieved_by_run_id::text,"
        "       ea.url, ea.source_id, ea.acquisition_method,"
        "       ex.method, ex.extractor_name, ex.extractor_version, ex.review_status,"
        "       ir.connector_name, ir.connector_version,"
        "       ir.started_at::text, ir.finished_at::text"
        "  FROM claim_evidence ce"
        "  JOIN evidence_capture ec ON ce.capture_id = ec.capture_id"
        "  JOIN evidence_artifact ea ON ec.artifact_id = ea.artifact_id"
        "  LEFT JOIN extraction ex ON ex.extraction_id = ce.extraction_id"
        "  LEFT JOIN ingest_run ir ON ir.run_id = ec.retrieved_by_run_id"
        " WHERE ea.sensitivity_tier = 0"
        "   AND {PUB_ARTIFACT_GATE}"
        "   AND {CAPTURE_SEAL_GATE}"
        # D-P37.68d-3: no SQL ORDER BY — at national scale (5.59M rows) the
        # external sort's temp files exceed sig-pg's temp_file_limit (2.45 GB);
        # fetch_export_raw orders these rows client-side (_CLIENT_SORTED).
        "",
    ),
    # P37.37 (R11-K13-EV-03 / K8 EV-03, SIG-EVUI-005/009): the claim-view and
    # capture-diff producer — every publishable claim bound to a REAL capture
    # (``ce.binding_status = 'actual_capture'`` AND the capture recorded
    # ``actual`` — a synthetic run record is never diffed or viewed, SIG-EVUI-005),
    # carrying the recorded locator + excerpt (D-K8-1's ≤300-char gate), the
    # claim's own fields (predicate/raw value/subject/review), the capture's
    # metadata + redaction identity (P8-5/6/8 re-serialisations render the
    # redacted derivative, never the parent), and the artifact's genre (the
    # document-genre scope of D-K8-2). Same eligibility join as
    # ``claim_binding_detail`` — shared artifact gate, capture-seal gate,
    # publishable-claim gate and effective rights — plus the claim table join
    # for the fields the viewer shows (``{EFFECTIVE}`` supplies
    # ``latest_decision``/``claim_source``). Guarded on ``claim_evidence``
    # like its siblings: a pre-P32.2 spine degrades to [] — honest absence.
    "claim_view_bindings": (
        "claim_evidence",
        "{EFFECTIVE}SELECT ce.claim_id::text, ce.capture_id::text, ec.artifact_id::text, ce.role,"
        "       ce.binding_status, ce.bound_at::text, ce.locator::text, ce.excerpt,"
        "       ce.extractor_version,"
        "       ec.retrieved_at::text, ec.content_digest, ec.byte_size, ec.media_type,"
        "       ec.storage_tier, ec.capture_classification, ec.retrieved_by_run_id::text,"
        "       ec.redaction_applied, ec.redaction_method, ec.redaction_version,"
        "       ea.artifact_type, ea.title, ea.url, ea.source_id, ea.acquisition_method,"
        "       c.subject_id::text, c.predicate_id, c.raw_value, c.observed_at::text,"
        "       c.review_status,"
        "       ex.method, ex.extractor_name, ex.extractor_version, ex.review_status"
        "  FROM claim_evidence ce"
        "  JOIN evidence_capture ec ON ce.capture_id = ec.capture_id"
        "  JOIN evidence_artifact ea ON ec.artifact_id = ea.artifact_id"
        "  JOIN claim c ON c.claim_id = ce.claim_id"
        "  LEFT JOIN extraction ex ON ex.extraction_id = ce.extraction_id"
        "  LEFT JOIN claim_source cs ON cs.claim_id = c.claim_id"
        "  LEFT JOIN latest_decision ld"
        "         ON ld.source_id = cs.source_id AND ld.prior_rights_id = c.rights_id"
        "  JOIN rights_record rr ON rr.rights_id = COALESCE(ld.rights_id, c.rights_id)"
        " WHERE ea.sensitivity_tier = 0"
        "   AND c.sensitivity_tier = 0"
        "   AND upper_inf(c.sys_period)"
        "   AND ce.binding_status = 'actual_capture'"
        "   AND ec.capture_classification = 'actual'"
        "   AND rr.redistributable = 'yes'"
        "   AND {PUB_CLAIM_GATE}"
        "   AND {PUB_ARTIFACT_GATE}"
        "   AND {CAPTURE_SEAL_GATE}"
        # D-P37.68d-3: no SQL ORDER BY — at national scale (5.59M rows) the
        # external sort's temp files exceed sig-pg's temp_file_limit (2.45 GB);
        # fetch_export_raw orders these rows client-side (_CLIENT_SORTED).
        "",
    ),
    # P37.30 (R11-K13-WX-05 / K7 §5.7, F-485, SIG-UI-027a): the recommender's
    # score inputs — every publishable claim bound to an eligible artifact,
    # with the epistemic axes the per-(artifact, subject) D/C derivation needs
    # (``claim_directness`` → the §10.5 D-class; ``observed_at`` +
    # ``predicate_id`` → the §28.3 currency-vs-volatility derivation at
    # ``as_of``) plus the subject identity the score is scoped to and the
    # ``object_entity`` the one-hop contract/agency neighbourhood is built
    # from. The same claim→capture→artifact eligibility join as
    # ``claim_binding_detail``/``evidence_bindings`` — the shared artifact
    # gate, the capture-seal gate, the publishable-claim gate and effective
    # rights — so a withheld claim or artifact never feeds a score. The
    # artifact-side ``capture_status = 'captured'`` mirrors the emitted
    # ``evidence_artifacts`` set exactly (the scores name the artifacts the
    # surface actually lists); the ``sig.connector.subject`` LATERALs carry
    # the canonical subject keys the watch item's ``subjects`` join on — a
    # subject without a key joins by its entity id, never a guessed name.
    "evidence_subject_claims": (
        "claim_evidence",
        "{EFFECTIVE}SELECT ea.artifact_id::text, c.subject_id::text, skey.subject_key,"
        "       c.claim_id::text, c.predicate_id, c.claim_directness,"
        "       c.observed_at::text, c.object_entity::text, okey.subject_key"
        "  FROM claim c"
        "  JOIN claim_evidence ce ON ce.claim_id = c.claim_id"
        "  JOIN evidence_capture ec ON ce.capture_id = ec.capture_id"
        "  JOIN evidence_artifact ea ON ec.artifact_id = ea.artifact_id"
        "  LEFT JOIN claim_source cs ON cs.claim_id = c.claim_id"
        "  LEFT JOIN latest_decision ld"
        "       ON ld.source_id = cs.source_id AND ld.prior_rights_id = c.rights_id"
        "  JOIN rights_record rr ON rr.rights_id = COALESCE(ld.rights_id, c.rights_id)"
        "  LEFT JOIN LATERAL (SELECT ei.value AS subject_key"
        "                     FROM entity_identifier ei"
        "                    WHERE ei.entity_id = c.subject_id"
        "                      AND ei.scheme = 'sig.connector.subject'"
        "                     ORDER BY ei.value LIMIT 1) skey ON true"
        "  LEFT JOIN LATERAL (SELECT ei.value AS subject_key"
        "                     FROM entity_identifier ei"
        "                    WHERE ei.entity_id = c.object_entity"
        "                      AND ei.scheme = 'sig.connector.subject'"
        "                     ORDER BY ei.value LIMIT 1) okey ON true"
        " WHERE ea.sensitivity_tier = 0 AND ea.capture_status = 'captured'"
        "   AND c.sensitivity_tier = 0"
        "   AND upper_inf(c.sys_period)"
        "   AND rr.redistributable = 'yes'"
        "   AND {PUB_CLAIM_GATE}"
        "   AND {PUB_ARTIFACT_GATE}"
        "   AND {CAPTURE_SEAL_GATE}"
        " ORDER BY ea.artifact_id, c.subject_id, c.claim_id",
    ),
    # P35.36 (R11-K13-TX-08a): the claim-level provenance fields the statements
    # row + panel need beyond the shaping row — review/epistemic status, the
    # recording run + belief instant, and the supersession pair. Same claim
    # gate + tier filter as every other claim read; a pre-bitemporal spine
    # degrades to [] and the fields emit ``not_recorded``.
    "claim_provenance": (
        "claim",
        "SELECT c.claim_id::text, c.review_status::text, c.claim_directness,"
        "       c.source_reliability, c.artifact_integrity,"
        "       c.ingest_run_id::text, lower(c.sys_period)::text,"
        "       c.revises_claim::text, c.retraction_of::text"
        "  FROM claim c"
        " WHERE c.sensitivity_tier = 0"
        "   AND upper_inf(c.sys_period)"
        "   AND {PUB_CLAIM_GATE}"
        " ORDER BY c.claim_id",
    ),
    # P35.19 / JUR-02b (K4 §3.3 note): landed ``geometry_defect`` claims
    # (P35.16 / PKG-06b) are placement inputs — ``raw_value`` is the defect
    # class itself. Absent predicate/table degrades to [] and the engine
    # applies its own R1/R3 checks ("consumes PKG-06b detectors if landed —
    # else flags only"). Read-only: this is a SELECT inside the export's
    # snapshot; nothing is written back (ADR-092).
    "geometry_defects": (
        "claim",
        "SELECT c.subject_id::text, c.raw_value"
        "  FROM claim c"
        " WHERE c.predicate_id = 'geometry_defect'"
        "   AND c.sensitivity_tier = 0"
        "   AND upper_inf(c.sys_period)"
        "   AND {PUB_CLAIM_GATE}"
        " ORDER BY c.subject_id, c.raw_value",
    ),
    # P35.30 (SIG-EXPORT-D21 draft / K2 §7 H-2): the declared independence
    # class per claim (P35.25 / SIG-CONF-014) — the input the network edge's
    # support level derives from (two+ declared-independent classes is a
    # genuinely corroborated edge; everything else stays the single-source
    # floor, never a constant). Guarded on ``claim_lineage`` — a pre-P35.25
    # spine degrades to [] and every edge keeps the honest floor.
    "claim_lineage": (
        "claim_lineage",
        "SELECT claim_id::text, independence_class FROM claim_lineage ORDER BY claim_id",
    ),
    # P35.29 (K2 §3 / A-10, R11-K13-GX-01): the shared ``sig.entity-label/1``
    # registry inputs. Three seams, each degrading independently:
    #   * ``label_entities`` — every entity + type + subject key + org columns
    #     (never gated: the registry itself renders the eligible/typed-review
    #     state per row; a spine with entities emits rows for all of them).
    #   * ``label_entity_dispositions`` — the CURRENT effective entity
    #     disposition per target (``publication_disposition`` is post-P32.5 —
    #     absent → honest "no dispositions", never a missing entity list).
    #   * ``label_facts`` — the publishable label-input claims (first value per
    #     subject+predicate under the same {PUB_CLAIM_GATE}/effective-rights
    #     semantics as claim_weights) + the rights slot each rides, so the
    #     emitted row files under the compartment its input claims license to.
    "label_entities": (
        "entity",
        "SELECT e.entity_id::text, e.entity_type,"
        "       (SELECT ei.value FROM entity_identifier ei"
        "         WHERE ei.entity_id = e.entity_id"
        "           AND ei.scheme = 'sig.connector.subject'"
        "         ORDER BY ei.value LIMIT 1) AS subject_key,"
        "       e.merged_into::text,"
        "       o.cached_canonical_name, o.publication_review_required, o.status"
        "  FROM entity e LEFT JOIN organization o ON o.entity_id = e.entity_id"
        " ORDER BY e.entity_id",
    ),
    "label_entity_dispositions": (
        "publication_disposition",
        "SELECT DISTINCT ON (d.target_id) d.target_id, d.disposition::text"
        "  FROM publication_disposition d"
        " WHERE d.target_kind = 'entity' AND d.decided_at <= clock_timestamp()"
        " ORDER BY d.target_id, d.decided_at DESC, d.disposition_seq DESC",
    ),
    "label_facts": (
        "claim",
        "{EFFECTIVE}SELECT DISTINCT ON (c.subject_id, c.predicate_id)"
        "       c.subject_id::text, c.predicate_id,"
        "       COALESCE(c.value_text, c.raw_value::text),"
        "       cs.source_id, rr.spdx_expression, rr.attribution_text,"
        "       rr.redistributable, rr.derivative_permitted, rr.terms_url,"
        "       rr.rights_id"
        "  FROM claim c"
        "  LEFT JOIN claim_source cs ON cs.claim_id = c.claim_id"
        "  LEFT JOIN latest_decision ld"
        "         ON ld.source_id = cs.source_id AND ld.prior_rights_id = c.rights_id"
        "  JOIN rights_record rr ON rr.rights_id = COALESCE(ld.rights_id, c.rights_id)"
        " WHERE c.predicate_id IN (" + ",".join(f"'{p}'" for p in _LABEL_FACT_PREDICATES) + ")"
        "   AND c.sensitivity_tier = 0"
        "   AND upper_inf(c.sys_period)"
        "   AND {PUB_CLAIM_GATE}"
        " ORDER BY c.subject_id, c.predicate_id, c.observed_at DESC, c.claim_id",
    ),
    # P36.30 (K2 GX-04 / D-K2-5, R11-K13-GX-04): the surveillance-relevance
    # inputs for procurement notices — EVERY current publishable
    # ``matched_keyword`` / product-classification claim value on the
    # notice subject families. The rule needs the full value list (the
    # label path's first-value-per-predicate read cannot carry it); the
    # normalized ``value_text`` keeps the emitted ids in SIG's own
    # reviewed-vocabulary space (term ids and classification codes, never
    # verbatim source text).
    "notice_relevance_facts": (
        "claim",
        "{EFFECTIVE}SELECT c.subject_id::text, c.predicate_id,"
        "       COALESCE(c.value_text, c.raw_value::text), cs.source_id"
        "  FROM claim c"
        "  LEFT JOIN claim_source cs ON cs.claim_id = c.claim_id"
        "  LEFT JOIN latest_decision ld"
        "         ON ld.source_id = cs.source_id AND ld.prior_rights_id = c.rights_id"
        "  JOIN rights_record rr ON rr.rights_id = COALESCE(ld.rights_id, c.rights_id)"
        " WHERE c.predicate_id IN ("
        + ",".join(f"'{p}'" for p in _NOTICE_RELEVANCE_PREDICATES)
        + ")"
        "   AND c.sensitivity_tier = 0"
        "   AND upper_inf(c.sys_period)"
        "   AND {PUB_CLAIM_GATE}"
        "   AND EXISTS (SELECT 1 FROM entity_identifier ei"
        "               WHERE ei.entity_id = c.subject_id"
        "                 AND ei.scheme = 'sig.connector.subject'"
        "                 AND (ei.value LIKE 'procurement\\_notice:%' ESCAPE '\\'"
        "                      OR ei.value LIKE 'notice:%'"
        # P37.24 (GX-08a): the contract/award/grant families' fields too —
        # the supply overview gates them through the ONE same rule.
        "                      OR ei.value LIKE 'contract:%' OR ei.value LIKE 'award:%'"
        "                      OR ei.value LIKE 'grant:%'))"
        " ORDER BY c.subject_id, c.predicate_id, c.claim_id",
    ),
    # P36.41 (K2 §6.2 / A-10, R11-K13-GX-05a, ``sig.entity-page/1``): the
    # publishable claims the entity-page twins build from — every claim whose
    # subject OR object is a contract-A page-kind entity (organisations,
    # agencies, portals — the SQL-side superset of ``exports.entity_page``'s
    # PAGE_KINDS; the label registry's own kind resolution is the emitted
    # truth, so an over-inclusion here is read, never emitted). Entity-ref
    # claims ride BOTH directions: the page entity's outbound relationships
    # and the inbound rows where a record names it (``buyer``,
    # ``camera_operator`` …). The rights slot each claim rides lets the
    # twin file under the compartment its content licenses to (ADR-106).
    "entity_page_claims": (
        "claim",
        "{EFFECTIVE}SELECT c.subject_id::text, c.predicate_id,"
        "       COALESCE(c.value_text, c.raw_value::text), c.claim_id::text,"
        "       c.object_entity::text, c.observed_at,"
        "       cs.source_id, rr.spdx_expression, rr.attribution_text,"
        "       rr.redistributable, rr.derivative_permitted, rr.terms_url,"
        "       rr.rights_id"
        "  FROM claim c"
        "  LEFT JOIN claim_source cs ON cs.claim_id = c.claim_id"
        "  LEFT JOIN latest_decision ld"
        "         ON ld.source_id = cs.source_id AND ld.prior_rights_id = c.rights_id"
        "  JOIN rights_record rr ON rr.rights_id = COALESCE(ld.rights_id, c.rights_id)"
        " WHERE c.sensitivity_tier = 0"
        "   AND upper_inf(c.sys_period)"
        "   AND {PUB_CLAIM_GATE}"
        "   AND (c.subject_id IN (" + _PAGE_ENTITY_SQL + ")"
        "        OR c.object_entity IN (" + _PAGE_ENTITY_SQL + "))"
        " ORDER BY c.subject_id, c.predicate_id, c.claim_id",
    ),
    # P37.9 (R11-DATA-05, §29.4 SIG-RECON-039/040): the publishable lifecycle
    # transition claims the dossier ``timeline`` section resolves through
    # ``reconcile.lifecycle`` — ``deployment_lifecycle_transition`` rows are the
    # §23.7 event log (preferred over the inferred ``lifecycle_transition``
    # rows). The transition blob rides ``value_json``; the EDTF fallbacks ride
    # the claim's own observed/valid EDTF columns so an EDTF-dated transition
    # never needs the blob's ``date`` slot twice. Same claim gate + tier as
    # every other claim read; a pre-P37.9 spine degrades to [] and the
    # timeline section is empty — honest absence, never a fabricated event.
    "lifecycle_claims": (
        "claim",
        "SELECT c.subject_id::text, c.predicate_id, c.value_json::text, c.claim_id::text,"
        "       c.observed_edtf, c.valid_edtf"
        "  FROM claim c"
        " WHERE c.predicate_id IN ('lifecycle_transition', 'deployment_lifecycle_transition')"
        "   AND c.sensitivity_tier = 0"
        "   AND upper_inf(c.sys_period)"
        "   AND {PUB_CLAIM_GATE}"
        " ORDER BY c.subject_id, c.predicate_id, c.claim_id",
    ),
    # P35.33 (J3 §3.1–3.3 + K9 C-4…C-7 + K10 C-13): the transparency
    # run/capture views, the per-source rights fields the interim lane
    # reads, and the predicate-registry volatility basis — every row
    # explicit-column, sig_export-facing, scrubbed again at emission.
    **_TRANSPARENCY_QUERIES,
    # P35.43 (K7 WX-01 / F-481, SIG-WATCH-D01): the watch producer's reads —
    # the publishable claims on the five §5.2 subject families + the read-only
    # sizing count, defined in ``exports/watch.py`` beside the derivation.
    **WATCH_QUERIES,
    # P35.44 (R11-K13-DSRC-01 / K5 §3.1): the dossier-contribution read — the
    # publishable-gated sighting aggregate over ``v_claim_sightings``, defined
    # in ``exports/dossier_sources.py`` beside the accumulation that reads it.
    **dossier_sources.DOSSIER_SOURCES_QUERIES,
}


#: EXPORT_QUERIES keys whose rows are ordered client-side instead of by SQL
#: ``ORDER BY`` — the national-scale binding reads, whose server-side sort
#: spills past sig-pg's temp_file_limit (D-P37.68d-3). The order is
#: (claim_id, capture_id, …) as before: canonical UUID text sorts as the UUID
#: bytes do; the remaining columns break ties deterministically.
_CLIENT_SORTED: frozenset[str] = frozenset({"claim_binding_detail", "claim_view_bindings"})

#: SQLSTATEs meaning "this spine predates the read" — undefined table, column
#: or function. Only these degrade a read to honest absence.
_SCHEMA_ABSENCE_SQLSTATES: frozenset[str] = frozenset({"42P01", "42703", "42883"})


def _is_schema_absence(exc: BaseException) -> bool:
    return getattr(exc, "sqlstate", None) in _SCHEMA_ABSENCE_SQLSTATES


def _client_sort_key(row: Sequence[Any]) -> tuple[tuple[bool, str], ...]:
    return tuple((v is not None, "" if v is None else str(v)) for v in row)


def fetch_export_raw(cur: Any, *, belief: datetime | None = None) -> dict[str, Any]:
    """Fetch every supplementary export query inside the caller's transaction.

    Read-only and snapshot-consistent: the caller runs this inside the SAME
    ``REPEATABLE READ READ ONLY`` snapshot as shaping, so every emitted artifact
    describes one spine state. Each query is guarded by ``to_regclass`` — a spine
    missing a table yields an empty result (honest absence), never an error.

    ``belief`` pins the belief-partitioned reads (P32.4 / ADR-123): ``claim``
    rows are filtered by ``sys_period @> belief`` *and* the shared
    ``claim_source`` CTE's evidence bindings by ``bound_at <= belief`` — the
    same frozen view every other consumer sees; non-partitioned reference
    tables are unchanged. The belief expressions are module constants, never
    caller SQL.
    """
    belief_filter = (
        "upper_inf(c.sys_period)" if belief is None else "c.sys_period @> %s::timestamptz"
    )
    occ_bound = BELIEF_PARAM if belief is not None else BELIEF_NOW
    effective = _LATEST_DECISION_CTE + claim_source_cte(occ_bound)
    # P32.5/ADR-124: the shared eligibility gates — real fragments when the
    # registry exists, ``true`` on a pre-P32.5 spine (no dispositions can be
    # recorded there). The entity gate also needs ``organization``.
    has_registry = _table_present(cur, "publication_disposition")
    has_orgs = _table_present(cur, "organization")
    entity_gate = entity_eligible_sql("ei.entity_id") if (has_registry and has_orgs) else "true"
    claim_gate = claim_eligible_sql("c") if has_registry else "true"
    # The same selector against the superseded side of a correction (`oc` —
    # never aliased `o`, which collides with the `organization o` subquery the
    # entity gate expands inline).
    old_claim_gate = claim_eligible_sql("oc") if has_registry else "true"
    task_gate = entity_eligible_sql("rt.subject_id") if (has_registry and has_orgs) else "true"
    # P32.13: the artifact twin of the same rule — one selector, never a
    # second eligibility definition.
    artifact_gate = artifact_eligible_sql("ea.artifact_id") if has_registry else "true"
    # P34.49/ADR-185: the capture-seal twin — ``capture_currently_sealed`` is
    # the SQL helper the seal_register change installs; a pre-seal spine
    # answers ``true`` (honest absence).
    seal_gate = (
        "NOT capture_currently_sealed(ce.capture_id)"
        if _table_present(cur, "capture_seal")
        else "true"
    )
    raw: dict[str, Any] = {}
    for key, (guard, sql) in EXPORT_QUERIES.items():
        cur.execute("SELECT to_regclass(%s) IS NOT NULL", (guard,))
        row = cur.fetchone()
        if not (row and row[0]):
            raw[key] = []
            continue
        try:
            final = (
                sql.replace("{EFFECTIVE}", effective)
                .replace("{PUB_ENTITY_GATE}", entity_gate)
                .replace("{PUB_CLAIM_GATE}", claim_gate)
                .replace("{OLD_CLAIM_GATE}", old_claim_gate)
                .replace("{PUB_TASK_GATE}", task_gate)
                .replace("{PUB_ARTIFACT_GATE}", artifact_gate)
                .replace("{CAPTURE_SEAL_GATE}", seal_gate)
                # P35.44: the sighting-link bound — same belief bound the
                # claim_source CTE applies to eligible occurrences.
                .replace("{SIGHTING_BOUND}", occ_bound)
                .replace("upper_inf(c.sys_period)", belief_filter)
            )
            cur.execute(final, tuple([belief] * final.count("%s")) or None)
            rows = cur.fetchall()
            if key in _CLIENT_SORTED:
                rows = sorted(rows, key=_client_sort_key)
            raw[key] = rows
        except Exception as exc:
            # Only a schema-shape mismatch (missing table/column/function) is
            # honest absence. Any other failure — a temp_file_limit overrun, a
            # cancel, an OOM — fails the build: an empty read here would ship
            # a release silently missing that surface (D-P37.68d-3).
            if not _is_schema_absence(exc):
                raise
            raw[key] = []
    # P34.49/ADR-185: fail-closed post-check on the emitted bindings — no
    # binding may name a capture under a CURRENT seal (the {CAPTURE_SEAL_GATE}
    # query fragment is the consult; this defensive filter is the assert, and
    # the dropped count is a counts-only record, never material).
    if _table_present(cur, "capture_seal"):
        cur.execute(
            "SELECT DISTINCT s.capture_id::text FROM capture_seal s"
            "  WHERE s.action = 'seal' AND NOT EXISTS ("
            "    SELECT 1 FROM capture_seal u"
            "     WHERE u.capture_id = s.capture_id AND u.action = 'unseal'"
            "       AND (u.recorded_at, u.seal_seq) > (s.recorded_at, s.seal_seq))"
        )
        sealed_ids = {str(r[0]) for r in cur.fetchall()}
        bindings = raw.get("evidence_bindings") or []
        kept = [r for r in bindings if str(r[1]) not in sealed_ids]
        # ``dropped`` is the post-check's own catch (0 while the query gate
        # holds — nonzero means the consult failed and the assert fired);
        # ``suppressed`` is the counts-only record of how many claim→capture
        # bindings the seal removes from the publishable tier. Both are
        # row-shaped like every other ``raw`` value (single-column counts).
        raw["sealed_bindings_dropped"] = [(len(bindings) - len(kept),)]
        raw["evidence_bindings"] = kept
        # P35.36: the statements detail read carries the same capture key in
        # position 1 — a sealed capture loses its binding row here too (the
        # same fail-closed assert, same rule).
        detail = raw.get("claim_binding_detail") or []
        raw["claim_binding_detail"] = [r for r in detail if str(r[1]) not in sealed_ids]
        # P37.37: the claim-view read carries the same capture key in position
        # 1 — a sealed capture loses its claim-view binding row here too (the
        # same fail-closed assert, same rule).
        cvb = raw.get("claim_view_bindings") or []
        raw["claim_view_bindings"] = [r for r in cvb if str(r[1]) not in sealed_ids]
        raw["sealed_bindings_suppressed"] = [(0,)]
        if _table_present(cur, "claim_evidence"):
            try:
                cur.execute(
                    "SELECT count(*) FROM claim_evidence WHERE capture_currently_sealed(capture_id)"
                )
                row = cur.fetchone()
                raw["sealed_bindings_suppressed"] = [(int(row[0]) if row else 0,)]
            except Exception as exc:
                if not _is_schema_absence(exc):
                    raise
                raw["sealed_bindings_suppressed"] = [(0,)]
    else:
        raw["sealed_bindings_dropped"] = [(0,)]
        raw["sealed_bindings_suppressed"] = [(0,)]
    # P34.18 / ADR-178 (S0 RI-01): the keyed-digest alias projection — every
    # retired identifier token in a supplementary row (source ids, evidence
    # titles/locators, subject refs, attribution strings) resolves or redacts
    # to its neutral public form here, once, before any surface builder sees
    # it. Nothing publicly renderable may repeat a handle (TS-04).
    return {k: resolve_public_text(v) for k, v in raw.items()}


def _table_present(cur: Any, table: str) -> bool:
    cur.execute("SELECT to_regclass(%s) IS NOT NULL", (table,))
    row = cur.fetchone()
    return bool(row and row[0])


# --------------------------------------------------------------------------- #
# The materialized graph (P28.1-P28.4, ADR-101) — read inside the SAME         #
# snapshot, degrading HONESTLY to [] when the tables are empty/absent.         #
# --------------------------------------------------------------------------- #

#: The materialized-graph seams the P28.5 surface reads, keyed by the table whose
#: ``input_digest`` column the materializer added. Each read is guarded by that
#: column's existence (a pre-P28 spine lacks it) and wrapped so a schema mismatch
#: is honest absence (``[]``) — never a crash, never a fabricated row (ADR-101).
_MATERIALIZED_SEAMS: tuple[tuple[str, str, Any], ...] = (
    ("materialized_resolutions", "resolution", read_materialized_resolutions),
    # P30.2b (ADR-105) — the latest completed camera-site ER run: the auto-written same-device
    # edges the resolved-site metric clusters (N of M), never a §28 value decision.
    ("materialized_site_runs", "camera_site_match", read_resolved_site_runs),
    ("materialized_edges", "relationship", read_materialized_edges),
    ("materialized_contradictions", "contradiction", read_materialized_contradictions),
    ("materialized_coverage", "coverage_record", read_materialized_coverage),
    # P28.6 — the L4 accountability links (in the inference.derived_fact table); the
    # read seam filters to accountability_link:* rows so only governance-chain links load.
    (
        "materialized_accountability_links",
        "derived_fact",
        read_materialized_accountability_links,
    ),
)


#: Raw keys the web-surface builders read for which NO spine query produces a
#: result — declared, never silently absent. P34.20 (K7 NEW-1 /
#: SIG-EVUI-D08): the static producer check
#: (``tests/unit/test_p34_20_producer_check.py``) fails any ``raw`` read whose
#: key is neither produced (``EXPORT_QUERIES`` ∪ ``shaping.QUERIES`` ∪
#: ``_MATERIALIZED_SEAMS``) nor declared here with its cause class, so a
#: surface can never silently render from a key a query was expected to fill —
#: the empty state then names a REAL cause ("no producer"), never a vague
#: "research gap".
DECLARED_UNPRODUCED_READ_KEYS: dict[str, str] = {
    # P35.43 (K7 WX-01 / F-481): ``contract_watch`` is produced — ``watch_claims``
    # + ``watch_subject_counts`` in WATCH_QUERIES fill the §5.2 derivation; the
    # old raw key is retired, not re-read.
    # §7 leverage (P34.34a): the changeset feed is not a spine query — the
    # recorded OSM replay XML is bound to the export by the operator/CLI
    # (HG-08: never a live poll). Unbound → the zeroed ledger, the honest
    # "measured nothing yet", not a missing artifact.
    "osm_changeset_feeds": "operator_bound_replay",
    # P37.36 (TX-12 / SIG-TRANSP-020): ``raw_hrefs`` is the raw-archive's
    # served digest → distribution-host URL map — produced by the archive
    # builder (`exports.raw_archive.served_href_map`), never a spine query;
    # absent → hrefs stay None (a label never implies a route).
    "raw_hrefs": "raw_archive_index",
    # P37.37 (EV-03 / SIG-EVUI-004): ``capture_texts`` is the stored-text map
    # the claim viewer's ``text_span`` pane reads (``content_digest → text``)
    # — produced by a capture-text extraction lane outside the spine queries,
    # never a fabricated document; absent → the pane falls to the lane's
    # download/locator form (a pane never implies bytes the release does
    # not carry).
    "capture_texts": "capture_text_lane",
}


def _has_materialize_column(cur: Any, table: str) -> bool:
    """True iff ``table`` exists AND carries the materializer's ``input_digest`` column.

    A cheap, non-erroring probe (``information_schema`` returns 0 rows for a missing
    table/column) so it never poisons the caller's open read-only snapshot — the guard
    that lets a pre-P28 spine degrade to honest absence rather than aborting the read.
    """
    cur.execute(
        "SELECT EXISTS(SELECT 1 FROM information_schema.columns "
        "WHERE table_name = %s AND column_name = 'input_digest')",
        (table,),
    )
    row = cur.fetchone()
    return bool(row and row[0])


def fetch_materialized_graph(cur: Any) -> dict[str, list[dict[str, Any]]]:
    """Read the four materialized-graph tables inside the caller's read-only snapshot.

    Consumes the P28.1-P28.4 read seams (``reconcile.materialize`` /
    ``inference.materialize`` — SIG-ENG-035, never re-implemented). Runs on the caller's OWN
    cursor (the same open ``REPEATABLE READ READ ONLY`` snapshot the shaping reads use — a
    psycopg ``cursor.execute(...)`` returns the cursor, so the seams' ``conn.execute(...).
    fetchall()`` shape is satisfied). Every read is guarded by the materializer's
    ``input_digest`` column and wrapped in ``try`` so a spine whose materialized tables are
    empty or pre-P28 yields ``[]`` — the honest degraded state the hosted spine is in until the
    deferred hosted materialization runs (D-R6.5-SURFACE), never a crash and never a fabricated
    resolved-site count.
    """
    out: dict[str, list[dict[str, Any]]] = {key: [] for key, _table, _seam in _MATERIALIZED_SEAMS}
    for key, table, seam in _MATERIALIZED_SEAMS:
        if not _has_materialize_column(cur, table):
            continue
        try:
            out[key] = list(seam(cur))
        except Exception:  # noqa: BLE001 - a schema mismatch is honest absence, not a crash
            out[key] = []
    # P32.5/ADR-124 (SIG-TRUST-006): a withheld entity or claim must not leak
    # through materialized TOPOLOGY either — edges, accountability links,
    # contradictions and resolutions citing a currently-withheld target are
    # dropped whole under the same selector (current dispositions, not the
    # materialization-time set). The rows stay materialized on the spine; the
    # public export never names them.
    return _eligibility_filter_materialized(cur, out)


def _eligibility_filter_materialized(
    cur: Any, out: dict[str, list[dict[str, Any]]]
) -> dict[str, list[dict[str, Any]]]:
    """Drop materialized rows that would expose a currently-withheld entity or
    claim — batch-evaluated through the shared selector (current access policy)."""
    if not _table_present(cur, "publication_disposition"):
        return out
    entity_ids: set[str] = set()
    claim_ids: set[str] = set()
    for e in out.get("materialized_edges", []):
        entity_ids.update((str(e["from_entity"]), str(e["to_entity"])))
        if e.get("evidence_claim"):
            claim_ids.add(str(e["evidence_claim"]))
    for link in out.get("materialized_accountability_links", []):
        for k in ("deployment_id", "object_id", "via_org", "via_contract"):
            if link.get(k):
                entity_ids.add(str(link[k]))
        claim_ids.update(map(str, link.get("establishing_claims") or ()))
        claim_ids.update(map(str, link.get("input_claim_ids") or ()))
    for c in out.get("materialized_contradictions", []):
        entity_ids.add(str(c["subject_id"]))
        claim_ids.update(map(str, c.get("claim_ids") or ()))
    for r in out.get("materialized_resolutions", []):
        entity_ids.add(str(r["subject_id"]))
        if r.get("winning_claim"):
            claim_ids.add(str(r["winning_claim"]))
    for cov in out.get("materialized_coverage", []):
        if cov.get("subject_id"):
            entity_ids.add(str(cov["subject_id"]))
    ok_entities = eligible_entity_ids(cur, sorted(entity_ids))
    ok_claims = eligible_claim_ids(cur, sorted(claim_ids))

    def _ent_ok(v: Any) -> bool:
        # Only entity-shaped (uuid) references are entity-gated — a coverage
        # metric's jurisdiction/candidate subject string is not an entity leak.
        s = str(v).strip().lower()
        if len(s) == 36 and s.count("-") == 4:
            return s in ok_entities
        return True

    def _all_ok(ids: Any) -> bool:
        return all(str(i) in ok_claims for i in (ids or ()))

    out["materialized_edges"] = [
        e
        for e in out.get("materialized_edges", [])
        if _ent_ok(e["from_entity"])
        and _ent_ok(e["to_entity"])
        and _all_ok([e.get("evidence_claim")])
    ]
    out["materialized_accountability_links"] = [
        link
        for link in out.get("materialized_accountability_links", [])
        if all(
            _ent_ok(link[k])
            for k in ("deployment_id", "object_id", "via_org", "via_contract")
            if link.get(k)
        )
        and _all_ok(link.get("establishing_claims"))
        and _all_ok(link.get("input_claim_ids"))
    ]
    out["materialized_contradictions"] = [
        c
        for c in out.get("materialized_contradictions", [])
        if _ent_ok(c["subject_id"]) and _all_ok(c.get("claim_ids"))
    ]
    out["materialized_resolutions"] = [
        r
        for r in out.get("materialized_resolutions", [])
        if _ent_ok(r["subject_id"]) and _all_ok([r.get("winning_claim")])
    ]
    out["materialized_coverage"] = [
        cov
        for cov in out.get("materialized_coverage", [])
        if not cov.get("subject_id") or _ent_ok(cov["subject_id"])
    ]
    return out


# --------------------------------------------------------------------------- #
# The built export                                                            #
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class SpineExport:
    """A built national export: the licence-compartmented bundle plus web bytes.

    ``bundle`` is the §38 licence-computed release (compartmented data tables,
    Frictionless package, per-artifact manifest). ``web_artifacts`` are the ten
    P27.1-contract JSONs (+ per-compartment PMTiles) the static site consumes.
    ``provenance`` is the PROV-O lineage (§21.6). ``exclusions`` is the loud
    refused-record report. ``manifest`` EXTENDS the bundle manifest with the web
    artifacts + provenance + exclusions, each with its checksum/compartment/licence.
    """

    bundle: Bundle
    web_artifacts: dict[str, bytes]
    provenance: bytes
    exclusions: dict[str, Any]
    manifest: Manifest
    tile_renderers: dict[str, str] = field(default_factory=dict)
    #: P35.39: the release-scope metadata artifacts (``datapackage.json``,
    #: ``dictionary.json``, ``catalog.jsonld``, ``provenance.jsonld``,
    #: ``schemas/*.tableschema.json``) regenerated over the extended artifact
    #: set — they supersede the bundle-scope copies the bundle wrote.
    metadata_artifacts: dict[str, bytes] = field(default_factory=dict)
    #: P36.54 (VIZ-01a, SIG-UI-134/DV12): the **restricted** build inputs —
    #: ``inputs/dossier-visuals/<slug>.json`` geometry docs the Astro build
    #: consumes and the publish path never serves. Written to disk for the
    #: downstream build, never manifest-listed (K6 §9.1/DV12: the release
    #: manifest carries no ``dossier_visuals`` path).
    restricted_artifacts: dict[str, bytes] = field(default_factory=dict)
    #: D-P37.68d-3: built by ``--diagnostic-collect-errors`` — the
    #: ``DIAGNOSTIC`` marker is written FIRST so even a partial tree is
    #: refused by every release/cut/publish path.
    diagnostic: bool = False

    def write_to(self, out_dir: Path | str, *, signing_secret_b64: str | None = None) -> Path:
        """Materialise the whole export under ``out_dir`` (deterministic bytes)."""
        root = Path(out_dir)
        if self.diagnostic:
            from .diagnostic import write_marker

            write_marker(root)
        # 1) the compartmented bundle data tables + descriptors.
        for path, data in self.bundle.artifact_bytes.items():
            target = root / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        # 2) the web-consumption JSONs (+ tiles) and the PROV-O lineage.
        for path, data in self.web_artifacts.items():
            target = root / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        # 2b) the restricted build inputs (P36.54) — on disk for the Astro
        #     build only; deliberately absent from the manifest below.
        for path, data in self.restricted_artifacts.items():
            target = root / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        (root / "provenance.ttl").write_bytes(self.provenance)
        (root / "exclusions.json").write_bytes(
            canonical_json(self.exclusions),
        )
        # 3) the P35.39 metadata regenerated over the extended artifact set —
        #    written AFTER the bundle bytes so the release-scope documents win.
        for path, data in self.metadata_artifacts.items():
            target = root / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        # 4) the EXTENDED manifest (bundle + web + provenance + exclusions + metadata).
        (root / "manifest.json").write_bytes(self.manifest.to_bytes())
        # 4b) P37.4a (SIG-SEC-006, R11-OPS-08): the deterministic CycloneDX SBOM
        #     rendered from the committed pylock.toml — emitted BEFORE the
        #     integrity files so SHA256SUMS covers it (``sbom.cdx.json`` is a
        #     declared sidecar member of the sums, like manifest.json — see
        #     downloads.SIDECAR_SUMS_MEMBERS).
        from . import downloads as _dl
        from . import sbom as _sbom

        _sbom.emit_sbom(root, signing_secret_b64=signing_secret_b64)
        # 5) P36.50 (SIG-TRANSP-018, D-J3-8 = a): SHA256SUMS over every
        #    manifest-listed member + manifest.json; the pipeline minisign
        #    signature + public key land beside it when the OP-20 key is
        #    provisioned (``signing_secret_b64`` — never a repo file).
        _dl.write_integrity_files(root, signing_secret_b64=signing_secret_b64)
        return root

    def write_signed_to(self, out_dir: Path | str, signing_secret_b64: str) -> Path:
        """Convenience wrapper kept for the pipeline call site."""
        return self.write_to(out_dir, signing_secret_b64=signing_secret_b64)

    def summary(self) -> dict[str, Any]:
        """A deterministic build summary for the CLI (no timestamps of its own)."""
        return {
            "release_id": self.bundle.build_spec.release_id(),
            "concept_id": self.bundle.build_spec.concept_id(),
            "artifact_count": len(self.manifest.artifacts),
            "licenses": sorted(self.manifest.licenses()),
            "compartments": sorted({a.compartment for a in self.manifest.artifacts}),
            "web_artifacts": sorted(self.web_artifacts),
            "tiles": dict(sorted(self.tile_renderers.items())),
            "excluded_slices": self.exclusions["totals"]["refused_slices"],
            "excluded_rows": self.exclusions["totals"]["refused_rows"],
        }


# --------------------------------------------------------------------------- #
# Pure helpers                                                                 #
# --------------------------------------------------------------------------- #


def _record_from_site_rights(r: Mapping[str, Any], *, retrieval: date) -> RightsRecord:
    """A :class:`RightsRecord` from one of a site's effective-rights dicts."""
    return RightsRecord(
        source_id=str(r["source_id"]),
        spdx=str(r["spdx"]),
        attribution=str(r.get("attribution", "")),
        redistributable=str(r.get("redistributable")) == "yes",
        derivative_permitted=str(r.get("derivative_permitted")) == "yes",
        terms_url=str(r.get("terms_url", "")),
        retrieval_date=retrieval,
    )


def _sig_record(retrieval: date) -> RightsRecord:
    """The SIG-original CC-BY-4.0 record governing the derived framing tables."""
    return RightsRecord(
        source_id=_SIG_SOURCE_ID,
        spdx=_SIG_SPDX,
        attribution=_SIG_ATTRIBUTION,
        redistributable=True,
        derivative_permitted=True,
        terms_url=_SIG_TERMS_URL,
        retrieval_date=retrieval,
    )


def _site_row_data(
    site: ShapedSite,
    rights: Mapping[str, Any],
    *,
    placement: _placement.PlacementResult | None = None,
    labels: Mapping[str, EntityLabel] | None = None,
    map_fields: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """The per-(site, source, rights) export row — geometry + provenance keys.

    P35.19 / JUR-02b (K4 §5.3): when a ``placement@1`` run is bound, the row
    gains the seven additive placement columns and — when the run withheld
    the point (suspect swap/flip, rejected null-island/invalid, or a guarded
    agency-centroid precision) — emits ``geometry: null`` so no downstream
    surface ever re-draws a point the ruleset refused to stand behind (the
    raw observed pair stays on the claim rows — nothing is erased). The
    legacy ``jurisdiction`` column is unchanged (the declared bucket,
    back-compat). With no placement run the row is byte-identical to today.
    """
    geometry: dict[str, Any] | None = None
    if (
        site.latitude is not None
        and site.longitude is not None
        and not (placement is not None and placement.point_withheld)
    ):
        geometry = {"type": "Point", "coordinates": [site.longitude, site.latitude]}
    # P35.29 (K2 §3/L-1): the public label is the shared registry's derivation
    # — never the per-slice envelope and never the entity id (L-2).
    lbl = (labels or {}).get(site.entity_id)
    row = {
        "entity_id": site.entity_id,
        "entity_type": site.entity_type,
        "label": (lbl.label if lbl is not None and lbl.label else site.label),
        "label_basis": (lbl.label_basis if lbl is not None and lbl.label_basis else None),
        # P35.15a / PKG-07: the declared SKOS technology slug (null when
        # unreported/conflicted — the status keeps the honest reason).
        "technology": site.technology,
        "technology_status": site.technology_status,
        "jurisdiction": site.jurisdiction,
        "tier": site.sensitivity_tier,
        "precision": site.precision,
        "point_status": site.point_status,
        "n_observation_claims": site.n_observation_claims,
        "n_sources": site.n_sources,
        "source_id": str(rights["source_id"]),
        "rights_id": str(rights["rights_id"]),
        "spdx": str(rights["spdx"]),
        "claim_ids": list(site.claim_ids),
        "geometry": geometry,
    }
    if placement is not None:
        row.update(placement.sites_columns())
    if map_fields:
        # P37.17 (MAP-01b, ADR-241): the additive ``sig.map-tiles/2`` facet
        # columns — first/last seen (``f``/``l``), operator (``op``/``oe``),
        # vendor (``vd`` slot key) and the source-declared uncertainty radius
        # (``pm``). All nullable; the tile emit drops the honest nulls.
        row.update(map_fields)
    return row


def _sites_specs() -> tuple[Any, ...]:
    """The ``sites`` table's own columns — the registry spec for the writer above.

    P35.39 (SIG-TRANSP-016 / J3 §6.5): the placement columns ride
    ``placement.PLACEMENT_COLUMN_SPECS`` (declared beside *that* writer) and the
    ``_rights``/``rights_*`` block rides ``compartments.RIGHTS_BLOCK_SPECS``.
    """
    from .column_registry import ColumnSpec as _CS

    return (
        _CS("entity_id", "the subject entity id", nullable=False),
        _CS("entity_type", "the subject's entity type", nullable=False),
        _CS(
            "label",
            "the shared entity-label registry's derivation (never the raw id)",
        ),
        _CS(
            "label_basis",
            "why the label holds — the closed ``policy.labels.LABEL_BASES`` vocabulary (L-3)",
            enum_source="export:policy.labels.LABEL_BASES",
            declared_values=tuple(LABEL_BASES),
        ),
        _CS(
            "technology",
            "the subject's declared SKOS technology slug (None when unreported or conflicted)",
            enum_source="linkml:skos:technology",
        ),
        _CS(
            "technology_status",
            "the technology envelope's status — ``resolved``/``conflicted``/"
            "``unreported`` (the honest gap is named, never guessed)",
            enum_source="export:shaping.ENVELOPE",
            declared_values=(
                ENVELOPE_RESOLVED,
                ENVELOPE_CONFLICTED,
                ENVELOPE_UNREPORTED,
            ),
        ),
        _CS(
            "jurisdiction",
            "the declared jurisdiction bucket (legacy column — the placement "
            "columns carry the checked chain)",
        ),
        _CS(
            "tier",
            "the subject's sensitivity tier (the published point is tier-reduced)",
            dtype="integer",
            nullable=False,
        ),
        _CS(
            "precision",
            "the declared geometry precision of the emitted point",
            enum_source="linkml:enum:GeometryPrecision",
        ),
        _CS(
            "point_status",
            "how the coordinate envelope resolved: ``resolved``/``conflicted``/"
            "``unreported`` — a conflicted site emits a null geometry, never a "
            "picked point",
            nullable=False,
            enum_source="export:shaping.PointStatus",
            declared_values=(ENVELOPE_RESOLVED, ENVELOPE_CONFLICTED, ENVELOPE_UNREPORTED),
        ),
        _CS(
            "n_observation_claims",
            "the site slice's observation-claim count",
            dtype="integer",
            nullable=False,
            unit="count",
        ),
        _CS(
            "n_sources",
            "the number of sources the slice's claims draw on — "
            "corroboration-visibility, not a merged record (SIG-RECON-058)",
            dtype="integer",
            nullable=False,
            unit="count",
        ),
        _CS(
            "source_id",
            "the registry source this slice's claims came from (the "
            "``source@rights_id`` slice key for multi-rights sources)",
            nullable=False,
        ),
        _CS(
            "rights_id",
            "the rights record id governing this slice (SIG-LIC-004a)",
            nullable=False,
        ),
        _CS("spdx", "the slice's effective SPDX licence id", nullable=False),
        _CS(
            "claim_ids",
            "the backing claim anchors (provenance, never raw literals)",
            dtype="array",
            nullable=False,
        ),
        _CS(
            "geometry",
            "the tier-reduced Point geometry the placement ruleset stands "
            "behind — ``null`` when the point was withheld (R1/R3/R5) or the "
            "envelope conflicted; a columnar serialisation carries it as "
            "GeoJSON JSON",
            dtype="object",
        ),
        # --- P35.47 (SIG-CONF-005 / GQ-10): the dedup publication fields ----
        # One row per post-collapse record: the shared site id, the collapsed
        # copies nested under ``copies[]`` (C0/C1/C2 basis, never an excess
        # row per copy), the inferential links listed under
        # ``possible_duplicates[]`` (not merged — the reason says so), the
        # same-layer co-located records classed ``multi_view`` (never
        # duplicates), and the site's declared independence-class count.
        # Every field emits its ``not_recorded``/``not_evaluable`` object
        # rather than omit when the run is absent — a serialisation carries
        # the nested arrays as canonical JSON.
        _CS(
            "site_id",
            "the camera-site id the latest completed ER run assigned this "
            "record's cluster (the record's own id for a singleton site) — "
            '``{"not_recorded": ...}`` when no run exists',
            nullable=False,
        ),
        _CS(
            "copies",
            "the collapsed derivation copies nested on this record's row "
            "(source, upstream id, C0/C1/C2 basis — ``same_as`` for a "
            "review-decision member); ``[]`` when none are recorded",
            dtype="array",
            nullable=False,
        ),
        _CS(
            "possible_duplicates",
            "the inferential/unresolved links listed for this record — "
            "linked record, distance and reason; NOT merged (SIG-CONF-005); "
            "``[]`` when none are recorded",
            dtype="array",
            nullable=False,
        ),
        _CS(
            "multi_view",
            "same-layer co-located distinct records classed ``multi_view`` — "
            "never duplicates (GQ-10); ``[]`` when none are recorded",
            dtype="array",
            nullable=False,
        ),
        _CS(
            "n_independent_lineages",
            "the site's count of DECLARED independence classes (P-link lineage "
            "classes, L3 §4.6) — undeclared and ``unclassified`` members never "
            "count (SIG-CONF-014), so a site of undeclared copies reads 0 — an "
            'integer, or the ``{"not_evaluable": ...}`` object when the '
            "``claim_lineage`` read is absent",
            dtype="object",
            nullable=False,
            unit="count",
        ),
        _CS(
            "n_independent_lineages_display",
            "the L3 §5.2 display text for the lineage count (e.g. "
            "``Listed by 1 source.`` / ``Seen independently by N sources: …`` / "
            "``No independent lineage declared.``)",
        ),
        # P37.17 (MAP-01b, ADR-241): the additive ``sig.map-tiles/2`` facet
        # columns — merged into the row by ``_map_enrichment``; all nullable
        # (the honest absent state; the tile emit drops the nulls).
        _CS(
            "first_seen",
            "the earliest ``yyyymm`` of the record's publishable claims "
            "(claim valid time) — the map tile's ``f`` facet",
            dtype="integer",
        ),
        _CS(
            "last_seen",
            "the latest ``yyyymm`` of the record's publishable claims "
            "(claim valid time) — the map tile's ``l`` facet",
            dtype="integer",
        ),
        _CS(
            "operator_label",
            "the first publishable ``camera_operator``/``operator_stated`` "
            "label-fact value — the map tile's ``op`` facet",
        ),
        _CS(
            "operator_key",
            "the resolved operator entity's label-registry url-key "
            "(``slug--hash``) when a ``camera_operator`` claim carries a "
            "page-kind ``object_entity`` — the map tile's ``oe`` facet",
        ),
        _CS(
            "vendor_label",
            "the first publishable ``vendor``/``manufacturer`` label-fact "
            "value — the display string behind the map tile's ``vd`` slot",
        ),
        _CS(
            "vendor_key",
            "the normalized ``vendor_label`` slot key (lower-cased, "
            "whitespace-collapsed) the map dictionary binds to a ``vd`` slot",
        ),
        # The request-surface ``sites`` table may carry this — the
        # observation-level record marker (SIG-RECON-058) a hand-built
        # request emits directly.
        _CS(
            "observation_level",
            "the observation record's level marker — ``observation`` for an "
            "observation-level row (SIG-RECON-058: rows are observations, "
            "never a resolved census)",
            enum_source="export:observation_level",
            declared_values=("observation",),
        ),
    )


#: P35.39 (SIG-TRANSP-016): the ``sites`` resource's own column specs.
SITES_COLUMN_SPECS = _sites_specs()


@dataclass(frozen=True)
class _SiteSlices:
    """The licence-sliced sites: per-compartment rows, the rights index, the loud exclusions,
    and — per subject — the licences its PUBLISHED slices carry plus the subjects with any
    REFUSED slice (ADR-106: the render surfaces never carry a refused subject, and a surface
    drawing on several licences is labelled with all of them)."""

    rows_by_compartment: dict[str, list[C.ExportRow]]
    index: dict[str, RightsRecord]
    exclusions: list[dict[str, Any]]
    licences_by_subject: dict[str, set[str]]
    refused_subjects: set[str]
    #: P35.19: the ``placement@1`` results behind the emitted rows — the
    #: quality report's input. Empty when no engine was bound.
    placement_results: tuple[_placement.PlacementResult, ...] = ()
    #: P35.47 (GQ-10): the nested copy members' slice rows — one row per
    #: post-collapse record means a collapsed copy never emits its own row;
    #: the rows are kept here (never in ``exclusions`` — dedup nesting is a
    #: derivation fact, not a licence refusal) so the dossier/source
    #: accounting still counts every member record and the claim anchors
    #: behind them stay emittable.
    nested_members: tuple[tuple[str, str, dict[str, Any]], ...] = ()
    #: P35.47: the member subjects (canonical records) whose rows emitted —
    #: the GQ-10 "published site rows" the inflation measure counts.
    emitted_member_subjects: frozenset[str] = frozenset()


def _slice_sites(
    claims: Sequence[ShapingClaim],
    entity_types: Mapping[str, str],
    *,
    subject_flags: Mapping[str, bool] | None = None,
    retrieval: date,
    registry: Mapping[str, Any] | None,
    placement: _placement.PlacementEngine | None = None,
    defect_flags: Mapping[str, frozenset[str]] | None = None,
    labels: Mapping[str, EntityLabel] | None = None,
    dedup_view: dedup.DedupView | None = None,
    map_enrichment: Mapping[str, Mapping[str, Any]] | None = None,
) -> _SiteSlices:
    """Licence-slice every site per (source, rights_id) into per-compartment rows.

    Each source's sites are recomputed from *that source's own* observations
    (``shape_sites`` over the per-source claim subset — never a silent cross-source
    merge, so a per-slice envelope reflects only what that source observed). A
    refused (source, rights) slice is dropped into the exclusions list, loudly; a
    surviving slice lands in the compartment its own computed licence declares.

    P35.66 (SIG-PUB-011/013): ``subject_flags`` carries the emit-stamped
    ``residential_parcel_flag`` per subject (from the ``subject_entities``
    read). A ``candidate_asset`` subject — or any flagged subject — never
    shapes a site at all (``shape_sites`` refuses it) and is folded into the
    returned ``refused_subjects`` so EVERY downstream surface (map, analytics,
    licence mix) excludes it identically; the refusal is counted on the
    dataset's ``candidate_subjects_excluded`` total.
    """
    publish_refused = {sid for sid, etype in entity_types.items() if etype == "candidate_asset"} | {
        sid for sid, flag in (subject_flags or {}).items() if flag
    }
    by_source: dict[str, list[ShapingClaim]] = {}
    rights_ids_by_source: dict[str, set[str]] = {}
    for claim in claims:
        if claim.publishable and claim.source_id:
            by_source.setdefault(claim.source_id, []).append(claim)
            rights_ids_by_source.setdefault(claim.source_id, set()).add(claim.effective_rights_id)
    # A source whose claims carry MORE THAN ONE effective rights record (e.g. a DOT feed with
    # some rows CC0 and some decision-resolved to a public-record basis) is keyed per
    # (source, rights_id) slice, so each slice is placed + attributed by ITS OWN record and
    # two licences are never computed into one compartment file (SIG-LIC-004a). A
    # single-rights source keeps its plain source id (the common case, unchanged).
    multi_rights = {s for s, ids in rights_ids_by_source.items() if len(ids) > 1}

    rows_by_compartment: dict[str, list[C.ExportRow]] = {}
    index: dict[str, RightsRecord] = {}
    refused: dict[tuple[str, str, str], dict[str, Any]] = {}
    licences_by_subject: dict[str, set[str]] = {}
    refused_subjects: set[str] = set()

    # P35.19 / JUR-02b: shape every source's sites first, then run
    # ``placement@1`` over ALL of them in one batch (a single DuckDB join —
    # never a per-record round trip) and keep the results keyed by
    # (source, subject) so each slice row stamps its own placement. With no
    # engine bound, nothing here changes.
    sites_by_source: dict[str, list[ShapedSite]] = {}
    for source_id in sorted(by_source):
        sites_by_source[source_id] = shape_sites(
            by_source[source_id],
            entity_types=entity_types,
            refused_subjects=publish_refused,
        )
    placements: dict[tuple[str, str], _placement.PlacementResult] = {}
    placement_results: list[_placement.PlacementResult] = []
    if placement is not None:
        inputs: list[_placement.PlacementInput] = []
        for source_id in sorted(sites_by_source):
            claims_by_id = {c.claim_id: c for c in by_source[source_id]}
            for site in sites_by_source[source_id]:
                inputs.append(
                    _placement.site_input(
                        site,
                        claims_by_id=claims_by_id,
                        defect_flags=(defect_flags or {}).get(site.entity_id, frozenset()),
                        source_id=source_id,
                    )
                )
        placement_results = placement.place_many(inputs)
        placements = {(r.source_id or "", r.record_id): r for r in placement_results}

    for source_id in sorted(by_source):
        for site in sites_by_source[source_id]:
            for rights in site.rights:
                record = _record_from_site_rights(rights, retrieval=retrieval)
                reason = export_refusal_reason(record, registry)
                if reason is not None:
                    key = (record.source_id, str(rights["rights_id"]), reason)
                    entry = refused.setdefault(
                        key,
                        {
                            "surface": "sites",
                            "source_id": record.source_id,
                            "rights_id": str(rights["rights_id"]),
                            "spdx": record.spdx,
                            "reason": reason,
                            "rows": 0,
                        },
                    )
                    entry["rows"] = int(entry["rows"]) + 1
                    refused_subjects.add(site.entity_id)
                    continue
                licence = compute_export_license([record], registry)
                compartment = C.compartment_for_license(licence, None, registry)
                licences_by_subject.setdefault(site.entity_id, set()).add(licence)
                slice_key = (
                    f"{record.source_id}@{rights['rights_id']}"
                    if record.source_id in multi_rights
                    else record.source_id
                )
                rows_by_compartment.setdefault(compartment, []).append(
                    C.ExportRow(
                        source_id=slice_key,
                        data=_site_row_data(
                            site,
                            rights,
                            placement=placements.get((source_id, site.entity_id)),
                            labels=labels,
                            map_fields=(map_enrichment or {}).get(site.entity_id),
                        ),
                    )
                )
                index.setdefault(slice_key, replace(record, source_id=slice_key))
    exclusions = [refused[k] for k in sorted(refused)]

    # --- P35.47 (SIG-CONF-005 / GQ-10): one row per post-collapse record ----
    # The emitted sites table lists the canonical member of every site —
    # collapsed copies nest in its ``copies[]`` (never an excess row per
    # copy, F-511). The canonical member is the derivation-preferred one
    # (origin, never republish) *that emitted at least one slice* — a
    # licence-refused canonical yields to the next emitted member so a site
    # never loses its only row to a licence refusal. Non-member subjects
    # (no camera coordinate claims — outside the ER record set) keep a row
    # with the honest ``not_recorded`` field states.
    nested: list[tuple[str, str, dict[str, Any]]] = []
    emitted_member_subjects: set[str] = set()
    if dedup_view is not None:
        emitted_by_member: dict[str, int] = {}
        for _comp, _rows in rows_by_compartment.items():
            for _row in _rows:
                _subj = str(_row.data.get("entity_id") or "")
                if _subj in dedup_view.member_site:
                    emitted_by_member[_subj] = emitted_by_member.get(_subj, 0) + 1
        emitted_canonical: set[str] = set()
        for site_key, members in dedup_view.site_members.items():
            candidates = [m for m in members if m in emitted_by_member]
            if not candidates:
                continue  # every member licence-refused — no row, honest
            pref = dedup_view.preferred.get(site_key)
            canonical = pref if pref in candidates else min(candidates)
            emitted_canonical.add(canonical)
        new_rows: dict[str, list[C.ExportRow]] = {}
        for comp, comp_rows in rows_by_compartment.items():
            for row in comp_rows:
                subj = str(row.data.get("entity_id") or "")
                if subj in dedup_view.member_site and subj not in emitted_canonical:
                    nested.append((comp, row.source_id, dict(row.data)))
                    continue
                new_rows.setdefault(comp, []).append(row)
        rows_by_compartment = new_rows
        emitted_member_subjects = emitted_canonical
    # Every emitted row carries the dedup fields — measured values for a
    # member, the honest ``not_recorded`` object for a subject the run never
    # evaluated (no run at all, or a non-camera-record subject).
    for comp, comp_rows in list(rows_by_compartment.items()):
        stamped: list[C.ExportRow] = []
        for row in comp_rows:
            subj = str(row.data.get("entity_id") or "")
            if dedup_view is None:
                extra = dedup.not_recorded_fields()
            elif subj in dedup_view.member_site:
                extra = dedup_view.record_fields(subj)
            else:
                extra = dedup.not_recorded_fields(
                    "subject carries no camera coordinate claims — "
                    "outside the camera-site ER record set"
                )
            stamped.append(replace(row, data={**row.data, **extra}))
        rows_by_compartment[comp] = stamped
    return _SiteSlices(
        rows_by_compartment=rows_by_compartment,
        index=index,
        exclusions=exclusions,
        licences_by_subject=licences_by_subject,
        # P35.66: publish-refused subjects (candidate / parcel-flagged) join
        # the licence-refused set — every render surface excludes them the
        # same way. The exclusion count lives on
        # ``ShapedDataset.candidate_subjects_excluded``.
        refused_subjects=refused_subjects | publish_refused,
        placement_results=tuple(placement_results),
        nested_members=tuple(nested),
        emitted_member_subjects=frozenset(emitted_member_subjects),
    )


def _map_enrichment(
    claims: Sequence[ShapingClaim],
    label_facts: Sequence[Any],
    entity_page_claims: Sequence[Any],
    label_registry: Mapping[str, EntityLabel],
) -> dict[str, dict[str, Any]]:
    """P37.17 (MAP-01b, ADR-241): the per-subject ``sig.map-tiles/2`` facet fields.

    Record-level derivations over the export's own snapshot: ``first_seen``/
    ``last_seen`` are the min/max ``yyyymm`` of the subject's publishable
    claims (claim valid time); ``operator_label`` the first publishable
    ``camera_operator``/``operator_stated`` label-fact value;
    ``operator_key`` the resolved operator entity's url-key when a
    ``camera_operator`` claim carries a page-kind ``object_entity`` the label
    registry names (``oe``); ``vendor_label``/``vendor_key`` the first
    ``vendor``/``manufacturer`` value and its normalized slot key. Every
    field is nullable — the honest absent state, never guessed.
    """
    first: dict[str, int] = {}
    last: dict[str, int] = {}
    for c in claims:
        if not c.publishable or c.observed_at is None:
            continue
        ym = int(c.observed_at.year) * 100 + int(c.observed_at.month)
        sid = str(c.subject_id)
        first[sid] = min(first.get(sid, ym), ym)
        last[sid] = max(last.get(sid, ym), ym)
    op_lbl: dict[str, str] = {}
    vend_lbl: dict[str, str] = {}
    for row in label_facts:
        try:
            subj, pred, val = str(row[0]), str(row[1]), row[2]
        except (TypeError, IndexError):
            continue
        if not val:
            continue
        if pred in ("camera_operator", "operator_stated"):
            op_lbl.setdefault(subj, str(val))
        elif pred in ("vendor", "manufacturer"):
            vend_lbl.setdefault(subj, str(val))
    op_key: dict[str, str] = {}
    for row in entity_page_claims:
        try:
            subj, pred, obj = str(row[0]), str(row[1]), row[4]
        except (TypeError, IndexError):
            continue
        if pred != "camera_operator" or not obj:
            continue
        lbl = label_registry.get(str(obj))
        if lbl is not None and lbl.slug and lbl.hash:
            op_key.setdefault(subj, f"{lbl.slug}--{lbl.hash}")
        elif lbl is not None and lbl.hash:
            op_key.setdefault(subj, str(lbl.hash))
    out: dict[str, dict[str, Any]] = {}
    for sid in set(first) | set(op_lbl) | set(op_key) | set(vend_lbl):
        vlabel = vend_lbl.get(sid)
        out[sid] = {
            "first_seen": first.get(sid),
            "last_seen": last.get(sid),
            "operator_label": op_lbl.get(sid),
            "operator_key": op_key.get(sid),
            "vendor_label": vlabel,
            "vendor_key": (" ".join(vlabel.lower().split()) if vlabel else None),
        }
    return out


def _claim_access_kind(predicate_id: str | None, materialized_kind: str | None) -> str | None:
    """P34.34a (SIG-UI-024): the §12.2 access-edge type a published claim
    carries, or ``None`` when the claim is not an access-typed claim at all.

    A materialized ``sharing`` edge's recorded ``access_kind`` wins when the
    §29.3 reconciler cited this claim as its ``evidence_claim`` — the
    recorded classification is never re-derived. Otherwise the predicate
    vocabulary gates emission (sharing/access/…``_edge`` predicates only) so
    an ordinary observation claim is never labelled an edge; an
    unclassifiable access predicate reports ``unclassified`` honestly —
    never coerced, never silently dropped (SIG-ONTO-042).
    """
    if materialized_kind:
        return str(materialized_kind)
    if not predicate_id:
        return None
    p = predicate_id.lower()
    if "sharing" in p or "access" in p or p.endswith("_edge"):
        return classify_access_kind(p) or "unclassified"
    return None


def _record_claims(
    claims: Sequence[ShapingClaim],
    slices: _SiteSlices,
    bindings: Sequence[Any],
    *,
    retrieval: date,
    registry: Mapping[str, Any] | None,
    materialized_edges: Sequence[Mapping[str, Any]] = (),
) -> dict[str, dict[str, Any]]:
    """P32.13 (SIG-FIND-002): the claim anchors + evidence bindings behind
    every published site row, sliced into per-compartment ``record_claims``
    payloads — each claim filed under **its own** licence compartment (the
    same ``compute_export_license`` + ``compartment_for_license`` gate the
    sites tables pass through; never co-mingled, never silently dropped).

    Rows carry public-safe fields only: the claim anchor (id, predicate,
    observed date, source) and typed capture/artifact locators — never raw
    claim literals. A claim whose licence computes to a refused compartment
    contributes no anchor row (its site slice already dropped the row).

    P34.34a: access-typed claims additionally carry ``access_kind``
    (configured_access / observed_use / declared_policy / unclassified) —
    the materialized edge's recorded kind when the claim backs one, else
    the predicate-vocabulary classification.
    """
    slots = _claim_slots(claims, slices, retrieval=retrieval, registry=registry)
    bindings_by_claim: dict[str, list[dict[str, Any]]] = {}
    for r in bindings or []:
        cid, cap, art, role = str(r[0]), str(r[1]), str(r[2]), str(r[3])
        bindings_by_claim.setdefault(cid, []).append(
            {"capture_id": cap, "artifact_id": art, "role": role}
        )
    # claim_id → the reconciler's recorded §12.2 kind (one row per edge's
    # evidence_claim — the first recorded kind wins; an edge never renames
    # its claim's kind).
    kind_by_claim: dict[str, str] = {}
    for e in materialized_edges or []:
        edge_cid = e.get("evidence_claim")
        edge_kind = e.get("access_kind")
        if edge_cid is not None and edge_kind is not None:
            kind_by_claim.setdefault(str(edge_cid), str(edge_kind))
    rows_by_comp: dict[str, list[dict[str, Any]]] = {}
    lic_by_comp: dict[str, str] = {}
    for c in sorted(claims, key=lambda c: c.claim_id):
        slot = slots.get(c.claim_id)
        if slot is None:
            continue
        licence, comp = slot
        lic_by_comp[comp] = str(licence)
        crow: dict[str, Any] = {
            "claim_id": c.claim_id,
            "entity_id": c.subject_id,
            "predicate_id": c.predicate_id,
            "observed_at": c.observed_at.isoformat() if c.observed_at else None,
            "source_id": c.source_id,
            "evidence": bindings_by_claim.get(c.claim_id, []),
        }
        # Sparse field: access-typed claims name their §12.2 kind; an ordinary
        # claim emits no key at all (byte-identical for non-edge rows).
        claim_kind = _claim_access_kind(c.predicate_id, kind_by_claim.get(c.claim_id))
        if claim_kind is not None:
            crow["access_kind"] = claim_kind
        rows_by_comp.setdefault(comp, []).append(crow)
    return {
        comp: {"rows": rows, "license": lic_by_comp[comp]} for comp, rows in rows_by_comp.items()
    }


def _record_claims_specs() -> tuple[Any, ...]:
    """The ``record_claims`` stream's columns — beside the writer (P35.39)."""
    from .column_registry import ColumnSpec as _CS

    return (
        _CS("claim_id", "the claim anchor id", nullable=False),
        _CS("entity_id", "the subject entity id", nullable=False),
        _CS("predicate_id", "the predicate the claim asserts"),
        _CS("observed_at", "the claim's recorded observation date", dtype="date"),
        _CS("source_id", "the registry source the claim came from", nullable=False),
        _CS(
            "evidence",
            "the typed capture/artifact locators bound to the claim: "
            "``{capture_id, artifact_id, role}`` — never raw claim literals",
            dtype="array",
            nullable=False,
        ),
        _CS(
            "access_kind",
            "the §12.2 access classification — sparse: emitted only on "
            "access-typed claims (the materialized edge's recorded kind wins)",
            enum_source="linkml:enum:AccessKind",
            declared_values=("unclassified",),
        ),
    )


#: P35.39 (SIG-TRANSP-016): the ``record_claims`` resource's column specs.
RECORD_CLAIMS_COLUMN_SPECS = _record_claims_specs()


def _claim_slots(
    claims: Sequence[ShapingClaim],
    slices: _SiteSlices,
    *,
    retrieval: date,
    registry: Mapping[str, Any] | None,
) -> dict[str, tuple[str, str]]:
    """claim_id → (licence, compartment) for every claim backing a published
    site row — the shared ``compute_export_license`` +
    ``compartment_for_license`` placement ``record_claims`` and ``statements``
    both file under (a claim lands under its OWN licence compartment; a claim
    whose rights refuse contributes no row at all — never co-mingled, never
    silently dropped, SIG-LIC-004a)."""
    wanted: set[str] = set()
    for rows in slices.rows_by_compartment.values():
        for row in rows:
            wanted.update(str(cid) for cid in (row.data.get("claim_ids") or []))
    # P35.47: a nested copy member's claim anchors stay emittable — the copy
    # nests under its site's canonical row (never an excess sites row), but
    # its backing claims are still published evidence (F-511 nests the
    # record, never erases its provenance).
    for _comp, _slice_key, data in slices.nested_members:
        wanted.update(str(cid) for cid in (data.get("claim_ids") or []))
    placement: dict[str, tuple[str | None, str | None]] = {}
    slots: dict[str, tuple[str, str]] = {}
    for c in sorted(claims, key=lambda c: c.claim_id):
        if c.claim_id not in wanted or not c.source_id:
            continue
        slot = placement.get(c.effective_rights_id)
        if slot is None:
            record = RightsRecord(
                source_id=c.source_id,
                spdx=c.effective_spdx,
                attribution=c.effective_attribution,
                redistributable=str(c.effective_redistributable) == "yes",
                derivative_permitted=str(c.effective_derivative_permitted) == "yes",
                terms_url=c.effective_terms_url,
                retrieval_date=retrieval,
            )
            if export_refusal_reason(record, registry) is not None:
                placement[c.effective_rights_id] = (None, None)
                continue
            licence2 = str(compute_export_license([record], registry))
            comp2 = C.compartment_for_license(licence2, None, registry)
            slot = (licence2, comp2)
            placement[c.effective_rights_id] = slot
        licence, comp = slot
        if comp is None:
            continue
        slots[c.claim_id] = (str(licence), str(comp))
    return slots


def _claim_lane_map(
    raw: Mapping[str, Any],
    source_registry: Mapping[str, Mapping[str, Any]] | None,
) -> dict[str, dict[str, Any]]:
    """source_id → {decision: LaneDecision, p8} for the statements upstream
    gate (P35.36 / J4 S-6).

    The recorded ``[redistribution]`` verdict wins — via the
    ``v_transparency_source`` mirror row first (the DB record), then the
    committed registry of record (``sources.toml``); absent both, the interim
    rights-record derivation stands with its basis labelled — the same
    precedence ``_lane_map`` + ``_registry_lane_decision`` encode on the
    transparency surfaces. A source with no recorded posture at all falls to
    the ``unknown`` lane — the fail-closed floor, never an assumed lane.
    """
    rights_rows = _tuples_to_dicts(
        raw.get("transparency_source_rights") or [], SOURCE_RIGHTS_COLUMNS
    )
    source_view_rows = _tuples_to_dicts(
        raw.get("transparency_sources") or [], TRANSPARENCY_SOURCE_VIEW_COLUMNS
    )
    lane_by_source = _lane_map(rights_rows, source_view_rows)
    for sid, reg in (source_registry or {}).items():
        red = reg.get("redistribution") or {}
        recorded_lane = str(red.get("lane") or "").strip()
        p8 = str(red.get("part_viii_class") or "").strip() or None
        entry = lane_by_source.get(str(sid))
        # P37.37 (D-K8-1 [B-44]): the recorded ``quotation_permitted`` terms
        # marker rides the lane entry — the claim-view excerpt gate reads it.
        if bool(red.get("quotation_permitted")):
            if entry is not None:
                entry["quotation_permitted"] = True
        if entry is None:
            lane_by_source[str(sid)] = {
                "decision": _registry_lane_decision(reg),
                "p8": p8,
            }
            if bool(red.get("quotation_permitted")):
                lane_by_source[str(sid)]["quotation_permitted"] = True
            continue
        if p8 and not entry.get("p8"):
            entry["p8"] = p8
        if recorded_lane:
            entry["decision"] = LaneDecision(recorded_lane, basis="registry:[redistribution]")
    return lane_by_source


def _statements(
    claims: Sequence[ShapingClaim],
    slices: _SiteSlices,
    bindings: Sequence[Any],
    detail_rows: Sequence[Any],
    provenance_rows: Sequence[Any],
    *,
    retrieval: date,
    registry: Mapping[str, Any] | None,
    source_registry: Mapping[str, Mapping[str, Any]] | None,
    lane_by_source: Mapping[str, Mapping[str, Any]],
    materialized_edges: Sequence[Mapping[str, Any]] = (),
    materialized_contradictions: Sequence[Mapping[str, Any]] = (),
    sighting_rows: Sequence[Sequence[Any]] = (),
) -> dict[str, dict[str, Any]]:
    """P35.36 (R11-K13-TX-08a / J3 §5.1–5.2, SIG-TRANSP-011): the
    ``sig.statement/1`` per-compartment statements stream — one row per
    published claim carrying the full provenance block the shared
    ``<ProvenancePanel>`` contract reads (binding state, scrubbed capture
    locators, S-6-gated upstream, extraction, epistemics, supersession,
    contradictions, per-claim rights). Compartment placement is exactly
    ``_record_claims``'s — the same licence gate, the same no-co-mingle rule.

    Raw claim values are never emitted (``value`` is the closed token
    ``not_published``); every upstream reference passes the P35.31 S-6 gate
    (``statements.upstream_block``); a claim with no publishable binding row
    carries ``not_recorded`` — honest absence, never a fabricated binding.
    """
    slots = _claim_slots(claims, slices, retrieval=retrieval, registry=registry)
    detail_by_claim: dict[str, list[dict[str, Any]]] = {}
    for d in _tuples_to_dicts(detail_rows or [], _stmt.BINDING_DETAIL_COLUMNS):
        detail_by_claim.setdefault(str(d["claim_id"]), []).append(d)
    plain_by_claim: dict[str, list[dict[str, Any]]] = {}
    for r in bindings or []:
        plain_by_claim.setdefault(str(r[0]), []).append(
            {"capture_id": str(r[1]), "artifact_id": str(r[2]), "role": str(r[3])}
        )
    prov_by_claim: dict[str, dict[str, Any]] = {}
    prior_recorded_at: dict[str, str | None] = {}
    for p in _tuples_to_dicts(provenance_rows or [], _stmt.CLAIM_PROVENANCE_COLUMNS):
        cid = str(p["claim_id"])
        prov_by_claim[cid] = p
        prior_recorded_at[cid] = str(p["recorded_at"]) if p.get("recorded_at") else None
    kind_by_claim: dict[str, str] = {}
    for e in materialized_edges or []:
        edge_cid = e.get("evidence_claim")
        edge_kind = e.get("access_kind")
        if edge_cid is not None and edge_kind is not None:
            kind_by_claim.setdefault(str(edge_cid), str(edge_kind))
    by_subject: dict[str, list[Mapping[str, Any]]] = {}
    for contra in materialized_contradictions or []:
        for cid in (str(x) for x in (contra.get("claim_ids") or [])):
            by_subject.setdefault(cid, []).append(contra)
    # P36.53 (DSRC-03 / K5 §6, SIG-DSRC-007): the statements' placement +
    # sighting columns — the dossier-slice keys county/place readers filter
    # on (D-K5-1). Placement reads the SAME ``placement@1`` results the
    # sites rows carry, keyed (source, subject); sightings read the same
    # ``claim_sightings`` aggregate the contribution artifacts accumulate —
    # one derivation, never a parallel count.
    placement_by_key: dict[tuple[str, str], dict[str, Any]] = {}
    for r in slices.placement_results:
        placement_by_key[(str(r.source_id or ""), str(r.record_id))] = {
            "jurisdiction_key": r.jurisdiction_key,
            "jurisdiction_chain": list(r.jurisdiction_chain),
            "placement_basis": r.placement_basis,
            "placement_check": r.placement_check,
            "declared_jkey": r.declared_jkey,
            "located_jkey": r.located_jkey,
            "boundary_vintage": r.boundary_vintage,
        }
    sightings_by_claim: dict[str, list[Any]] = {}
    for s in dossier_sources._parse_sightings(sighting_rows):
        sightings_by_claim.setdefault(s.claim_id, []).append(s)

    def _sighting_block(claim_id: str, source_id: str) -> dict[str, Any] | None:
        cands = [
            s for s in sightings_by_claim.get(claim_id, ()) if s.source_id == source_id
        ] or list(sightings_by_claim.get(claim_id, ()))
        if not cands:
            return None
        first = min(
            (s for s in cands if s.first_seen_at is not None),
            key=lambda s: (s.first_seen_at, s.claim_id),
            default=None,
        )
        last = max(
            (s for s in cands if s.last_seen_at is not None),
            key=lambda s: (s.last_seen_at, s.claim_id),
            default=None,
        )
        run_ids = sorted({rid for s in cands for rid in s.run_ids})
        return {
            "first_seen_at": iso_utc(first.first_seen_at) if first else None,
            "last_seen_at": iso_utc(last.last_seen_at) if last else None,
            "first_run_id": first.first_run_id if first else None,
            "last_run_id": last.last_run_id if last else None,
            "sighting_runs": len(run_ids),
        }

    rows_by_comp: dict[str, list[dict[str, Any]]] = {}
    lic_by_comp: dict[str, str] = {}
    for c in sorted(claims, key=lambda c: c.claim_id):
        slot = slots.get(c.claim_id)
        if slot is None:
            continue
        licence, comp = slot
        lic_by_comp[comp] = str(licence)
        lane_entry = lane_by_source.get(str(c.source_id)) or {}
        decision = lane_entry.get("decision")
        lane = str(getattr(decision, "lane", "unknown") or "unknown")
        lane_basis = getattr(decision, "basis", None)
        p8 = lane_entry.get("p8")
        homepage = (
            str(
                ((source_registry or {}).get(str(c.source_id)) or {}).get("homepage_url") or ""
            ).strip()
            or None
        )
        row = _stmt.statement_row(
            claim_id=c.claim_id,
            entity_id=c.subject_id,
            predicate_id=c.predicate_id,
            observed_at=c.observed_at.isoformat() if c.observed_at else None,
            source_id=str(c.source_id),
            licence=licence,
            compartment=comp,
            attribution=c.effective_attribution or None,
            access_kind=_claim_access_kind(c.predicate_id, kind_by_claim.get(c.claim_id)),
            provenance=prov_by_claim.get(c.claim_id),
            details=detail_by_claim.get(c.claim_id, ()),
            plain_bindings=plain_by_claim.get(c.claim_id, ()),
            lane=lane,
            lane_basis=lane_basis,
            part_viii_class=p8,
            gate_passed=True,  # the claim published — the gate's own verdict
            source_homepage=homepage,
            prior_recorded_at=prior_recorded_at,
            contradictions=by_subject.get(c.claim_id, ()),
            placement=placement_by_key.get((str(c.source_id), c.subject_id)),
            sightings=_sighting_block(c.claim_id, str(c.source_id)),
        )
        rows_by_comp.setdefault(comp, []).append(row)
    return {
        comp: {"rows": rows, "license": lic_by_comp[comp]} for comp, rows in rows_by_comp.items()
    }


def _leverage_metric(raw: Mapping[str, Any]) -> dict[str, Any]:
    """The §7 contribution-back leverage record (P21.7, SIG-CONTRIB-016e).

    Folds any recorded changeset feed bound to the export
    (``raw["osm_changeset_feeds"]`` — XML documents captured for replay, the
    HG-08 posture; nothing is fetched live) into a fresh
    :class:`LeverageLedger`. An unbound export emits the zeroed ledger —
    the honest ``0`` of a metric that has measured nothing yet, never a
    fabricated count (§3.1) and never a missing file (P34.34a).
    """
    ledger = LeverageLedger()
    for xml in raw.get("osm_changeset_feeds") or []:
        ingest_changesets(ledger, parse_changesets(xml))
    return leverage_metric_json(ledger)


def surface_license(licences: set[str] | frozenset[str]) -> str:
    """The honest licence label of a render surface drawing on ``licences`` (ADR-106).

    One licence → that id. Several → an SPDX ``AND`` expression (sorted, deterministic),
    which marks the file a MIXED-LICENCE artifact: the public-cut-over classifier keeps it
    out of every public object (it is a build input of the produced-work website, never a
    downloadable dataset — the per-licence compartments are the downloads). No licence (an
    empty surface) → SIG's own CC-BY-4.0.
    """
    ordered = sorted(licences)
    if not ordered:
        return _SIG_SPDX
    return ordered[0] if len(ordered) == 1 else " AND ".join(ordered)


def _queue_shard_compartment(queue_license: str, registry: Mapping[str, Any] | None) -> str:
    """The compartment label for queue-v2 task shards.

    A single-licence union lands in that licence's real compartment. A
    mixed-union ``AND`` expression (ADR-106 §4) has no compartment row by
    construction — `compartment_for_license` raises rather than returning
    falsy, so the shard set files in the `web` pseudo-compartment like every
    other mixed-label web artifact.
    """
    try:
        return C.compartment_for_license(queue_license, None, registry)
    except LicenseIncompatibilityError:
        return _WEB_COMPARTMENT


# --------------------------------------------------------------------------- #
# The ten P27.1-contract web surfaces                                         #
# --------------------------------------------------------------------------- #


def _as_of_echo(as_of: str, belief: datetime | None) -> dict[str, Any]:
    return {
        "as_of_world": as_of[:10],
        "as_of_belief": belief.date().isoformat() if belief is not None else as_of[:10],
        "belief_pinned": belief is not None,
    }


#: The §32.5 population-note every counted quantity carries: the true population is
#: unknown, so no figure is a total (SIG-METRIC-008/010).
_POPULATION_NOTE = (
    "The true population of surveillance devices is unknown. These are recorded "
    "observations from named sources — an inventory, not a census or an estimate "
    "(SIG-METRIC-008)."
)

#: The provisional-eval disclosure the resolved-site framing carries until D-R6.1-EVAL
#: closes (ADR-101 §3): a "resolved sites" claim rests on a provisional (LLM-bootstrap)
#: eval, and the surface says so.
_RESOLVED_EVAL_DISCLOSURE = (
    " Resolution rests on a provisional eval (LLM-bootstrapped gold set; D-R6.1-EVAL, OPEN)."
)

#: ``inference.completeness.CompletenessMethod`` → the web ``metrics.ts#CoverageMetricKind``.
#: A 1:1 map (both are the four §32.5 legitimate kinds); a value outside it degrades to a
#: counted quantity rather than fabricating a kind.
_COMPLETENESS_TO_KIND: dict[str, str] = {
    "counted_with_denominator": "counted_quantity",
    "records_derived_bounds": "records_derived_bound",
    "reconciliation_ratio": "reconciliation_ratio",
    "measured_survey_recall": "survey_recall",
}


def _fmt_count(value: Any) -> str:
    """A whole-number-or-decimal count formatter for a metric phrase."""
    if value is None:
        return "0"
    f = float(value)
    return str(int(f)) if f.is_integer() else f"{f:g}"


def coverage_metric_from_materialized(row: Mapping[str, Any]) -> dict[str, Any] | None:
    """Map one materialized ``coverage_record`` metric row → a web ``CoverageMetric`` (§32.5).

    Only *metric* rows (``metric_method`` set) map to a coverage-page metric; negative-space
    absence rows (``absence_kind`` set, no method) feed the dossier gaps, not the coverage
    list, and return ``None``. Every emitted metric carries the row's NAMED denominator
    (the DB CHECK guarantees it is not a reality/total denominator) and ``is_population_total``
    is pinned ``false`` — never a total (SIG-METRIC-009/010).

    P35.20a / ED-42 (F-134): a reconciliation ratio carries its excluded classes as
    data — ``exclusions`` (``{conflicted, withheld, non_publishable, filtered}``)
    plus ``excluded_total``. The numerator ⊆ denominator join and the
    ``numerator + not_evaluable = denominator`` CHECK mean the emitted ``value``
    can never read "N of N" while an exclusion exists — the excluded subjects are
    disclosed, never clamped away.
    """
    method = row.get("metric_method")
    if not method:
        return None
    named = row.get("named_denominator")
    if not named:
        return None  # a metric with no named denominator is not publishable (§32.5)
    numerator = row.get("numerator")
    denominator = row.get("denominator")
    if numerator is not None and denominator is not None:
        value = f"{_fmt_count(numerator)} of {_fmt_count(denominator)}"
    elif row.get("metric_value") is not None:
        value = _fmt_count(row.get("metric_value"))
    else:
        value = _fmt_count(numerator)
    label = row.get("metric_label") or str(method)
    ident = row.get("predicate_id") or row.get("subject_class") or row.get("coverage_id")
    out: dict[str, Any] = {
        "id": f"materialized_{method}_{ident}",
        "kind": _COMPLETENESS_TO_KIND.get(str(method), "counted_quantity"),
        "label": str(label),
        "value": value,
        "denominator": str(named),
        "population_note": _POPULATION_NOTE,
        "is_population_total": False,
    }
    # The excluded-class disclosure (ED-42): persisted on the measured row,
    # carried through as data — the presentation seam that renders it is
    # DSRC-01's; the derivation emits it here.
    exclusions = row.get("exclusions")
    if isinstance(exclusions, Mapping):
        out["exclusions"] = {str(k): int(v) for k, v in exclusions.items()}
        out["excluded_total"] = sum(int(v) for v in exclusions.values())
    elif row.get("not_evaluable") is not None:
        out["excluded_total"] = int(float(row["not_evaluable"]))
    return out


def resolved_site_counts(
    resolved_site_runs: Sequence[Mapping[str, Any]], dataset: ShapedDataset
) -> dict[str, Any] | None:
    """``M``, ``N`` and the dedup ratio over the export's own sites (P30.2b, ADR-105).

    **The unit.** ``M`` = the observation-level camera records in this export (the sites
    carrying coordinate claims — each ONE source's row). A **resolved site** is a cluster
    of those records the latest completed camera-site ER run judged to be the same
    physical device; ``N`` = the number of such clusters (singletons included), so
    ``N <= M`` by construction and ``dedup ratio = 1 - N/M``. The edges that join
    records are the AUTO-WRITTEN same-device edges (tiers whose measured holdout
    precision cleared the published floor) PLUS every valid human-accepted edge
    (P31.11/ADR-R9-HUMANER, ``human_accept`` — a curator's recorded decision,
    applied under the same hard constraints). PROPOSED merges await human review,
    human REJECTS (cannot-link) and refused accept attempts are recorded but never
    cluster. A §28 value decision on one record (ADR-104) is NOT a resolved site
    and is never counted as one.

    Returns ``None`` when no camera-site ER run has completed (the surface then keeps its
    observation-level framing — never a fabricated resolved-site count).
    """
    if not resolved_site_runs:
        return None
    run = resolved_site_runs[0]
    subjects = sorted({s.entity_id for s in dataset.sites if s.has_coordinate_claims})
    m = len(subjects)
    if m == 0:
        return None
    in_export = set(subjects)
    parent: dict[str, str] = {x: x for x in subjects}

    def find(x: str) -> str:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    merges = auto_merges = human_merges = 0
    for kind, edges in (
        ("auto", run.get("auto_write_edges") or ()),
        ("human", run.get("human_accept_edges") or ()),
    ):
        for left, right in edges:
            a, b = str(left), str(right)
            if a not in in_export or b not in in_export:
                continue
            ra, rb = find(a), find(b)
            if ra != rb:
                lo, hi = sorted((ra, rb))
                parent[hi] = lo
                merges += 1
                if kind == "auto":
                    auto_merges += 1
                else:
                    human_merges += 1
    n = m - merges
    return {
        "observations": m,
        "resolved_sites": n,
        "dedup_ratio": 1.0 - n / m,
        "merges": merges,
        "auto_merges": auto_merges,
        "human_merges": human_merges,
        "proposed": int(run.get("proposed_count") or 0),
        "refused": int(run.get("refused_count") or 0),
        "cannot_link": int(run.get("cannot_link_count") or 0),
        "run_key": run.get("run_key"),
    }


def resolved_sites_metric(
    resolved_site_runs: Sequence[Mapping[str, Any]],
    dataset: ShapedDataset,
    *,
    dedup_view: dedup.DedupView | None = None,
    dedup_members: Mapping[str, str] | None = None,
) -> dict[str, Any] | None:
    """The honest resolved-sites / count-interval coverage metric (ADR-105, P35.47).

    Denominated in ``M`` observation-level camera records (never a total, §32).
    Under P35.47 the national figure publishes in SIG-CONF-005 interval form —
    the record count beside ``[lower, upper]`` listed cameras — read off the
    shared :class:`exports.dedup.DedupView` (the dep's bound computation,
    never a re-derivation); the pre-run framing keeps the ``N resolved sites
    (from M records)`` wording. Carries the provisional-eval disclosure
    (D-R6.1-EVAL). ``None`` when no ER run has completed.
    """
    counts = resolved_site_counts(resolved_site_runs, dataset)
    if counts is None:
        return None
    m, n = counts["observations"], counts["resolved_sites"]
    interval = (
        dedup.interval_block(dedup_view, (dedup_members or {}).keys(), records=m)
        if dedup_view is not None
        else None
    )
    value = (
        interval["display"]
        if interval is not None and "upper" in interval
        else (
            f"{n} resolved sites (from {m} observation-level records; "
            f"dedup ratio {counts['dedup_ratio']:.3f})"
        )
    )
    out: dict[str, Any] = {
        "id": "resolved_sites",
        "kind": "counted_quantity",
        "label": "resolved sites (clusters of observation-level records of the same device)",
        "value": value,
        "denominator": (
            f"{m} observation-level sites carrying coordinate claims (each one source's record)"
        ),
        "population_note": (
            _POPULATION_NOTE
            + " A resolved site is a cluster of records judged to describe the same physical "
            f"device: {counts['auto_merges']} same-device merges were auto-written (only tiers "
            "whose measured holdout precision cleared the published floor) and "
            f"{counts['human_merges']} were accepted in human review under the same hard "
            f"constraints; {counts['proposed']} proposed merges still await review and are not "
            f"counted, {counts['cannot_link']} reviewer rejects are recorded as cannot-link and "
            f"{counts['refused']} accepted merges were refused by the hard constraints — none of "
            "these cluster." + _RESOLVED_EVAL_DISCLOSURE
        ),
        "is_population_total": False,
    }
    if interval is not None:
        out["count_interval"] = interval
    return out


def contradictions_visible_metric(
    materialized_contradictions: Sequence[Mapping[str, Any]],
) -> dict[str, Any] | None:
    """The "contradictions kept visible" coverage metric (P28.3, §3.1/§31).

    Surfaces the materialized §31 contradiction object as a counted quantity: how many
    recorded contradictions are open, of the full recorded set — both disagreeing sides
    retained, never silently reconciled (§3.1). Returns ``None`` when the materialized
    contradiction table is empty (the degraded hosted state), so no fabricated count is
    shown. The denominator names the recorded contradiction set (never reality); the value
    is never a total.
    """
    recorded = list(materialized_contradictions)
    k = len(recorded)
    if k == 0:
        return None
    open_states = {"open", "under_research"}
    open_n = sum(1 for c in recorded if str(c.get("status")) in open_states)
    return {
        "id": "contradictions_visible",
        "kind": "counted_quantity",
        # P34.11 (K12b NEW-17 / F-22): "contradictions kept visible" claimed a
        # browsability the public surface does not have — the claim is withdrawn;
        # only the recorded count is shown. Mirrors the web fixture.
        "label": "recorded contradictions",
        "value": f"{open_n} open of {k} recorded contradictions",
        "denominator": (
            f"{k} recorded contradictions in the materialized graph "
            "(both evidence sides retained, §31)"
        ),
        "population_note": (
            "Contradictions are never silently reconciled (§3.1); both disagreeing sides are "
            "retained. This counts recorded contradictions, not an estimate of every "
            "disagreement that exists. This page shows only the recorded count; SIG does "
            "not publish a contradiction browser."
        ),
        "is_population_total": False,
    }


# --- P35.30 (R11-K13-GX-02, SIG-EXPORT-D21 draft): honest edge fields ---------
#
# Every emitted edge carries the relation in words, the observed date AND its
# kind (the epoch-zero placeholder renders ``undated``, never a synthetic
# 1970-01-01 — SIG-TIME-012 class honesty; the spine-side repair is L3
# CONF-06's), the source display names, the currency class and the full set of
# supporting claim ids — all from the claims, never constants (K2 §7 H-2).

#: The three §12.2 access kinds — emitted separately, never merged
#: (SIG-UI-024 / SIG-RECON-034).
_NETWORK_ACCESS_KINDS: frozenset[str] = frozenset(
    {"configured_access", "observed_use", "declared_policy"}
)

#: Alias for the shared degree-predicate vocabulary (SIG-INGEST-043c /
#: K2 §7 H-4) — the degree is a node attribute, never an edge.
_DEGREE_PREDICATES = SHARING_DEGREE_PREDICATES

#: The epoch-zero placeholder a pre-P35.26 write stamped for "no recorded date"
#: (the ``*_no_epoch_zero`` constraints now refuse it on the spine). Rendered
#: ``undated`` — never a real-looking 1970 date.
_EPOCH_DATE = "1970-01-01"

#: ``reconcile.weight.currency`` C-codes → the web's currency words
#: (``web/src/lib/epistemic.ts#CURRENCY_LEVELS``), plus K2 §5.3's ``UNDATED``
#: class for an edge with no evidenced date (currency is uncomputable, not
#: fabricated).
_CURRENCY_WORDS = {"C1": "CURRENT", "C2": "AGING", "C3": "STALE", "C4": "HISTORICAL"}

#: valid-to bound kinds meaning the edge's valid time has ENDED (the
#: bound-kind vocabulary, ``db/deploy/role_edges.sql``: exact/before/after all
#: bound the end; ``ongoing``/``never`` assert non-ending, ``unknown`` asserts
#: nothing). The raw inputs for the H-3 historical marking.
_ENDED_TO_KINDS: frozenset[str] = frozenset({"exact", "before", "after"})


def _uuid_like(value: Any) -> bool:
    """True iff ``value`` parses as a UUID (an entity id, never a literal)."""
    try:
        uuid.UUID(str(value))
    except (ValueError, AttributeError, TypeError):
        return False
    return True


@dataclass(frozen=True)
class _NetworkEvidence:
    """The claim-side evidence the network surface joins onto its edges.

    ``claim_source``/``claim_predicate``/``claim_observed`` come from the
    publishable ``claim_weights`` read (one row per claim × source — sources
    accumulate, never overwrite); ``lineage`` carries each claim's declared
    independence class (P35.25 ``claim_lineage`` — ``unclassified`` is never
    corroboration); ``as_of`` pins currency to the build's snapshot date so the
    emitted class is reproducible, never wall-clock.
    """

    claim_source: Mapping[str, frozenset[str]]
    claim_predicate: Mapping[str, str]
    claim_observed: Mapping[str, str]
    lineage: Mapping[str, str]
    as_of: date | None


def _norm_iso_date(value: Any) -> str | None:
    """An ISO ``YYYY-MM-DD`` date, or ``None`` for absence/epoch placeholder."""
    if value is None:
        return None
    d = value.date() if isinstance(value, datetime) else value
    if isinstance(d, date):
        text = d.isoformat()
    else:
        text = str(value)[:10]
    return None if text == _EPOCH_DATE else text


def _network_evidence(raw: Mapping[str, Any], as_of: str | date | None) -> _NetworkEvidence:
    """Index the publishable-claim reads the network edges cite (P35.30)."""
    claim_source: dict[str, set[str]] = {}
    claim_predicate: dict[str, str] = {}
    claim_observed: dict[str, str] = {}
    for row in raw.get("claim_weights") or []:
        try:
            cid = str(row[0])
        except (TypeError, IndexError):
            continue
        if len(row) > 1 and row[1]:
            claim_source.setdefault(cid, set()).add(str(row[1]))
        if len(row) > 2 and row[2]:
            claim_predicate[cid] = str(row[2])
        if len(row) > 6:
            obs = _norm_iso_date(row[6])
            if obs:
                claim_observed[cid] = obs
    lineage: dict[str, str] = {}
    for row in raw.get("claim_lineage") or []:
        try:
            lineage[str(row[0])] = str(row[1])
        except (TypeError, IndexError):
            continue
    as_of_date: date | None = None
    if isinstance(as_of, datetime):
        as_of_date = as_of.date()
    elif isinstance(as_of, date):
        as_of_date = as_of
    elif as_of:
        try:
            as_of_date = date.fromisoformat(str(as_of)[:10])
        except ValueError:
            as_of_date = None
    return _NetworkEvidence(
        claim_source={cid: frozenset(s) for cid, s in claim_source.items()},
        claim_predicate=claim_predicate,
        claim_observed=claim_observed,
        lineage=lineage,
        as_of=as_of_date,
    )


def _sharing_edge_groups(
    sharing_edges: Sequence[SharingEdge],
) -> tuple[
    dict[tuple[str, str, str], list[SharingEdge]],
    dict[tuple[str, str, str], list[SharingEdge]],
    dict[str, list[SharingEdge]],
]:
    """Group the publishable sharing-edge claims for the network surface.

    Returns ``(entity, literal, degree)``:

    - ``entity`` — claims whose ``partner_ref`` is an entity id, keyed by
      (subject, partner, access_kind): the claim set behind each materialized
      edge, or a publishable entity edge awaiting materialization.
    - ``literal`` — claims whose ``partner_ref`` is a source-stated literal
      (the K2 §2 "literal twin" that never materializes), keyed the same.
    - ``degree`` — ``subject → claims`` for the count predicates: a node
      attribute, never an edge (SIG-INGEST-043c).
    """
    entity: dict[tuple[str, str, str], list[SharingEdge]] = {}
    literal: dict[tuple[str, str, str], list[SharingEdge]] = {}
    degree: dict[str, list[SharingEdge]] = {}
    for e in sharing_edges:
        if e.predicate_id in _DEGREE_PREDICATES:
            degree.setdefault(e.subject_id, []).append(e)
            continue
        if e.access_kind not in _NETWORK_ACCESS_KINDS or not e.partner_ref:
            continue
        key = (e.subject_id, e.partner_ref, e.access_kind)
        (entity if _uuid_like(e.partner_ref) else literal).setdefault(key, []).append(e)
    return entity, literal, degree


def _edge_support(claim_ids: Sequence[str], evidence: _NetworkEvidence) -> str:
    """The edge's §10.7-style support floor — derived, never a constant.

    Two or more DISTINCT *declared* independence classes among the backing
    claims is genuine corroboration (``STRONGLY_SUPPORTED``); an edge on a
    single source/class — or undeclared lineage — keeps the single-source
    floor (``WEAKLY_SUPPORTED``). ``CONFIRMED`` is never emitted at this layer
    (W4 needs artifact-weighted evidence the edge surface does not evaluate).
    """
    classes = {
        evidence.lineage.get(cid, "")
        for cid in claim_ids
        if evidence.lineage.get(cid) not in (None, "", "unclassified")
    }
    if len(classes) >= 2:
        return "STRONGLY_SUPPORTED"
    if claim_ids:
        return "WEAKLY_SUPPORTED"
    return "UNSUPPORTED"


def _edge_currency(
    predicate_ids: Sequence[str],
    observed: str | None,
    evidence: _NetworkEvidence,
) -> str | None:
    """The edge's currency class (§28.3, derived at export time).

    ``UNDATED`` when no evidenced date exists (K2 §5.3's fifth class); the
    worst (most conservative) class across the edge's distinct registered
    predicates; ``None`` when no predicate resolves in the registry — honest
    absence, never a guessed class.
    """
    if observed is None:
        return "UNDATED"
    if evidence.as_of is None:
        return None
    from reconcile.weight import currency, predicate_meta

    observed_d = date.fromisoformat(observed)
    classes: list[str] = []
    for pid in sorted(set(predicate_ids)):
        try:
            meta = predicate_meta(pid)
        except KeyError:
            continue
        classes.append(
            currency(
                volatility_class=str(meta.get("volatility_class", "")),
                half_life=str(meta.get("half_life", "")),
                observed_at=observed_d,
                as_of=evidence.as_of,
            )
        )
    if not classes:
        return None
    return _CURRENCY_WORDS[max(classes)]


def _predicate_words(predicate_ids: Sequence[str], fallback: str) -> str:
    """The relation in words — the claim's predicate unslugged, never a raw
    slot name (K2 H-2); ``fallback`` (the edge type / access kind, likewise
    unslugged) when no claim resolves."""
    words = sorted({p.replace("_", " ") for p in predicate_ids if p})
    return "; ".join(words) if words else fallback.replace("_", " ")


def _edge_withheld_entity(entity_id: str, labels: Mapping[str, EntityLabel]) -> bool:
    """True when the registry withholds the entity — a withheld/person entity
    is never a node and an edge that would name it is dropped whole (Part VIII,
    A-10 c)."""
    lbl = labels.get(entity_id)
    return lbl is not None and lbl.label_state == "withheld"


def _network_node(
    nodes: dict[str, dict[str, Any]],
    entity_id: str,
    *,
    node_type: str,
    word: str,
    labels: Mapping[str, EntityLabel],
) -> None:
    """Emit a node whose label is the registry's — never a raw id (L-2/D20)."""
    if entity_id in nodes:
        return
    lbl = labels.get(entity_id)
    node: dict[str, Any] = {"id": entity_id, "type": node_type}
    if lbl is not None and lbl.label:
        node["label"] = lbl.label
        node["label_basis"] = lbl.label_basis or "derived"
    elif lbl is not None and lbl.label_state == "not_yet_reviewed":
        # A-10 b: the typed review state IS the node label — visible, never
        # improvised.
        node["label"] = lbl.descriptor or "Organisation · not yet reviewed"
        node["label_basis"] = None
        node["label_state"] = "not_yet_reviewed"
    else:
        # The registry is the ONLY label authority — a source id is never a
        # label (K2 §2 fault 1, L-2/D20), so ``source_names`` is never consulted
        # here; an unlabelled entity renders the typed hash fallback.
        node["label"] = f"{word} #{hash4(entity_id)}"
        node["label_basis"] = "fallback"
    nodes[entity_id] = node


def _literal_partner_label(text: str) -> str | None:
    """The display label for a source-stated literal partner, or ``None``.

    ``None`` withholds the whole edge — the literal is never a node id, so a
    text we cannot honestly name never leaks. Two withhold cases (Part VIII,
    K2 §3.4 R-8 — the screen runs over literal party values BEFORE any label,
    node or slug is made from them):

    - a person-shaped literal (the affirmative ``natural_person_signal``);
    - a literal the shared derivation cannot turn into a display label (the
      L-2 typed fallback would leave the raw text as the node id).
    """
    if natural_person_signal(text):
        return None
    lbl = derive_label(
        LabelFacts(
            entity_id=f"literal:{text}",
            kind="org",
            disposition="allow",
            canonical_name=text,
        ),
        person_screen=lambda t: bool(natural_person_signal(t)),
    )
    if lbl.label is None or lbl.label_basis == "fallback":
        return None
    return lbl.label


def _emit_network_edge(
    out_edges: list[dict[str, Any]],
    *,
    src: str,
    dst: str,
    access_kind: str,
    direction: str,
    relation_fallback: str,
    claims: Sequence[SharingEdge],
    extra_claim_ids: Sequence[str],
    evidence: _NetworkEvidence,
    source_names: Mapping[str, str],
    valid_from_kind: str | None,
    valid_to_kind: str | None,
    valid_to: Any,
    extra_observed: Any = None,
) -> None:
    """Emit one honest evidence-carrying edge (P35.30, SIG-EXPORT-D21 draft)."""
    claim_ids = sorted({c.claim_id for c in claims if c.claim_id} | set(extra_claim_ids))
    predicate_ids = sorted(
        {c.predicate_id for c in claims}
        | {evidence.claim_predicate[cid] for cid in claim_ids if cid in evidence.claim_predicate}
    )
    source_ids = sorted(
        {c.source_id for c in claims if c.source_id}
        | {sid for cid in claim_ids for sid in evidence.claim_source.get(cid, ())}
    )
    observed_dates = sorted(
        {
            d
            for d in (
                *(_norm_iso_date(c.observed_at) for c in claims),
                *(_norm_iso_date(evidence.claim_observed.get(cid)) for cid in claim_ids),
                _norm_iso_date(extra_observed),
            )
            if d
        }
    )
    observed = observed_dates[0] if observed_dates else None
    date_kind = "observed" if observed else "undated"
    currency = _edge_currency(predicate_ids, observed, evidence)
    valid_to_s = _norm_iso_date(valid_to)
    ended = valid_to_s is not None or (valid_to_kind or "") in _ENDED_TO_KINDS
    historical = ended or currency == "HISTORICAL"
    sources = sorted({source_names[sid] for sid in source_ids if sid in source_names})
    out_edges.append(
        {
            "from": src,
            "to": dst,
            "access_kind": access_kind,
            "relation": _predicate_words(predicate_ids, relation_fallback),
            "predicate": _predicate_words(predicate_ids, relation_fallback),
            "direction": direction,
            "observed_at": observed,
            "date_kind": date_kind,
            "valid_from_kind": valid_from_kind or "unknown",
            "valid_to_kind": valid_to_kind or "unknown",
            "valid_to": valid_to_s,
            "source": "; ".join(sources) if sources else None,
            "sources": sources,
            "currency": currency,
            "historical": historical,
            # Derived from the claim set's declared independence classes —
            # never a constant (the pre-P35.30 ``WEAKLY_SUPPORTED``/
            # ``evidence_count: 1`` placeholders are gone, D21).
            "support": _edge_support(claim_ids, evidence),
            "evidence_count": len(claim_ids),
            # P32.15 (SIG-FIND-004) — the supporting claims travel with the
            # edge; ``evidence`` stays as the P32.15 name, ``claim_ids`` is
            # the D21 contract's name for the same set.
            "evidence": claim_ids,
            "claim_ids": claim_ids,
        }
    )


def _degree_attribute(node: dict[str, Any], claims: Sequence[SharingEdge]) -> None:
    """Attach the source-stated partner COUNT to the node — an attribute, never
    an edge (SIG-INGEST-043c / H-4). Carries its own provenance (§3.1)."""
    values = sorted(
        {int(e.partner_ref) for e in claims if e.partner_ref and e.partner_ref.strip().isdigit()}
    )
    if not values:
        return
    node["degree"] = values[0] if len(values) == 1 else values
    node["degree_claim_ids"] = sorted(e.claim_id for e in claims if e.claim_id)
    observed = sorted({d for d in (_norm_iso_date(e.observed_at) for e in claims) if d})
    if observed:
        node["degree_observed_at"] = observed[0]


def _network_from_materialized(
    edges: Sequence[Mapping[str, Any]],
    source_names: Mapping[str, str],
    labels: Mapping[str, EntityLabel] | None = None,
    *,
    sharing_edges: Sequence[SharingEdge] = (),
    evidence: _NetworkEvidence | None = None,
) -> dict[str, Any]:
    """Build the §39.4 network surface from the materialized ``relationship`` edges (P28.2).

    Consumes ``reconcile.materialize.read_materialized_edges`` (already reconciled through the
    P08.2 §29.3 reconciler): the three §12.2 access kinds stay separate, every edge carries its
    backing ``evidence_claim`` (no unevidenced edge, §3.1). An edge whose access kind is not one
    of the three typed kinds is honestly absent from the typed network rather than coerced.

    P35.30 (SIG-EXPORT-D21 draft / K2 §7 H-2…H-4): each edge rejoins the
    publishable claim set that evidences it (the relationship row stores one
    representative claim; ``sharing_edges`` carries the full publishable set)
    and gains the real dates/kinds/sources/currency. The literal-twin claims a
    materializer could not map to an entity (``skipped_unmapped``) join the
    emitted edge set as person-screened literal partner nodes; a withheld or
    person-shaped endpoint drops the edge whole (Part VIII).
    """
    labels = labels or {}
    evidence = evidence or _NetworkEvidence({}, {}, {}, {}, None)
    entity_claims, literal_claims, degree_claims = _sharing_edge_groups(sharing_edges)
    nodes: dict[str, dict[str, Any]] = {}
    out_edges: list[dict[str, Any]] = []
    covered: set[tuple[str, str, str]] = set()
    for e in edges:
        access_kind = str(e.get("access_kind"))
        if access_kind not in _NETWORK_ACCESS_KINDS:
            continue
        src = str(e["from_entity"])
        dst = str(e["to_entity"])
        if _edge_withheld_entity(src, labels) or _edge_withheld_entity(dst, labels):
            continue
        key = (src, dst, access_kind)
        covered.add(key)
        claims = entity_claims.get(key, [])
        _network_node(nodes, src, node_type="agency", word="Record", labels=labels)
        _network_node(nodes, dst, node_type="partner", word="Partner", labels=labels)
        _emit_network_edge(
            out_edges,
            src=src,
            dst=dst,
            access_kind=access_kind,
            direction=str(e.get("direction") or "a_to_b"),
            relation_fallback=str(e.get("edge_type") or access_kind),
            claims=claims,
            extra_claim_ids=[str(e["evidence_claim"])] if e.get("evidence_claim") else [],
            evidence=evidence,
            source_names=source_names,
            valid_from_kind=e.get("valid_from_kind"),
            valid_to_kind=e.get("valid_to_kind"),
            valid_to=e.get("valid_to"),
            extra_observed=e.get("observed_at"),
        )
    # Publishable entity-ref claims with no materialized edge (awaiting
    # materialization) still emit — the claim is publishable; only the
    # reconciled row is missing.
    for (src, dst, kind), claims in sorted(entity_claims.items()):
        if (src, dst, kind) in covered:
            continue
        if _edge_withheld_entity(src, labels) or _edge_withheld_entity(dst, labels):
            continue
        _network_node(nodes, src, node_type="agency", word="Record", labels=labels)
        _network_node(nodes, dst, node_type="partner", word="Partner", labels=labels)
        _emit_network_edge(
            out_edges,
            src=src,
            dst=dst,
            access_kind=kind,
            direction="a_to_b",
            relation_fallback=kind,
            claims=claims,
            extra_claim_ids=[],
            evidence=evidence,
            source_names=source_names,
            valid_from_kind="unknown",
            # No reconciled valid-to bound exists yet — ``unknown``, never the
            # assertion ``ongoing`` (absence of an end bound is not evidence of
            # continuation).
            valid_to_kind="unknown",
            valid_to=None,
        )
    # The literal-twin edges (K2 §2): a source-stated partner name that never
    # resolved to an entity joins the edge set — person-screened first; a
    # person-shaped literal withholds the edge whole (Part VIII, §3.4 R-8).
    for (src, literal_text, kind), claims in sorted(literal_claims.items()):
        label = _literal_partner_label(literal_text)
        if label is None:
            continue
        if _edge_withheld_entity(src, labels):
            continue
        _network_node(nodes, src, node_type="agency", word="Record", labels=labels)
        nodes.setdefault(
            literal_text,
            {
                "id": literal_text,
                "label": label,
                "type": "partner",
                "label_basis": "source_name",
            },
        )
        _emit_network_edge(
            out_edges,
            src=src,
            dst=literal_text,
            access_kind=kind,
            direction="a_to_b",
            relation_fallback=kind,
            claims=claims,
            extra_claim_ids=[],
            evidence=evidence,
            source_names=source_names,
            valid_from_kind="unknown",
            valid_to_kind="unknown",
            valid_to=None,
        )
    # Degree is a node attribute, never an edge (SIG-INGEST-043c / H-4).
    for subject, claims in sorted(degree_claims.items()):
        node = nodes.get(subject)
        if node is None:
            if _edge_withheld_entity(subject, labels):
                continue
            _network_node(
                nodes,
                subject,
                node_type="agency",
                word="Record",
                labels=labels,
            )
            node = nodes[subject]
        _degree_attribute(node, claims)
    return {"nodes": [nodes[k] for k in sorted(nodes)], "edges": out_edges, "access_paths": []}


def _map_layer(
    dataset: ShapedDataset,
    *,
    resolved: Mapping[str, Any] | None = None,
    exclude: set[str] | frozenset[str] = frozenset(),
    placements: Mapping[str, _placement.PlacementResult] | None = None,
    dedup_view: dedup.DedupView | None = None,
    emitted_members: Iterable[str] | None = None,
) -> dict[str, Any]:
    """Surface 3 — MapLayer / MapAsset / JurisdictionIndicator (§39.3).

    When a camera-site ER run has completed (``resolved`` = :func:`resolved_site_counts`,
    ADR-105), the layer describes the resolved sites with the honest N-of-M framing; otherwise
    it keeps the launch observation-level description (the honest degraded state, ADR-092).
    Assets stay one per observation-level record: each carries ONE record's own point, so no
    published point ever mixes coordinates from two sources (ADR-104/ADR-105).

    P35.47 (GQ-10): under a bound dedup view the map draws the canonical
    member of every post-collapse site — a collapsed copy never paints its
    own point (F-511's inflation ends at the emit shape); the layer
    description and the ``count_interval`` block adopt the SIG-CONF-005
    interval form. The richer per-record fields belong to MAP-01b (row 440);
    the assets carry ``site_id`` + ``n_independent_lineages`` only.
    """
    emitted = set(emitted_members or ())
    assets: list[dict[str, Any]] = []
    drawn_sites: list[str] = []
    for site in dataset.sites:
        if site.entity_id in exclude:
            # A subject with any licence-REFUSED slice never reaches a render surface (its
            # aggregate point could carry refused bytes) — it is in exclusions.json instead.
            continue
        if dedup_view is not None and site.entity_id in dedup_view.member_site:
            if site.entity_id not in emitted:
                # A collapsed copy — nested under its site's canonical row,
                # never an excess point on the map.
                continue
        res = placements.get(site.entity_id) if placements is not None else None
        # P35.19 / JUR-02b (K4 §3.3): under a placement run only a
        # ``point_in_polygon``-placed point may draw — a declared-level
        # fallback, a suspected swap/flip, a rejected point, and a guarded
        # agency centroid never paint the map. The additive
        # ``jurisdictionKey``/``placementCheck`` fields carry the honest
        # verdict on every asset (the frozen MapAsset contract admits extra
        # properties).
        draw_point = (
            site.latitude is not None
            and site.longitude is not None
            and (
                placements is None
                or (res is not None and res.placement_basis == "point_in_polygon")
            )
        )
        asset: dict[str, Any] = {
            "id": site.entity_id,
            # P35.29 (L-2): the registry label — never the entity id.
            "label": site.label or f"Surveillance camera #{hash4(site.entity_id)}",
            "jurisdiction": site.jurisdiction,
            # P35.15a / PKG-07: the declared technology slug for the map's
            # facet band; `technologyStatus` keeps an unresolved/conflicted
            # declaration honest (never a guessed class).
            "technology": site.technology,
            "technologyStatus": site.technology_status,
            "tier": site.sensitivity_tier,
            "lat": site.latitude if draw_point else None,
            "lon": site.longitude if draw_point else None,
            "precision": site.precision,
        }
        if res is not None:
            asset["jurisdictionKey"] = res.jurisdiction_key
            asset["placementCheck"] = res.placement_check
        if not draw_point:
            # An honest reason there is no point (a gap, not a guess, §3.1), in the web's
            # §9.5 absence vocabulary (`epistemic.ts#ABSENCE_KINDS`, P30.3): conflicting
            # coordinate evidence is UNRESOLVED; a record whose named source carries no
            # coordinate is NO_EVIDENCE_FOUND (the point was looked for in that record).
            # P35.19: under a placement run a withheld/suspect point is also
            # UNRESOLVED — the record HAS coordinates but the ruleset refused
            # to publish them as a point (the placementCheck names why).
            asset["locationAbsence"] = (
                "UNRESOLVED"
                if site.point_status == "conflicted" or site.latitude is not None
                else "NO_EVIDENCE_FOUND"
            )
        if dedup_view is not None and site.entity_id in dedup_view.member_site:
            # P35.47: the fields the tile contract carries — the site's shared
            # id + its declared independence count (never a merge claim; the
            # richer copy/duplicate fields are MAP-01b, row 440).
            fields = dedup_view.record_fields(site.entity_id)
            asset["site_id"] = fields["site_id"]
            asset["n_independent_lineages"] = fields["n_independent_lineages"]
            asset["n_independent_lineages_display"] = fields["n_independent_lineages_display"]
            drawn_sites.append(str(fields["site_id"]))
        assets.append(asset)
    doc: dict[str, Any]
    if resolved:
        interval = None
        if dedup_view is not None:
            map_members = {m for s in drawn_sites for m in dedup_view.site_members.get(s, ())}
            interval = dedup.interval_block(dedup_view, map_members, records=len(map_members))
        description = (
            f"{resolved['resolved_sites']} resolved device sites (clusters of the same "
            f"physical device) from {resolved['observations']} observation-level "
            f"records (dedup ratio {resolved['dedup_ratio']:.3f}), via materialized "
            "camera-site entity resolution (ADR-105). Each point shown is one "
            "record's own. Resolution rests on a provisional eval (D-R6.1-EVAL, OPEN)."
        )
        if interval is not None and "upper" in interval:
            description = (
                f"{interval['records']} camera records on the map · between "
                f"{interval['lower']} and {interval['upper']} listed cameras "
                "(SIG-CONF-005: copies collapsed for the upper bound; every "
                "possible duplicate within the declared distance merged for "
                "the lower bound). Each point shown is one record's own. "
                "Resolution rests on a provisional eval (D-R6.1-EVAL, OPEN)."
            )
        layers = [
            {
                "id": "resolved_sites",
                "label": "Resolved device sites",
                "kind": "resolved",
                "description": description,
            }
        ]
        doc = {"layers": layers, "assets": assets, "jurisdiction_indicators": []}
        if interval is not None:
            doc["count_interval"] = interval
    else:
        layers = [
            {
                "id": "observed_sites",
                "label": "Observed device sites",
                "kind": "observed",
                "description": (
                    "Observation-level device sites from named sources — N observations "
                    "across M sources, never a resolved census (SIG-RECON-058)."
                ),
            }
        ]
        doc = {"layers": layers, "assets": assets, "jurisdiction_indicators": []}
    indicators = [{"jurisdiction": j.jurisdiction} for j in dataset.jurisdictions]
    doc["jurisdiction_indicators"] = indicators
    return doc


def _network(
    dataset: ShapedDataset,
    source_names: Mapping[str, str],
    labels: Mapping[str, EntityLabel] | None = None,
    *,
    evidence: _NetworkEvidence | None = None,
) -> dict[str, Any]:
    """Surface 4 — NetworkNode / NetworkEdge (§39.4). The three §12.2 access-edge
    types are never merged; an unclassifiable edge carries no typed relationship, so
    it is honestly absent from the typed network rather than coerced into one.

    The compute-on-read fallback (ADR-092) — P35.30 routes it through the SAME
    emitter as the materialized path so both paths produce the additive D21
    fields (dates/kinds, sources, claim ids, currency); a claim-level edge that
    has not been reconciled simply carries ``valid_from_kind="unknown"`` (the
    single-snapshot rule — never an inferred start).
    """
    return _network_from_materialized(
        [],
        source_names,
        labels,
        sharing_edges=dataset.sharing_edges,
        evidence=evidence,
    )


def _freshness(dataset: ShapedDataset) -> list[dict[str, Any]]:
    """Surface 5 — FreshnessRow[] (§32.4). Straight from the shaping layer."""
    return [s.freshness_row() for s in dataset.sources]


def _coverage(
    dataset: ShapedDataset,
    *,
    materialized_coverage: Sequence[Mapping[str, Any]] = (),
    resolved_site_runs: Sequence[Mapping[str, Any]] = (),
    materialized_contradictions: Sequence[Mapping[str, Any]] = (),
    dedup_view: dedup.DedupView | None = None,
    dedup_members: Mapping[str, str] | None = None,
) -> list[dict[str, Any]]:
    """Surface 6 — CoverageMetric[] (§32.5). Named denominators, never a total (ADR-101).

    Reads the materialized §32 coverage (P28.4) when present, else the compute-on-read shaping
    metrics (ADR-092, the honest fallback for an unmaterialized spine). Then APPENDS the two
    materialized-graph counted quantities — the resolved-site framing (post-ER clusters of the
    same device, P30.2b/ADR-105) and contradictions kept visible (P28.3) — each gated on its own
    materialized input being non-empty, so an empty hosted spine shows neither a fabricated
    resolved count nor a fabricated contradiction count.
    """
    if materialized_coverage:
        base: list[dict[str, Any]] = [
            m
            for m in (coverage_metric_from_materialized(r) for r in materialized_coverage)
            if m is not None
        ]
    else:
        base = list(dataset.coverage_metrics)
    resolved = resolved_sites_metric(
        resolved_site_runs, dataset, dedup_view=dedup_view, dedup_members=dedup_members
    )
    if resolved is not None:
        base.append(resolved)
    contradictions = contradictions_visible_metric(materialized_contradictions)
    if contradictions is not None:
        base.append(contradictions)
    return base


def _coverage_specs() -> tuple[Any, ...]:
    """The ``coverage`` table's columns — the registry spec for the writers here.

    The rows are the web ``CoverageMetric`` contract (§32.5): the shaping
    path, the materialized path (``coverage_metric_from_materialized``), and
    the appended resolved-sites / contradictions-visible metrics all emit the
    same keys; the materialized path adds the excluded-class disclosure.
    """
    from .column_registry import ColumnSpec as _CS

    return (
        _CS("id", "the metric's stable id", nullable=False),
        _CS(
            "kind",
            "the §32.5 metric kind",
            nullable=False,
            declared_values=("counted_quantity", "reconciliation_ratio"),
        ),
        _CS("label", "what the metric counts", nullable=False),
        _CS(
            "value",
            "the displayed value phrase — always denominator-qualified, never a bare total",
            nullable=False,
        ),
        _CS("denominator", "the NAMED denominator (never reality)", nullable=False),
        _CS(
            "population_note",
            "the §32.5 disclosure that the true population is unknown",
            nullable=False,
        ),
        _CS(
            "is_population_total",
            "always ``false`` — a coverage metric is never a population total (SIG-METRIC-009/010)",
            dtype="boolean",
            nullable=False,
            declared_values=("false",),
        ),
        _CS(
            "exclusions",
            "the excluded-class counts — ``{conflicted, withheld, "
            "non_publishable, filtered}`` (ED-42; materialized path)",
            dtype="object",
        ),
        _CS(
            "excluded_total",
            "the excluded subjects' count — disclosed, never clamped away",
            dtype="integer",
            unit="count",
        ),
        _CS(
            "count_interval",
            "P35.47 (SIG-CONF-005): the resolved-sites count interval — "
            "``{records, lower, upper, declared_distance_m, display}``, the "
            "dep's bound computation verbatim (sparse: the resolved-sites "
            "metric only)",
            dtype="object",
        ),
    )


#: P35.39 (SIG-TRANSP-016): the ``coverage`` resource's column specs.
COVERAGE_COLUMN_SPECS = _coverage_specs()


def _watch(
    raw: Mapping[str, Any],
    *,
    dataset: ShapedDataset,
    generated_at: str,
    placement: _placement.PlacementEngine | None,
    lane_by_source: Mapping[str, Mapping[str, Any]],
    keyed_places: Sequence[Mapping[str, str]] | None = None,
) -> dict[str, Any]:
    """Surface 7 — the ``sig/watch/2`` envelope (P35.43 / K7 WX-01 / F-481).

    The §39.5 surface the claim spine now produces: ``exports.watch`` derives
    the six §5.2 kinds from the publishable ``watch_claims`` read and always
    emits the versioned envelope — an empty ``items`` list still carries the
    per-place coverage block (SIG-WATCH-D04). The dossier-index jurisdictions
    seed the coverage rows so every rendered place shows its own last-checked.

    P35.45: under a bound placement run the caller passes ``keyed_places`` —
    the canonical ``{key: jkey, slug: slug_path}`` page set — so the coverage
    rows name the same keys the dossiers occupy.
    """
    as_of = date.fromisoformat(dataset.as_of[:10]) if dataset.as_of else date.today()
    dossier_places = (
        [dict(p) for p in keyed_places]
        if keyed_places is not None
        else [
            {"key": str(j.jurisdiction), "slug": jurisdiction_slug(str(j.jurisdiction))}
            for j in dataset.jurisdictions
        ]
    )
    return build_watch_payload(
        raw,
        as_of=as_of,
        generated_at=generated_at,
        dossier_places=dossier_places,
        placement=placement,
        lane_by_source=lane_by_source,
    )


#: P37.30 (R11-K13-WX-05 / K7 §5.7): positional columns of the
#: ``evidence_subject_claims`` read (mirrors the SELECT order).
_EVIDENCE_SUBJECT_CLAIM_COLUMNS: tuple[str, ...] = (
    "artifact_id",
    "subject_id",
    "subject_key",
    "claim_id",
    "predicate_id",
    "claim_directness",
    "observed_at",
    "object_entity",
    "object_key",
)

#: The §10.5 directness classes, ranked (D1 most probative). ``D6`` is
#: non-probative — it never contributes to a score pair (the same exclusion
#: ``web/src/lib/recommender.ts#isAdmissible`` applies).
_DIRECTNESS_RANK: dict[str, int] = {"D1": 1, "D2": 2, "D3": 3, "D4": 4, "D5": 5, "D6": 6}

#: The §28.3 currency classes, ranked (C1 freshest — the web recommender's
#: ``CURRENCY_SCORE`` ordering).
_CURRENCY_RANK: dict[str, int] = {"C1": 1, "C2": 2, "C3": 3, "C4": 4}

#: The retrievability vocabulary ``web/src/lib/recommender.ts#CaptureStatus``
#: closes over — mapped from the spine's ``evidence_artifact.capture_status``
#: vocabulary plus the §17.6 ``disappeared_observed_at`` event (K7 §5.7: a
#: disappearance observed means the live document is link-rotted; the stored
#: capture stays the record, SIG-EVID-013/014). An unmapped status raises —
#: the gate only emits ``captured`` today, so a new status reaching the
#: surface unmapped is a defect that fails loud, never a silent zero.
_RETRIEVABILITY: dict[str, str] = {
    "captured": "retrievable",
    "access_restricted": "access_restricted",
    "paywalled": "paywalled",
    "link_rotted": "link_rotted",
    "not_attempted": "link_rotted",
}


def _retrievability(capture_status: str, disappeared_observed_at: Any) -> str:
    """The recommender's retrievability word for one artifact (K7 §5.7)."""
    if disappeared_observed_at not in (None, ""):
        return "link_rotted"
    try:
        return _RETRIEVABILITY[str(capture_status)]
    except KeyError:
        raise ValueError(
            f"unmapped evidence_artifact.capture_status {capture_status!r} — "
            "the recommender retrievability vocabulary covers "
            f"{sorted(_RETRIEVABILITY)}; extend the map deliberately (SIG-ENG-042)"
        ) from None


def _iso_date(value: Any) -> date | None:
    """A ``date`` from a SQL ``observed_at::text``/date/datetime value, or None."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value).strip()[:10])
    except ValueError:
        return None


def _subject_scores(
    raw: Mapping[str, Any],
    as_of_date: date,
) -> tuple[dict[str, list[dict[str, Any]]], dict[str, dict[str, set[str]]], dict[str, int]]:
    """P37.30 (K7 §5.7): per-(artifact, subject) score inputs.

    Returns ``(scores_by_artifact, neighbours, uncomputable)``:

    * ``scores_by_artifact`` — ``artifact_id → [subject_scores row]`` where each
      row carries ``subject_id``/``subject_key``, the best §10.5 directness
      class over the artifact's claims ABOUT THAT SUBJECT (D1 most probative;
      D6 never contributes), the best §28.3 currency class over the same
      claims (``reconcile.weight.currency`` at ``as_of``, never stored), and
      the subject-scoped dispute flags (``touches_open_contradiction`` /
      ``answers_open_task`` — the §39.5a inputs are "touching the subject",
      so they live on the pair, not the artifact).
    * ``neighbours`` — canonical key → neighbour canonical keys, the one-hop
      contract/agency neighbourhood K7 §5.7 names: for every bound claim
      ``(subject S, object_entity O)`` the two are mutual neighbours (the
      claim links them — a document bearing on one bears on the decision's
      subject one hop out). Canonical key = ``subject_key`` where recorded,
      else the entity id.
    * ``uncomputable`` — ``artifact_id → count`` of (artifact, subject) pairs
      whose score could not be computed (no probative directness or no
      derivable currency). They are COUNTED, never emitted — a score names
      exactly what it measures, so an uncomputable pair is an honest absence
      on the artifact row plus this recorded count (SIG-ENG-042), never a
      zeroed score.

    A pair whose only bound claims are non-probative (D6) or whose claims
    lack every currency input (no ``observed_at``, unknown predicate) is
    uncomputable. Withdrawn claims/entities never feed a score (the same
    ``policy_withdrawals`` fail-closed the watch read applies).
    """
    from reconcile.weight import currency as _cur
    from reconcile.weight import predicate_meta

    contested_claims: set[str] = set()
    contested_subjects: set[str] = set()
    for c in raw.get("materialized_contradictions") or ():
        if not isinstance(c, Mapping):
            continue
        for cid in c.get("claim_ids") or ():
            contested_claims.add(str(cid))
        if c.get("subject_id"):
            contested_subjects.add(str(c["subject_id"]))
    task_subjects: set[str] = set()
    for r in raw.get("research_tasks") or ():
        if isinstance(r, Mapping):
            status, sid = str(r.get("status") or ""), str(r.get("subject_id") or "")
        else:
            try:
                status, sid = str(r[5]), str(r[2])
            except (TypeError, IndexError):
                continue
        if status not in {"resolved", "closed", "done", "completed", "withdrawn"} and sid:
            task_subjects.add(sid)

    claims_by_pair: dict[tuple[str, str], list[dict[str, Any]]] = {}
    neighbours: dict[str, dict[str, set[str]]] = {}
    for r in raw.get("evidence_subject_claims") or ():
        d = (
            {c: r.get(c) for c in _EVIDENCE_SUBJECT_CLAIM_COLUMNS}
            if isinstance(r, Mapping)
            else dict(zip(_EVIDENCE_SUBJECT_CLAIM_COLUMNS, r, strict=False))
        )
        artifact_id = str(d.get("artifact_id") or "")
        subject_id = str(d.get("subject_id") or "")
        claim_id = str(d.get("claim_id") or "")
        if not artifact_id or not subject_id:
            continue
        # P34.19/F-337 (SIG-GOV-007): the committed publication withdrawals
        # bind score inputs exactly as they bind the watch read — a listed
        # claim or subject entity never feeds a public score.
        if policy_withdrawals.withdrawal_for_claim(claim_id) is not None:
            continue
        if policy_withdrawals.withdrawal_for_entity(subject_id) is not None:
            continue
        claims_by_pair.setdefault((artifact_id, subject_id), []).append(d)
        # One hop of the contract/agency neighbourhood (K7 §5.7): a bound
        # claim's subject and its object entity are mutual neighbours.
        skey = str(d.get("subject_key") or "") or subject_id
        oent = str(d.get("object_entity") or "")
        if oent:
            okey = str(d.get("object_key") or "") or oent
            neighbours.setdefault(skey, {"id": set(), "key": set()})
            neighbours.setdefault(okey, {"id": set(), "key": set()})
            neighbours[skey]["key"].add(okey)
            neighbours[okey]["key"].add(skey)
            neighbours[skey]["id"].add(oent)
            neighbours[okey]["id"].add(subject_id)

    scores_by_artifact: dict[str, list[dict[str, Any]]] = {}
    uncomputable: dict[str, int] = {}
    for (artifact_id, subject_id), rows in sorted(claims_by_pair.items()):
        subject_key = ""
        for d in rows:
            if d.get("subject_key"):
                subject_key = str(d["subject_key"])
                break
        best_d: str | None = None
        best_c: str | None = None
        for d in rows:
            direct = str(d.get("claim_directness") or "").strip().upper()
            # D6 is non-probative (§10.5) — never a score input.
            if direct in _DIRECTNESS_RANK and direct != "D6":
                if best_d is None or _DIRECTNESS_RANK[direct] < _DIRECTNESS_RANK[best_d]:
                    best_d = direct
            observed = _iso_date(d.get("observed_at"))
            if observed is not None:
                try:
                    meta = predicate_meta(str(d.get("predicate_id") or ""))
                    c = _cur(
                        volatility_class=str(meta.get("volatility_class", "")),
                        half_life=str(meta.get("half_life", "")),
                        observed_at=observed,
                        as_of=as_of_date,
                    )
                except Exception:  # noqa: BLE001 - underivable → not an input
                    c = ""
                if c in _CURRENCY_RANK and (
                    best_c is None or _CURRENCY_RANK[c] < _CURRENCY_RANK[best_c]
                ):
                    best_c = c
        if best_d is None or best_c is None:
            uncomputable[artifact_id] = uncomputable.get(artifact_id, 0) + 1
            continue
        pair_claims = {str(d.get("claim_id") or "") for d in rows}
        row: dict[str, Any] = {
            "subject_id": subject_id,
            "directness": best_d,
            "currency": best_c,
            "touches_open_contradiction": bool(
                subject_id in contested_subjects or pair_claims & contested_claims
            ),
            "answers_open_task": subject_id in task_subjects,
        }
        if subject_key:
            row["subject_key"] = subject_key
        scores_by_artifact.setdefault(artifact_id, []).append(row)
    for rows in scores_by_artifact.values():
        rows.sort(key=lambda r: (str(r.get("subject_key") or ""), r["subject_id"]))
    return scores_by_artifact, neighbours, uncomputable


def _evidence(
    raw: Mapping[str, Any],
    as_of: str,
    lane_by_source: Mapping[str, Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Surface 8 — EvidenceArtifact[] + ClaimView[] (§39.6). Metadata only; sealed
    captures never carry bytes (§17.5).

    P34.20 (K8 NEW-6): the row also carries the registry ``source_name``, the
    honest ``capture_classification`` (synthetic captures are run records —
    SIG-EVUI-D04), and the S-6-scrubbed ``upstream_url`` (the source's own
    link, present only where the query's effective-rights gate allows it).

    P36.51 (R11-K13-TX-08b / K8 §4.2, SIG-EVUI-004/007, SIG-TRANSP-012): the
    artifact carries its disclosure ``lane`` + Part VIII class (the same
    ``lane_by_source`` map the statements rows read — unknown sources fail to
    ``unknown``, never an assumed lane), the S-6 ``upstream`` block, and the
    recorded ``captures`` history — each capture carrying its J3 §5.3
    ``view_original`` label state (the raw-byte href stays ``None`` until the
    TX-12 archive mints a locator; a label never implies a route the release
    does not carry).

    P37.36 (R11-K13-TX-12 / J3 §6.9, SIG-TRANSP-020): the raw-ok archive
    lane's resolver — the export input may carry ``raw_hrefs``
    (``content_digest → distribution-host URL``, minted by
    :func:`exports.raw_archive.served_href_map` over the served
    ``raw/index.json`` objects). A capture whose digest the archive serves
    mints the locator on its ``download_original``/``download_redacted``
    label; anything else stays ``None`` — a label never implies a route the
    release does not carry.

    P37.30 (R11-K13-WX-05 / K7 §5.7, F-485, SIG-UI-027a): the recommender
    repair — the artifact now carries the score inputs the evidence
    recommender reads, scoped to exactly what they measure: per
    (artifact, subject) ``subject_scores`` rows (the best §10.5 D-class +
    §28.3 C-class over the artifact's claims about THAT subject, plus the
    subject-scoped dispute flags), the retrievability vocabulary mapped
    from ``capture_status`` + ``disappeared_observed_at``, and the
    envelope-level ``subject_neighbours`` one-hop map. A pair that cannot
    be computed is counted under ``build.recommender_scores`` and emitted
    nowhere — an uncomputable score fails typed, never a silent zero.
    """
    as_of_date = date.fromisoformat(as_of[:10]) if as_of else date.today()
    # P37.36: the raw-archive's served digest → distribution-host URL map
    # (absent on an export without a built archive — hrefs stay None).
    raw_hrefs = raw.get("raw_hrefs") or {}
    # P37.37 (R11-K13-EV-03 / K8 EV-03, SIG-EVUI-005/009): the claim-view
    # generator — one view per document-genre claim with an
    # ``actual_capture`` binding under the published cap, and the per-capture
    # ``fields`` map (recorded predicate → raw-value) the §4.4 field-by-field
    # diff computes over. Real captures only — never a fixture pair.
    claim_view_rows, claim_view_stats, _cap_field_maps = _claim_views.claim_views(
        raw, lane_by_source=lane_by_source
    )
    scores_by_artifact, neighbours, uncomputable = _subject_scores(raw, as_of_date)
    artifacts: list[dict[str, Any]] = []
    for r in raw.get("evidence_artifacts") or []:
        (
            artifact_id,
            source_id,
            title,
            artifact_type,
            locator,
            direct,
            capture_status,
            published,
            source_name,
            capture_class,
            upstream_url,
        ) = r[:11]
        # Column 12 (P36.51) is additive — a pre-P36.51 row shape feeds no
        # capture history and the page renders the typed empty state.
        captures_raw = r[11] if len(r) > 11 else []
        # Column 13 (P37.30) is additive — the §17.6 disappearance event the
        # retrievability map reads; a pre-P37.30 row shape degrades to None.
        disappeared_at = r[12] if len(r) > 12 else None
        sid = str(source_id)
        lane_entry = (lane_by_source or {}).get(sid) or {}
        decision = lane_entry.get("decision")
        lane = str(getattr(decision, "lane", "unknown") or "unknown")
        p8 = lane_entry.get("p8")
        upstream = _stmt.upstream_block(
            str(upstream_url) if upstream_url else None,
            lane=lane,
            gate_passed=True,  # the artifact published — the gate's own verdict
            part_viii_class=str(p8) if p8 else None,
        )
        captures: list[dict[str, Any]] = []
        for c in captures_raw or []:
            if not isinstance(c, Mapping):
                continue
            cap = {str(k): v for k, v in dict(c).items()}
            _cap_id = str(cap.get("capture_id") or "")
            if _cap_id in _cap_field_maps:
                cap["fields"] = _cap_field_maps[_cap_id]
            cap["view_original"] = _stmt.capture_view_original(
                lane=lane,
                part_viii_class=str(p8) if p8 else None,
                bytes_stored=(
                    str(cap.get("storage_tier") or "") == "public"
                    and int(cap.get("byte_size") or 0) > 0
                ),
                upstream=upstream,
                raw_href=(raw_hrefs or {}).get(str(cap.get("content_digest") or "")),
            )
            captures.append(cap)
        scores = scores_by_artifact.get(str(artifact_id)) or []
        # P37.30 (K7 §5.7, F-485): the honest headline fields. The pre-repair
        # emission stuffed ``primary_or_secondary`` into ``directness`` and the
        # EDTF publish date into ``currency`` — the NaN the recommender
        # computed over. Now ``directness`` is the best §10.5 class over the
        # artifact's bound claims (``not_recorded`` when no bound claim
        # carries one — never the primary/secondary label relabelled as a
        # class), ``currency`` the best §28.3 class at ``as_of``, and
        # ``capture_status`` the retrievability vocabulary the recommender's
        # type closes over. The spine values stay under their TRUE names —
        # ``primary_or_secondary`` and ``published_at_edtf`` — additive, never
        # dropped. ``subject_id`` names the artifact's subject only when the
        # scored set says exactly one — the ``subject_scores`` list is the
        # authoritative per-(artifact, subject) shape.
        scores_by_d = sorted(scores, key=lambda s: _DIRECTNESS_RANK[s["directness"]])
        scores_by_c = sorted(scores, key=lambda s: _CURRENCY_RANK[s["currency"]])
        best_d = scores_by_d[0]["directness"] if scores_by_d else "not_recorded"
        best_c = scores_by_c[0]["currency"] if scores_by_c else "not_recorded"
        single_subject = (
            str(scores[0].get("subject_key") or scores[0]["subject_id"]) if len(scores) == 1 else ""
        )
        artifact: dict[str, Any] = {
            "artifact_id": str(artifact_id),
            "subject_id": single_subject,
            "title": title or str(artifact_id),
            "source": sid,
            "artifact_type": str(artifact_type),
            "directness": best_d,
            "currency": best_c,
            "touches_open_contradiction": any(s["touches_open_contradiction"] for s in scores),
            "answers_open_task": any(s["answers_open_task"] for s in scores),
            "capture_status": _retrievability(str(capture_status), disappeared_at),
            "permalink": str(locator),
            "as_of": as_of,
            "lane": lane,
            "lane_basis": getattr(decision, "basis", None) or "not_recorded",
            "part_viii_class": str(p8) if p8 else None,
            "upstream": upstream,
            "captures": captures,
            # The per-(artifact, subject) score inputs (K7 §5.7): each row
            # names exactly the subject the D/C it carries is computed over —
            # the subject-scoped shape the recommender filters on.
            "subject_scores": scores,
        }
        if direct:
            artifact["primary_or_secondary"] = str(direct)
        if published:
            artifact["published_at_edtf"] = str(published)
        if disappeared_at not in (None, ""):
            artifact["disappeared_observed_at"] = str(disappeared_at)
        uncomputable_n = uncomputable.get(str(artifact_id), 0)
        if uncomputable_n:
            artifact["subject_scores_uncomputable"] = uncomputable_n
        # Optional, additive fields — absent means "not known / not allowed",
        # never a fabricated value.
        if source_name:
            artifact["source_name"] = str(source_name)
        if capture_class:
            artifact["capture_classification"] = str(capture_class)
        if upstream_url:
            artifact["upstream_url"] = str(upstream_url)
        artifacts.append(artifact)
    return {
        "artifacts": artifacts,
        # P37.37: generated views — document-genre claims with an
        # ``actual_capture`` binding under the published cap (SIG-EVUI-009).
        "claim_views": claim_view_rows,
        # The one-hop contract/agency neighbourhood (K7 §5.7): canonical
        # subject key/entity-id → the subjects one claim-hop links it to. The
        # recommender's scope is the decision's subjects PLUS this map.
        "subject_neighbours": {
            k: sorted(v["key"] | v["id"]) for k, v in sorted(neighbours.items())
        },
        "build": {
            # SIG-EVUI-009: the published cap + overflow count /evidence/
            # states verbatim.
            "claim_views": claim_view_stats,
            "recommender_scores": {
                "pairs_emitted": sum(len(v) for v in scores_by_artifact.values()),
                "pairs_uncomputable": sum(uncomputable.values()),
                "basis": (
                    "P37.30 (K7 §5.7 / F-485): per-(artifact, subject) score "
                    "inputs — the best §10.5 directness class and the best "
                    "§28.3 currency class over the artifact's claims about "
                    "THAT subject (D6 non-probative never contributes), plus "
                    "the subject-scoped dispute flags and the retrievability "
                    "vocabulary mapped from capture_status + "
                    "disappeared_observed_at (§17.6). A pair whose axes "
                    "cannot be computed is counted here and emitted nowhere — "
                    "an uncomputable score fails typed, never silently zero."
                ),
            },
        },
    }


def _corrections(raw: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Surface 9 — CorrectionEntry[] (§39.8). History never rewritten: the prior
    value stays citable at its belief-time (SIG-GOV-005)."""
    out: list[dict[str, Any]] = []
    for r in raw.get("corrections") or []:
        (
            claim_id,
            subject_id,
            predicate_id,
            raw_value,
            reason,
            revises,
            retraction,
            recorded,
            old_id,
            old_value,
            old_belief,
            old_eligible,
        ) = r
        old_id = str(old_id) if old_id else ""
        # The prior assertion's value/date surface only when that row is itself
        # publicly eligible — otherwise the entry carries the withheld marker.
        show_old = bool(old_id) and bool(old_eligible)
        out.append(
            {
                "id": str(claim_id),
                "subject_id": str(subject_id),
                "subject_label": str(subject_id),
                "what_changed": str(predicate_id),
                "corrected_at": recorded.isoformat() if hasattr(recorded, "isoformat") else "",
                "reason": str(reason or ""),
                "reported_by": "anonymous",
                "category": "retraction" if retraction else "revision",
                "outcome": "applied",
                # P32.16a (SIG-FIND-008): old/new assertion identity — the entry
                # points to BOTH the superseded claim and this successor.
                "previous_claim_id": old_id,
                "revises_claim": str(revises or ""),
                "retraction_of": str(retraction or ""),
                "previous_value": str(old_value or "") if show_old else "",
                "corrected_value": str(raw_value or ""),
                "previous_belief_date": (
                    old_belief.date().isoformat()
                    if show_old and hasattr(old_belief, "date")
                    else ""
                ),
                "previous_withheld": bool(old_id) and not show_old,
                "subject_path": f"/dossier/{subject_id}",
            }
        )
    return out


#: The honest label a queue card carries in its classification fields when the
#: task's ``task_type`` is not in the §33.2 catalog (a legacy/hand-inserted
#: row, or catalog drift). P34.12 (K11 RQ-00, C3 NEW-10): never an invented
#: ``contributor`` assignee, never an ``unknown`` effort. Mirrored verbatim by
#: the web surface (``web/src/lib/research-queue.ts``), kept in lockstep by
#: ``tests/exports/test_spine_export.py``.
NOT_YET_CLASSIFIED = "not yet classified"


def _research_queue(raw: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Surface 10 — ResearchTaskCard[] (§39.7). Every task has a testable closing
    condition (SIG-TASK-002).

    P34.12 (K11 RQ-00): the card carries the task's own ``task_id`` and its
    classification comes from the §33.2 catalog — the ``TaskType`` registry
    entry for the row's ``task_type`` supplies ``assignee_class``,
    ``effort_estimate``, ``geographic_scope`` and the permitted ``dispositions``
    (SIG-TASK-001/008). A type the catalog does not know emits
    ``not yet classified`` for those fields plus the FULL §33.4 disposition
    vocabulary — an unclassified task may reach any legal outcome, and `[]`
    would claim it can never leave the queue.
    """
    registry = _task_catalog()
    out: list[dict[str, Any]] = []
    for r in raw.get("research_tasks") or []:
        task_id, task_type, subject_id, jurisdiction_id, priority, status, disp, closing, det = r[
            :9
        ]
        # P29.2: trigger_kind/trigger_ref cite what made the detector fire — present when the
        # detector run wrote the row, absent (None) for a legacy/hand-inserted row.
        trigger_kind = r[9] if len(r) > 9 else None
        trigger_ref = r[10] if len(r) > 10 else None
        # P36.58 (RQ-01): generated_at rides the v2 card's History block.
        generated = r[11] if len(r) > 11 else None
        # P37.35 (RQ-02): the recorded predicate set the task seeks — NULL on a
        # pre-change row (trigger-derived predicate resolution stays the fallback).
        stored_preds = list(r[12]) if len(r) > 12 and r[12] else []
        spec = registry.get(str(task_type)) if str(task_type) in registry else None
        card: dict[str, Any] = {
            "task_id": str(task_id),
            "predicate_ids": stored_preds,
            "task_type": str(task_type),
            "subject_id": str(subject_id or task_id),
            "subject_label": str(subject_id or task_id),
            "closing_condition": str(closing),
            "evidence_sought": str(task_type),
            "assignee_class": (
                spec.assignee_class.value if spec is not None else NOT_YET_CLASSIFIED
            ),
            "effort_estimate": (
                spec.effort_estimate.value if spec is not None else NOT_YET_CLASSIFIED
            ),
            "geographic_scope": (
                spec.geographic_scope.value if spec is not None else NOT_YET_CLASSIFIED
            ),
            "jurisdiction": str(jurisdiction_id or ""),
            "dispositions": (
                [d.value for d in spec.dispositions]
                if spec is not None
                else [d.value for d in Disposition]
            ),
            "priority": float(priority) if priority is not None else 0.0,
            "status": str(status or "generated"),
            "detector_version": str(det or ""),
        }
        if disp:
            card["disposition"] = str(disp)
        if generated:
            card["generated_at"] = (
                generated.isoformat() if hasattr(generated, "isoformat") else str(generated)
            )
        if trigger_kind:
            card["trigger"] = {"kind": str(trigger_kind), "ref": str(trigger_ref or "")}
        out.append(card)
    return out


#: The P28.6 governance-chain segments, in chain order, with the dossier section each
#: link rides into (the frozen ``web/src/lib/dossier.ts`` ``Section``/``Row`` contract —
#: no new IA). ``chain_role`` is the value_json role the materializer stamps.
_GOVERNANCE_SEGMENTS: tuple[tuple[str, str, str], ...] = (
    ("vendor", "what_is_deployed", "Vendor / platform provider"),
    ("contract", "cost_and_expiry", "Procured under contract"),
    ("funding", "cost_and_expiry", "Funded by"),
    ("policy", "policy", "Governing policy"),
    ("oversight", "accountability_events", "Oversight"),
)


def _governance_by_jurisdiction(
    dataset: ShapedDataset, accountability_links: Sequence[Mapping[str, Any]]
) -> dict[str, dict[str, list[Mapping[str, Any]]]]:
    """Attribute each materialized accountability link to a jurisdiction, by chain role.

    The honest bridge: a link is attributed to a jurisdiction ONLY when its
    ``deployment_id`` matches a shaped site's ``subject_id`` (the deployment is a
    geolocated site subject in that bucket). A link whose deployment cannot be proven to
    sit in a jurisdiction is left unattributed — never guessed onto a dossier. Returns
    ``{jurisdiction: {chain_role: [link, ...]}}``.
    """
    site_jurisdiction: dict[str, str] = {}
    for site in dataset.sites:
        # First writer wins deterministically (sites are ordered); a conflicted site keeps
        # its first bucket — attribution is best-effort and never fabricated. The site's
        # ``entity_id`` is the deployment/subject entity the accountability link anchors on.
        site_jurisdiction.setdefault(str(site.entity_id), site.jurisdiction)
    out: dict[str, dict[str, list[Mapping[str, Any]]]] = {}
    for link in accountability_links:
        juris = site_jurisdiction.get(str(link.get("deployment_id")))
        if juris is None:
            continue
        role = str(link.get("chain_role") or "")
        out.setdefault(juris, {}).setdefault(role, []).append(link)
    return out


def _governance_row(link: Mapping[str, Any], label: str) -> dict[str, Any]:
    """One governance-chain link as a frozen ``Row`` — always citing its claims (§3.1)."""
    claims = ", ".join(str(c) for c in (link.get("establishing_claims") or ())) or "(none)"
    via_bits = []
    if link.get("via_org"):
        via_bits.append(f"via operator org {link['via_org']}")
    if link.get("via_contract"):
        via_bits.append(f"via contract {link['via_contract']}")
    via = f" ({'; '.join(via_bits)})" if via_bits else ""
    # P36.14 (SIG-RECON-052): the row IS an inference — it carries the typed
    # marker fields (``inferred``/``layer: "L4"``), not only the prose note, so
    # every consumer can branch on it. The web ``Row`` renders the
    # ``sig-inferred`` chip off these fields.
    return mark_inferred(
        {
            "label": label,
            "value": str(link.get("object_id")),
            "note": (
                f"Derived accountability link (L4 inference, confidence "
                f"{link.get('confidence', 'probable')}){via}; established by claim(s) {claims} "
                "— procured ≠ deployed (§3.1)."
            ),
        }
    )


def _governance_chain_field(
    slug: str, by_role: Mapping[str, Sequence[Mapping[str, Any]]]
) -> dict[str, Any]:
    """The structured per-dossier governance chain, with honest gaps for empty segments.

    Additive to the dossier JSON: each of the five chain segments lists its evidenced
    links (object + establishing claims + confidence) or is marked ``not_researched`` —
    the honest gap the ticket demands, never a fabricated link.
    """
    segments: dict[str, Any] = {}
    for role, _section, _label in _GOVERNANCE_SEGMENTS:
        links = list(by_role.get(role, ()))
        if links:
            segments[role] = {
                "status": "evidenced",
                "links": [
                    # P36.14 (SIG-RECON-052): each emitted chain link is an L4
                    # derived fact — it carries the typed ``inferred``/``layer``
                    # marker, not only the "Derived" prose.
                    mark_inferred(
                        {
                            "object_id": str(link.get("object_id")),
                            "object_type": link.get("object_type"),
                            "confidence": link.get("confidence", "probable"),
                            "establishing_claims": [
                                str(c) for c in (link.get("establishing_claims") or ())
                            ],
                            "via_org": link.get("via_org"),
                            "via_contract": link.get("via_contract"),
                        }
                    )
                    for link in links
                ],
            }
        else:
            segments[role] = {
                "status": "not_researched",
                "links": [],
                "note": (
                    f"No evidenced {role} link for a resolved deployment in this "
                    "jurisdiction — an honest gap, not an absence of one (§3.1)."
                ),
            }
    return {"subject_id": f"jurisdiction:{slug}", "segments": segments}


#: coverage_record ``absence_kind`` (§32.1/SIG-METRIC-002) → the web ``Gap.kind``
#: (§9.5/SIG-UI-007). ``not_applicable`` is not an unknown — it drops out.
_COVERAGE_ABSENCE_TO_GAP_KIND: dict[str, str | None] = {
    "not_researched": "NOT_RESEARCHED",
    "searched_not_found": "NO_EVIDENCE_FOUND",
    "evidence_of_absence": "EVIDENCE_OF_ABSENCE",
    "not_applicable": None,
}


class _CoverageGapIndex:
    """D-P37.68d-3: the gap-bearing ``coverage_record`` rows, indexed once per build.

    ``_coverage_gaps`` attributes a row to a dossier when the row's jurisdiction
    label equals the dossier's jurisdiction or its subject is one of the
    dossier's subjects. Scanning every national coverage row for every keyed
    dossier page is rows x pages; this index lets a page visit only the rows
    that can match, in their original order, so the emitted gaps are
    identical to the full scan.
    """

    def __init__(
        self,
        coverage_rows: Sequence[Mapping[str, Any]],
        entity_label_by_id: Mapping[str, str],
    ) -> None:
        self.rows: list[tuple[Mapping[str, Any], str, str]] = []
        self.by_label: dict[str, list[int]] = {}
        self.by_subject: dict[str, list[int]] = {}
        for row in coverage_rows:
            kind = _COVERAGE_ABSENCE_TO_GAP_KIND.get(str(row.get("absence_kind") or ""))
            if kind is None:
                continue  # a metric row or a not_applicable row is not a gap
            i = len(self.rows)
            subject = str(row.get("subject_id") or "")
            self.rows.append((row, kind, subject))
            label = entity_label_by_id.get(str(row.get("jurisdiction_id") or ""))
            if label is not None:
                self.by_label.setdefault(label, []).append(i)
            self.by_subject.setdefault(subject, []).append(i)

    def candidates(
        self, jurisdiction: str, subjects: Iterable[str]
    ) -> list[tuple[Mapping[str, Any], str, str]]:
        idx = set(self.by_label.get(jurisdiction, ()))
        for s in subjects:
            hit = self.by_subject.get(s)
            if hit:
                idx.update(hit)
        return [self.rows[i] for i in sorted(idx)]


def _coverage_gaps(
    jurisdiction: str,
    coverage_rows: Sequence[Mapping[str, Any]],
    *,
    entity_label_by_id: Mapping[str, str],
    site_jurisdiction: Mapping[str, str],
    subject_key: str | None = None,
    index: _CoverageGapIndex | None = None,
) -> list[dict[str, Any]]:
    """Evidence-backed dossier gaps (P32.17, SIG-DOS-001): negative-space
    ``coverage_record`` rows become first-class gaps with their absence kind and
    the named searched sources — replacing the former hardcoded "Data-sharing
    partners / NOT_RESEARCHED" row that minted the same generic gap on every
    jurisdiction regardless of evidence. A spine with no recorded absences emits
    zero gaps (honest absence, never a fabricated field state).
    """
    subjects_in_jurisdiction = {eid for eid, j in site_jurisdiction.items() if j == jurisdiction}
    if index is None:
        index = _CoverageGapIndex(coverage_rows, entity_label_by_id)
    out: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    # Every candidate satisfies the attribution test (label match or subject
    # membership) by construction, in original row order.
    for row, kind, subject in index.candidates(jurisdiction, subjects_in_jurisdiction):
        predicate = str(row.get("predicate_id") or "unrecorded_field")
        key = (predicate, kind)
        if key in seen:
            continue
        seen.add(key)
        searched = [str(s) for s in (row.get("sources_searched") or ()) if s]
        gap: dict[str, Any] = {
            "label": predicate.replace("_", " "),
            "kind": kind,
            # P35.18 (JUR-02a): ``jurisdiction`` is the declared-scheme bucket
            # key — the subject id slugs the KEY, never a bare value.
            # P35.45: keyed dossiers pass ``subject_key`` so the emitted id is
            # the canonical ``jurisdiction:<jkey>`` form, never a slug.
            "subject_id": subject
            or f"jurisdiction:{subject_key or jurisdiction_slug(jurisdiction)}",
            "predicate_id": predicate,
            "note": "Recorded negative-space coverage finding (§32.1).",
        }
        if searched:
            gap["sources_searched"] = searched
        out.append(gap)
    return out


def _dossiers(
    dataset: ShapedDataset,
    as_of: str,
    belief: datetime | None,
    *,
    accountability_links: Sequence[Mapping[str, Any]] = (),
    coverage_rows: Sequence[Mapping[str, Any]] = (),
    entity_label_by_id: Mapping[str, str] | None = None,
    lifecycle_events: Mapping[str, Sequence[Any]] | None = None,
) -> list[dict[str, Any]]:
    """Surfaces 1 + 2 — the dossier index / per-jurisdiction dossiers (§39.2).

    One dossier per publishable jurisdiction bucket (incl. the honest ``unresolved``
    bucket), in the frozen ``web/src/lib/dossier.ts`` ``Dossier`` contract. Every
    published count is denominated (§32) and gaps stay first-class (§3.1) — nothing
    fabricated, nothing collapsed.

    P28.6: when materialized accountability links exist (P28.6), each dossier is enriched
    with the deployment→vendor→contract→funding→policy→oversight governance chain — rows
    riding the frozen ``Section``/``Row`` contract (no new IA), each citing its
    establishing claims, plus a structured ``governance_chain`` field with honest gaps.
    An unmaterialized spine (no links) leaves the dossier exactly as before (honest
    degrade — the surface plumbing is P28.5's; this only fills it where evidence exists).
    """
    echo = _as_of_echo(as_of, belief)
    governance = _governance_by_jurisdiction(dataset, accountability_links)
    # P35.29 (K2 §3/L-1): jurisdiction attribution reads the shared label
    # registry — a row's ``jurisdiction_id`` entity label is looked up, never
    # the raw identifier value and never guessed from the id.
    label_by_id: dict[str, str] = dict(entity_label_by_id or {})
    site_jurisdiction = {str(s.entity_id): s.jurisdiction for s in dataset.sites}
    dossiers: list[dict[str, Any]] = []
    for group in dataset.jurisdictions:
        # P35.18 (JUR-02a): the dossier slug derives from the declared-scheme
        # jurisdiction KEY (``iso3166-2:US-OK`` → ``iso3166-2-us-ok``), never
        # a bare asserted value.
        slug = jurisdiction_slug(group.jurisdiction)
        by_role = governance.get(group.jurisdiction, {})
        # Governance-chain rows, keyed by the dossier section they ride into.
        gov_rows: dict[str, list[dict[str, Any]]] = {}
        for role, section_id, label in _GOVERNANCE_SEGMENTS:
            for link in by_role.get(role, ()):
                gov_rows.setdefault(section_id, []).append(_governance_row(link, label))
        sections: list[dict[str, Any]] = []
        for section_id in _DOSSIER_SECTIONS:
            section: dict[str, Any] = {"section_id": section_id}
            rows: list[dict[str, Any]] = []
            if section_id == "what_is_deployed":
                rows.append(
                    {
                        "label": "Geolocated site observations",
                        "value": group.sites.phrase(),
                        "note": (
                            "Observation-level count from named sources — not a "
                            "resolved device census (SIG-RECON-058)."
                        ),
                    }
                )
            elif section_id == "where_the_hardware_is":
                rows.append(
                    {
                        "label": "Publishable subjects in this jurisdiction",
                        "value": group.subjects,
                    }
                )
            elif section_id == "how_we_know_this":
                rows.append(
                    {
                        "label": "Sources",
                        "value": ", ".join(group.source_ids) or "(none recorded)",
                    }
                )
            elif section_id == "timeline" and lifecycle_events:
                # P37.9 (R11-DATA-05): the dossier's lifecycle timeline —
                # event-log transitions decide where they speak once
                # (SIG-RECON-039); fuzzy windows stay marked unordered
                # (SIG-RECON-040); only subjects placed in this bucket emit
                # rows (unattributed subjects are never guessed here).
                subjects_here = {
                    s.entity_id for s in dataset.sites if s.jurisdiction == group.jurisdiction
                }
                rows.extend(
                    lifecycle_timeline.dossier_timeline_rows(
                        subjects_here,
                        lifecycle_events,
                        label_by_id=label_by_id,
                        as_of_edtf=as_of,
                    )
                )
            rows.extend(gov_rows.get(section_id, ()))
            if rows:
                section["rows"] = rows
            sections.append(section)
        # Evidence-backed gaps only (P32.17/SIG-DOS-001): the recorded coverage
        # absences for this jurisdiction, plus conflicted-subject rows — never a
        # hardcoded generic gap.
        gaps = _coverage_gaps(
            group.jurisdiction,
            coverage_rows,
            entity_label_by_id=label_by_id,
            site_jurisdiction=site_jurisdiction,
        )
        if group.conflicted_subjects:
            gaps.append(
                {
                    "label": "Subjects with conflicting coordinate evidence",
                    "kind": "UNRESOLVED",
                    "subject_id": f"jurisdiction:{slug}",
                    "predicate_id": "camera_latitude",
                }
            )
        dossier: dict[str, Any] = {
            # P32.17 (SIG-DOS-003): the §39.2 inventory overview is marked so it
            # can never be mistaken for a reviewed research-dossier portfolio.
            "kind": "inventory_overview",
            "slug": slug,
            "subject_label": f"Surveillance infrastructure — {group.jurisdiction}",
            "jurisdiction": group.jurisdiction,
            "asOf": echo,
            "rulesetVersion": SHAPING_SCHEMA_VERSION,
            "sections": sections,
            "gaps": gaps,
            "source_families": list(group.source_ids),
            # The three action blocks (SIG-UI-014a) in their FULL contract shape with every
            # field explicitly UNKNOWN (null / []) — the spine holds no authorization /
            # termination / legal-regime facts for a jurisdiction yet. An empty object made
            # the web render "no" for auto-renewal (a fabricated fact) and crash on
            # `disclosure_duties.length` (P30.3).
            "authorization": dict(_UNKNOWN_AUTHORIZATION),
            "termination": dict(_UNKNOWN_TERMINATION),
            "legal_regime": {**_UNKNOWN_LEGAL_REGIME, "disclosure_duties": []},
        }
        # Only attach the governance chain where it is materialized for this jurisdiction;
        # an unmaterialized spine leaves the dossier byte-identical (honest degrade, P28.5).
        if by_role:
            dossier["governance_chain"] = _governance_chain_field(slug, by_role)
        dossiers.append(dossier)
    return dossiers


#: The web ``dossier.ts`` action-block contracts with every field explicitly unknown.
_UNKNOWN_AUTHORIZATION: dict[str, Any] = {
    "approving_body": None,
    "vote": None,
    "consent_agenda": None,
    "public_comment": None,
    "date": None,
}
_UNKNOWN_TERMINATION: dict[str, Any] = {
    "auto_renews": None,
    "notice_window_days": None,
    "expiry_date": None,
}
_UNKNOWN_LEGAL_REGIME: dict[str, Any] = {
    "state_statute": None,
    "local_ordinance": None,
    "disclosure_duties": [],
}


def _dossier_index(dossiers: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            "slug": d["slug"],
            "subject_label": d["subject_label"],
            "jurisdiction": d["jurisdiction"],
            "asOf": d["asOf"],
        }
        for d in dossiers
    ]


# --------------------------------------------------------------------------- #
# P35.45 — keyed dossiers, index v2, the unplaced report, the migration maps   #
# --------------------------------------------------------------------------- #

DOSSIER_SCHEMA_V2 = "sig.dossier/2"
DOSSIER_INDEX_SCHEMA_V2 = "sig.dossier-index/2"
JURISDICTION_KEY_MAP_SCHEMA = "sig.jurisdiction-key-map/1"
SLUG_HISTORY_SCHEMA = "sig.jurisdiction-slug-history/1"
UNPLACED_REPORT_SCHEMA = "sig.unplaced-report/1"
DBRIGHT_REREVIEW_SCHEMA = "sig.dbright-rereview/1"

_DBRIGHT_LICENSE = "LicenseRef-OperatorAccepted-DBRight"

#: The publication engine's code vocabulary (``policy/data/jurisdictions.toml``
#: + ``jurisdiction_adapters.toml``) predates ISO keying — the UK sits under
#: ``UK`` there while D-K4-7's wire ``jurisdictionCode`` is the ISO alpha-2
#: ``GB``. One named alias, applied loudly (the dossier reports the code
#: actually evaluated); an unmapped country still lands on the conservative
#: default.
_PUBLICATION_CODE_ALIAS: dict[str, str] = {"GB": "UK"}


def _publication_block(country_a2: str | None) -> dict[str, Any]:
    """The dossier's D-K4-7 publication posture.

    ``jurisdictionCode`` is the COUNTRY's ISO alpha-2 — never the leaf's
    code, never a guessed value. A country with no publication adapter
    evaluates under the conservative profile: public-employee names are
    withheld (``publication_permitted``'s unknown-jurisdiction default),
    never invented and never exposed.
    """
    from policy.jurisdiction import adapters as _adapters
    from policy.publication import publication_permitted

    code = str(country_a2 or "")
    eval_code = _PUBLICATION_CODE_ALIAS.get(code, code)
    adapter = _adapters().get(eval_code)
    names_ok = publication_permitted(eval_code, eval_code, is_public_employee_name=True)
    return {
        "jurisdictionCode": code or None,
        "publication_jurisdiction": eval_code,
        "adapter_code": adapter.code if adapter is not None else None,
        "profile": adapter.publication_profile if adapter is not None else None,
        "conservative_default": adapter is None,
        "public_employee_names_publishable": names_ok,
        "note": (
            None
            if adapter is not None
            else (
                "no publication adapter for this country — the conservative "
                "profile applies and public-employee names are withheld (D-K4-7)"
            )
        ),
    }


def _chain_links(
    info: dossier_keys.KeyedJurisdiction,
    keyed: dossier_keys.KeyedRegistry,
) -> list[dict[str, Any]]:
    """The root-first breadcrumb rows — name + path per ancestor (the
    page's breadcrumb and the index's parent display read the same list)."""
    rows: list[dict[str, Any]] = []
    for a in info.chain:
        kj = keyed.keys.get(a)
        rows.append(
            {
                "jkey": a,
                "name": kj.name if kj is not None else a,
                "level": kj.level if kj is not None else None,
                "slug_path": kj.slug_path if kj is not None else None,
            }
        )
    return rows


def _nonsite_place_keys(
    packets: Sequence[Mapping[str, Any]] | None,
    rows: Sequence[Mapping[str, Any]],
) -> set[str]:
    """D-K4-3's "any US place with non-site evidence": research-dossier
    packet jurisdictions resolved through ``lookup@1`` at municipality level.
    An unmatched or ambiguous name mints NOTHING — the honest absence, never
    a guessed place. Only US places qualify (the decision's own scope)."""
    from .jurisdictions import lookup

    out: set[str] = set()
    for packet in packets or ():
        name = str(packet.get("jurisdiction") or "").strip()
        if not name:
            continue
        hits = lookup(rows, name, level="municipality")
        if len(hits) != 1:
            continue
        jkey = str(hits[0]["jkey"])
        row = next((r for r in rows if str(r["jkey"]) == jkey), None)
        parent = row.get("parent") if row else None
        # Only US Census places — the row's parent is a US admin-1 key.
        if isinstance(parent, str) and parent.startswith("iso3166-2:US-"):
            out.add(jkey)
    return out


def _freshness_bounds(acc: dossier_sources._DossierAcc) -> dict[str, Any]:
    """Newest last-seen / oldest first-seen over the dossier's sighted claims
    (the same instants the source rows carry — never re-derived)."""
    first = min(
        (s.first_seen_at for rows in acc.claims.values() for s in rows if s.first_seen_at),
        default=None,
    )
    last = max(
        (s.last_seen_at for rows in acc.claims.values() for s in rows if s.last_seen_at),
        default=None,
    )
    return {
        "oldest_first_seen": first.isoformat() if first else None,
        "newest_last_seen": last.isoformat() if last else None,
    }


def _techs_of(acc: dossier_sources._DossierAcc) -> list[str] | str:
    """The dossier's declared technology slugs — ``"not typed yet"`` unless
    a placed record carries a resolved technology (the index's honest cell)."""
    techs: set[str] = set()
    for sacc in acc.by_source.values():
        for subj in sacc.placed_subjects:
            techs.update(sacc.techs.get(subj) or ())
    return sorted(techs) if techs else "not typed yet"


def _keyed_dossier_docs(
    dataset: ShapedDataset,
    as_of: str,
    belief: datetime | None,
    *,
    plan: dossier_sources.DossierContributionPlan,
    keyed: dossier_keys.KeyedRegistry,
    pages: Mapping[str, str],
    accountability_links: Sequence[Mapping[str, Any]],
    coverage_rows: Sequence[Mapping[str, Any]],
    entity_label_by_id: Mapping[str, str],
    source_names: Mapping[str, str],
    lifecycle_events: Mapping[str, Sequence[Any]] | None = None,
) -> list[dict[str, Any]]:
    """The P35.45 keyed dossier set — one doc per D-K4-3 page key.

    Figures read the shared contribution accumulation (the placed leg), the
    section/gap/governance scaffolding rides the frozen ``Dossier`` contract,
    and ``rollup``/``children`` carry the conserved parent↔child arithmetic:
    a parent's placed count is its own leaf records plus every registry
    child's placed count — asserted, never re-derived downstream.
    """
    echo = _as_of_echo(as_of, belief)
    # deployment subject → leaf dossier key — the governance chain attributes
    # to the dossier the deployment was actually placed under.
    leaf_of: dict[str, str] = {}
    for key, acc in plan.dossiers.items():
        if key == dossier_keys.UNPLACED:
            continue
        for s in acc.leaf_subjects:
            leaf_of[s] = key
    gov_by_key: dict[str, dict[str, list[Mapping[str, Any]]]] = {}
    for link in accountability_links:
        gov_key = leaf_of.get(str(link.get("deployment_id")))
        if gov_key is None:
            continue  # unproven placement → unattributed, never guessed
        gov_by_key.setdefault(gov_key, {}).setdefault(str(link.get("chain_role") or ""), []).append(
            link
        )

    gap_index = _CoverageGapIndex(coverage_rows, entity_label_by_id)
    docs: list[dict[str, Any]] = []
    for jkey in sorted(pages):
        info = keyed.keys[jkey]
        acc = plan.dossiers.get(jkey) or dossier_sources._DossierAcc(key=jkey)
        placed_n = len(acc.placed_subjects)
        leaf_n = len(acc.leaf_subjects)
        appearing_n = len(acc.subjects)
        by_role = gov_by_key.get(jkey, {})

        # Sections — the §39.2 twelve, populated from the placed leg.
        gov_rows: dict[str, list[dict[str, Any]]] = {}
        for role, section_id, label in _GOVERNANCE_SEGMENTS:
            for link in by_role.get(role, ()):
                gov_rows.setdefault(section_id, []).append(_governance_row(link, label))
        sections: list[dict[str, Any]] = []
        for section_id in _DOSSIER_SECTIONS:
            section: dict[str, Any] = {"section_id": section_id}
            srows: list[dict[str, Any]] = []
            if section_id == "what_is_deployed":
                srows.append(
                    {
                        "label": "Geolocated site observations",
                        "value": len(acc.placed_point_subjects),
                        "note": (
                            "Observation-level records placed here by point — "
                            "not a resolved device census (SIG-RECON-058)."
                        ),
                    }
                )
            elif section_id == "where_the_hardware_is":
                srows.append(
                    {
                        "label": "Published records placed here",
                        "value": placed_n,
                        "note": (
                            "Distinct records whose placement chain contains "
                            "this key (placed leg, K4 §5.2)."
                        ),
                    }
                )
                srows.append(
                    {
                        "label": "…placed only at this level",
                        "value": leaf_n,
                        "note": "Chain leaf is this key — the additive roll-up term.",
                    }
                )
                if appearing_n != placed_n:
                    srows.append(
                        {
                            "label": "Also appearing (declared here)",
                            "value": appearing_n - placed_n,
                            "note": (
                                "Records that DECLARED this jurisdiction but "
                                "placed elsewhere — the disagreement stays "
                                "visible on both sides."
                            ),
                        }
                    )
            elif section_id == "how_we_know_this":
                names = sorted(str(source_names.get(sid) or sid) for sid in acc.by_source)
                srows.append(
                    {
                        "label": "Sources",
                        "value": ", ".join(names) or "(none recorded)",
                    }
                )
            elif section_id == "timeline" and lifecycle_events:
                # P37.9 (R11-DATA-05): lifecycle events on the dossier's placed
                # member subjects, resolved through reconcile.lifecycle —
                # event-log transitions decide (SIG-RECON-039), indeterminate
                # windows stay marked unordered (SIG-RECON-040), and the two
                # owned SIG-ONTO-065 soft-constraint flags surface as rows.
                srows.extend(
                    lifecycle_timeline.dossier_timeline_rows(
                        acc.placed_subjects,
                        lifecycle_events,
                        label_by_id=entity_label_by_id,
                        as_of_edtf=as_of,
                    )
                )
            srows.extend(gov_rows.get(section_id, ()))
            if srows:
                section["rows"] = srows
            sections.append(section)

        # Gaps — the recorded coverage absences attributed to this dossier's
        # placed subjects, plus the conflicted-subjects row. subject_id is
        # re-keyed to the canonical ``jurisdiction:<jkey>`` form (P35.45).
        placed_subject_scope = {s: jkey for s in acc.placed_subjects}
        gaps = _coverage_gaps(
            jkey,
            coverage_rows,
            entity_label_by_id=entity_label_by_id,
            site_jurisdiction=placed_subject_scope,
            subject_key=jkey,
            index=gap_index,
        )
        conflicted = {
            s
            for sacc in acc.by_source.values()
            for s in sacc.conflicted
            if s in acc.placed_subjects
        }
        if conflicted:
            gaps.append(
                {
                    "label": "Subjects with conflicting coordinate evidence",
                    "kind": "UNRESOLVED",
                    "subject_id": f"jurisdiction:{jkey}",
                    "predicate_id": "camera_latitude",
                }
            )

        child_keys = list(keyed.children.get(jkey) or ())
        children: list[dict[str, Any]] = [
            {
                "jkey": c,
                "slug_path": keyed.keys[c].slug_path,
                "name": keyed.keys[c].name,
                "level": keyed.keys[c].level,
                "records": len(
                    (plan.dossiers.get(c) or dossier_sources._DossierAcc(key=c)).placed_subjects
                ),
                "records_placed_only_here": len(
                    (plan.dossiers.get(c) or dossier_sources._DossierAcc(key=c)).leaf_subjects
                ),
                "page": c in pages,
                "href": (f"/dossier/{keyed.keys[c].slug_path}/" if c in pages else "/map/"),
            }
            for c in child_keys
        ]
        # SIG-JUR-D07's roll-up conservation, realised under keyed dossiers:
        # every placed record's chain ends at exactly ONE leaf, so the placed
        # total partitions as own-leaf + Σ over the leaf keys this dossier's
        # members land at. NOT Σ children.records — a record whose chain
        # spans two registry siblings (a county and a place under one state)
        # counts on both, and a record whose leaf is not a registry child
        # of this key (a US place's registry parent is the state while its
        # located chain passes through the county) still belongs below.
        leaf_rows: list[dict[str, Any]] = []
        for leaf_jkey, subs in sorted(acc.leaf_members.items()):
            leaf_info = keyed.keys.get(leaf_jkey)
            leaf_rows.append(
                {
                    "jkey": leaf_jkey,
                    "name": (leaf_info.name if leaf_info is not None else leaf_jkey),
                    "slug_path": (leaf_info.slug_path if leaf_info is not None else None),
                    "records": len(subs),
                    "page": leaf_jkey in pages,
                }
            )
        below_n = sum(int(r["records"]) for r in leaf_rows)
        conserved = placed_n == leaf_n + below_n

        by_source_placed = {
            sid: len(sacc.placed_subjects)
            for sid, sacc in sorted(acc.by_source.items())
            if sacc.placed_subjects
        }
        overlap = sum(by_source_placed.values()) != placed_n
        parent = keyed.keys.get(info.parent) if info.parent else None

        doc: dict[str, Any] = {
            "schema": DOSSIER_SCHEMA_V2,
            "kind": "inventory_overview",
            "slug": info.slug_path,
            "slug_path": info.slug_path,
            "subject_label": (f"Surveillance infrastructure — {keyed.display_name(jkey)}"),
            # The canonical key is the machine identity; ``name``/``display``
            # carry what a person reads (K4 §5.2 — name first, code secondary).
            "jurisdiction": jkey,
            "jurisdiction_key": jkey,
            "jurisdictionCode": info.country_a2,
            "level": info.level,
            "name": info.name,
            "display_name": keyed.display_name(jkey),
            "display": {
                "name": info.name,
                "parent_name": parent.name if parent is not None else None,
                "level": info.level,
                "code": info.code,
                "scheme": info.scheme,
            },
            "parent_jkey": info.parent,
            "parent_slug_path": parent.slug_path if parent is not None else None,
            "chain": _chain_links(info, keyed),
            "boundary_vintage": info.vintage,
            "registry_note": info.note,
            "page_threshold_basis": pages[jkey],
            "placement_rules": _placement.PLACEMENT_RULESET,
            "publication": _publication_block(info.country_a2),
            "asOf": echo,
            "rulesetVersion": SHAPING_SCHEMA_VERSION,
            "sections": sections,
            "gaps": gaps,
            "source_families": sorted(acc.by_source),
            "sources": [
                {
                    "source_id": sid,
                    "name": str(source_names.get(sid) or sid),
                    "records": len(sacc.subjects),
                    "records_placed": len(sacc.placed_subjects),
                }
                for sid, sacc in sorted(
                    acc.by_source.items(), key=lambda kv: (-len(kv[1].placed_subjects), kv[0])
                )
            ],
            "rollup": {
                "records": placed_n,
                "records_placed_only_here": leaf_n,
                "records_placed_below": below_n,
                "records_appearing": appearing_n,
                # The leaf-key partition: every placed member's chain ends at
                # exactly one leaf — this dossier itself or one of these.
                "by_leaf": leaf_rows,
                "children": [
                    {"jkey": c["jkey"], "slug_path": c["slug_path"], "records": c["records"]}
                    for c in children
                ],
                "by_source": by_source_placed,
                # The by_source legs overlap when a record's sources differ —
                # the same honesty the sig.dossier-sources/1 sum_rule carries.
                "by_source_sum_rule": "distinct" if overlap else "sum",
                "conserved": conserved,
                # P35.47 (SIG-CONF-005): the dossier's count interval beside
                # the conserved roll-up — the member record count plus
                # ``[lower, upper]`` listed cameras from the shared dep bound
                # computation (``not_evaluable`` when the run is absent).
                "count_interval": plan.dedup_intervals.get(
                    jkey,
                    {"records": placed_n, "not_evaluable": "no interval computed"},
                ),
                "dossier_inflation_vs_lineage_roots": plan.dedup_inflation.get(
                    jkey,
                    {"published_rows": placed_n, "not_evaluable": "no interval computed"},
                ),
                "note": (
                    "records == records_placed_only_here + records_placed_below "
                    "(Σ by_leaf.records) — each placed record's chain ends at "
                    "exactly one leaf, so the leaf partition is conserved by "
                    "construction. The children table lists registry children "
                    "with each child's own placed total — a record counts on "
                    "every chain ancestor, so child totals never sum."
                ),
            },
            "children": children,
            "disagreements": {
                "declared_here_located_elsewhere": sum(acc.located_elsewhere_pairs.values()),
                "located_here_declared_elsewhere": sum(acc.declared_elsewhere_pairs.values()),
            },
            "links": {
                "self": f"/dossier/{info.slug_path}/",
                "print": (
                    f"/dossier/{info.slug_path}/print/"
                    if info.level in dossier_sources.RUNS_FILE_LEVELS
                    else None
                ),
                "json": f"/dossier/{info.slug_path}.json",
                "sources": f"web/dossier_sources/{info.slug_path}.json",
                "map": "/map/",
                "provenance": info.slug_path,
                "record_list": None,  # release-bound — no latest tree exists at export time
            },
            "authorization": dict(_UNKNOWN_AUTHORIZATION),
            "termination": dict(_UNKNOWN_TERMINATION),
            "legal_regime": {**_UNKNOWN_LEGAL_REGIME, "disclosure_duties": []},
        }
        if by_role:
            doc["governance_chain"] = _governance_chain_field(jkey, by_role)
        docs.append(doc)
    return docs


def _dossier_index_v2(
    docs: Sequence[Mapping[str, Any]],
    *,
    plan: dossier_sources.DossierContributionPlan,
    keyed: dossier_keys.KeyedRegistry,
    pages: Mapping[str, str],
    release: Mapping[str, Any],
    as_of: str,
    generated_at: str,
    boundary_pack: Mapping[str, Any] | None,
    measurement: Mapping[str, Any] | None,
) -> dict[str, Any]:
    """``web/dossiers/index.json`` — the ``sig.dossier-index/2`` index.

    One row per page dossier carrying parity with its dossier JSON (the same
    accumulated numbers — never a second pass). ``unplaced`` is a SIBLING
    block, never a dossier row: the report is excluded from jurisdiction
    counts and place facets by construction (K4 §5.2).
    """
    rows: list[dict[str, Any]] = []
    by_key = {str(d["jurisdiction_key"]): d for d in docs}
    for jkey in sorted(pages):
        info = keyed.keys[jkey]
        doc = by_key[jkey]
        acc = plan.dossiers.get(jkey) or dossier_sources._DossierAcc(key=jkey)
        srcs = doc["sources"]
        parent = keyed.keys.get(info.parent) if info.parent else None
        kids = doc["children"]
        rows.append(
            {
                "slug": info.slug_path,
                "slug_path": info.slug_path,
                "jkey": jkey,
                "jurisdiction": jkey,
                "jurisdictionCode": info.country_a2,
                "subject_label": doc["subject_label"],
                "name": info.name,
                "display_name": doc["display_name"],
                "parent_name": parent.name if parent is not None else None,
                "parent_jkey": info.parent,
                "parent_slug_path": parent.slug_path if parent is not None else None,
                "level": info.level,
                "code": info.code,
                "scheme": info.scheme,
                "asOf": doc["asOf"],
                "records": len(acc.placed_subjects),
                "records_placed_only_here": len(acc.leaf_subjects),
                "located": {
                    "by_point": len(acc.placed_point_subjects),
                    "of": len(acc.placed_subjects),
                },
                "sources": {
                    "count": len(acc.by_source),
                    "top": [s["name"] for s in srcs[:3]],
                },
                "evidence_types": {
                    "site_observations": len(acc.placed_subjects),
                    "other_classes": {
                        "not_evaluated": (
                            "no evidence-class vocabulary beyond site "
                            "observations lands on dossiers yet (I8)"
                        )
                    },
                },
                "technology": _techs_of(acc),
                "open_questions": len(doc["gaps"]),
                "disagreements": doc["disagreements"],
                "freshness": _freshness_bounds(acc),
                "children": {
                    "count": len(kids),
                    "with_records": sum(1 for k in kids if k["records"] > 0),
                    "pages": sum(1 for k in kids if k["page"]),
                },
                "page_threshold_basis": pages[jkey],
            }
        )
    unplaced_acc = plan.dossiers.get(dossier_keys.UNPLACED)
    unplaced_n = len(unplaced_acc.subjects) if unplaced_acc is not None else 0
    return {
        "schema": DOSSIER_INDEX_SCHEMA_V2,
        "release": dict(release),
        "as_of": as_of,
        "generated_at": generated_at,
        "placement_rules": _placement.PLACEMENT_RULESET,
        "boundary_pack": boundary_pack or {},
        "dossiers": rows,
        # SIBLING, never a row: "Not yet placed" is a data-quality state — it
        # joins neither the jurisdiction count nor the place facet.
        "unplaced": {
            "slug_path": dossier_keys.UNPLACED,
            "href": "/dossier/unplaced/",
            "report": "web/unplaced.json",
            "records": unplaced_n,
            "excluded_from": [
                "jurisdiction counts",
                "the place facet",
                "canonical jurisdiction rows",
            ],
        },
        "counts": {
            "jurisdictions": len(rows),
            "dossier_pages": len(rows),
            "unplaced_records": unplaced_n,
        },
        "notes": [
            "unplaced is a data-quality report, not a jurisdiction — it is "
            "counted separately, never in the jurisdiction total",
            "per dossier, records == records_placed_only_here + "
            "records_placed_below (Σ by_leaf.records) — each placed record's "
            "chain ends at exactly one leaf, so the leaf partition is "
            "conserved by construction",
        ],
        "measurement": measurement,
    }


#: The closed ``placement_check`` → reason text the unplaced report prints —
#: every reason a record can land on the report carries its honest definition.
_UNPLACED_REASON_DEFS: dict[str, str] = {
    "no_location_evidence": ("nothing was declared and no usable point exists (R7)"),
    "no_point": ("no usable point geometry, and no declared key to fall back to (R5)"),
    "coordinates_conflicted": (
        "the record's own coordinate evidence conflicts — the shaping "
        "envelope refuses a single point"
    ),
    "outside_all_boundaries": (
        "the point falls outside every boundary in the release's boundary pack (R6)"
    ),
    "name_unmatched": ("the declared name matched no registry row (lookup@1, R8)"),
    "name_ambiguous": (
        "the declared name matched several registry rows — ambiguity is "
        "recorded, never resolved by a guess (R8)"
    ),
    "not_evaluated": (
        "the deeper levels were never evaluated for this record — a partial "
        "verdict, honestly marked"
    ),
    "axis_swap_suspected": (
        "the recorded point looks axis-swapped; the point was withheld rather than re-drawn (R3)"
    ),
    "sign_flip_suspected": (
        "the recorded point looks sign-flipped; the point was withheld rather than re-drawn (R3)"
    ),
    "null_island": ("the recorded point is (0,0) — rejected (R1)"),
    "invalid_point": ("the recorded point is out of range — rejected (R1)"),
    "point_rejected:null_island": ("the recorded point is (0,0) — rejected (R1)"),
    "point_rejected:invalid_point": ("the recorded point is out of range — rejected (R1)"),
    "outside_declared": ("located outside the declared boundary (R4)"),
    "outside_declared_country": ("located across a country border (R4)"),
    "on_boundary": ("the point sits on a shared boundary — lowest-code tie-break (R2)"),
    "consistent": ("located consistently with the declared key (R2)"),
}

#: K4 §5.5's header — the verbatim honest framing the page prints (carried,
#: never paraphrased: the design marks it agent-drafted, so it rides the
#: artifact where the copy batch pins it).
UNPLACED_HEADER = (
    "These records are published, but SIG cannot yet say which jurisdiction "
    "they belong to. This is a data-quality list, not a place."
)

#: What would move a record off the report — one honest fix per check
#: (the unplaced page's "what would fix it" column, K4 §5.5).
_UNPLACED_FIXES: dict[str, str] = {
    "no_location_evidence": ("a verifiable location claim or a canonical declared key places it"),
    "no_point": ("a usable point, or a canonical declared key, places it"),
    "coordinates_conflicted": ("resolving the record's own conflicting coordinates places it"),
    "outside_all_boundaries": (
        "a point inside a boundary in the pack, or a declared key, places it"
    ),
    "name_unmatched": ("a declared name the registry knows places it"),
    "name_ambiguous": ("a more specific declaration (parent context) places it"),
    "not_evaluated": ("re-running placement under the full ruleset evaluates it"),
    "axis_swap_suspected": ("confirming or correcting the coordinate order places it"),
    "sign_flip_suspected": ("confirming or correcting the coordinate sign places it"),
    "null_island": ("a non-zero point, or a declared key, places it"),
    "invalid_point": ("an in-range point, or a declared key, places it"),
    "point_rejected:null_island": ("a non-zero point, or a declared key, places it"),
    "point_rejected:invalid_point": ("an in-range point, or a declared key, places it"),
    "outside_declared": ("a declaration matching the located place places it"),
    "outside_declared_country": ("a declaration matching the located country places it"),
    "on_boundary": ("evidence naming one side of the shared boundary places it"),
    "consistent": ("already placed consistently — this row never lists it"),
}


def _unplaced_report(
    plan: dossier_sources.DossierContributionPlan,
    *,
    release: Mapping[str, Any],
    as_of: str,
    generated_at: str,
    boundary_pack: Mapping[str, Any] | None,
) -> dict[str, Any]:
    """``web/unplaced.json`` — the "Not yet placed" data-quality report.

    Reads the shared accumulation's ``unplaced`` sentinel dossier — the same
    subjects/reasons the ``sig.dossier-sources/1`` unplaced artifact carries.
    Count conservation: ``records == Σ by_reason`` and each source's reasons
    sum to its own record count (one check per record).
    """
    acc = plan.dossiers.get(dossier_keys.UNPLACED)
    by_reason: dict[str, int] = {}
    reason_sources: dict[str, set[str]] = {}
    by_source: list[dict[str, Any]] = []
    records = 0
    if acc is not None:
        records = len(acc.subjects)
        for sid, sacc in sorted(acc.by_source.items()):
            reasons = {c: n for c, n in sorted(sacc.checks.items())}
            for c, n in reasons.items():
                by_reason[c] = by_reason.get(c, 0) + n
                reason_sources.setdefault(c, set()).add(sid)
            by_source.append(
                {
                    "source_id": sid,
                    "records": len(sacc.subjects),
                    "top_reasons": [
                        {"reason": c, "records": n} for c, n in sorted(reasons.items())
                    ],
                }
            )
    return {
        "schema": UNPLACED_REPORT_SCHEMA,
        "release": dict(release),
        "as_of": as_of,
        "generated_at": generated_at,
        "placement_rules": _placement.PLACEMENT_RULESET,
        "boundary_pack": boundary_pack or {},
        "kind": "data_quality_report",
        "name": "Not yet placed",
        # K4 §5.5's header, carried verbatim — the page renders this string.
        "header": UNPLACED_HEADER,
        "note": (
            "This is a data-quality report, not a jurisdiction and not a "
            "place. It names WHY each record could not be placed under the "
            "recorded placement@1 checks — a record is never guessed into a "
            "jurisdiction. It is excluded from jurisdiction counts, the "
            "place facet, and the canonical jurisdiction rows."
        ),
        "records": records,
        "by_reason": dict(sorted(by_reason.items())),
        # K4 §5.5's table rows — reason, records, share of the report total,
        # the sources the reason appears under (linked by id), and the honest
        # "what would fix it" note.
        "reason_rows": [
            {
                "reason": reason,
                "records": n,
                "share_percent": round(100 * n / records, 1) if records else None,
                "sources": sorted(reason_sources.get(reason, ())),
                "definition": _UNPLACED_REASON_DEFS.get(
                    reason, "placement@1 check (vocabulary: closed)"
                ),
                "fix": _UNPLACED_FIXES.get(reason, "a placement check naming a key places it"),
            }
            for reason, n in sorted(by_reason.items())
        ],
        "by_source": by_source,
        "reason_definitions": {
            check: _UNPLACED_REASON_DEFS.get(check, "placement@1 check (vocabulary: closed)")
            for check in sorted(by_reason)
        },
        "check_vocabulary": list(_placement.PLACEMENT_CHECKS),
        "methodology": (
            "placement@1 evaluates every published record against the "
            "release's boundary pack: point-in-polygon first (with rejection "
            "and suspect-swap guards), then the declared key, then the "
            "name lookup. A record reaches this report when every honest "
            "route fails — the reason names which rule exhausted it. "
            "Reasons are per (record, source) slices: a multi-source record "
            "counts once per source, matching the dossier-sources artifacts."
        ),
        # K4 §5.5 links — both to LIVE public routes: the research queue the
        # report's tasks file under, and the corrections log re-keyed pages
        # land in. Never `/intake/` or `/queue/` — the intake receiver is
        # deliberately non-operational and `/queue/` is not a route.
        "correction": {
            "corrections": "/corrections/",
            "research_queue": "/research-queue/",
            "note": (
                "A record here is placed nowhere — correcting its declared "
                "jurisdiction or contributing a verifiable location moves it "
                "off this report in the next release."
            ),
        },
        # K4 §5.5 download slot — the per-compartment unplaced slice ships
        # with the per-dossier downloads row (DSRC-03); the slot is present
        # and honest, the files are not emitted yet.
        "downloads": {
            "status": "not_emitted",
            "note": (
                "Per-compartment downloads of this report are not emitted yet "
                "— they land with the per-dossier downloads work (DSRC-03), "
                "after the attribution and egress gates pass."
            ),
            "items": [],
        },
        "excluded_from": [
            "jurisdiction counts",
            "'N jurisdictions' copy",
            "the place facet",
            "canonical jurisdiction rows",
        ],
    }


def _jurisdiction_key_map(
    keyed: dossier_keys.KeyedRegistry,
    *,
    boundary_pack: Mapping[str, Any] | None,
    generated_at: str,
) -> dict[str, Any]:
    """``web/jurisdiction_key_map.json`` — every registry key → its dossier
    slug path (the single lookup the map, the release record lists, and the
    search facet resolve through — never a re-derived slug)."""
    return {
        "schema": JURISDICTION_KEY_MAP_SCHEMA,
        "generated_at": generated_at,
        "boundary_pack": boundary_pack or {},
        "unplaced_slug_path": dossier_keys.UNPLACED,
        "entries": [
            {
                "jkey": info.jkey,
                "slug_path": info.slug_path,
                "name": info.name,
                "display_name": keyed.display_name(info.jkey),
                "level": info.level,
                "parent": info.parent,
                "chain": list(info.chain),
                "country_code": info.country_a2,
                "code": info.code,
                "scheme": info.scheme,
                "vintage": info.vintage,
            }
            for info in sorted(keyed.keys.values(), key=lambda i: i.jkey)
        ],
    }


#: The §8.1 migration seed — the 55 published flat slugs and where each goes.
#: ``first_release``/``last_release`` are honestly ``null`` (the pre-history
#: releases never recorded them); the rows are append-only from here.
_SLUG_HISTORY_SEED: list[dict[str, Any]] = [
    *(
        {
            "slug": st,
            "kind": "moved",
            "successor": f"iso3166-2:US-{st.upper()}",
            "note": "US state dossier — one referent; now at /dossier/usa/<st>/",
            "first_release": None,
            "last_release": None,
        }
        for st in (
            "al az ca co dc fl ga hi ia il ks ky la ma md mo nc ny or pa sd tn tx ut va wa"
        ).split()
    ),
    {
        "slug": "id",
        "kind": "split",
        "successor": ["iso3166-2:US-ID", "iso3166-1:ID"],
        "note": ("this page combined Idaho (US) and Indonesia — they are now separate dossiers"),
        "first_release": None,
        "last_release": None,
    },
    {
        "slug": "mn",
        "kind": "split",
        "successor": ["iso3166-2:US-MN", "iso3166-1:MN"],
        "note": ("this page combined Minnesota (US) and Mongolia — they are now separate dossiers"),
        "first_release": None,
        "last_release": None,
    },
    *(
        {
            "slug": sub,
            "kind": "moved",
            "successor": f"iso3166-2:{sub.upper()}",
            "note": "ISO 3166-2 dossier — now at /dossier/<a3>/<sub>/",
            "first_release": None,
            "last_release": None,
        }
        for sub in (
            "au-act au-qld au-vic ca-ab ca-bc ca-mb ca-on co-met gb-eng gb-nir gb-sct ie-dl"
        ).split()
    ),
    *(
        {
            "slug": a2,
            "kind": "moved",
            "successor": f"iso3166-1:{a2.upper()}",
            "note": "country dossier — now at /dossier/<a3>/",
            "first_release": None,
            "last_release": None,
        }
        for a2 in "be de gb hk jp my nz ps pt sa th".split()
    ),
    {
        "slug": "bd",
        "kind": "corrected",
        "successor": "iso3166-1:SG",
        "note": (
            "records were mislabelled Bangladesh — they are located in "
            "Singapore; this is a correction page, not a rename"
        ),
        "first_release": None,
        "last_release": None,
    },
    {
        "slug": "nl",
        "kind": "corrected",
        "successor": "iso3166-1:BE",
        "note": (
            "records were mislabelled Netherlands — they are located in "
            "Belgium; this is a correction page, not a rename"
        ),
        "first_release": None,
        "last_release": None,
    },
    {
        "slug": "us",
        "kind": "moved",
        "successor": "iso3166-1:US",
        "note": "this page used to show only country-level registry records",
        "first_release": None,
        "last_release": None,
    },
    {
        "slug": "unresolved",
        "kind": "moved",
        "successor": "unplaced",
        "note": (
            "the unresolved bucket is now the 'Not yet placed' data-quality "
            "report — most records formerly here are now placed by location"
        ),
        "first_release": None,
        "last_release": None,
    },
]


def _slug_history(
    keyed: dossier_keys.KeyedRegistry,
    *,
    generated_at: str,
    prior: Sequence[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """``web/jurisdiction_slug_history.json`` — the append-only slug map.

    Seeded with K4 §8.1's 55 rows (the published flat dossier set) plus one
    ``moved`` row per registry key's P35.18-era ``jurisdiction_slug`` form —
    the slug the pre-P35.45 keyed export already published (``iso3166-2-us-ok``),
    so every URL ever emitted resolves. ``prior`` rows (a previous export's
    history) carry forward verbatim — append-only, never rewritten.
    """
    rows: list[dict[str, Any]] = [dict(r) for r in (prior or ())] + [
        dict(r) for r in _SLUG_HISTORY_SEED
    ]
    seen = {str(r["slug"]) for r in rows}
    for jkey, info in sorted(keyed.keys.items()):
        legacy = jurisdiction_slug(jkey)
        if legacy in seen or legacy == info.slug_path:
            continue
        seen.add(legacy)
        rows.append(
            {
                "slug": legacy,
                "kind": "moved",
                "successor": jkey,
                "note": "the P35.18-era flat key slug → the canonical slug path",
                "first_release": None,
                "last_release": None,
            }
        )
    return {
        "schema": SLUG_HISTORY_SCHEMA,
        "generated_at": generated_at,
        "rows": rows,
    }


def _legacy_slug_map(keyed: dossier_keys.KeyedRegistry) -> dict[str, str]:
    """``old slug → jkey`` for every UNAMBIGUOUS successor — the research-queue
    re-key map. Split/corrected rows are excluded: a card naming ``id`` can
    never be silently re-homed to one of two places."""
    out: dict[str, str] = {}
    for row in _SLUG_HISTORY_SEED:
        succ = row.get("successor")
        if row.get("kind") == "moved" and isinstance(succ, str) and succ != "unplaced":
            out[str(row["slug"])] = succ
    for jkey in keyed.keys:
        out.setdefault(jurisdiction_slug(jkey), jkey)
    return out


def _rekey_queue_cards(
    cards: Sequence[Mapping[str, Any]],
    slug_map: Mapping[str, str],
    keyed: dossier_keys.KeyedRegistry,
) -> list[dict[str, Any]]:
    """Re-key ``jurisdiction:<slug>`` subject ids to ``jurisdiction:<jkey>``
    (P35.45). A resolvable card keeps its legacy id under
    ``legacy_subject_id`` (the mapping is retained, never erased); an
    unresolvable card stays as recorded — never silently resolved."""
    out: list[dict[str, Any]] = []
    for card in cards:
        card = dict(card)
        sid = str(card.get("subject_id") or "")
        if sid.startswith("jurisdiction:"):
            tail = sid.split(":", 1)[1]
            if tail in keyed.keys:
                pass  # already canonical
            elif tail in slug_map:
                card["legacy_subject_id"] = sid
                card["subject_id"] = f"jurisdiction:{slug_map[tail]}"
            elif tail:
                # Unmappable — recorded on the card, never silently resolved
                # and never dropped (the row's own id stays its identity).
                card["rekey_note"] = (
                    "no canonical jurisdiction key maps this legacy subject — recorded unchanged"
                )
        jur = str(card.get("jurisdiction") or "")
        if jur and jur not in keyed.keys and jur in slug_map:
            card["legacy_jurisdiction"] = jur
            card["jurisdiction"] = slug_map[jur]
        out.append(card)
    return out


def _dbright_rereview(
    rows_by_compartment: Mapping[str, Sequence[Any]],
) -> dict[str, Any] | None:
    """``web/dbright_rereview.json`` — the US-located DBRight re-review list
    (P35.45 / E4). REPORT ONLY: it names the (record, source, located key)
    rows whose slice carries the operator-accepted DBRight licence and whose
    placement located them under ``iso3166-1:US`` — the input to a future
    human rights review. It changes no ``ingestion_permitted``, no rights
    decision, and no publication gate."""
    rows: list[dict[str, Any]] = []
    for comp in sorted(rows_by_compartment):
        for row in rows_by_compartment[comp]:
            data = row.data
            if str(data.get("spdx") or "") != _DBRIGHT_LICENSE:
                continue
            chain = [str(k) for k in data.get("jurisdiction_chain") or ()]
            if not chain or chain[0] != "iso3166-1:US":
                continue
            rows.append(
                {
                    "entity_id": str(data.get("entity_id") or ""),
                    "source_id": str(data.get("source_id") or ""),
                    "located_jkey": str(data.get("jurisdiction_key") or "") or None,
                    "chain": chain,
                    "placement_check": str(data.get("placement_check") or "") or None,
                    "compartment": comp,
                }
            )
    if not rows:
        return None
    rows.sort(key=lambda r: (r["source_id"], r["entity_id"]))
    return {
        "schema": DBRIGHT_REREVIEW_SCHEMA,
        "report_only": True,
        "note": (
            "US-located records whose slice carries "
            "LicenseRef-OperatorAccepted-DBRight — the re-review LIST for the "
            "E4 rights pass. Nothing here changes a rights decision, an "
            "ingestion gate, or a publication gate."
        ),
        "rows": rows,
        "records": len(rows),
    }


# P35.18 (JUR-02a): the only slugging this module performs on the jurisdiction
# path is ``jurisdictions.jurisdiction_slug`` — of the declared-scheme KEY,
# never a bare value; the old bare-value slug helper is gone by design.


# --------------------------------------------------------------------------- #
# The build                                                                    #
# --------------------------------------------------------------------------- #


def _apply_publication_withdrawals(
    claims: Sequence[ShapingClaim],
) -> tuple[list[ShapingClaim], list[dict[str, Any]]]:
    """Drop committed publication-withdrawal targets (P34.19, F-337, SIG-GOV-007).

    The committed ``sig.publication-withdrawals/1`` list names the claims that
    leave every public artifact — leak-provenance refusals and other
    ``rights_withdrawal`` entries. Matching is fail-closed
    (``candidate_claim_ids`` suppress alongside ``claim_ids`` until a host-side
    rerun narrows them); unmatched claims pass through untouched. Returns the
    kept claims plus one loud exclusion record per dropped claim.
    """
    kept: list[ShapingClaim] = []
    dropped: list[dict[str, Any]] = []
    for claim in claims:
        # A listed claim id is suppressed; so is ANY claim about a listed
        # subject entity (the withdrawal's public-artifact semantics —
        # "suppress matching claims and their subject entities" — fail
        # closed both directions; the spine record itself is untouched).
        entry = policy_withdrawals.withdrawal_for_claim(
            str(claim.claim_id)
        ) or policy_withdrawals.withdrawal_for_entity(str(claim.subject_id))
        if entry is None:
            kept.append(claim)
            continue
        dropped.append(
            {
                "surface": "all",
                "source_id": claim.source_id,
                "entity_id": claim.subject_id,
                "claim_id": str(claim.claim_id),
                "upstream_id": entry["upstream_id"],
                "reason": entry["reason"],
                "authority": entry["authority"],
            }
        )
    return kept, dropped


def _base_source_id(slice_key: str) -> str:
    """The source id a ``source@rights`` multi-rights slice key counts under."""
    return slice_key.split("@", 1)[0]


def _terms_disclosure_payload(
    rows_by_compartment: Mapping[str, list[C.ExportRow]],
    *,
    as_of: str,
    generated_at: str,
) -> dict[str, Any] | None:
    """The ``web/terms_disclosure.json`` payload (sig.terms-disclosure/1).

    Every affected source this export actually carries is listed with its
    captured terms verbatim + the ADR-183 publication basis; the per-source
    row counts are computed from the built slices (never copied from the
    acceptance narrative). ``None`` when no affected source has rows (a
    fixture or scoped export without them emits no artifact — honest absence).
    """
    table = policy_disclosure.express_terms()
    counts: dict[str, int] = {}
    for rows in rows_by_compartment.values():
        for row in rows:
            base = _base_source_id(row.source_id)
            counts[base] = counts.get(base, 0) + 1
    sources = [
        {**entry, "export_row_count": counts[entry["source_id"]]}
        for entry in table["sources"]
        if counts.get(entry["source_id"], 0) > 0
    ]
    if not sources:
        return None
    return {
        "schema": "sig.terms-disclosure/1",
        "as_of": as_of,
        "generated_at": generated_at,
        "basis": table["basis"],
        "sources": sources,
    }


#: P34.21b (E2-12 / ADR-194): the marker a ``rights_decision.basis`` carries
#: when it is an attribution correction (``db.rights_corrections`` validates
#: the recorded basis names ADR-194) — what distinguishes a correction from
#: an ordinary rights-resolution decision in this export's effective set.
_CORRECTION_BASIS_MARKER = "ADR-194"


def _attribution_corrections_payload(
    claims: Sequence[ShapingClaim],
    *,
    as_of: str,
    generated_at: str,
) -> dict[str, Any] | None:
    """The ``web/attribution_corrections.json`` payload (sig.attribution-corrections/1).

    One row per source whose rows this export resolves through an attribution-
    correction ``rights_decision`` (the ADR-194 basis marker), carrying the
    decision's ``decided_at`` — the dated correction note ``/sources/``
    renders (E2-12: "earlier downloads credited some rows to the wrong
    source"). Source ids are the claims' ALREADY-ALIASed (re-keyed) public
    ids, so the note never repeats a retired identifier. ``None`` when no
    carried claim resolves through a correction — honest absence (a fixture
    or pre-backfill export emits no artifact and the page shows no note).
    """
    per_source: dict[str, dict[str, Any]] = {}
    for claim in claims:
        basis = claim.effective_decision_basis or ""
        if _CORRECTION_BASIS_MARKER not in basis:
            continue
        if not claim.source_id or claim.effective_decision_decided_at is None:
            continue
        stamp = claim.effective_decision_decided_at.isoformat()
        entry = per_source.setdefault(
            claim.source_id, {"decided_at": "", "basis": "", "affected_rows": 0}
        )
        entry["affected_rows"] += 1
        if stamp > entry["decided_at"]:
            # the newest correction decision wins the stamp/basis pair — the
            # append-only ordering the effective-rights join itself obeys.
            entry["decided_at"] = stamp
            entry["basis"] = basis
    if not per_source:
        return None
    return {
        "schema": "sig.attribution-corrections/1",
        "as_of": as_of,
        "generated_at": generated_at,
        "note": (
            "The append-only attribution corrections (E2-12 / ADR-194) this "
            "export's effective rights resolve through — one row per corrected "
            "source with the decision's decided_at, its recorded basis, and "
            "the count of rows this export carries under it. Earlier downloads "
            "of the same rows may carry the wrong credit; re-users must take "
            "this export's per-row attribution."
        ),
        "corrections": [
            {
                "source_id": sid,
                "decided_at": entry["decided_at"],
                "basis": entry["basis"],
                "affected_rows": entry["affected_rows"],
            }
            for sid, entry in sorted(per_source.items())
        ],
    }


def _compartment_tile_attribution(
    rows: Sequence[C.ExportRow], index: Mapping[str, RightsRecord]
) -> str | None:
    """The drawn sources' own credit for a compartment's tile archive (E2-12).

    The deduplicated attribution strings of the slice records actually drawn in
    this compartment — the line the PMTiles metadata + map sources carry instead
    of the generic "© The SIG project" fallback. ``None`` when no slice record
    carries attribution (the renderer's licence-level fallback applies).
    """
    lines: dict[str, None] = {}
    for row in rows:
        record = index.get(row.source_id)
        text = (record.attribution if record is not None else "") or ""
        if text.strip():
            lines.setdefault(text.strip())
    return " · ".join(sorted(lines)) if lines else None


def _compartment_attribution(
    compartment: str,
    rows: Sequence[C.ExportRow],
    *,
    index: Mapping[str, RightsRecord],
    license_id: str,
    license_url: str | None,
    source_names: Mapping[str, str],
    registry: Mapping[str, Any] | None,
    generated_at: str,
) -> dict[str, Any] | None:
    """The ``<compartment>/ATTRIBUTION.json`` payload for a compartment.

    P34.21a (E2-12, ADR-194, SIG-CONTRIB-020/SIG-LIC-011): EVERY source whose
    rows sit in this compartment is named — not only the express-terms set —
    with the effective attribution + terms URL its own rights record carries,
    the licence the file computes to, its licence URL (``null`` for a
    project LicenseRef — the terms then live in ``terms_url``/the recorded
    basis), the ``attribution_required`` fact, and the row count this export
    contributes. Express-terms sources additionally carry their captured terms
    verbatim + the operator-accepted publication basis (P34.19, ADR-183 —
    additive keys, unchanged). ``None`` when the compartment carries no rows
    (honest absence — never an empty artifact).
    """
    reg = _license_registry(registry)["licenses"]
    facts = reg.get(license_id, {})
    per_source: dict[str, dict[str, Any]] = {}
    any_express_terms = False
    for row in rows:
        # Key on the slice key (source or source@rights_id): a source sliced
        # under two rights records appears once per record, each named by its
        # own effective attribution/terms (SIG-LIC-004a).
        record = index.get(row.source_id)
        base = _base_source_id(row.source_id)
        rec = per_source.setdefault(
            row.source_id,
            {
                "source_id": base,
                "name": source_names.get(base) or base,
                "license": license_id,
                "license_url": license_url,
                "attribution_required": bool(facts.get("attribution_required", True)),
                "attribution": record.attribution if record is not None else "",
                "terms_url": record.terms_url if record is not None else "",
                "rights_ids": [],
                "slice_source_ids": [],
                "rows": 0,
            },
        )
        rights_id = str(row.data.get("rights_id") or "")
        if rights_id and rights_id not in rec["rights_ids"]:
            rec["rights_ids"].append(rights_id)
        disclosure = policy_disclosure.disclosure_for(base)
        if disclosure is not None and "captured_terms_verbatim" not in rec:
            any_express_terms = True
            rec["captured_terms_verbatim"] = disclosure["captured_terms_verbatim"]
            rec["captured_terms_evidence"] = disclosure["captured_terms_evidence"]
            rec["publication_basis"] = disclosure["publication_basis"]
        rec["rows"] = int(rec["rows"]) + 1
        if row.source_id not in rec["slice_source_ids"]:
            rec["slice_source_ids"].append(row.source_id)
    if not per_source:
        return None
    note = (
        "Every source whose rows sit in this compartment is named with the "
        "effective attribution its own rights record carries (E2-12 / ADR-194) — "
        "the credit a re-user must carry (SIG-CONTRIB-020, SIG-LIC-011)."
    )
    if any_express_terms:
        note += (
            " Sources carrying captured_terms_verbatim publish under the "
            "operator's recorded acceptance of the express-terms risk (P34.19, "
            "ADR-183); the captured terms are verbatim. Scheduled refreshes of "
            "the same sources are covered (SB-2); a new source with a "
            "non-commercial clause follows A-9 (facts and pointers only)."
        )
    return {
        "schema": "sig.compartment-attribution/2",
        "compartment": compartment,
        "generated_at": generated_at,
        "license": license_id,
        "license_url": license_url,
        "attribution_required": bool(facts.get("attribution_required", True)),
        "publication_basis": PUBLICATION_BASIS,
        "note": note,
        "sources": [per_source[k] for k in sorted(per_source)],
    }


def _table(name: str, rows: Sequence[C.ExportRow], *, kind: str, compartment: str) -> C.ExportTable:
    return C.ExportTable(name=name, rows=tuple(rows), kind=kind, compartment=compartment)


# --------------------------------------------------------------------------- #
# P35.29 (K2 §3 / A-10, R11-K13-GX-01): the shared ``sig.entity-label/1``      #
# registry. ONE derivation (policy.labels.derive_label) over the export's own  #
# snapshot — the artifact, map, dossier, network and record surfaces all read  #
# this registry rather than re-deriving a name (L-1).                          #
# --------------------------------------------------------------------------- #

#: The disposition vocabulary's denying side (policy.eligibility.DENYING).
_DENYING_DISPOSITIONS = frozenset({"withhold", "restrict", "withdraw"})
#: Organisation ``status`` values the shared selector denies on.
_WITHDRAWN_ORG_STATUSES = frozenset({"withdrawn", "suppressed"})


def _org_disposition(
    review_required: bool, status: str | None, effective: str | None
) -> str | None:
    """Render the shared selector's outcome for an organisation (A-10 / D-K2-1).

    Exactly ``db.dispositions.entity_eligible_sql``'s org rule, rendered as a
    label input rather than a boolean: a current deny disposition or a
    withdrawn/suppressed org status denies; a recorded ``allow`` or an org
    without ``publication_review_required`` labels; everything else is the
    operator-mandated typed ``not_yet_reviewed`` state (``None`` — the label
    module renders the row; we never silently drop the org).
    """
    if effective in _DENYING_DISPOSITIONS or (status or "") in _WITHDRAWN_ORG_STATUSES:
        return "deny"
    if effective == "allow" or not review_required:
        return "allow"
    return None


def _label_registry(
    raw: Mapping[str, Any],
    dataset: ShapedDataset,
    *,
    retrieval: date,
    registry: Mapping[str, Any] | None,
) -> tuple[dict[str, EntityLabel], dict[str, set[str]]]:
    """Build ``entity_id → EntityLabel`` + ``entity_id → compartment set``.

    Compartment rule (the same law as ``_record_claims``): an entity's rows
    file under every compartment its label-input claims license to — the
    label text embeds those claims' literals, so an ODbL-sourced name lands
    in the ODbL compartment, never co-mingled. Site subjects additionally
    carry their published-slice licences (the caller augments the returned
    sets after ``_slice_sites``); an entity with no publishable label inputs
    defaults to the SIG compartment at emit time (its typed/fallback row is
    SIG's own derived framing).
    """
    dispositions = {str(r[0]): str(r[1]) for r in (raw.get("label_entity_dispositions") or [])}
    identifiers: dict[str, list[tuple[str, str]]] = {}
    for row in raw.get("entity_labels") or []:
        try:
            identifiers.setdefault(str(row[0]), []).append((str(row[1]), str(row[2])))
        except (TypeError, IndexError):
            continue
    fields: dict[str, dict[str, str]] = {}
    fact_rights: dict[str, dict[str, RightsRecord]] = {}
    for row in raw.get("label_facts") or []:
        try:
            sid, pred, val = str(row[0]), str(row[1]), row[2]
            src, spdx, attr = row[3], str(row[4]), str(row[5])
            redist, deriv, terms, rid = str(row[6]), str(row[7]), row[8], str(row[9])
        except (TypeError, IndexError):
            continue
        if val not in (None, ""):
            fields.setdefault(sid, {}).setdefault(pred, str(val))
        if src:
            fact_rights.setdefault(sid, {})[rid] = RightsRecord(
                source_id=str(src),
                spdx=spdx,
                attribution=attr,
                redistributable=redist == "yes",
                derivative_permitted=deriv == "yes",
                terms_url=str(terms or ""),
                retrieval_date=retrieval,
            )
    site_by_id = {s.entity_id: s for s in dataset.sites}
    results: list[EntityLabel] = []
    comps: dict[str, set[str]] = {}
    for row in raw.get("label_entities") or []:
        try:
            eid, etype = str(row[0]), str(row[1])
            skey = str(row[2]) if row[2] else None
            merged = row[3]
            cname = str(row[4]) if row[4] else None
            review_req = bool(row[5])
            status = str(row[6]) if row[6] else None
        except (TypeError, IndexError):
            continue
        kind = kind_for(etype, skey)
        effective = dispositions.get(eid)
        if merged or kind == "person":
            disposition: str | None = "deny"
        elif kind == "org":
            disposition = _org_disposition(review_req, status, effective)
        else:
            disposition = "deny" if effective in _DENYING_DISPOSITIONS else "allow"
        site = site_by_id.get(eid)
        extra: dict[str, Any] = {}
        place: str | None = None
        if site is not None:
            if site.technology:
                extra["technology"] = site.technology
            if site.jurisdiction_status == "resolved":
                place = site.jurisdiction
        facts = LabelFacts(
            entity_id=eid,
            entity_key=skey,
            entity_type=etype,
            kind=kind,
            disposition=disposition,
            canonical_name=cname,
            place=place,
            identifiers=tuple(identifiers.get(eid, ())),
            fields=fields.get(eid, {}),
            extra=extra,
        )
        results.append(
            derive_label(
                facts,
                person_screen=lambda t: bool(natural_person_signal(t)),
            )
        )
        entity_comps = comps.setdefault(eid, set())
        for rec in (fact_rights.get(eid) or {}).values():
            if export_refusal_reason(rec, registry) is not None:
                continue
            licence = compute_export_license([rec], registry)
            comp = C.compartment_for_license(licence, None, registry)
            if comp:
                entity_comps.add(str(comp))
    resolved = {r.entity_id: r for r in resolve_disambiguators(results)}
    return resolved, comps


def _label_artifacts(
    registry: Mapping[str, EntityLabel],
    entity_comps: Mapping[str, set[str]],
    *,
    default_compartment: str,
) -> dict[str, list[dict[str, Any]]]:
    """``compartment → sig.entity-label/1 rows`` for ``labels/<comp>.jsonl``.

    A withheld entity emits NO row (no label, no node, no slug — A-10 c);
    a review-pending organisation emits its typed ``not_yet_reviewed`` row
    (A-10 b — the state is visible, the label is not). Rows sort by
    (kind, label, entity_id) for byte-stable output.
    """
    by_comp: dict[str, list[dict[str, Any]]] = {}
    for eid, label in registry.items():
        if label.label_state == "withheld":
            continue
        for comp in entity_comps.get(eid) or {default_compartment}:
            by_comp.setdefault(comp, []).append(label.row())
    for rows in by_comp.values():
        rows.sort(key=lambda r: (r["kind"], r["label"] or "", r["entity_id"]))
    return by_comp


def _label_specs() -> tuple[Any, ...]:
    """The ``labels/<comp>.jsonl`` row fields — the registry spec for the
    ``sig.entity-label/1`` rows ``EntityLabel.row()`` emits (P35.39)."""
    from .column_registry import ColumnSpec as _CS

    return (
        _CS("entity_id", "the entity id", nullable=False),
        _CS("sig_id", "the canonical SIG identifier", nullable=False),
        _CS(
            "kind",
            "the label kind (the closed ``policy.labels.KINDS`` vocabulary)",
            nullable=False,
            enum_source="export:policy.labels.KINDS",
            declared_values=tuple(KINDS),
        ),
        _CS("url_type", "the URL type segment the entity page hangs under"),
        _CS("label", "the derived display label (None on a withheld/typed-absence row)"),
        _CS("descriptor", "the ``· <kind>``-style descriptor segment"),
        _CS(
            "label_basis",
            "why the label holds — the closed L-3 vocabulary",
            enum_source="export:policy.labels.LABEL_BASES",
            declared_values=tuple(LABEL_BASES),
        ),
        _CS("label_source_id", "the source the label's text derives from"),
        _CS("place_jkey", "the jurisdiction key naming the entity's place"),
        _CS("slug", "the URL slug"),
        _CS("hash", "the disambiguating hash4 suffix"),
        _CS("url", "the entity's page URL path"),
        _CS("disambiguator", "the disambiguation qualifier text"),
        _CS("component_id", "the boundary-pack component the entity places under"),
        _CS(
            "part8",
            "whether the row passed the Part VIII screen: ``pass``|``fallback``",
            nullable=False,
            declared_values=("pass", "fallback"),
        ),
        _CS("subject_key", "the subject key (the kind-prefix source)"),
        _CS(
            "label_state",
            "the typed-absence state: ``not_yet_reviewed`` | ``withheld`` "
            "(sparse — absent on an ordinary labelled row)",
            declared_values=("not_yet_reviewed", "withheld"),
        ),
    )


#: P35.39 (SIG-TRANSP-016): the ``labels`` resource's column specs.
LABEL_COLUMN_SPECS = _label_specs()


# --------------------------------------------------------------------------- #
# P36.30 (K2 GX-04 / D-K2-5, R11-K13-GX-04): the procurement relevance rule — #
# ONE classification over every notice-family entity in the label registry.   #
# --------------------------------------------------------------------------- #


def _notice_relevance_rows(
    raw: Mapping[str, Any],
    registry: Mapping[str, EntityLabel],
    *,
    vocab: ReviewedVocabulary,
) -> list[NoticeRelevance]:
    """``subject_key → fields`` from ``notice_relevance_facts``, classified.

    Every notice-family entity in the label registry earns a verdict — an
    entity with no publishable classification claims is ``not_classified``
    (the typed absence the buyer-page row renders), never a missing row.
    A withheld entity emits NO row (the same posture as the label
    artifact). Rows sort by subject key for byte-stable output.
    """
    fields_by_subject: dict[str, dict[str, list[str]]] = {}
    for row in raw.get("notice_relevance_facts") or []:
        try:
            sid, pred, val = str(row[0]), str(row[1]), row[2]
        except (TypeError, IndexError):
            continue
        if val not in (None, ""):
            fields_by_subject.setdefault(sid, {}).setdefault(pred, []).append(str(val))
    out: list[NoticeRelevance] = []
    for eid, label in registry.items():
        if label.label_state == "withheld":
            continue
        skey = label.subject_key or ""
        if not is_notice_subject(skey):
            continue
        # label_facts key on subject_id (the entity uuid, like every label
        # query); fixture rows may key on the subject key — take both.
        fields = fields_by_subject.get(eid) or fields_by_subject.get(skey) or {}
        out.append(
            classify_notice(
                skey,
                fields,
                vocab=vocab,
                entity_id=eid,
                kind=label.kind,
            )
        )
    out.sort(key=lambda r: (r.subject_key, r.entity_id or ""))
    return out


def build_spine_export(
    dataset: ShapedDataset,
    raw: Mapping[str, Any] | None = None,
    *,
    build_spec: BuildSpec,
    generated_at: str,
    note: str = "",
    belief: datetime | None = None,
    claims: Sequence[ShapingClaim] | None = None,
    entity_types: Mapping[str, str] | None = None,
    subject_flags: Mapping[str, bool] | None = None,
    registry: Mapping[str, Any] | None = None,
    dossier_packets: Sequence[Mapping[str, Any]] | None = None,
    placement: _placement.PlacementEngine | None = None,
    cadence_sources: Mapping[str, Mapping[str, str]] | None | object = _UNSET,
    scheduler_drift: Mapping[str, bool] | None = None,
    previous_entity_history: Sequence[Mapping[str, Any]] | None = None,
    download_signing: bool = False,
    mirror_registry_path: Path | None = None,
    quality_report: Mapping[str, Any] | None = None,
    collector: ErrorCollector | None = None,
) -> SpineExport:
    """Assemble the national :class:`SpineExport` (pure — no database).

    ``dataset`` is the P27.3 shaped dataset (the aggregate national view the web
    surfaces read). ``claims``/``entity_types`` are the parsed shaping rows used to
    licence-slice the sites per (source, rights_id) with per-slice envelopes
    recomputed; when omitted they are re-derived from ``raw['shaping_claims']`` /
    ``raw['subject_entities']`` if present, else from ``dataset`` (a coarser slice
    that reuses the aggregate point). ``raw`` carries the supplementary read sets
    (watch/evidence/corrections/research_queue/source_names) — any missing key is
    honest absence.

    ``dossier_packets`` (P32.17, SIG-DOS-001/002) are the reviewed
    ``sig.dossier-packet/1`` records the dossier tickets author; when supplied,
    the portfolio is composed through ``exports.research_dossier`` and emitted
    as ``web/research_dossiers.json``. Absent input emits no artifact (honest
    absence — the web getter reads a missing file as an empty portfolio).

    ``placement`` (P35.19 / JUR-02b, ADR-092 compute-on-read) is a
    :class:`exports.placement.PlacementEngine` built over the verified
    boundary pack + bound registry. When supplied, every site row gains the
    seven K4 §5.3 columns, withheld points lose their emitted geometry, the
    map draws only ``point_in_polygon`` placements, and the
    ``sig.placement-report/1`` quality report lands at
    ``web/placement.json``. When absent the export is byte-identical to the
    pre-placement posture — placement never silently defaults on.

    ``previous_entity_history`` (P36.29 / K2 GX-03) is the previous release's
    emitted ``sig.slug-history/1`` rows when one is bound — the merge carries
    them verbatim and appends this release's transitions, and their issued
    hashes bound the collision-extension rule (a hash is never reissued).
    ``None`` is the honest first-release posture: the emitted history is the
    current key set plus recorded merged/withdrawn tombstones, and the
    7-char hash stands until a real collision is recorded.

    ``collector`` (D-P37.68d-3, :mod:`exports.diagnostic`): every top-level
    stage runs under ``dx.stage`` + ``dx.guard``. Absent or disabled (the
    default) both are transparent — fail-fast, byte-identical output. An
    enabled collector records a failing stage and continues with that
    stage's outputs at their pre-initialised empty values; the export is
    then marked diagnostic (manifest ``"diagnostic": true``).
    """
    dx = collector or ErrorCollector()
    raw = dict(raw or {})
    retrieval = date.fromisoformat(dataset.as_of[:10]) if dataset.as_of else date.today()

    if claims is None and raw.get("shaping_claims"):
        claims = parse_shaping_claims(raw["shaping_claims"])
    if entity_types is None:
        entity_types = {str(r[0]): str(r[1]) for r in (raw.get("subject_entities") or [])}
    if subject_flags is None:
        # P35.66: the emit-stamped residential-parcel flag per subject — read
        # off the subject_entities rows when they carry it (a 2-column row set
        # degrades to no flags — the candidate_asset type check still binds).
        subject_flags = {
            str(r[0]): bool(r[2]) for r in (raw.get("subject_entities") or []) if len(r) > 2
        }
    if claims is None:
        claims = _claims_from_dataset(dataset)

    source_names = {str(r[0]): str(r[1]) for r in (raw.get("source_names") or [])}

    withdrawn_claims: list[dict[str, Any]] = []
    withdrawn_entities: set[str] = set()
    with dx.stage("withdrawals"), dx.guard("withdrawals"):
        # --- P34.19 (F-337, SIG-GOV-007): committed publication withdrawals -------
        # Every public surface derives from ``claims`` (the sites slice, record
        # claims, tiles, search) or from ``dataset.sites`` (map, dossiers, coverage,
        # analytics), so suppressing the committed withdrawal targets at BOTH seams
        # — before any surface is built — keeps every artifact consistent. The
        # dropped claims are recorded loudly in exclusions.json; the withdrawal is
        # the claim, never the agency's whole deployment record.
        claims, withdrawn_claims = _apply_publication_withdrawals(claims)
        withdrawn_entities = policy_withdrawals.withdrawn_entity_ids()
        if withdrawn_entities:
            dataset = replace(
                dataset,
                sites=tuple(s for s in dataset.sites if s.entity_id not in withdrawn_entities),
            )

    # --- the materialized graph (P28.1-P28.4, ADR-101) --------------------------
    # Read from ``raw`` (populated by ``run_spine_export`` inside the read-only snapshot);
    # each defaults to () so a pure caller / an unmaterialized spine degrades honestly to the
    # compute-on-read shaping layer, never a crash and never a fabricated resolved-site count.
    m_site_runs = list(raw.get("materialized_site_runs") or [])
    m_edges = list(raw.get("materialized_edges") or [])
    m_contradictions = list(raw.get("materialized_contradictions") or [])
    m_coverage = list(raw.get("materialized_coverage") or [])
    m_acct_links = list(raw.get("materialized_accountability_links") or [])

    lifecycle_events_by_subject: dict[str, list[Any]] = {}
    with dx.stage("lifecycle"), dx.guard("lifecycle"):
        # P37.9 (R11-DATA-05): the publishable lifecycle transition claims,
        # claim-row → subject's event list via reconcile.lifecycle (event-log vs
        # inferred is decided inside the reconciler, SIG-RECON-039). An absent key
        # is honest absence — every dossier's timeline section stays empty.
        lifecycle_events_by_subject = lifecycle_timeline.events_by_subject(
            raw.get("lifecycle_claims") or []
        )

    dedup_view: dedup.DedupView | None = None
    coverage_metrics: list[dict[str, Any]] = []
    resolved_counts: dict[str, Any] | None = None
    with dx.stage("dedup_coverage"), dx.guard("dedup_coverage"):
        # --- P35.47 (SIG-CONF-005 / GQ-10): the ONE dedup publication view ------
        # Built once over the latest completed camera-site ER run's links and the
        # export's own member records — every surface (sites rows, record_claims,
        # map, dossier intervals, the national figure, the GQ-10 accounting)
        # reads this derivation, never a second one. ``None`` when no completed
        # run exists: the surfaces then publish the honest ``not_recorded``
        # field states, never a fabricated link set.
        lineage_by_claim: dict[str, str] | None = None
        if raw.get("claim_lineage") is not None:
            lineage_by_claim = {str(r[0]): str(r[1]) for r in (raw.get("claim_lineage") or [])}
        member_records: dict[str, str] = {}
        member_lineages: dict[str, tuple[str, ...]] = {}
        for _site in dataset.sites:
            if not _site.has_coordinate_claims:
                continue  # the ER record set is coordinate-claim subjects only
            member_records[_site.entity_id] = (
                sorted(_site.source_ids)[0] if _site.source_ids else ""
            )
            if lineage_by_claim is not None:
                member_lineages[_site.entity_id] = tuple(
                    sorted(
                        {
                            lineage_by_claim[cid]
                            for cid in _site.claim_ids
                            if cid in lineage_by_claim
                        }
                    )
                )
        dedup_view = dedup.build_dedup_view(
            m_site_runs,
            member_records=member_records,
            member_lineages=(member_lineages if lineage_by_claim is not None else None),
            source_names=source_names,
        )

        # Coverage is computed ONCE (materialized when present, else shaping) so the web
        # coverage.json and the sig_graph coverage table never drift.
        coverage_metrics = _coverage(
            dataset,
            materialized_coverage=m_coverage,
            resolved_site_runs=m_site_runs,
            materialized_contradictions=m_contradictions,
            dedup_view=dedup_view,
            dedup_members=member_records,
        )
        resolved_counts = resolved_site_counts(m_site_runs, dataset)

    with dx.stage("defect_flags"), dx.guard("defect_flags"):
        # --- P35.19: landed geometry-defect claims are placement inputs ---------
        # (P35.16 / PKG-06b; K4 §3.3 "consumes PKG-06b detectors if landed").
        defect_flags: dict[str, frozenset[str]] = {}
        if placement is not None:
            by_subject: dict[str, set[str]] = {}
            for row in raw.get("geometry_defects") or []:
                by_subject.setdefault(str(row[0]), set()).add(str(row[1]))
            defect_flags = {k: frozenset(v) for k, v in by_subject.items()}

    label_registry: dict[str, EntityLabel] = {}
    label_comps: dict[str, set[str]] = {}
    with dx.stage("label_registry"), dx.guard("label_registry"):
        # --- P35.29 (K2 §3 / A-10): the shared label registry ----------------------
        # Built ONCE over the export's own snapshot before any surface is drawn —
        # sites rows, map assets, network nodes, dossier attribution and the
        # labels/<comp>.jsonl artifact all read this one derivation (L-1).
        label_registry, label_comps = _label_registry(
            raw, dataset, retrieval=retrieval, registry=registry
        )
        # P36.29 (K2 GX-03, SIG-UI-113): the hash is authoritative + frozen —
        # collision-extend any new key that hits an already-issued hash (the
        # prior history binds the issued set) or a sibling in this registry,
        # never rewrite an issued one. Then SIG-UI-111: two public entities of
        # one kind may never share a full display label — a violated invariant
        # refuses the export rather than shipping a duplicate.
        label_registry = freeze_hashes(label_registry, previous_entity_history or ())
        check_unique_labels(label_registry)
    # The history merge's terminal inputs — entity id → URL type segment and
    # entity id → survivor id, off the same snapshot rows the registry read.
    entity_url_types: dict[str, str] = {}
    entity_merged_into: dict[str, str] = {}
    for _row in raw.get("label_entities") or []:
        try:
            _eid, _etype = str(_row[0]), str(_row[1])
            _skey = str(_row[2]) if _row[2] else None
            _merged = str(_row[3]) if _row[3] else None
        except (TypeError, IndexError):
            continue
        entity_url_types[_eid] = URL_TYPES.get(kind_for(_etype, _skey), "entity")
        if _merged:
            entity_merged_into[_eid] = _merged

    slices = _SiteSlices(
        rows_by_compartment={},
        index={},
        exclusions=[],
        licences_by_subject={},
        refused_subjects=set(),
    )
    site_rows: dict[str, list[C.ExportRow]] = {}
    site_index: dict[str, RightsRecord] = {}
    site_exclusions: list[dict[str, Any]] = []
    with dx.stage("slice_sites"), dx.guard("slice_sites"):
        # --- the licence-critical path: sites sliced per (source, rights) -----------
        slices = _slice_sites(
            claims,
            entity_types,
            subject_flags=subject_flags,
            retrieval=retrieval,
            registry=registry,
            placement=placement,
            defect_flags=defect_flags,
            labels=label_registry,
            dedup_view=dedup_view,
            map_enrichment=_map_enrichment(
                claims,
                raw.get("label_facts") or (),
                raw.get("entity_page_claims") or (),
                label_registry,
            ),
        )
        site_rows, site_index, site_exclusions = (
            slices.rows_by_compartment,
            slices.index,
            slices.exclusions,
        )
        # Sites' published-slice licences join their label-row compartments (the
        # registry itself only saw label-input claims).
        for _eid, _lics in slices.licences_by_subject.items():
            for _lic in _lics:
                _comp = C.compartment_for_license(_lic, None, registry)
                if _comp:
                    label_comps.setdefault(_eid, set()).add(str(_comp))
        # The map/dossier layer reads site.label — stamp the registry's label so
        # every surface shows the ONE derivation (a withheld/typed-absence site
        # keeps its shaping label; those subjects are excluded from surfaces).
        if label_registry:
            dataset = replace(
                dataset,
                sites=tuple(
                    replace(
                        s,
                        label=(
                            label_registry[s.entity_id].label
                            if s.entity_id in label_registry and label_registry[s.entity_id].label
                            else s.label
                        ),
                    )
                    for s in dataset.sites
                ),
            )

    with dx.stage("bundle"):
        tables: list[C.ExportTable] = []
        for compartment in sorted(site_rows):
            tables.append(
                _table("sites", site_rows[compartment], kind="geo", compartment=compartment)
            )

        # --- the SIG-derived framing tables (CC-BY-4.0 → sig_graph) ----------------
        sig = _sig_record(retrieval)
        sig_rows: dict[str, list[C.ExportRow]] = {
            "jurisdictions": [
                C.ExportRow(source_id=_SIG_SOURCE_ID, data=j.as_json())
                for j in dataset.jurisdictions
            ],
            "coverage": [
                C.ExportRow(source_id=_SIG_SOURCE_ID, data=dict(m)) for m in coverage_metrics
            ],
            "freshness": [
                C.ExportRow(source_id=_SIG_SOURCE_ID, data=s.freshness_row())
                for s in dataset.sources
            ],
            "sharing_edges": [
                C.ExportRow(source_id=_SIG_SOURCE_ID, data=e.as_json())
                for e in dataset.sharing_edges
            ],
        }
        sig_compartment = C.compartment_for_license(
            compute_export_license([sig], registry), None, registry
        )
        for name, rows in sig_rows.items():
            if rows:
                tables.append(_table(name, rows, kind="tabular", compartment=sig_compartment))

        rights = [*site_index.values(), sig]
        bundle = build_bundle(build_spec, tables, rights, registry=registry)

    with dx.stage("map_placements"), dx.guard("map_placements"):
        # P35.19: the aggregate (cross-source) sites the map draws are placed by
        # the same engine + the same rule — a point the ruleset refused never
        # paints the map even at the aggregate level.
        map_placements: dict[str, _placement.PlacementResult] | None = None
        if placement is not None:
            all_claims_by_id = {c.claim_id: c for c in claims}
            map_inputs = [
                _placement.site_input(
                    site,
                    claims_by_id=all_claims_by_id,
                    defect_flags=defect_flags.get(site.entity_id, frozenset()),
                )
                for site in dataset.sites
            ]
            map_placements = {r.record_id: r for r in placement.place_many(map_inputs)}

    contribution_plan: dossier_sources.DossierContributionPlan | None = None
    with dx.stage("contribution_plan"), dx.guard("contribution_plan"):
        # --- P35.44 (R11-K13-DSRC-01 / K5 §3, TRANSP-040): the shared
        # dossier↔source contribution accumulation — computed BEFORE the
        # surfaces now: the P35.45 keyed dossiers read the SAME placed/leaf
        # accumulation the dossier-sources artifacts and the contributions[]
        # mirror carry (one computation, three surfaces). A spine missing
        # ``v_claim_sightings`` yields an empty sighting set — the dossier
        # artifacts still emit with honest zero/null states (T14).
        contribution_plan = dossier_sources.accumulate_dossier_contributions(
            sightings_rows=list(raw.get("claim_sightings") or []),
            site_rows=[
                (comp, row.source_id, row.data)
                for comp, comp_rows in slices.rows_by_compartment.items()
                for row in comp_rows
            ],
            # P35.47: the nested copy members' rows — dossier/source accounting
            # counts every member record (the "412 camera records"), never just
            # the emitted canonical rows.
            nested_member_rows=list(slices.nested_members),
            dedup_view=dedup_view,
            emitted_member_subjects=slices.emitted_member_subjects,
            run_rows=list(raw.get("transparency_runs") or []),
            contradictions=m_contradictions,
            weight_rows=analytics._claim_weight_rows(raw),
            lineage_rows=list(raw.get("claim_lineage") or []),
            release={
                "label": build_spec.release_id(),
                "publication_id": None,
                "as_of_world": dataset.as_of,
            },
            ruleset_version=build_spec.ruleset_version,
            as_of=dataset.as_of,
            placement=placement,
        )
    if contribution_plan is None:
        # Diagnostic mode only (fail-fast raised above): the accumulation
        # failed — continue over an empty, unplaced plan so later stages run.
        contribution_plan = dossier_sources.accumulate_dossier_contributions(
            sightings_rows=[],
            site_rows=[],
            run_rows=[],
            contradictions=[],
            weight_rows=[],
            lineage_rows=[],
            release={"label": build_spec.release_id(), "publication_id": None},
            ruleset_version=build_spec.ruleset_version,
            as_of=dataset.as_of,
        )
    if dx.enabled:
        with dx.guard("diagnostic_counts"):
            _dx_levels: dict[str, int] = {}
            _dx_runs = 0
            for _dx_key in contribution_plan.dossiers:
                if _dx_key == dossier_keys.UNPLACED:
                    _dx_level = "unplaced"
                elif (
                    contribution_plan.keyed is not None and _dx_key in contribution_plan.keyed.keys
                ):
                    _dx_level = str(contribution_plan.keyed.keys[_dx_key].level or "none")
                else:
                    _dx_level = "unkeyed"
                _dx_levels[_dx_level] = _dx_levels.get(_dx_level, 0) + 1
                if _dx_level in dossier_sources.RUNS_FILE_LEVELS:
                    _dx_runs += 1
            dx.count("dossiers", len(contribution_plan.dossiers))
            for _dx_level, _dx_n in _dx_levels.items():
                dx.count(f"dossiers_by_level.{_dx_level}", _dx_n)
            dx.count("dossiers_runs_file_level", _dx_runs)
            dx.count("weight_rows", len(contribution_plan.weight_rows))
            dx.count(
                "site_rows",
                sum(len(v) for v in slices.rows_by_compartment.values()),
            )
            dx.count("dataset_sites", len(dataset.sites))
            dx.count("claims", len(claims))

    with dx.stage("keyed_dossiers"), dx.guard("keyed_dossiers"):
        # --- P35.45 (JUR-03, K4 §5): the keyed dossier set ------------------------
        # Under a bound placement run, dossiers key on the canonical registry:
        # ``group_by_key`` roll-ups over the recorded chains, D-K4-3 page
        # thresholds applied verbatim, per-dossier ``web/dossiers/<slug-path>.json``
        # files + the ``sig.dossier-index/2`` index, the ``unplaced`` data-quality
        # report, the key map + append-only slug history, the US-located DBRight
        # re-review list, and a measured build cost. Without a run the legacy
        # flat declared-bucket dossiers emit unchanged (honest degrade).
        keyed = contribution_plan.keyed if placement is not None else None
        dossier_pages: dict[str, str] = {}
        dossier_docs: list[dict[str, Any]] = []
        dossier_index_doc: dict[str, Any] | None = None
        unplaced_doc: dict[str, Any] | None = None
        key_map_doc: dict[str, Any] | None = None
        slug_history_doc: dict[str, Any] | None = None
        dbright_doc: dict[str, Any] | None = None
        dossier_measurement: dict[str, Any] | None = None
        if placement is not None and keyed is not None:
            registry_rows = list(placement.jurisdiction_rows().values())
            nonsite_keys = _nonsite_place_keys(dossier_packets, registry_rows)
            placed_counts = {
                k: len(a.placed_subjects) for k, a in contribution_plan.dossiers.items()
            }
            dossier_pages = dossier_keys.page_keys(keyed, placed_counts, nonsite_keys)
            pack_view = {
                "pack_id": (placement.pack_manifest or {}).get("pack_id"),
                "boundaries_root": (placement.pack_manifest or {}).get("boundaries_root"),
                "vintages": dict(
                    sorted(((placement.pack_manifest or {}).get("vintages") or {}).items())
                ),
            }
            _t0 = time.monotonic()
            import resource as _resource

            _rss0 = _resource.getrusage(_resource.RUSAGE_SELF).ru_maxrss
            dossier_docs = _keyed_dossier_docs(
                dataset,
                dataset.as_of,
                belief,
                plan=contribution_plan,
                keyed=keyed,
                pages=dossier_pages,
                accountability_links=m_acct_links,
                coverage_rows=m_coverage,
                entity_label_by_id={
                    eid: lbl.label for eid, lbl in label_registry.items() if lbl.label is not None
                },
                source_names=source_names,
                lifecycle_events=lifecycle_events_by_subject,
            )
            dossier_index_doc = _dossier_index_v2(
                dossier_docs,
                plan=contribution_plan,
                keyed=keyed,
                pages=dossier_pages,
                release={
                    "label": build_spec.release_id(),
                    "publication_id": None,
                    "as_of_world": dataset.as_of,
                },
                as_of=dataset.as_of,
                generated_at=generated_at,
                boundary_pack=pack_view,
                measurement=None,  # filled below — the measured block covers the whole emit
            )
            unplaced_doc = _unplaced_report(
                contribution_plan,
                release={
                    "label": build_spec.release_id(),
                    "publication_id": None,
                    "as_of_world": dataset.as_of,
                },
                as_of=dataset.as_of,
                generated_at=generated_at,
                boundary_pack=pack_view,
            )
            key_map_doc = _jurisdiction_key_map(
                keyed, boundary_pack=pack_view, generated_at=generated_at
            )
            slug_history_doc = _slug_history(keyed, generated_at=generated_at)
            dbright_doc = _dbright_rereview(slices.rows_by_compartment)
            _rss1 = _resource.getrusage(_resource.RUSAGE_SELF).ru_maxrss
            dossier_measurement = {
                "scope": (
                    "keyed dossier docs + index + unplaced report + key maps (in-process emit)"
                ),
                "wall_seconds": round(time.monotonic() - _t0, 3),
                # ru_maxrss is BYTES on macOS, KiB on Linux (release.measure_build
                # normalises the same way) — a peak, not a delta; the dossier emit
                # shares the process heap so no per-dossier attribution is claimed.
                "peak_rss_bytes": (_rss1 if sys.platform == "darwin" else _rss1 * 1024),
                "dossier_pages": len(dossier_docs),
                "registry_keys": len(keyed.keys),
                "unplaced_records": (
                    len(contribution_plan.dossiers[dossier_keys.UNPLACED].subjects)
                    if dossier_keys.UNPLACED in contribution_plan.dossiers
                    else 0
                ),
            }
            dossier_index_doc["measurement"] = dossier_measurement

    with dx.stage("coverage_map_dict"), dx.guard("coverage_map_dict"):
        # --- P37.17 (MAP-01b, ADR-241): the real declared-scope coverage rule ----
        # D-K1-4 [B-22] = yes: a source covers the jurisdictions in its declared
        # ``sources.toml`` scope; crowdsourced globals are listed, never counted.
        _map_registry_sources: dict[str, Any] = {}
        try:
            from . import map_dict as _md

            _map_registry_sources = dict(_md.load_source_registry_sources())
        except Exception:  # noqa: BLE001 — an unreadable registry degrades honestly
            _map_registry_sources = {}
        _coverage_verdicts: dict[str, str] = {}
        _coverage_observed: dict[str, dict[str, Any]] = {}
        _coverage_doc: dict[str, Any] | None = None
        _dict_doc: dict[str, Any] | None = None
        _dict_source_index: dict[tuple[str, str], int] = {}
        _dict_tech_codes: dict[str, int] = {}
        _dict_vendor_slots: dict[str, int] = {}
        _release_info_cov = {
            "label": build_spec.release_id(),
            "publication_id": None,
            "as_of_world": dataset.as_of,
        }
        if placement is not None:
            from . import map_dict as _md

            _ancestors = placement.ancestor_chains()
            _scopes = _md.declared_scopes(_map_registry_sources)
            _globals = _md.crowdsourced_globals(_map_registry_sources)
            _all_jkeys = sorted(placement.jurisdiction_rows())
            for comp_rows in slices.rows_by_compartment.values():
                for _r in comp_rows:
                    d = _r.data
                    jk = str(d.get("jurisdiction_key") or d.get("jurisdiction") or "unplaced")
                    obs = _coverage_observed.setdefault(
                        jk, {"sources": set(), "technologies": set()}
                    )
                    if d.get("source_id"):
                        obs["sources"].add(str(d["source_id"]))
                    if d.get("technology"):
                        obs["technologies"].add(str(d["technology"]))
            try:
                _dict_tech_codes = _md.technology_codes()
            except Exception:  # noqa: BLE001 — vocab unreadable → honest 0 codes
                _dict_tech_codes = {}
            _vend_counts: dict[str, int] = {}
            _vend_labels: dict[str, str] = {}
            for comp_rows in slices.rows_by_compartment.values():
                for _r in comp_rows:
                    vk = _r.data.get("vendor_key")
                    if vk:
                        _vend_counts[str(vk)] = _vend_counts.get(str(vk), 0) + 1
                        _vend_labels.setdefault(str(vk), str(_r.data.get("vendor_label") or vk))
            _dict_vendor_slots = _md.vendor_slot_map(_vend_counts)
            _coverage_doc = _md.coverage_doc(
                _coverage_observed,
                release=_release_info_cov,
                scopes=_scopes,
                global_sources=_globals,
                ancestors=_ancestors,
                all_jkeys=_all_jkeys,
            )
            _coverage_verdicts = {
                jk: str(row.get("coverage") or "not_covered")
                for jk, row in (_coverage_doc.get("jurisdictions") or {}).items()
            }
            _map_rows = [
                {**_r.data, "_compartment": comp}
                for comp, comp_rows in slices.rows_by_compartment.items()
                for _r in comp_rows
            ]
            _dict_doc, _dict_source_index = _md.build_map_dict(
                _map_rows,
                release=_release_info_cov,
                source_names={str(k): str(v) for k, v in (source_names or {}).items()},
                registry_sources=_map_registry_sources,
                tech_codes=_dict_tech_codes,
                vendor_slots=_dict_vendor_slots,
                vendor_labels=_vend_labels,
                jurisdictions=placement.jurisdiction_rows(),
                ancestor_chains=_ancestors,
            )
            # D-P37.68d-3: the national row-dict copy is read only by the map
            # dictionary — release it before the memory-heavy later stages.
            del _map_rows

    with dx.stage("dossier_visuals"), dx.guard("dossier_visuals"):
        # --- P36.54 (K6 VIZ-01a): dossier map + locator figures --------------------
        # Restricted ``sig.dossier-visuals/1`` geometry per D-K4-3 page (never
        # manifest-listed, SIG-UI-134), the ``figures[]`` metadata twin injected
        # into each ``sig.dossier/2``, the soft ``coverage_by_jurisdiction.json``
        # (D-K1-4 pending — the 'rule pending' legend), the locator symbol sheet
        # and the country/admin-1 standalone SVG downloads (D-K6-5).
        restricted_artifacts: dict[str, bytes] = {}
        dossier_visuals_out: dict[str, Any] | None = None
        if placement is not None and keyed is not None:
            from . import dossier_visuals as _dv
            from . import static_map as _dv_sm
            from .compartments import compartment_for_license as _cfl
            from .shaping import GEO_PREDICATES as _GEO_PREDS

            _lic_comp: dict[str, str] = {}
            for _lics in slices.licences_by_subject.values():
                for _lic in _lics:
                    if _lic not in _lic_comp:
                        try:
                            _lic_comp[_lic] = _cfl(_lic, None, None)
                        except Exception:  # noqa: BLE001 — an unmapped licence is honest
                            _lic_comp[_lic] = "unknown"
            _vintages = {
                str(k): str(v)
                for k, v in ((placement.pack_manifest or {}).get("vintages") or {}).items()
            }
            _release_info = {
                "label": build_spec.release_id(),
                "publication_id": None,
                "as_of_world": dataset.as_of,
            }
            # P37.28 (K6 VIZ-01b): the network-figure inputs — the same
            # procurement-relevance verdicts + entity-page claim rows the
            # overview emission below derives (the inputs hoisted into this
            # block; the rule itself is never re-derived).
            _dn_vocab = load_reviewed_vocabulary()
            _dn_notice_rows = _notice_relevance_rows(raw, label_registry, vocab=_dn_vocab)
            _dn_relevance = {
                str(r.entity_id): str(r.relevance) for r in _dn_notice_rows if r.entity_id
            }
            _dn_relevance_fields: dict[str, dict[str, Any]] = {}
            for _row in raw.get("notice_relevance_facts") or []:
                try:
                    _dn_relevance_fields.setdefault(str(_row[0]), {}).setdefault(
                        str(_row[1]), []
                    ).append(str(_row[2]))
                except (TypeError, IndexError):
                    continue
            dossier_visuals_out = _dv.build_dossier_visuals(
                dataset=dataset,
                contribution_plan=contribution_plan,
                keyed=keyed,
                pages=dossier_pages,
                outlines_geojson=placement.jurisdiction_outlines(),
                registry_rows=placement.jurisdiction_rows(),
                licences_by_subject=slices.licences_by_subject,
                compartment_of_lic=_lic_comp,
                geo_predicates=frozenset(_GEO_PREDS),
                release=_release_info,
                vintages=_vintages,
                placement_results=slices.placement_results,
                coverage_verdicts=_coverage_verdicts,
                labels=label_registry,
                claim_rows=raw.get("entity_page_claims") or [],
                value_claims=claims,
                relevance=_dn_relevance,
                relevance_fields=_dn_relevance_fields,
                ancestors={str(k): tuple(v) for k, v in placement.ancestor_chains().items()},
                source_names=source_names,
                lineage=lineage_by_claim or {},
                as_of=build_spec.as_of_snapshot,
            )
            # The ``fig-*`` edge-count breakdowns ride the contribution plan into
            # each ``sig.dossier-sources/1`` doc's ``figures[]`` (K6 §7.2).
            contribution_plan.network_figures = dossier_visuals_out["figures_k5"]
            for _jkey, _doc in dossier_visuals_out["docs"].items():
                _slug = keyed.keys[_jkey].slug_path
                restricted_artifacts[f"{_dv.VISUALS_DIR}/{_slug}.json"] = _dv.visuals_bytes(_doc)
            restricted_artifacts[f"{_dv.VISUALS_DIR}/index.json"] = _dv.visuals_bytes(
                dossier_visuals_out["report"]
            )
            restricted_artifacts[f"{_dv.VISUALS_DIR}/locator-symbols.json"] = _dv.visuals_bytes(
                dossier_visuals_out["locator_index"]
            )
            # The published metadata twin — ``figures[]`` on each sig.dossier/2
            # (id + caption + desc counts + links + rule; NO geometry, K6 §9.2).
            for _doc in dossier_docs:
                _twin = dossier_visuals_out["figures_twin"].get(_doc["jurisdiction_key"])
                if _twin is not None:
                    _doc["figures"] = _twin

    stmt_source_registry: dict[str, dict[str, Any]] | None = None
    lane_by_source: dict[str, dict[str, Any]] = {}
    _watch_payload: dict[str, Any] = {}
    with dx.stage("watch"), dx.guard("watch"):
        # --- the ten P27.1-contract web surfaces ------------------------------------
        # The statements lane map is derived BEFORE the surfaces so the watch's
        # evidence links pass the identical J3 §5.3 upstream gate (P35.43 — one
        # lane derivation feeds statements, provenance AND the watch, never two).
        stmt_source_registry = load_source_registry()
        lane_by_source = _claim_lane_map(raw, stmt_source_registry)

        # P37.32 (K7 WX-06): the watch payload builds BEFORE the queue so the
        # task ↔ item link rides the emitted item handles — never a re-derived
        # handle the placement engine might disagree with. The SAME payload the
        # ``watch`` surface emits feeds the link (one derivation, never two).
        _watch_payload = _watch(
            raw,
            dataset=dataset,
            generated_at=generated_at,
            placement=placement,
            lane_by_source=lane_by_source,
            keyed_places=(
                [
                    {"key": jkey, "slug": keyed.keys[jkey].slug_path}
                    for jkey in sorted(dossier_pages)
                ]
                if keyed is not None
                else None
            ),
        )
    _watch_items_by_subject: dict[str, list[dict[str, Any]]] = {}
    for _wi in _watch_payload.get("items") or ():
        for _sk in _wi.get("subjects") or ():
            if _sk:
                _watch_items_by_subject.setdefault(str(_sk), []).append(_wi)

    queue_v2 = task_export.QueueBuild()
    with dx.stage("task_queue"), dx.guard("task_queue"):
        # --- P36.58 (R11-K13-RQ-01, K11 §3–§5): task export v2 -------------------
        # The research lane's v2 cards: task_id + trigger detail + the named
        # predicate(s), the shared label registry's subject label/url, §4.3
        # jurisdiction attribution, the K11 §3 handle + title, and the routing
        # table's lanes (per-object field gaps aggregate to M-campaigns; registry-
        # only fields stay in coverage metrics, counted — never silently dropped).
        _queue_leaf_by_subject: dict[str, str] = (
            {
                s: key
                for key, acc in contribution_plan.dossiers.items()
                if key != dossier_keys.UNPLACED
                for s in acc.leaf_subjects
            }
            if keyed is not None
            else {}
        )
        queue_v2 = task_export.build_queue(
            (
                _rekey_queue_cards(_research_queue(raw), _legacy_slug_map(keyed), keyed)
                if keyed is not None
                else _research_queue(raw)
            ),
            raw,
            label_registry=label_registry,
            keyed=keyed,
            slug_map=(_legacy_slug_map(keyed) if keyed is not None else {}),
            leaf_by_subject=_queue_leaf_by_subject,
            routing=load_gap_routing(),
            codes=load_task_codes(),
            generated_at=generated_at,
            watch_items_by_subject=_watch_items_by_subject,
        )
    web_artifacts: dict[str, bytes] = {}
    with dx.stage("web_surfaces"), dx.guard("web_surfaces"):
        dossiers = (
            []
            if keyed is not None
            else _dossiers(
                dataset,
                dataset.as_of,
                belief,
                accountability_links=m_acct_links,
                coverage_rows=m_coverage,
                entity_label_by_id={
                    eid: lbl.label for eid, lbl in label_registry.items() if lbl.label is not None
                },
                lifecycle_events=lifecycle_events_by_subject,
            )
        )
        surfaces: dict[str, Any] = {
            # P35.45: under a bound placement run the flat ``dossier_index``/
            # ``dossiers`` monoliths are NOT emitted — the keyed
            # ``web/dossiers/<slug-path>.json`` + ``web/dossiers/index.json``
            # (sig.dossier-index/2) set below replaces them.
            **(
                {}
                if keyed is not None
                else {
                    "dossier_index": _dossier_index(dossiers),
                    "dossiers": dossiers,
                }
            ),
            "map": _map_layer(
                dataset,
                resolved=resolved_counts,
                exclude=slices.refused_subjects | withdrawn_entities,
                placements=map_placements,
                dedup_view=dedup_view,
                emitted_members=slices.emitted_member_subjects,
            ),
            # The network reads the materialized §29.3 edges (P28.2) when present, else the
            # compute-on-read shaping envelope (the honest fallback for an unmaterialized spine).
            # P35.30: both paths emit the additive D21 fields — dates/kinds, source names,
            # claim ids, currency — by joining the publishable claim reads and the
            # declared-independence lineage over the same shaping rows.
            "network": (
                _network_from_materialized(
                    m_edges,
                    source_names,
                    label_registry,
                    sharing_edges=dataset.sharing_edges,
                    evidence=_network_evidence(raw, dataset.as_of),
                )
                if m_edges
                else _network(
                    dataset,
                    source_names,
                    label_registry,
                    evidence=_network_evidence(raw, dataset.as_of),
                )
            ),
            "freshness": _freshness(dataset),
            "coverage": coverage_metrics,
            # P37.32: the payload built above — the same emission the task ↔
            # item links resolved against (one derivation, never two).
            "watch": _watch_payload,
            "evidence": _evidence(raw, dataset.as_of, lane_by_source=lane_by_source),
            "corrections": _corrections(raw),
            # P36.58 (RQ-01): the v2 card set — the research lane only; campaign
            # members ride ``web/tasks/campaign/**`` shards + the queue_meta index.
            "research_queue": queue_v2.cards,
        }
        for name, payload in surfaces.items():
            # P35.39 (SIG-TRANSP-016): the web payloads that are row surfaces of a
            # registered resource must carry only declared columns.
            if name == "freshness" and isinstance(payload, list):
                for r in payload:
                    if isinstance(r, Mapping):
                        CR.assert_documented("freshness", r.keys())
            if name == "coverage" and isinstance(payload, list):
                for r in payload:
                    if isinstance(r, Mapping):
                        CR.assert_documented("coverage", r.keys())
            web_artifacts[f"{_WEB_DIR}/{name}.json"] = _web_bytes(payload)
        # P35.43 (SIG-WATCH-D01): the produced watch items feed the decision-point
        # analytic — the analytic consumes the SAME derived rows the artifact emits
        # (never a second read path, never a ``contract_watch`` key no query fills).
        # ``raw`` is the local copy made above; the write is a derivation seam the
        # P34.20 producer check counts as produced.
        raw["watch_items"] = surfaces["watch"].get("items", [])
        # P32.17 (SIG-DOS-001/002): reviewed dossier packets compose into the
        # research-dossier portfolio — a separate artifact class from the §39.2
        # inventory overviews above. Emitted only when packets are supplied (the
        # reviewed packets are authored per dossier ticket; an empty input emits no
        # artifact — honest absence, and the web getter treats a missing file as an
        # empty portfolio).
        if dossier_packets:
            from .research_dossier import build_portfolio, render_portfolio_json

            web_artifacts[f"{_WEB_DIR}/research_dossiers.json"] = render_portfolio_json(
                build_portfolio(dossier_packets)
            )

    web_licenses: dict[str, str] = {}
    with dx.stage("map_licence_leverage"), dx.guard("map_licence_leverage"):
        # The map surface carries every published subject's own point + label, so it draws on
        # every site compartment's licence (ODbL OSM points beside CC-BY/CC0/… points) — its
        # label says so (ADR-106). The other surfaces carry SIG's aggregate framing (counts,
        # freshness, coverage) and stay SIG CC-BY-4.0.
        mapped = {
            site.entity_id
            for site in dataset.sites
            if site.entity_id not in slices.refused_subjects
            and site.entity_id not in withdrawn_entities
        }
        web_licenses[f"{_WEB_DIR}/map.json"] = surface_license(
            {lic for sid in mapped for lic in slices.licences_by_subject.get(sid, ())}
        )

        # P34.34a (G2 step-4, F5 PKG-03a): the §7 contribution-back leverage
        # record — web/leverage.json is a first-class web artifact of EVERY
        # spine export so `SIG_DATA_SOURCE=export` builds never hit a missing
        # file. The metric is the *recorded* ledger: when a recorded changeset
        # feed is bound to the export (raw["osm_changeset_feeds"] — the same
        # fixture-replay XML the jurisdiction path reads; no live poll, HG-08)
        # it is folded in; otherwise the zeroed ledger is the honest state — an
        # export that never measured never fabricates a count (§3.1), and the
        # record carries only hashtag + count + public changeset ids (no OSM
        # user data, Part VIII §0.7).
        leverage_path = f"{_WEB_DIR}/leverage.json"
        web_artifacts[leverage_path] = _web_bytes(_leverage_metric(raw))
        web_licenses[leverage_path] = _SIG_SPDX

    # --- the P31.14 analytics family (web/analytics/<name>.json) ---------------
    # The presentation analytics the surfaces render — density bins, centrality +
    # focus, the watch's decision point, per-surface provenance (W4..W0 tiers),
    # queue metadata — emitted with schema id / as_of / named denominator /
    # source compartments, licence-labelled like map.json (ADR-R9-ANALYTICS).
    web_compartments: dict[str, str] = {}
    # P35.36 (R11-K13-TX-08a): per-artifact schema ids + row/entity counts the
    # manifest carries for the ``sig.*`` row streams (``statements.jsonl``).
    web_schemas: dict[str, str] = {
        # P35.43: the versioned watch envelope declares its schema id in-band
        # (``schema``) and here, so the manifest names it like the row streams.
        f"{_WEB_DIR}/watch.json": SCHEMA_WATCH,
        # P36.58 (RQ-01): the v2 queue cards — additive over the P34.12 card.
        f"{_WEB_DIR}/research_queue.json": task_export.CARD_SCHEMA,
    }
    web_counts: dict[str, tuple[int, int | None]] = {}

    with dx.stage("task_export_artifacts"), dx.guard("task_export_artifacts"):
        # --- P36.58: the task-export v2 artifacts --------------------------------
        # ``web/task_handles_history.json`` (the JUR-05 redirect generator's
        # `*_handles_history.json` family — id-aliases + the rename history) and
        # the per-lane/place ``web/tasks/<lane>/<slug>.jsonl.gz`` shards. Licence
        # is computed like map.json's: the cards embed subject labels derived from
        # the subjects' claim slices, so the union of those licences labels the
        # files (a mixed label lands the set in web_mixed — ADR-106 §4).
        _queue_subject_licences = {
            lic
            for card in queue_v2.cards
            for lic in slices.licences_by_subject.get(str(card.get("subject_id") or ""), ())
        }
        _queue_license = (
            surface_license(_queue_subject_licences) if _queue_subject_licences else _SIG_SPDX
        )
        _queue_compartment = _queue_shard_compartment(_queue_license, registry)
        handles_path = f"{_WEB_DIR}/task_handles_history.json"
        web_artifacts[handles_path] = _web_bytes(queue_v2.handles_history)
        web_licenses[handles_path] = _SIG_SPDX
        web_compartments[handles_path] = _WEB_COMPARTMENT
        web_schemas[handles_path] = task_export.HANDLES_HISTORY_SCHEMA
        for shard_path, blob in sorted(queue_v2.shards.items()):
            web_artifacts[shard_path] = blob
            web_licenses[shard_path] = _queue_license
            web_compartments[shard_path] = str(_queue_compartment)
            web_schemas[shard_path] = (
                task_export.CAMPAIGN_SCHEMA
                if "/campaign/" in shard_path
                else task_export.CARD_SCHEMA
            )
            web_counts[shard_path] = (
                sum(
                    int(s["rows"])
                    for s in queue_v2.summary.get("shards", ())
                    if s.get("path") == shard_path
                ),
                None,
            )

    with dx.stage("keyed_dossier_artifacts"), dx.guard("keyed_dossier_artifacts"):
        # --- P35.45: the keyed dossier artifact set (placement-bound only) -----
        # ``web/dossiers/<slug-path>.json`` per D-K4-3 page + the v2 index, the
        # ``unplaced`` report, the key map + append-only slug history, and the
        # DBRight re-review list — all SIG-derived framing → CC-BY-4.0. Emitted
        # AFTER the licence/compartment/schema dicts exist so each path is
        # manifest-labelled like every other web artifact.
        if keyed is not None:
            for doc in dossier_docs:
                path = f"{_WEB_DIR}/dossiers/{doc['slug_path']}.json"
                web_artifacts[path] = _web_bytes(doc)
                web_licenses[path] = _SIG_SPDX
                web_compartments[path] = _WEB_COMPARTMENT
                web_schemas[path] = DOSSIER_SCHEMA_V2
            for path, payload, schema in (
                (f"{_WEB_DIR}/dossiers/index.json", dossier_index_doc, DOSSIER_INDEX_SCHEMA_V2),
                (f"{_WEB_DIR}/unplaced.json", unplaced_doc, UNPLACED_REPORT_SCHEMA),
                (f"{_WEB_DIR}/jurisdiction_key_map.json", key_map_doc, JURISDICTION_KEY_MAP_SCHEMA),
                (
                    f"{_WEB_DIR}/jurisdiction_slug_history.json",
                    slug_history_doc,
                    SLUG_HISTORY_SCHEMA,
                ),
            ):
                if payload is None:
                    continue
                web_artifacts[path] = _web_bytes(payload)
                web_licenses[path] = _SIG_SPDX
                web_compartments[path] = _WEB_COMPARTMENT
                web_schemas[path] = schema
            if dbright_doc is not None:
                path = f"{_WEB_DIR}/dbright_rereview.json"
                web_artifacts[path] = _web_bytes(dbright_doc)
                web_licenses[path] = _SIG_SPDX
                web_compartments[path] = _WEB_COMPARTMENT
                web_schemas[path] = DBRIGHT_REREVIEW_SCHEMA
            # P36.54 (K6 VIZ-01a): the public produced-work figure artifacts —
            # the soft coverage table (CC-BY-4.0 SIG metadata, K1 §7), the
            # locator symbol sheet + index (boundary geometry is registry
            # public-domain data), and the standalone SVG downloads for
            # country + admin-1 dossiers (D-K6-5; licence = the drawn
            # compartments' union like map.json).
            if dossier_visuals_out is not None:
                path = _dv.COVERAGE_PATH
                # P37.17 (D-K1-4 = yes): the real declared-scope coverage table
                # replaces the soft rule-pending emission.
                web_artifacts[path] = _web_bytes(
                    _coverage_doc if _coverage_doc is not None else dossier_visuals_out["coverage"]
                )
                web_licenses[path] = _SIG_SPDX
                web_compartments[path] = _WEB_COMPARTMENT
                web_schemas[path] = _dv_sm.COVERAGE_SCHEMA
                # P37.17 (MAP-01b): the ``sig.map-dict/1`` field dictionary.
                if _dict_doc is not None:
                    path = "web/map/dict.json"
                    web_artifacts[path] = _web_bytes(_dict_doc)
                    web_licenses[path] = _SIG_SPDX
                    web_compartments[path] = _WEB_COMPARTMENT
                    web_schemas[path] = "sig.map-dict/1"
                if dossier_visuals_out["locator_svg"] is not None:
                    path = _dv.LOCATOR_SVG_PATH
                    web_artifacts[path] = dossier_visuals_out["locator_svg"].encode("utf-8")
                    web_licenses[path] = _SIG_SPDX
                    web_compartments[path] = _WEB_COMPARTMENT
                path = _dv.LOCATOR_INDEX_PATH
                web_artifacts[path] = _web_bytes(dossier_visuals_out["locator_index"])
                web_licenses[path] = _SIG_SPDX
                web_compartments[path] = _WEB_COMPARTMENT
                web_schemas[path] = _dv_sm.LOCATOR_SYMBOLS_SCHEMA
                for _jkey, _svg in sorted(dossier_visuals_out["standalone"].items()):
                    _slug = keyed.keys[_jkey].slug_path
                    path = f"{_dv.STANDALONE_DIR}/{_slug}.svg"
                    web_artifacts[path] = _svg.encode("utf-8")
                    _lics = {
                        lic
                        for subj in contribution_plan.dossiers[_jkey].placed_subjects
                        for lic in slices.licences_by_subject.get(subj, ())
                    }
                    web_licenses[path] = surface_license(_lics) if _lics else _SIG_SPDX
                    web_compartments[path] = _WEB_COMPARTMENT
    with dx.stage("analytics"), dx.guard("analytics"):
        for art in analytics.build_analytics(
            dataset,
            raw,
            licences_by_subject=slices.licences_by_subject,
            refused_subjects=slices.refused_subjects,
            materialized_edges=m_edges,
            materialized_site_runs=m_site_runs,
            ruleset_version=build_spec.ruleset_version,
            registry=registry,
            # P35.20b (ED-44): the density bins reconcile cell→jurisdiction against
            # the same placement run's scheme-qualified keys (P35.19) the map layer
            # already consumes; absent a run they key on the declared buckets.
            placements=map_placements,
            # P35.45: keyed dossier provenance scopes — slug_path → the claims
            # backing THAT dossier's records (the shared accumulation's own
            # sighting set, never a second derivation).
            dossier_scope_claims=(
                {
                    contribution_plan.slug_path(jkey): (
                        frozenset(contribution_plan.dossiers[jkey].claims)
                        if jkey in contribution_plan.dossiers
                        else frozenset()
                    )
                    for jkey in dossier_pages
                }
                if keyed is not None
                else None
            ),
            # P36.58 (RQ-01): the v2 lane/facet/shard index the queue surfaces read.
            queue_summary=queue_v2.summary,
        ):
            web_artifacts[art.path] = _web_bytes(art.payload)
            web_licenses[art.path] = art.license
            web_compartments[art.path] = art.compartment

    with dx.stage("placement_report"), dx.guard("placement_report"):
        # P35.19 / JUR-02b (SIG-JUR-D05, K4 §3.4): the placement quality report —
        # the "Not yet placed" data — emitted only when a placement run happened;
        # absent input emits no artifact (the same honest-absence posture as
        # research_dossiers). SIG's own analytical expression → CC-BY-4.0.
        if placement is not None:
            placement_path = f"{_WEB_DIR}/placement.json"
            web_artifacts[placement_path] = _web_bytes(
                _placement.build_report(slices.placement_results, manifest=placement.pack_manifest)
            )
            web_licenses[placement_path] = _SIG_SPDX
            web_compartments[placement_path] = _WEB_COMPARTMENT

    with dx.stage("count_intervals"), dx.guard("count_intervals"):
        # --- P35.47 (SIG-CONF-005): per-compartment count intervals --------------
        # The bulk surface's honest range: every compartment whose sites table
        # carries member rows gets a ``count_interval.json`` naming the member
        # records it covers beside ``[lower, upper]`` listed cameras — the dep's
        # bound computation verbatim, never a silent point value. SIG's own
        # analytical expression → CC-BY-4.0.
        if dedup_view is not None:
            members_by_comp: dict[str, set[str]] = {}
            for comp, comp_rows in slices.rows_by_compartment.items():
                for row in comp_rows:
                    subj = str(row.data.get("entity_id") or "")
                    site_key = dedup_view.member_site.get(subj)
                    if site_key is not None:
                        members_by_comp.setdefault(comp, set()).update(
                            dedup_view.site_members.get(site_key, (subj,))
                        )
            for comp, members in sorted(members_by_comp.items()):
                path = f"{comp}/count_interval.json"
                web_artifacts[path] = _web_bytes(
                    {
                        "schema": "sig.count-interval/1",
                        "compartment": comp,
                        **dedup.interval_block(dedup_view, members, records=len(members)),
                    }
                )
                web_licenses[path] = _SIG_SPDX
                web_compartments[path] = comp
                web_schemas[path] = "sig.count-interval/1"

    with dx.stage("record_claims"), dx.guard("record_claims"):
        # --- P32.13 (SIG-FIND-002): per-compartment `record_claims.jsonl` ---------
        # The claim/evidence anchors behind every published site — filed under the
        # claim's OWN licence compartment with its checksum in the manifest.
        for comp, payload in sorted(
            _record_claims(
                claims,
                slices,
                raw.get("evidence_bindings") or [],
                retrieval=retrieval,
                registry=registry,
                materialized_edges=m_edges,
            ).items()
        ):
            path = f"{comp}/record_claims.jsonl"
            # P35.39 (SIG-TRANSP-016): the emitted record must be registry-covered —
            # an undeclared field fails the build here, beside its writer.
            for r in payload["rows"]:
                CR.assert_documented("record_claims", r)
            web_artifacts[path] = b"".join(canonical_json(r) for r in payload["rows"])
            web_licenses[path] = str(payload["license"])
            web_compartments[path] = comp

    with dx.stage("statements"), dx.guard("statements"):
        # --- P35.36 (R11-K13-TX-08a / J3 §5.1–5.2, SIG-TRANSP-011): per-compartment
        # `statements.jsonl` — the sig.statement/1 stream the release's claim index
        # and every <ProvenancePanel> consumer reads. One file per licence
        # compartment (the _record_claims placement — an ODbL claim never lands in
        # a CC-BY statements file); the committed source registry is the
        # homepage-fallback input for unbound claims' upstream reference.
        # The lane derivation was hoisted above the surfaces block (P35.43 — the
        # watch's evidence links consume the same map); stmt_source_registry +
        # lane_by_source are already in scope here.
        _ = stmt_source_registry  # referenced above; kept for readability
        stmt_rows_by_comp: dict[str, list[Mapping[str, Any]]] = {}
        for comp, payload in sorted(
            _statements(
                claims,
                slices,
                raw.get("evidence_bindings") or [],
                raw.get("claim_binding_detail") or [],
                raw.get("claim_provenance") or [],
                retrieval=retrieval,
                registry=registry,
                source_registry=stmt_source_registry,
                lane_by_source=lane_by_source,
                materialized_edges=m_edges,
                materialized_contradictions=m_contradictions,
                sighting_rows=list(raw.get("claim_sightings") or []),
            ).items()
        ):
            path = f"{comp}/statements.jsonl"
            # P35.39 (SIG-TRANSP-016): fail closed on any undeclared emitted column.
            for r in payload["rows"]:
                CR.assert_documented("statements", r)
            web_artifacts[path] = b"".join(canonical_json(r) for r in payload["rows"])
            web_licenses[path] = str(payload["license"])
            web_compartments[path] = comp
            web_schemas[path] = _stmt.STATEMENT_SCHEMA
            # P37.22 (GX-05b): the same rows feed the per-entity statements slice
            # — the slice is this stream filtered on entity_id, never re-derived.
            stmt_rows_by_comp[comp] = payload["rows"]
            web_counts[path] = (
                len(payload["rows"]),
                len({r["entity_id"] for r in payload["rows"]}),
            )

    # --- P34.19 (F-403, ADR-183): express-terms disclosure ----------------------
    # Each express-terms source the operator chose to keep public discloses its
    # captured terms verbatim + the accepted publication basis: file-level in a
    # per-compartment ``ATTRIBUTION.json`` (P34.21a generalises the mechanism to
    # every compartment file) and machine-readable in ``web/terms_disclosure.json``
    # for P34.17's interim sources-and-licences page. Row counts are computed
    # from THIS export's slices — never copied from the acceptance narrative.
    comp_licenses = {pt.compartment: pt.license for pt in bundle.placed}

    with dx.stage("label_artifacts"), dx.guard("label_artifacts"):
        # --- P35.29 (K2 §3/L-1): the ``sig.entity-label/1`` registry artifact -----
        # One derivation for every publishable entity, filed per the compartment
        # its label inputs license to — the single registry every downstream
        # consumer (API, pages, graph, typeahead) reads instead of re-deriving.
        for comp, label_rows in sorted(
            _label_artifacts(
                label_registry,
                label_comps,
                default_compartment=sig_compartment,
            ).items()
        ):
            path = f"labels/{comp}.jsonl"
            # P35.39 (SIG-TRANSP-016): fail closed on any undeclared emitted column.
            for r in label_rows:
                CR.assert_documented("labels", r)
            web_artifacts[path] = b"".join(canonical_json(r) for r in label_rows)
            web_licenses[path] = str(comp_licenses.get(comp, _SIG_SPDX))
            web_compartments[path] = comp

    with dx.stage("entity_slug_history"), dx.guard("entity_slug_history"):
        # --- P36.29 (K2 GX-03/GX-05, ``sig.slug-history/1``): the entity URL-key
        # history — one append-only log of every issued public entity key. The
        # current rows carry the frozen hash + cosmetic slug; the terminal rows
        # record rename/merge/split/withdrawal so ``/id/<type>/<uuid>`` and
        # stale-key requests resolve truthfully — the rows JUR-05's single
        # redirect generator reads. A prior release's rows carry through
        # verbatim; a person entity emits nothing, ever (SIG-UI-112); a
        # publication-withdrawn entity is scrubbed entirely — its id may not
        # appear in a public artifact (P34.19/F-337), not even a tombstone.
        entity_history_rows = merge_history(
            previous_entity_history or (),
            label_registry,
            publication=build_spec.release_id(),
            url_types=entity_url_types,
            merged_into=entity_merged_into,
            withdrawn=withdrawn_entities,
        )
        entity_history_doc = history_doc(
            entity_history_rows,
            generated_at=generated_at,
            publication=build_spec.release_id(),
        )
        entity_history_path = f"{_WEB_DIR}/entity_slug_history.json"
        web_artifacts[entity_history_path] = _web_bytes(entity_history_doc)
        web_licenses[entity_history_path] = _SIG_SPDX
        web_compartments[entity_history_path] = _WEB_COMPARTMENT
        web_schemas[entity_history_path] = ENTITY_SLUG_HISTORY_SCHEMA
        web_counts[entity_history_path] = (
            len(entity_history_rows),
            len({r.uuid for r in entity_history_rows}),
        )

    notice_rows: list[NoticeRelevance] = []
    with dx.stage("procurement_relevance"), dx.guard("procurement_relevance"):
        # --- P36.30 (K2 GX-04 / D-K2-5, ``sig.procurement-relevance/1``): the
        # procurement relevance rule — ONE classification over every
        # notice-family entity in the registry (``matched_keyword`` +
        # products/CPV/NAICS inputs, the connectors' reviewed vocabulary read
        # as data). Surveillance surfaces (O1 supply graphs, entity pages —
        # GX-08a/GX-06) filter on the emitted verdict; an unclassified notice
        # is never silently dropped — it surfaces only as a buyer-page row
        # carrying the H-13 'not classified as surveillance-related' label.
        relevance_vocab = load_reviewed_vocabulary()
        notice_rows = _notice_relevance_rows(raw, label_registry, vocab=relevance_vocab)
        relevance_path = f"{_WEB_DIR}/procurement_relevance.json"
        relevance_payload = relevance_doc(
            notice_rows,
            generated_at=generated_at,
            publication=build_spec.release_id(),
            vocab=relevance_vocab,
        )
        web_artifacts[relevance_path] = _web_bytes(relevance_payload)
        web_licenses[relevance_path] = _SIG_SPDX
        web_compartments[relevance_path] = _WEB_COMPARTMENT
        web_schemas[relevance_path] = PROCUREMENT_RELEVANCE_SCHEMA
        web_counts[relevance_path] = (
            len(notice_rows),
            sum(1 for r in notice_rows if r.relevance == "surveillance_related"),
        )

    page_sightings: list[dict[str, Any]] = []
    with dx.stage("entity_pages"), dx.guard("entity_pages"):
        # --- P36.41 (K2 §4.2/§6.2 / A-10, R11-K13-GX-05a, ``sig.entity-page/1``) --
        # The contract-A entity twins — organisations, agencies and portals with
        # their relationship rows and degree-only facts. A registry auto-allowed
        # (keyed) entity emits one twin per compartment its facts license to —
        # ``web/entity/<url_type>/<slug>--<hash>/index.<comp>.json`` — schema-
        # registered so the release descriptor lists it (SIG-EXPORT-014). A
        # ``not_yet_reviewed`` organisation emits no twin (its typed state rides
        # ``labels/<comp>.jsonl`` — no key, no URL, never a broken page); a
        # withheld or person entity emits nothing, ever.
        page_identifiers: dict[str, list[tuple[str, str]]] = {}
        for row in raw.get("entity_labels") or []:
            try:
                page_identifiers.setdefault(str(row[0]), []).append((str(row[1]), str(row[2])))
            except (TypeError, IndexError):
                continue
        page_entity_types: dict[str, str] = {}
        for row in raw.get("label_entities") or []:
            try:
                page_entity_types[str(row[0])] = str(row[1])
            except (TypeError, IndexError):
                continue
        page_resolutions: dict[tuple[str, str], Mapping[str, Any]] = {}
        for _res in raw.get("materialized_resolutions") or []:
            try:
                page_resolutions[(str(_res["subject_id"]), str(_res["predicate_id"]))] = _res
            except (KeyError, TypeError):
                continue
        # P37.22 (GX-05b) — the contract-B section inputs, each consumed never
        # re-derived: the minted task handles ride the queue's own cards; the
        # dossier links the keyed registry's slug paths; the documents the
        # claim→artifact bindings joined to the published artifact metadata.
        page_task_index: dict[str, list[Mapping[str, Any]]] = {}
        for _card in queue_v2.cards:
            _sid = str(_card.get("subject_id") or "")
            if _sid:
                page_task_index.setdefault(_sid, []).append(_card)
        page_dossier_index: dict[str, Mapping[str, Any]] = (
            {
                jkey: {"slug_path": info.slug_path, "name": info.name, "level": info.level}
                for jkey, info in keyed.keys.items()
            }
            if keyed is not None
            else {}
        )
        page_claim_documents: dict[str, set[str]] = {}
        for _b in raw.get("claim_binding_detail") or []:
            try:
                page_claim_documents.setdefault(str(_b[0]), set()).add(str(_b[2]))
            except (TypeError, IndexError):
                continue
        page_doc_index: dict[str, Mapping[str, Any]] = {}
        for _a in raw.get("evidence_artifacts") or []:
            try:
                page_doc_index[str(_a[0])] = {
                    "title": str(_a[2]) if _a[2] else None,
                    "artifact_type": str(_a[3]) if _a[3] else None,
                    "source_id": str(_a[1]) if _a[1] else None,
                    "source_name": str(_a[8]) if _a[8] else None,
                }
            except (TypeError, IndexError):
                continue
        page_sightings = [
            {
                "claim_id": s.claim_id,
                "subject_id": s.subject_id,
                "source_id": s.source_id,
                "first_seen": s.first_seen_at.date().isoformat() if s.first_seen_at else None,
                "last_seen": s.last_seen_at.date().isoformat() if s.last_seen_at else None,
            }
            for s in dossier_sources._parse_sightings(raw.get("claim_sightings") or [])
        ]
        # D-P37.65a-15: the emitted published-record key set — compartment →
        # (entity_type, entity_id) for every sites.jsonl row. The release mints
        # exactly one record per unique pair, so a twin's cite.record_url may
        # name the route only when the pair lands here — an org/agency/portal
        # twin carries no site slice and its record route is a 404 the V1 link
        # leg flags (K13 R-6: never link a record that does not exist).
        page_record_keys: dict[str, frozenset[tuple[str, str]]] = {
            comp: frozenset(
                (
                    str((_row.data or {}).get("entity_type") or "deployment"),
                    str((_row.data or {}).get("entity_id") or ""),
                )
                for _row in _rows
            )
            for comp, _rows in slices.rows_by_compartment.items()
        }
        for path, (page_doc, page_comp) in sorted(
            entity_page.entity_page_artifacts(
                label_registry,
                claim_rows=raw.get("entity_page_claims") or [],
                edge_rows=m_edges,
                identifiers=page_identifiers,
                entity_types=page_entity_types,
                resolutions=page_resolutions,
                lineage=lineage_by_claim or {},
                source_names=source_names,
                entity_comps=label_comps,
                default_compartment=sig_compartment,
                publication=build_spec.release_id(),
                generated_at=generated_at,
                as_of=build_spec.as_of_snapshot,
                retrieval=retrieval,
                registry_license=registry,
                contradiction_rows=m_contradictions,
                sighting_rows=page_sightings,
                task_index=page_task_index,
                dossier_index=page_dossier_index,
                claim_documents=page_claim_documents,
                doc_index=page_doc_index,
                statement_rows=stmt_rows_by_comp,
                record_keys=page_record_keys,
            ).items()
        ):
            web_artifacts[path] = page_doc if isinstance(page_doc, bytes) else _web_bytes(page_doc)
            web_licenses[path] = str(comp_licenses.get(page_comp, _SIG_SPDX))
            web_compartments[path] = page_comp
            _schema = (
                page_doc.get("schema")
                if isinstance(page_doc, Mapping)
                else (_stmt.STATEMENT_SCHEMA if path.endswith(".jsonl") else None)
            )
            if _schema:
                web_schemas[path] = str(_schema)
            web_counts[path] = (1, 1)

    with dx.stage("graph_overview"), dx.guard("graph_overview"):
        # --- P37.24 (K2 GX-08a, R11-K13-GX-08a, ``sig.graph-overview/1``) -------
        # The four 08a overviews — types / supply / funding / operators — per
        # compartment, columnar (K2 §6.3), each with its static SVG + the
        # nodes/edges CSV downloads; ``web/graph/index.json`` carries the hub
        # manifest. ``published_by`` never mints an operator edge (NEW-2);
        # degree-only facts can never mint any edge (SIG-UI-117). A withheld or
        # review-pending entity is never a node.
        _relevance_by_eid = {str(r.entity_id): str(r.relevance) for r in notice_rows if r.entity_id}
        _relevance_fields: dict[str, dict[str, Any]] = {}
        for _row in raw.get("notice_relevance_facts") or []:
            try:
                _relevance_fields.setdefault(str(_row[0]), {}).setdefault(str(_row[1]), []).append(
                    str(_row[2])
                )
            except (TypeError, IndexError):
                continue
        _places: dict[str, graph_overview.PlaceInfo] = {}
        if keyed is not None:
            for _jk, _info in keyed.keys.items():
                _places[str(_jk)] = graph_overview.PlaceInfo(
                    name=str(_info.name or _jk),
                    slug_path=str(_info.slug_path or ""),
                    level=str(_info.level or ""),
                )
        _graph_ancestors: dict[str, tuple[str, ...]] = (
            {str(k): tuple(v) for k, v in placement.ancestor_chains().items()}
            if placement is not None
            else {}
        )
        for _path, (_payload, _comp) in sorted(
            graph_overview.build_overviews(
                label_registry,
                claim_rows=raw.get("entity_page_claims") or [],
                value_claims=claims,
                relevance=_relevance_by_eid,
                relevance_fields=_relevance_fields,
                lineage=lineage_by_claim or {},
                source_names=source_names,
                places=_places,
                ancestors=_graph_ancestors,
                entity_comps=label_comps,
                default_compartment=sig_compartment,
                publication=build_spec.release_id(),
                generated_at=generated_at,
                as_of=build_spec.as_of_snapshot,
                retrieval=retrieval,
                registry_license=registry,
            ).items()
        ):
            web_artifacts[_path] = _payload if isinstance(_payload, bytes) else _web_bytes(_payload)
            web_licenses[_path] = str(comp_licenses.get(_comp, _SIG_SPDX))
            web_compartments[_path] = _comp
            if _path.endswith(".json") and isinstance(_payload, Mapping) and _payload.get("schema"):
                web_schemas[_path] = str(_payload["schema"])
            elif "nodes." in _path.rsplit("/", 1)[-1]:
                web_schemas[_path] = graph_overview.GRAPH_NODES_SCHEMA
            elif "edges." in _path.rsplit("/", 1)[-1]:
                web_schemas[_path] = graph_overview.GRAPH_EDGES_SCHEMA

    with dx.stage("terms_disclosure"), dx.guard("terms_disclosure"):
        disclosure = _terms_disclosure_payload(
            slices.rows_by_compartment,
            as_of=dataset.as_of,
            generated_at=generated_at,
        )
        if disclosure is not None:
            path = f"{_WEB_DIR}/terms_disclosure.json"
            web_artifacts[path] = _web_bytes(disclosure)
            web_licenses[path] = _SIG_SPDX
            web_compartments[path] = _WEB_COMPARTMENT

    with dx.stage("sources_table"), dx.guard("sources_table"):
        # --- P35.37 (R11-K13-TX-09, SIG-TRANSP-013, J3 §5.4): the figure-evidence
        # artifacts the <Figure> pointer contract resolves into -----------------
        # ``web/sources.json`` — the ``sig.source-licence-table/1`` artifact the
        # /sources/ page's per-source row-count figures point at. It is the same
        # aggregation the web data layer would re-derive from the compartment
        # row streams — emitted once so the pointer lands on manifest-listed
        # bytes and the page can never drift from the downloads.
        sources_table = source_licences.source_licence_table(
            slices.rows_by_compartment, slices.index, registry=registry
        )
        # P35.39 (SIG-TRANSP-016): fail closed on any undeclared emitted column.
        for r in sources_table["rows"]:
            CR.assert_documented("source_licence_table", r.keys())
        sources_path = f"{_WEB_DIR}/sources.json"
        web_artifacts[sources_path] = _web_bytes(sources_table)
        web_licenses[sources_path] = _SIG_SPDX
        web_compartments[sources_path] = _WEB_COMPARTMENT
        web_schemas[sources_path] = source_licences.SCHEMA
        web_counts[sources_path] = (len(sources_table["rows"]), None)

    with dx.stage("evaluation"), dx.guard("evaluation"):
        # ``web/evaluation.json`` — the ``sig.resolution-eval/1`` record (DR-C3-03):
        # the numbers that measure SIG's own resolver (§32.5, SIG-METRIC-008b) are a
        # published release artifact — emitted verbatim from the committed record,
        # never a hard-coded page constant.
        eval_path = f"{_WEB_DIR}/evaluation.json"
        web_artifacts[eval_path] = (
            Path(__file__).resolve().parent / "data" / "resolution_eval.json"
        ).read_bytes()
        web_licenses[eval_path] = _SIG_SPDX
        web_compartments[eval_path] = _WEB_COMPARTMENT
        web_schemas[eval_path] = "sig.resolution-eval/1"

    with dx.stage("mech_eval"), dx.guard("mech_eval"):
        # ``web/mech_eval.json`` — the ``sig.mech-eval/1`` mechanical evaluation
        # report (P37.44 / CONF-09, SIG-EVAL-003 + SIG-EVAL-006 + SIG-CONF-012):
        # computed at export time from THIS release's latest completed camera-site
        # ER run + shared dedup view + the committed corpus record — so the
        # published estimands name this release's populations, source mix, ruleset
        # and window. With no completed run every spine measure reports
        # ``unavailable`` with the honest reason — never a fabricated figure.
        from resolution.camera_sites import CameraSiteRules as _CSR

        _mech_corpus = json.loads(
            (Path(__file__).resolve().parent / "data" / "mech_eval_corpus.json").read_text()
        )
        _mech_rules = _CSR.from_data()
        mech_eval_doc = mech_eval.build_mech_eval(
            runs=m_site_runs,
            dedup_view=dedup_view,
            member_records=member_records,
            corpus_doc=_mech_corpus,
            source_names=source_names,
            ruleset_version=str(_mech_rules.version),
            copy_tolerance_m=float(_mech_rules.copy_tolerance_m),
            as_of=dataset.as_of or generated_at[:10],
        )
        _lint = mech_eval.mech_eval_lint_errors(mech_eval_doc)
        if _lint:
            raise ValueError("sig.mech-eval/1 failed its own lint: " + "; ".join(_lint))
        mech_path = f"{_WEB_DIR}/mech_eval.json"
        web_artifacts[mech_path] = _web_bytes(mech_eval_doc)
        web_licenses[mech_path] = _SIG_SPDX
        web_compartments[mech_path] = _WEB_COMPARTMENT
        web_schemas[mech_path] = mech_eval.SCHEMA

    with dx.stage("quality_page"), dx.guard("quality_page"):
        # ``web/quality.json`` — the ``sig.quality-page/1`` public-quality
        # artifact (P37.45 / CONF-12, SIG-CONF-011 + SIG-CONF-001/010): the
        # whole registry declaration (every check, failing and ratchet
        # included — Q-L3-5) plus the measured ``sig.quality-report/1`` when
        # the caller binds one; ``None`` records its named absence. The page
        # renders only this artifact. SIG's own analytical expression →
        # CC-BY-4.0.
        _q_registry = _quality.load_registry()
        quality_page_doc = _quality.build_quality_page(
            _q_registry,
            quality_report,
            generated_at=generated_at,
            target=f"export {dataset.as_of or generated_at[:10]}",
        )
        _q_lint = _quality.quality_page_lint_errors(quality_page_doc)
        if _q_lint:
            raise ValueError("sig.quality-page/1 failed its own lint: " + "; ".join(_q_lint))
        quality_path = f"{_WEB_DIR}/quality.json"
        web_artifacts[quality_path] = _web_bytes(quality_page_doc)
        web_licenses[quality_path] = _SIG_SPDX
        web_compartments[quality_path] = _WEB_COMPARTMENT
        web_schemas[quality_path] = _quality.PAGE_SCHEMA

    # P36.50 (R11-K13-TX-10b, J3 §6.2/§6.7 — SIG-TRANSP-014/015): per-bundle
    # ATTRIBUTION.txt/LICENCE.txt + the per-source slices (the K9 C-8
    # statements slice + sites where applicable) — emitted from the same
    # compartment payload the JSON form carries so the captured terms and the
    # operator-accepted basis (ADR-183, no withdrawal) read identically.
    from . import downloads as _dl

    with dx.stage("compartment_attribution"), dx.guard("compartment_attribution"):
        _comp_attribution_payloads: dict[str, dict[str, Any]] = {}
        for comp, rows in sorted(slices.rows_by_compartment.items()):
            comp_license = str(comp_licenses.get(comp, _SIG_SPDX))
            payload = _compartment_attribution(
                comp,
                rows,
                index=slices.index,
                license_id=comp_license,
                license_url=policy_license_url(comp_license, registry),
                source_names=source_names,
                registry=registry,
                generated_at=generated_at,
            )
            if payload is None:
                continue
            _comp_attribution_payloads[comp] = payload
            path = f"{comp}/ATTRIBUTION.json"
            web_artifacts[path] = _web_bytes(payload)
            web_licenses[path] = comp_license
            web_compartments[path] = comp
            path = f"{comp}/ATTRIBUTION.txt"
            web_artifacts[path] = _dl.attribution_txt(payload, title=f"{comp} compartment")
            web_licenses[path] = comp_license
            web_compartments[path] = comp
            path = f"{comp}/LICENCE.txt"
            web_artifacts[path] = _dl.licence_txt(
                comp_license,
                policy_license_url(comp_license, registry),
                compartment=comp,
            )
            web_licenses[path] = comp_license
            web_compartments[path] = comp

    # Per-source slices — one ``by-source/<id>/`` bundle per source whose
    # rows landed in a compartment: its sites slice (when it contributes
    # site rows), its per-source statements slice (K9 C-8), and its own
    # ATTRIBUTION.txt/LICENCE.txt. A required-but-empty attribution refuses
    # (SIG-TRANSP-015) — the slice inherits the compartment licence, never a
    # re-computed one.
    _slice_ids_by_comp: dict[str, dict[str, frozenset[str]]] = {
        comp: _dl.slice_source_ids([{"source_id": r.source_id} for r in rows])
        for comp, rows in slices.rows_by_compartment.items()
    }
    _dl_mirror = _dl.mirror_posture(mirror_registry_path)
    _dl_release_id = build_spec.release_id()

    def _file_entry(path: str, data: bytes, count: int | None) -> dict[str, Any]:
        """One listing row for a slice file — sha256 + the R2 content-hash
        href computed from the emitted bytes themselves (A-3 = a)."""
        sha = sha256_hex(data)
        entry: dict[str, Any] = {
            "path": path,
            "name": path.rsplit("/", 1)[-1],
            "format": path.rsplit(".", 1)[-1],
            "bytes": len(data),
            "sha256": sha,
            "href": _dl.download_href(str(_dl_mirror["base_url"]), _dl_release_id, path, sha),
        }
        if count is not None:
            entry["rows"] = count
        return entry

    source_downloads: dict[str, list[dict[str, Any]]] = {}
    with dx.stage("source_slices"), dx.guard("source_slices"):
        for comp, by_source in sorted(_slice_ids_by_comp.items()):
            comp_license = str(comp_licenses.get(comp, _SIG_SPDX))
            license_url = policy_license_url(comp_license, registry)
            sites_csv = bundle.artifact_bytes.get(f"{comp}/sites.csv")
            statements = web_artifacts.get(f"{comp}/statements.jsonl")
            for sid, slice_ids in sorted(by_source.items()):
                with dx.guard("source_slices", sid):
                    files, counts = _dl.emit_source_slice(
                        sid,
                        sites_csv=sites_csv,
                        statements_jsonl=statements,
                        slice_ids=slice_ids,
                        attribution_payload=_comp_attribution_payloads.get(comp),
                        license_id=comp_license,
                        license_url=license_url,
                        compartment=comp,
                        release_id=_dl_release_id,
                    )
                    for path, data in files.items():
                        web_artifacts[path] = data
                        web_licenses[path] = comp_license
                        web_compartments[path] = comp
                        if path.endswith((".jsonl.gz", ".csv.gz")):
                            web_counts[path] = (counts.get(path, 0), None)
                            if path.endswith("statements.jsonl.gz"):
                                web_schemas[path] = _stmt.STATEMENT_SCHEMA
                    # P36.53 (K5 §3.2): the dossier source row's downloads[] —
                    # the same by-source/<sid>/ files, listed once (never a
                    # re-computed slice).
                    source_downloads.setdefault(sid, []).extend(
                        _file_entry(p, d, counts.get(p)) for p, d in sorted(files.items())
                    )

    # --- P36.53 (R11-K13-DSRC-03 / K5 §6, SIG-DSRC-007): the per-dossier
    # slices — ``by-dossier/<slug>/<compartment>/`` (sites.csv.gz +
    # statements.jsonl.gz + ATTRIBUTION.txt/LICENCE.txt) materialised for
    # country/admin-1 dossiers and the ``unplaced`` sentinel only (D-K5-1
    # "as recommended"; county/place readers get the recipe block inside
    # the artifact, never a 4× materialisation). The dossier's member set
    # is the contribution accumulation's own ``subjects`` — the same
    # records its ``records`` figure counts; the permitted set is the
    # compartment's gated slice sources, so an unflipped/refused source
    # is refused by the builder with no override path (HG-03 E4).
    # D-P37.68d-3: the per-page statement and sighting working sets are read
    # only by the stages above; free them before the slice loop, tiles,
    # provenance and the manifest add their own national-scale peaks.
    with dx.stage("dossier_slices"):
        del stmt_rows_by_comp, page_sightings
        downloads_by_slug: dict[str, list[dict[str, Any]]] = {}
        dossier_names: dict[str, str] = {}
        unplaced_download_items: list[dict[str, Any]] = []
        # D-P37.68d-3: per-compartment inputs computed once, not once per dossier —
        # the slice index over sites.csv/statements.jsonl, the gated (permitted)
        # base sources, and entity_id -> contributing base sources.
        _slice_index: dict[str, _dl.DossierSliceIndex] = {}
        _permitted_by_comp: dict[str, frozenset[str]] = {}
        _entity_sources_by_comp: dict[str, dict[str, set[str]]] = {}

        def _comp_inputs(
            comp: str,
        ) -> tuple[_dl.DossierSliceIndex, frozenset[str], dict[str, set[str]]]:
            if comp not in _slice_index:
                comp_rows = slices.rows_by_compartment.get(comp, ())
                _permitted_by_comp[comp] = frozenset(
                    str(r.source_id).split("@", 1)[0] for r in comp_rows
                )
                by_entity: dict[str, set[str]] = {}
                for r in comp_rows:
                    by_entity.setdefault(str(r.data.get("entity_id") or ""), set()).add(
                        str(r.source_id).split("@", 1)[0]
                    )
                _entity_sources_by_comp[comp] = by_entity
                _slice_index[comp] = _dl.DossierSliceIndex.build(
                    bundle.artifact_bytes.get(f"{comp}/sites.csv"),
                    web_artifacts.get(f"{comp}/statements.jsonl"),
                )
            return _slice_index[comp], _permitted_by_comp[comp], _entity_sources_by_comp[comp]

        for key, acc in sorted(contribution_plan.dossiers.items()):
            with dx.guard("dossier_slices", key):
                info = (
                    contribution_plan.keyed.keys.get(key)
                    if contribution_plan.keyed is not None
                    else None
                )
                level = info.level if info is not None else None
                is_unplaced = key == dossier_keys.UNPLACED
                if not is_unplaced and level not in _dl.DOSSIER_SLICE_LEVELS:
                    continue
                slug = contribution_plan.slug_path(key)
                subjects = frozenset(acc.subjects)
                entries: list[dict[str, Any]] = []
                for comp in sorted(acc.compartments):
                    comp_license = str(comp_licenses.get(comp, _SIG_SPDX))
                    license_url = policy_license_url(comp_license, registry)
                    sites_csv = bundle.artifact_bytes.get(f"{comp}/sites.csv")
                    statements = web_artifacts.get(f"{comp}/statements.jsonl")
                    comp_index, permitted, entity_sources = _comp_inputs(comp)
                    comp_source_ids = frozenset(
                        src
                        for e in (
                            [e for e in subjects if e in entity_sources]
                            if len(subjects) <= len(entity_sources)
                            else [e for e in entity_sources if e in subjects]
                        )
                        for src in entity_sources[e]
                    )
                    files, counts = _dl.emit_dossier_slice(
                        slug,
                        comp,
                        sites_csv=sites_csv,
                        statements_jsonl=statements,
                        subject_ids=subjects,
                        source_ids=comp_source_ids,
                        permitted_source_ids=permitted,
                        attribution_payload=_comp_attribution_payloads.get(comp),
                        license_id=comp_license,
                        license_url=license_url,
                        index=comp_index,
                    )
                    if not files:
                        continue
                    for path, data in files.items():
                        web_artifacts[path] = data
                        web_licenses[path] = comp_license
                        web_compartments[path] = comp
                        if path.endswith((".jsonl.gz", ".csv.gz")):
                            web_counts[path] = (counts.get(path, 0), None)
                            if path.endswith("statements.jsonl.gz"):
                                web_schemas[path] = _stmt.STATEMENT_SCHEMA
                    entries.append(
                        {
                            "compartment": comp,
                            "license": comp_license,
                            "directory": f"{_dl.DOSSIER_SLICE_DIR}/{slug}/{comp}/",
                            "files": [
                                _file_entry(p, d, counts.get(p)) for p, d in sorted(files.items())
                            ],
                        }
                    )
                if entries:
                    downloads_by_slug[slug] = entries
                    dossier_names[slug] = (
                        contribution_plan.keyed.display_name(key)
                        if contribution_plan.keyed is not None
                        and key in contribution_plan.keyed.keys
                        else slug
                    )
                    if is_unplaced:
                        unplaced_download_items = entries

        # D-P37.68d-3: the per-compartment slice indexes are done.
        _slice_index.clear()
        _entity_sources_by_comp.clear()
        _permitted_by_comp.clear()
    if dx.enabled:
        with dx.guard("diagnostic_counts"):
            dx.count("dossier_slice_dossiers", len(downloads_by_slug))
            dx.count("dossier_slice_entries", sum(len(v) for v in downloads_by_slug.values()))

    with dx.guard("unplaced_downloads"):
        # K4 §5.5's download slot on the unplaced report — the materialised
        # ``by-dossier/unplaced/<comp>/`` slices now fill it (DSRC-03); the
        # report's own bytes are re-stamped so the slot names real files.
        if unplaced_doc is not None and unplaced_download_items:
            unplaced_doc["downloads"] = {
                "status": "emitted",
                "note": (
                    "Per-compartment downloads of this report — the same "
                    "by-dossier slices the jurisdiction dossiers carry."
                ),
                "items": unplaced_download_items,
            }
            web_artifacts[f"{_WEB_DIR}/unplaced.json"] = _web_bytes(unplaced_doc)

    with dx.stage("attribution_corrections"), dx.guard("attribution_corrections"):
        # --- P34.21b (E2-12): the dated attribution-correction record ------------
        # The /sources/ note renders only when THIS export's effective rights
        # resolve through ADR-194 correction decisions — absent otherwise (a
        # pre-backfill export shows no note, never a fabricated correction).
        corrections = _attribution_corrections_payload(
            claims, as_of=dataset.as_of, generated_at=generated_at
        )
        if corrections is not None:
            path = f"{_WEB_DIR}/attribution_corrections.json"
            web_artifacts[path] = _web_bytes(corrections)
            web_licenses[path] = _SIG_SPDX
            web_compartments[path] = _WEB_COMPARTMENT

    transparency_artifacts: dict[str, bytes] = {}
    with dx.stage("transparency"), dx.guard("transparency"):
        # --- P35.33 (J3 §3.1–3.2 + K9 C-4…C-7 + K10 C-13): the transparency
        # run/capture/issue release artifacts under transparency/. The
        # evaluation instant is the release as-of — a release-bound value,
        # never the reader's clock (K9 C-4's two-clocks rule).
        transparency_at = (
            _parse_instant(str(getattr(dataset, "as_of", "") or ""))
            or _parse_instant(generated_at)
            or datetime.now(UTC)
        )
        # P35.35: the source ids this release's published site records name —
        # the ``with site records`` attribute K9 C-1 counts.
        site_source_ids: set[str] = set()
        for site in dataset.sites:
            site_source_ids.update(site.source_ids)
        transparency_artifacts = emit_transparency_artifacts(
            raw,
            claims=list(claims or ()),
            cadence_sources=cadence_sources,
            scheduler_drift=scheduler_drift,
            site_source_ids=site_source_ids,
            at=transparency_at,
            contributions_by_source=contribution_plan.contributions_by_source,
        )
        for path, data in transparency_artifacts.items():
            web_artifacts[path] = data
            web_licenses[path] = _SIG_SPDX
            web_compartments[path] = _META_COMPARTMENT
    with dx.stage("dossier_sources_render"), dx.guard("dossier_sources_render"):
        # The dossier contribution artifacts render AFTER sources.json exists —
        # the dossier source rows read the emitted registry fields back so both
        # surfaces show one derivation (TRANSP-040).
        for path, data in contribution_plan.render(
            transparency_artifacts,
            downloads=downloads_by_slug,
            source_downloads=source_downloads,
            collector=dx,
        ).items():
            web_artifacts[path] = data
            web_licenses[path] = _SIG_SPDX
            web_compartments[path] = _WEB_COMPARTMENT
            if path.endswith(".json"):
                web_schemas[path] = dossier_sources.SCHEMA
            elif path.endswith(".runs.jsonl.gz"):
                # Row-stream manifest metadata (J3 §6.5): the row count +
                # distinct contributing sources, read back from the emitted
                # bytes — never a parallel derivation.
                try:
                    run_rows = [
                        json.loads(line)
                        for line in gzip.decompress(data).decode("utf-8").splitlines()
                        if line.strip()
                    ]
                except (OSError, ValueError):
                    run_rows = []
                web_counts[path] = (
                    len(run_rows),
                    len({str(r.get("source_id")) for r in run_rows if r.get("source_id")}) or None,
                )
                web_schemas[path] = dossier_sources.RUNS_ROW_SCHEMA

    # --- per-compartment PMTiles (ODbL attribution on the OSM layer) ------------
    # P35.52 (sig.map-tiles/2, ADR-156): content-hash-named archives +
    # web/tiles/index.json — <compartment>-sites.<sha8>.pmtiles where sha8 is
    # the leading 8 hex of the archive sha256, so nginx can serve them
    # immutable and release pinning is byte-exact (D12). One archive per
    # licence compartment — counts are summed in the browser, never pooled
    # into a licence-mixed public file (ADR-106 §4).
    with dx.stage("tiles"), dx.guard("tiles"):
        tile_renderers: dict[str, str] = {}
        # (published_path, compartment, license, bytes)
        tile_artifacts: list[tuple[str, str, str, bytes]] = []
        tiles_index_entries: list[dict[str, Any]] = []
        for pt in bundle.placed:
            with dx.guard("tiles", pt.compartment):
                if pt.table.name != "sites" or pt.table.kind != "geo":
                    continue
                geojson_path = f"{pt.compartment}/sites.geojson"
                geojson_bytes = bundle.artifact_bytes.get(geojson_path)
                if geojson_bytes is None:
                    continue
                attribution = _compartment_tile_attribution(
                    slices.rows_by_compartment.get(pt.compartment, []), slices.index
                )
                rendered = _render_tiles(
                    pt.compartment,
                    geojson_bytes,
                    pt.license,
                    attribution=attribution,
                    source_index=_dict_source_index,
                    tech_codes=_dict_tech_codes,
                    vendor_slots=_dict_vendor_slots,
                )
                tile_path = f"{_WEB_DIR}/tiles/{pt.compartment}-sites.{rendered.sha256[:8]}.pmtiles"
                web_artifacts[tile_path] = rendered.data
                tile_renderers[pt.compartment] = rendered.renderer
                tile_artifacts.append((tile_path, pt.compartment, pt.license, rendered.data))
                tiles_index_entries.append(
                    tiles_index_entry(
                        compartment=pt.compartment,
                        path=tile_path,
                        license_id=pt.license,
                        attribution=attribution,
                        rendered=rendered,
                        source=geojson_path,
                    )
                )
        tiles_index_bytes = canonical_json(tiles_index_document(tiles_index_entries))
        web_artifacts[f"{_WEB_DIR}/tiles/index.json"] = tiles_index_bytes
        web_schemas[f"{_WEB_DIR}/tiles/index.json"] = TILES_INDEX_SCHEMA

    provenance = b""
    provenance_jsonld = b""
    with dx.stage("provenance"), dx.guard("provenance"):
        # --- the PROV-O lineage (§21.6) --------------------------------------------
        _prov_lineage = _provenance_lineage(
            dataset,
            source_names,
            raw.get("claim_binding_detail") or [],
            lane_by_source=lane_by_source,
            release_id=build_spec.release_id(),
            generated_at=generated_at,
        )
        provenance = provo.export_lineage(_prov_lineage, fmt="nt").encode("utf-8")
        # P35.39 (SIG-TRANSP-016 / J3 §6.6): the JSON-LD twin — canonicalised for
        # byte stability (rdflib json-ld makes no ordering promise).
        provenance_jsonld = canonical_json(
            json.loads(provo.export_lineage(_prov_lineage, fmt="json-ld"))
        )

    # --- the loud exclusions report --------------------------------------------
    exclusions = {
        "schema": "p27.4/exclusions/1.0.0",
        "as_of": dataset.as_of,
        "generated_at": generated_at,
        "note": note,
        "refused": site_exclusions,
        # P34.19 (F-337, SIG-GOV-007): the committed publication-withdrawal
        # targets dropped before any surface was built — recorded loudly, one
        # row per suppressed claim.
        "withdrawn": withdrawn_claims,
        "totals": {
            "refused_slices": len(site_exclusions),
            "refused_rows": sum(int(e["rows"]) for e in site_exclusions),
            "withdrawn_claims": len(withdrawn_claims),
        },
    }

    with dx.stage("manifest"):
        manifest, metadata_artifacts = _extended_manifest(
            bundle,
            web_artifacts=web_artifacts,
            tile_artifacts=tile_artifacts,
            web_licenses=web_licenses,
            web_compartments=web_compartments,
            web_schemas=web_schemas,
            web_counts=web_counts,
            provenance=provenance,
            provenance_jsonld=provenance_jsonld,
            exclusions=exclusions,
            downloads_ctx={
                "release_id": build_spec.release_id(),
                "generated_at": generated_at,
                "mirror": _dl_mirror,
                "signed": download_signing,
                "source_names": source_names,
                "dossier_names": dossier_names,
            },
        )
    if dx.enabled:
        # D-P37.68d-3: a diagnostic build is marked — the manifest carries
        # ``"diagnostic": true`` and write_to drops the DIAGNOSTIC marker first.
        manifest = replace(manifest, diagnostic=True)
    return SpineExport(
        bundle=bundle,
        web_artifacts=web_artifacts,
        provenance=provenance,
        exclusions=exclusions,
        manifest=manifest,
        tile_renderers=tile_renderers,
        metadata_artifacts=metadata_artifacts,
        restricted_artifacts=restricted_artifacts,
        diagnostic=dx.enabled,
    )


def _web_bytes(payload: Any) -> bytes:
    """Deterministic, human-diffable JSON for a web surface (indented, sorted)."""
    return (json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False) + "\n").encode(
        "utf-8"
    )


def _render_tiles(
    compartment: str,
    geojson_bytes: bytes,
    license_id: str,
    *,
    attribution: str | None = None,
    source_index: Mapping[tuple[str, str], int] | None = None,
    tech_codes: Mapping[str, int] | None = None,
    vendor_slots: Mapping[str, int] | None = None,
) -> RenderedTiles:
    """Render one compartment's sites.geojson → a ``sig.map-tiles/2`` archive.

    Thin alias over :func:`exports.tiles.render_compartment_sites_pmtiles` (the shared
    per-compartment renderer — ODbL keeps its OSM notice, the ``cells`` +
    ``sites`` contract layers, z0–z14 via tippecanoe or the pure-Python
    encoder). ``attribution`` is the drawn sources' own credit (P34.21a /
    E2-12); absent it, the licence-level fallback stands.
    """
    return render_compartment_sites_pmtiles(
        compartment,
        geojson_bytes,
        license_id,
        attribution=attribution,
        source_index=source_index,
        tech_codes=tech_codes,
        vendor_slots=vendor_slots,
    )


#: Bundle-level metadata artifacts the spine manifest regenerates over the
#: FULL artifact set (the bundle's copies only describe the bundle's tables —
#: the release's dictionary/catalog/datapackage must cover every emitted
#: column of every artifact, SIG-TRANSP-016).
_REGENERATED_METADATA = frozenset({"datapackage.json", "dictionary.json", "catalog.jsonld"})


def _row_sources_from_bytes(path: str, data: bytes) -> list[str]:
    """The upstream source ids a row-bearing artifact drew on — read back from
    the emitted bytes so the descriptor's ``sources`` is the artifact's own
    truth, never a parallel derivation."""
    ids: set[str] = set()
    try:
        if path.endswith(".jsonl"):
            for line in data.decode("utf-8").splitlines():
                if not line.strip():
                    continue
                row = json.loads(line)
                for key in ("source_id", "source", "sourceId", "label_source_id"):
                    value = row.get(key)
                    if isinstance(value, str) and value:
                        ids.add(value)
        elif path.endswith(".json"):
            doc = json.loads(data)
            rows = doc if isinstance(doc, list) else doc.get("rows") or doc.get("sources") or []
            for row in rows if isinstance(rows, list) else []:
                if isinstance(row, Mapping):
                    for key in ("source_id", "source", "sourceId", "label_source_id"):
                        value = row.get(key)
                        if isinstance(value, str) and value:
                            ids.add(value)
    except (ValueError, UnicodeDecodeError):
        return []  # a document that doesn't parse as rows asserts no sources
    return sorted(ids)


def _extended_manifest(
    bundle: Bundle,
    *,
    web_artifacts: Mapping[str, bytes],
    tile_artifacts: Sequence[tuple[str, str, str, bytes]],
    provenance: bytes,
    exclusions: Mapping[str, Any],
    provenance_jsonld: bytes | None = None,
    web_licenses: Mapping[str, str] | None = None,
    web_compartments: Mapping[str, str] | None = None,
    web_schemas: Mapping[str, str] | None = None,
    web_counts: Mapping[str, tuple[int, int | None]] | None = None,
    downloads_ctx: Mapping[str, Any] | None = None,
) -> tuple[Manifest, dict[str, bytes]]:
    """Extend the bundle manifest with the web JSONs, tiles, provenance, exclusions.

    Every added artifact carries its checksum + compartment + computed licence, so a
    consumer can verify integrity and know the governing licence of each file
    (SIG-EXPORT-001/006). P35.36: ``web_schemas`` records the emitted ``sig.*``
    row-schema id (``sig.statement/1`` on the statements files) and
    ``web_counts`` the ``(row_count, distinct_entities)`` pair where the
    artifact is a row stream.

    P35.39 (SIG-TRANSP-016 / J3 §6.5–6.6): the bundle-scope metadata artifacts
    (``datapackage.json``, ``dictionary.json``, ``catalog.jsonld``,
    ``schemas/*``) are **regenerated over the extended artifact set** — the
    release's dictionary covers every emitted column of every stream and
    payload, its datapackage links a Table Schema per registry resource, and
    its DCAT catalog distributes every listed file. Returns the manifest plus
    the regenerated metadata bytes (they supersede the bundle-scope copies;
    ``SpineExport.write_to`` writes them last).
    """
    from . import dcat as _dcat
    from . import frictionless as _fl

    # Each tile is labelled with the compartment its sites were placed in (and that
    # compartment's licence) — a CC-BY-SA tile is never filed under `sig_graph` (ADR-106).
    tiles = {path: (comp, lic) for path, comp, lic, _ in tile_artifacts}
    labels = dict(web_licenses or {})
    compartments_for = dict(web_compartments or {})
    schemas = dict(web_schemas or {})
    counts = dict(web_counts or {})
    artifacts: list[Artifact] = [
        a
        for a in bundle.manifest.artifacts
        if a.path not in _REGENERATED_METADATA and not a.path.startswith(f"{CR.SCHEMAS_DIR}/")
    ]
    for path in sorted(web_artifacts):
        data = web_artifacts[path]
        if path in tiles:
            compartment, license_id = tiles[path]
            artifacts.append(
                Artifact.of(
                    name=Path(path).name,
                    path=path,
                    media_type="application/vnd.pmtiles",
                    compartment=compartment,
                    license=license_id,
                    data=data,
                )
            )
        else:
            row_count, distinct_entities = counts.get(path, (None, None))
            artifacts.append(
                Artifact.of(
                    name=Path(path).name,
                    path=path,
                    media_type=(
                        "application/x-ndjson"
                        if path.endswith(".jsonl")
                        else "application/gzip"
                        if path.endswith(".gz")
                        else "application/json"
                    ),
                    compartment=compartments_for.get(path, _WEB_COMPARTMENT),
                    license=labels.get(path, _SIG_SPDX),
                    data=data,
                    row_count=row_count,
                    distinct_entities=distinct_entities,
                    schema=schemas.get(path),
                )
            )
    # --- P35.39: the release-scope metadata, regenerated over every artifact --
    metadata_bytes: dict[str, bytes] = {}
    artifacts.append(
        Artifact.of(
            name="provenance.ttl",
            path="provenance.ttl",
            media_type="text/turtle",
            compartment=_META_COMPARTMENT,
            license=_SIG_SPDX,
            data=provenance,
        )
    )
    if provenance_jsonld is not None:
        artifacts.append(
            Artifact.of(
                name="provenance.jsonld",
                path="provenance.jsonld",
                media_type="application/ld+json",
                compartment=_META_COMPARTMENT,
                license=_SIG_SPDX,
                data=provenance_jsonld,
            )
        )
        metadata_bytes["provenance.jsonld"] = provenance_jsonld
    artifacts.append(
        Artifact.of(
            name="exclusions.json",
            path="exclusions.json",
            media_type="application/json",
            compartment=_META_COMPARTMENT,
            license=_SIG_SPDX,
            data=canonical_json(exclusions),
        )
    )

    artifact_bytes: dict[str, bytes] = dict(bundle.artifact_bytes)
    artifact_bytes.update(web_artifacts)
    artifact_bytes["provenance.ttl"] = provenance
    if provenance_jsonld is not None:
        artifact_bytes["provenance.jsonld"] = provenance_jsonld
    artifact_bytes["exclusions.json"] = canonical_json(exclusions)

    paths_by_resource: dict[str, list[str]] = {}
    documents: list[dict[str, Any]] = []
    sources_by_resource: dict[str, list[str]] = {}
    for art in artifacts:
        res = CR.assert_path_documented(art.path)
        if res is None:
            if art.path.startswith("by-source/"):
                # P36.50: the per-source slice directory is documented once
                # as a pattern, not one row per emitted file (the dictionary
                # page would otherwise list every slice file).
                continue
            doc: dict[str, Any] = {
                "path": art.path,
                "media_type": art.media_type,
                "compartment": art.compartment,
                "license": art.license,
            }
            if art.schema is not None:
                doc["schema"] = art.schema
            documents.append(doc)
        else:
            paths_by_resource.setdefault(res, []).append(art.path)
            for sid in _row_sources_from_bytes(art.path, artifact_bytes[art.path]):
                if sid not in sources_by_resource.setdefault(res, []):
                    sources_by_resource[res].append(sid)
    resources = sorted(paths_by_resource)
    for srcs in sources_by_resource.values():
        srcs.sort()

    # A Table Schema for every emitted resource (J3 §6.5).
    schema_bytes = CR.table_schema_artifacts(resources)
    metadata_bytes.update(schema_bytes)
    for path, data in schema_bytes.items():
        artifacts.append(
            Artifact.of(
                name=Path(path).name,
                path=path,
                media_type="application/json",
                compartment=_META_COMPARTMENT,
                license=_SIG_SPDX,
                data=data,
            )
        )

    # The release-scope datapackage — the bundle's covers only its tables;
    # this one lists every row-bearing artifact with its Table Schema link and
    # upstream sources (J1 NEW-11's missing fields).
    tabular = [
        a
        for a in artifacts
        if CR.resource_for_path(a.path) is not None
        and a.path not in {e.path for e in bundle.evidence_artifacts}
    ]
    schema_by_path = {
        a.path: CR.table_schema_path(res)
        for a in tabular
        if (res := CR.resource_for_path(a.path)) is not None
    }
    sources_by_path = {
        a.path: sources_by_resource.get(CR.resource_for_path(a.path) or "", ()) for a in tabular
    }
    dp_bytes = _fl.data_package(
        tuple(tabular),
        bundle.build_spec,
        schema_by_path=schema_by_path,
        sources_by_path=sources_by_path,
    )
    metadata_bytes["datapackage.json"] = dp_bytes
    artifacts.append(
        Artifact.of(
            name="datapackage.json",
            path="datapackage.json",
            media_type="application/json",
            compartment=_META_COMPARTMENT,
            license=_SIG_SPDX,
            data=dp_bytes,
        )
    )

    # dictionary.json — resource entries + the document listing: every
    # non-row-bearing artifact, plus the generated schema/descriptor set.
    dict_documents: list[dict[str, Any]] = [
        *documents,
        {
            "path": "datapackage.json",
            "media_type": "application/json",
            "compartment": _META_COMPARTMENT,
            "license": _SIG_SPDX,
        },
        *[
            {
                "path": p,
                "media_type": "application/json",
                "compartment": _META_COMPARTMENT,
                "license": _SIG_SPDX,
                "schema": CR.TABLESCHEMA_PROFILE,
            }
            for p in sorted(schema_bytes)
        ],
        {
            "path": "dictionary.json",
            "media_type": "application/json",
            "compartment": _META_COMPARTMENT,
            "license": _SIG_SPDX,
            "schema": CR.DICTIONARY_SCHEMA,
        },
        {
            "path": "catalog.jsonld",
            "media_type": "application/ld+json",
            "compartment": _META_COMPARTMENT,
            "license": _SIG_SPDX,
        },
    ]
    if downloads_ctx is not None:
        dict_documents += [
            {
                "path": "by-dossier/<slug-path>/<compartment>/",
                "media_type": "directory",
                "description": (
                    "per-dossier slice directory (P36.53 / K5 §6, D-K5-1): "
                    "country/admin-1 dossiers plus the unplaced report — the "
                    "dossier's sites.csv.gz slice, its statements.jsonl.gz "
                    "slice (sig.statement/1 rows on the dossier's member "
                    "records, placement + sightings columns), and its own "
                    "ATTRIBUTION.txt/LICENCE.txt"
                ),
            },
            {
                "path": "by-source/<source_id>/",
                "media_type": "directory",
                "description": (
                    "per-source slice directory — the source's sites.csv.gz "
                    "(when it contributes site rows), its statements.jsonl.gz "
                    "slice (the K9 C-8 per-source statements slice, sharing "
                    "the compartment statements row schema) and its own "
                    "ATTRIBUTION.txt/LICENCE.txt bundle files"
                ),
            },
            {
                "path": "web/downloads.json",
                "media_type": "application/json",
                "compartment": _WEB_COMPARTMENT,
                "license": _SIG_SPDX,
                "schema": "sig.download-listing/1",
            },
        ]
    dict_bytes = canonical_json(
        CR.dictionary_document(
            build_spec=bundle.build_spec,
            resources=resources,
            paths_by_resource=paths_by_resource,
            documents=dict_documents,
            sources_by_resource=sources_by_resource,
        )
    )
    metadata_bytes["dictionary.json"] = dict_bytes
    artifacts.append(
        Artifact.of(
            name="dictionary.json",
            path="dictionary.json",
            media_type="application/json",
            compartment=_META_COMPARTMENT,
            license=_SIG_SPDX,
            data=dict_bytes,
            schema=CR.DICTIONARY_SCHEMA,
        )
    )
    catalog_bytes = _dcat.export_catalog(
        tuple(artifacts),
        release_id=bundle.build_spec.release_id(),
        created=bundle.build_spec.as_of_snapshot.isoformat(),
        compartments_public={a.compartment for a in artifacts},
    )
    metadata_bytes["catalog.jsonld"] = catalog_bytes
    artifacts.append(
        Artifact.of(
            name="catalog.jsonld",
            path="catalog.jsonld",
            media_type="application/ld+json",
            compartment=_META_COMPARTMENT,
            license=_SIG_SPDX,
            data=catalog_bytes,
        )
    )

    # P36.50 (R11-K13-TX-10b, SIG-TRANSP-014/018, SIG-UI-082): the downloads
    # listing ``web/downloads.json`` — every downloadable file with licence,
    # format, size, row count and sha256, grouped by compartment / per-source
    # slice / release-integrity / transparency-metadata, plus the R2-host
    # download links (A-3 = a) and the signature block (D-J3-8 = a; the
    # ``unsigned`` state is declared, never silent). Emitted last so the
    # listing covers every other artifact; the listing names itself in the
    # note rather than listing its own checksum.
    if downloads_ctx is not None:
        from . import downloads as _dl2

        listing_bytes = canonical_json(
            _dl2.download_listing(
                artifacts,
                release_id=str(downloads_ctx["release_id"]),
                generated_at=str(downloads_ctx["generated_at"]),
                mirror=dict(downloads_ctx["mirror"]),
                signed=bool(downloads_ctx.get("signed")),
                source_names=dict(downloads_ctx.get("source_names") or {}),
                dossier_names=dict(downloads_ctx.get("dossier_names") or {}),
            )
        )
        metadata_bytes["web/downloads.json"] = listing_bytes
        artifacts.append(
            Artifact.of(
                name="downloads.json",
                path="web/downloads.json",
                media_type="application/json",
                compartment=_WEB_COMPARTMENT,
                license=_SIG_SPDX,
                data=listing_bytes,
                schema="sig.download-listing/1",
            )
        )

    return (
        Manifest(build_spec=bundle.build_spec, artifacts=tuple(artifacts)),
        metadata_bytes,
    )


def _provenance_lineage(
    dataset: ShapedDataset,
    source_names: Mapping[str, str],
    binding_detail: Sequence[Sequence[Any]],
    *,
    lane_by_source: Mapping[str, Mapping[str, Any]],
    release_id: str,
    generated_at: str,
) -> provo.Lineage:
    """Build the PROV-O lineage for the release (§21.6, SIG-INGEST-016).

    Every source the export drew from is a ``prov:Agent``; the export build and
    the real retrieving ``ingest_run``s are ``prov:Activity``s; each bound
    ``evidence_capture`` row is a ``prov:Entity`` attributed to its source and
    generated by the run that actually retrieved it.

    P35.38b (F5 PKG-09b / R11-SAFE-06): capture times are the recorded
    ``retrieved_at`` values — never the export clock (the pre-fix defect
    stamped ``generated_at`` on every capture) — and each capture carries its
    content digest plus the S-6-gated upstream reference
    (``statements.upstream_block`` — the identical lane vocabulary the
    statements path emits). The export run ``prov:used`` every bound capture.
    A spine whose ``claim_binding_detail`` is absent (pre-P32.2) degrades to
    the source-agent + export-run skeleton — honest absence, never a
    fabricated capture.

    ``_provenance_ttl`` serialises it as canonical N-Triples (a valid Turtle
    subset) and ``_provenance_jsonld`` as canonical JSON-LD — both
    byte-reproducible (SIG-EXPORT-003).
    """
    source_ids: set[str] = set()
    for site in dataset.sites:
        source_ids.update(site.source_ids)
    for s in dataset.sources:
        source_ids.add(s.freshness.source_id)
    generated = _parse_instant(generated_at)

    def _lane(sid: str | None) -> tuple[str, str | None]:
        entry = (lane_by_source or {}).get(str(sid or "")) or {}
        decision = entry.get("decision")
        return str(getattr(decision, "lane", "unknown") or "unknown"), entry.get("p8")

    captures_by_id: dict[str, dict[str, Any]] = {}
    runs_by_id: dict[str, dict[str, Any]] = {}
    for row in _tuples_to_dicts(binding_detail, _stmt.BINDING_DETAIL_COLUMNS):
        # Every source the export drew from is a prov:Agent — a bound capture
        # cites the export even when the source surfaced no sites/freshness
        # rows (the OPS-EXPORT-GCE-6 okc_council_statement refusal: an
        # un-typed wasAttributedTo target fails closed).
        bound_src = str(row.get("artifact_source_id") or "")
        if bound_src:
            source_ids.add(bound_src)
        cid = str(row.get("capture_id") or "")
        if not cid or cid in captures_by_id:
            continue
        captures_by_id[cid] = row
        rid = str(row.get("retrieved_by_run_id") or "")
        if rid and rid not in runs_by_id:
            runs_by_id[rid] = row

    ingest_runs: list[provo.IngestRun] = []
    run_connectors: list[provo.Connector] = []
    seen_connectors: set[str] = set()
    for rid, row in sorted(runs_by_id.items()):
        cname = str(row.get("run_connector_name") or "") or None
        cver = str(row.get("run_connector_version") or "") or None
        ingest_runs.append(
            provo.IngestRun(
                run_id=rid,
                connector_name=cname,
                connector_version=cver,
                started_at=_parse_instant(str(row.get("run_started_at") or "")),
                finished_at=_parse_instant(str(row.get("run_finished_at") or "")),
            )
        )
        if cname is not None and cname not in seen_connectors:
            seen_connectors.add(cname)
            run_connectors.append(provo.Connector(name=cname, version=cver))

    captures: list[provo.Capture] = []
    for cid, row in sorted(captures_by_id.items()):
        sid = str(row.get("artifact_source_id") or "") or None
        lane, p8 = _lane(sid)
        upstream = _stmt.upstream_block(
            str(row.get("artifact_url") or "") or None,
            lane=lane,
            gate_passed=True,  # the binding row exists only past the gates
            part_viii_class=p8,
        )
        captures.append(
            provo.Capture(
                capture_id=cid,
                source_id=sid,
                run_id=str(row.get("retrieved_by_run_id") or "") or None,
                retrieved_at=_parse_instant(str(row.get("retrieved_at") or "")),
                content_digest=str(row.get("content_digest") or "") or None,
                upstream_status=str(upstream["status"]),
                upstream_url=str(upstream["url"]) if upstream["url"] else None,
                upstream_host=str(upstream["host"]) if upstream["host"] else None,
                upstream_path_sha256=(
                    str(upstream["path_sha256"]) if upstream["path_sha256"] else None
                ),
            )
        )

    lineage = provo.Lineage(
        connectors=[
            provo.Connector(name="sig-exports", version=SHAPING_SCHEMA_VERSION),
            *sorted(run_connectors, key=lambda c: c.name),
        ],
        runs=[
            provo.IngestRun(
                run_id=release_id,
                connector_name="sig-exports",
                started_at=generated,
                finished_at=generated,
                used_capture_ids=tuple(sorted(captures_by_id)),
            ),
            *ingest_runs,
        ],
        sources=[
            provo.Source(source_id=sid, name=source_names.get(sid)) for sid in sorted(source_ids)
        ],
        captures=captures,
    )
    return lineage


def _provenance_ttl(
    dataset: ShapedDataset,
    source_names: Mapping[str, str],
    binding_detail: Sequence[Sequence[Any]],
    *,
    lane_by_source: Mapping[str, Mapping[str, Any]],
    release_id: str,
    generated_at: str,
) -> bytes:
    return provo.export_lineage(
        _provenance_lineage(
            dataset,
            source_names,
            binding_detail,
            lane_by_source=lane_by_source,
            release_id=release_id,
            generated_at=generated_at,
        ),
        fmt="nt",
    ).encode("utf-8")


def _parse_instant(value: str) -> datetime | None:
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (ValueError, AttributeError):
        return None


def _claims_from_dataset(dataset: ShapedDataset) -> list[ShapingClaim]:
    """A coarse fallback: reconstruct minimal claims from the aggregate sites.

    Used only when the parsed shaping rows are unavailable — it reuses each site's
    aggregate point for every one of its (source, rights) slices (no per-source
    envelope recompute). The production path always passes the real claims.
    """
    claims: list[ShapingClaim] = []
    for site in dataset.sites:
        for rights in site.rights:
            sid = str(rights["source_id"])
            base = f"{site.entity_id}:{sid}:{rights['rights_id']}"
            if site.latitude is not None:
                claims.append(
                    _synthetic_claim(f"{base}:lat", site, sid, rights, LAT_PREDICATE, site.latitude)
                )
            if site.longitude is not None:
                claims.append(
                    _synthetic_claim(
                        f"{base}:lon", site, sid, rights, LON_PREDICATE, site.longitude
                    )
                )
    return claims


def _synthetic_claim(
    claim_id: str,
    site: ShapedSite,
    source_id: str,
    rights: Mapping[str, Any],
    predicate_id: str,
    value: float,
) -> ShapingClaim:
    return ShapingClaim(
        claim_id=claim_id,
        subject_id=site.entity_id,
        predicate_id=predicate_id,
        value_kind="value",
        value_text=str(value),
        value_num=value,
        raw_value=str(value),
        observed_at=None,
        sensitivity_tier=site.sensitivity_tier,
        source_id=source_id,
        connector_name=None,
        effective_rights_id=str(rights["rights_id"]),
        effective_spdx=str(rights["spdx"]),
        effective_redistributable=str(rights.get("redistributable", "yes")),
        effective_derivative_permitted=str(rights.get("derivative_permitted", "yes")),
        effective_attribution=str(rights.get("attribution", "")),
        effective_terms_url=str(rights.get("terms_url", "")),
    )


def run_spine_export(
    conn: Any,
    *,
    build_spec: BuildSpec | None = None,
    as_of: str | None = None,
    belief: datetime | None = None,
    note: str = "",
    spine_label: str = "(unlabelled spine)",
    ruleset_version: str = SHAPING_SCHEMA_VERSION,
    resolver_version: str | None = None,
    dataset_slug: str = "sig",
    dossier_packets: Sequence[Mapping[str, Any]] | None = None,
    generated_at: datetime | None = None,
    environment: str | None = None,
    replay: str | None = None,
    materialize_run: str | None = None,
    restore_point: str | None = None,
    boundary_pack: str | Path | None = None,
    jurisdiction_registry: str | Path | None = None,
    boundary_spec: str | Path | None = None,
    cadence_sources: Mapping[str, Mapping[str, str]] | None | object = _UNSET,
    scheduler_drift: Mapping[str, bool] | None = None,
    previous_entity_history: Sequence[Mapping[str, Any]] | None = None,
    download_signing: bool = False,
    collector: ErrorCollector | None = None,
) -> SpineExport:
    """Execute the read-only reads and assemble the national export.

    One ``REPEATABLE READ READ ONLY`` snapshot covers BOTH shaping and the
    supplementary export reads, so every emitted artifact describes the same spine
    state. The session is put in read-only mode first — no statement can mutate the
    append-only spine (§16). When the caller already holds an open transaction (the
    test seam) the reads run inside it unchanged.

    P35.12 / SIG-REL-003 clock rules: ``generated_at`` is T0 — read exactly
    once here (injected by tests/replay); the default ``as_of`` is literally
    that same instant, and a typed ``as_of`` later than T0 refuses before
    any DB read (a future snapshot can never be cut). ``environment`` /
    ``replay`` ride the :class:`BuildSpec` into the export manifest (the
    release builder reads them back for the v2 descriptor); ``replay``
    marks a Class-S rebuild of a historical snapshot.

    P35.19 / JUR-02b (ADR-092 compute-on-read): ``boundary_pack`` +
    ``jurisdiction_registry`` stage the verified placement inputs — a
    ``sig.boundary-pack/1`` directory and the ``sig.jurisdiction-registry/1``
    document derived from it. Both must be given together; the engine
    verifies the pack and cross-binds ``boundaries_root`` + vintages before
    any placement runs, and a failure refuses the export. Absent → no
    placement columns and no ``web/placement.json`` — honest absence, never
    a silently-half-configured placement.
    """
    from .release_identity import ClockGuardError, parse_instant
    from .shaping import (
        _queries_for,
        build_shaped_dataset,
        fetch_shaping_raw,
    )
    from .versioning import code_commit, default_resolver_version

    # T0, read exactly once (G3 §3.3 rule 7): the build instant, the default
    # as-of, and every emitted stamp share it.
    t0 = generated_at or datetime.now(UTC)
    if t0.tzinfo is None:
        t0 = t0.replace(tzinfo=UTC)
    t0 = t0.astimezone(UTC)
    generated_at_s = t0.strftime("%Y-%m-%dT%H:%M:%SZ")
    as_of = as_of or generated_at_s
    as_of_dt = parse_instant(as_of)
    if as_of_dt is None:
        raise ClockGuardError(f"--as-of {as_of!r} is not an ISO-8601 date or instant")
    if as_of_dt > t0:
        raise ClockGuardError(
            f"--as-of {as_of!r} is later than the build instant {generated_at_s} — "
            "an export can never name a future snapshot (SIG-REL-003)"
        )

    dx = collector or ErrorCollector()
    with dx.stage("spine_reads"):
        cur = conn.cursor()
        cur.execute("SET default_transaction_read_only = on")
        status = getattr(getattr(conn, "info", None), "transaction_status", None)
        snapshot = status is None or int(status) == 0
        if snapshot:
            cur.execute("BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY")
        sqitch_head: str | None = None
        try:
            cur.execute("SELECT to_regclass('rights_decision') IS NOT NULL")
            has_row = cur.fetchone()
            has_decisions = bool(has_row and has_row[0])
            # P35.25 (SIG-CONF-014): the claim_lineage record — absent on a
            # pre-P35.25 spine, where independence_class projects NULL (undeclared).
            cur.execute("SELECT to_regclass('claim_lineage') IS NOT NULL")
            has_row = cur.fetchone()
            shaping_raw = fetch_shaping_raw(
                cur,
                _queries_for(has_decisions, has_lineage=bool(has_row and has_row[0])),
                belief=belief,
            )
            export_raw = fetch_export_raw(cur, belief=belief)
            # The materialized graph (P28.1-P28.4, ADR-101), read inside the SAME snapshot so
            # every emitted artifact describes one spine state; empty/absent tables degrade to []
            # (the honest state until the hosted materialization runs, D-R6.5-SURFACE).
            export_raw.update(
                {k: resolve_public_text(v) for k, v in fetch_materialized_graph(cur).items()}
            )
            # The sqitch head inside the SAME snapshot (SIG-REL-001
            # snapshot.sqitch_head — the schema state the export ran against);
            # an absent sqitch schema degrades to None, honestly recorded.
            cur.execute("SELECT to_regclass('sqitch.changes') IS NOT NULL")
            has_sqitch = cur.fetchone()
            if has_sqitch and has_sqitch[0]:
                cur.execute("SELECT change FROM sqitch.changes ORDER BY committed_at DESC LIMIT 1")
                row = cur.fetchone()
                sqitch_head = str(row[0]) if row and row[0] else None
        finally:
            if snapshot:
                cur.execute("ROLLBACK")

    with dx.stage("shaping"):
        dataset = build_shaped_dataset(
            shaping_raw,
            as_of=as_of,
            generated_at=generated_at_s,
            spine_label=spine_label,
            note=note,
        )
        claims = parse_shaping_claims(shaping_raw.get("shaping_claims") or [])
        subject_rows = list(shaping_raw.get("subject_entities") or [])
        entity_types = {str(r[0]): str(r[1]) for r in subject_rows}
        # P35.66: the emit-stamped residential-parcel flag rides the subject rows.
        subject_flags = {str(r[0]): bool(r[2]) for r in subject_rows if len(r) > 2}
    # ``fetch_export_raw`` already read source_registry names into
    # ``export_raw['source_names']`` (compat-guarded); the surface builders consume it.

    # P35.19: the placement engine is constructed HERE — before the bundle is
    # assembled — so an unverified/inconsistent pack refuses the export
    # outright rather than emitting half-placed surfaces. Constructing it
    # touches nothing but its own in-memory DuckDB; the spine snapshot above
    # is already closed.
    engine: _placement.PlacementEngine | None = None
    if boundary_pack is not None or jurisdiction_registry is not None:
        if boundary_pack is None or jurisdiction_registry is None:
            raise _placement.PlacementError(
                "boundary_pack and jurisdiction_registry must be given "
                "together — placement refuses a half-staged input set"
            )
        engine = _placement.PlacementEngine(
            boundary_pack, jurisdiction_registry, spec_path=boundary_spec
        )

    if build_spec is None:
        as_of_snapshot = date.fromisoformat(as_of[:10]) if as_of else date.today()
        as_of_belief = belief.date() if belief is not None else as_of_snapshot
        build_spec = BuildSpec(
            as_of_snapshot=as_of_snapshot,
            as_of_belief=as_of_belief,
            ruleset_version=ruleset_version,
            # SIG-REL-014 (G3 §3.2 ★): the resolver's code identity — the
            # resolution package version + the tree's commit — never the
            # exports placeholder the pre-REL-10 manifests carried.
            resolver_version=resolver_version or default_resolver_version(),
            dataset_slug=dataset_slug,
            # SIG-REL-001 (P35.12): the full instants, watermark, commit and
            # declared environment/replay — the export-id key inputs and the
            # descriptor snapshot block's source.
            as_of_snapshot_instant=as_of,
            as_of_belief_instant=(
                (belief if belief.tzinfo is not None else belief.replace(tzinfo=UTC))
                .astimezone(UTC)
                .strftime("%Y-%m-%dT%H:%M:%SZ")
                if belief is not None
                else generated_at_s
            ),
            belief_pinned=belief is not None,
            spine_watermark=str(shaping_raw.get("spine_watermark") or "") or None,
            code_commit=code_commit() or None,
            environment=environment,
            replay=replay,
            materialize_run=materialize_run,
            sqitch_head=sqitch_head,
            restore_point=restore_point,
        )

    return build_spine_export(
        dataset,
        export_raw,
        build_spec=build_spec,
        generated_at=generated_at_s,
        note=note,
        belief=belief,
        claims=claims,
        entity_types=entity_types,
        subject_flags=subject_flags,
        dossier_packets=dossier_packets,
        placement=engine,
        # P35.41: the cadence declaration and orchestration's drift flags ride
        # through — ``_UNSET`` lets the emit load the committed
        # ``ops/cadence.toml`` itself; an explicit ``None`` is the honest
        # "doc unreadable" marker, never silently either.
        cadence_sources=cadence_sources,
        scheduler_drift=scheduler_drift,
        previous_entity_history=previous_entity_history,
        download_signing=download_signing,
        collector=collector,
    )


def digest_web_artifacts(export: SpineExport) -> dict[str, str]:
    """The ``path -> sha256`` map of the web artifacts (for a live-run record)."""
    return {path: sha256_hex(data) for path, data in sorted(export.web_artifacts.items())}


__all__ = [
    "EXPORT_QUERIES",
    "SpineExport",
    "build_spine_export",
    "fetch_export_raw",
    "fetch_materialized_graph",
    "coverage_metric_from_materialized",
    "resolved_sites_metric",
    "resolved_site_counts",
    "surface_license",
    "contradictions_visible_metric",
    "run_spine_export",
    "digest_web_artifacts",
]
