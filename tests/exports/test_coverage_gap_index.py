# SPDX-License-Identifier: Apache-2.0
"""D-P37.68d-3: keyed dossier gaps read an index, never a per-page full scan.

``_coverage_gaps`` attributes a recorded coverage absence to a dossier when the
row's jurisdiction label is the dossier's jurisdiction or its subject is one of
the dossier's subjects. These pin that attribution, the original row order and
the (predicate, kind) de-duplication, with and without a shared index.
"""

from __future__ import annotations

from exports.spine_export import _coverage_gaps, _CoverageGapIndex

LABELS = {"j-tulsa": "Tulsa", "j-okc": "Oklahoma City"}
ROWS = [
    {"absence_kind": "not_researched", "subject_id": "s1", "predicate_id": "retention"},
    {"absence_kind": "searched_not_found", "jurisdiction_id": "j-tulsa", "predicate_id": "vendor"},
    {"absence_kind": "not_applicable", "subject_id": "s1", "predicate_id": "skipped"},
    {"metric_method": "share", "subject_id": "s1", "predicate_id": "metric"},
    {"absence_kind": "evidence_of_absence", "subject_id": "s9", "predicate_id": "audit"},
    {"absence_kind": "not_researched", "subject_id": "s2", "predicate_id": "retention"},
    {
        "absence_kind": "searched_not_found",
        "jurisdiction_id": "j-okc",
        "predicate_id": "vendor",
        "sources_searched": ["src-a", "", "src-b"],
    },
    {"absence_kind": "not_researched", "subject_id": "s2", "predicate_id": "sharing"},
]


def _gaps(jurisdiction: str, subjects: list[str], index: _CoverageGapIndex | None = None):
    return _coverage_gaps(
        jurisdiction,
        ROWS,
        entity_label_by_id=LABELS,
        site_jurisdiction={s: jurisdiction for s in subjects},
        subject_key="us-ok-tulsa",
        index=index,
    )


def test_attribution_order_and_dedup() -> None:
    gaps = _gaps("Tulsa", ["s1", "s2"])
    assert [(g["predicate_id"], g["kind"], g["subject_id"]) for g in gaps] == [
        ("retention", "NOT_RESEARCHED", "s1"),
        ("vendor", "NO_EVIDENCE_FOUND", "jurisdiction:us-ok-tulsa"),
        ("sharing", "NOT_RESEARCHED", "s2"),
    ]  # s2's retention row de-duplicates; not_applicable, metric and s9 never attribute


def test_label_match_carries_searched_sources() -> None:
    gaps = _gaps("Oklahoma City", [])
    assert gaps == [
        {
            "label": "vendor",
            "kind": "NO_EVIDENCE_FOUND",
            "subject_id": "jurisdiction:us-ok-tulsa",
            "predicate_id": "vendor",
            "note": "Recorded negative-space coverage finding (§32.1).",
            "sources_searched": ["src-a", "src-b"],
        }
    ]


def test_shared_index_matches_per_call_scan() -> None:
    index = _CoverageGapIndex(ROWS, LABELS)
    for jurisdiction, subjects in [
        ("Tulsa", ["s1", "s2"]),
        ("Tulsa", []),
        ("Oklahoma City", ["s9"]),
        ("Nowhere", ["s1"]),
        ("Nowhere", ["absent"]),
    ]:
        assert _gaps(jurisdiction, subjects, index) == _gaps(jurisdiction, subjects)
