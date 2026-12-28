# SPDX-License-Identifier: Apache-2.0
# Copyright (C) 2026 The SIG project. Code is Apache-2.0; data and documentation
# carry per-artifact licences — see LICENSE and docs/2_canonical_design_spec.md §42.
"""P32.13 / ADR-132 (SIG-FIND-001/002) — immutable release namespaces and
specific public record routes: two-stage identity, deterministic build,
atomic validation/activation, rollback, the withdrawal barrier before origin,
legacy-selector resolution, and the measured-build seam."""

from __future__ import annotations

import json
import shutil
from datetime import UTC, datetime
from pathlib import Path

import pytest
from exports.manifest import canonical_json
from exports.release import (
    INTEGRITY_SCHEMA,
    PUBLICATION_RE,
    ReleaseError,
    ReleaseRegistry,
    activate,
    apply_withdrawals,
    build_release,
    clear_latest_pointer,
    measure_build,
    resolve_selector,
    rollback,
    route_access,
    validate_release,
)
from policy.eligibility import (
    Disposition,
    ReasonCategory,
    TargetKind,
    new_disposition,
)

REVISION = "deadbeef" * 8  # 64-char test revision


def _rights(source: str, spdx: str) -> dict:
    return {
        "attribution": f"© {source}",
        "attribution_required": True,
        "license": spdx,
        "share_alike": spdx.startswith("ODbL"),
        "source_id": source,
        "terms_url": "https://example/terms",
        "upstream_license": None,
    }


def _site_row(i: int, source: str, spdx: str, juris: str = "OK") -> dict:
    return {
        "_rights": _rights(source, spdx),
        "claim_ids": [f"claim-{source}-{i}-a", f"claim-{source}-{i}-b"],
        "entity_id": f"ent-{source}-{i}",
        "entity_type": "deployment",
        "geometry": {"coordinates": [-97.5 + i * 0.01, 35.46], "type": "Point"},
        "jurisdiction": juris,
        "label": f"Site {source} {i}",
        "n_observation_claims": 2,
        "n_sources": 1,
        "point_status": "resolved",
        "precision": "full_precision",
        "rights_id": "r1",
        "source_id": source,
        "spdx": spdx,
        "tier": 0,
    }


def _claim_row(cid: str, ent: str, source: str, artifact: str | None) -> dict:
    return {
        "claim_id": cid,
        "entity_id": ent,
        "predicate_id": "camera_latitude",
        "observed_at": "2026-05-01",
        "source_id": source,
        "evidence": (
            [{"capture_id": f"cap-{cid}", "artifact_id": artifact, "role": "establishes"}]
            if artifact
            else []
        ),
    }


def _write_export(root: Path, *, n_records: int = 3, two_compartments: bool = True) -> Path:
    """A minimal but real-shaped export directory: two licence compartments,
    record_claims, evidence + dossiers + manifest."""
    comp_a = "sig_graph"
    comp_b = "osm_physical" if two_compartments else "sig_graph"
    lic = {comp_a: "CC-BY-4.0", "osm_physical": "ODbL-1.0"}
    src = {comp_a: "src_a", "osm_physical": "src_osm"}

    (root / comp_a).mkdir(parents=True, exist_ok=True)
    (root / "web").mkdir(parents=True, exist_ok=True)
    if two_compartments:
        (root / comp_b).mkdir(parents=True, exist_ok=True)

    artifacts = []
    for comp in {comp_a, comp_b} if two_compartments else {comp_a}:
        s, spdx, lic_id = src[comp], lic[comp], lic[comp]
        rows = [_site_row(i, s, spdx) for i in range(n_records)]
        (root / comp / "sites.jsonl").write_text(
            "".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8"
        )
        claims = [
            _claim_row(f"claim-{s}-{i}-a", f"ent-{s}-{i}", s, f"art-{comp}")
            for i in range(n_records)
        ] + [_claim_row(f"claim-{s}-{i}-b", f"ent-{s}-{i}", s, None) for i in range(n_records)]
        (root / comp / "record_claims.jsonl").write_text(
            "".join(json.dumps(r) + "\n" for r in claims), encoding="utf-8"
        )
        for p in ("sites.jsonl", "record_claims.jsonl"):
            artifacts.append(
                {
                    "path": f"{comp}/{p}",
                    "compartment": comp,
                    "license": lic_id,
                    "sha256": "x",
                    "byte_size": 1,
                    "media_type": "application/json",
                }
            )

    evidence = {
        "artifacts": [
            {
                "artifact_id": "art-sig_graph",
                "artifact_type": "registry_table",
                "as_of": "2026-09-27",
                "capture_status": "captured",
                "currency": "",
                "directness": "primary",
                "permalink": "sig:connector:test:sig",
                "source": "src_a",
                "subject_id": "",
                "title": "sig registry page",
                "touches_open_contradiction": False,
                "answers_open_task": False,
            },
            *(
                [
                    {
                        "artifact_id": "art-osm_physical",
                        "artifact_type": "dump",
                        "as_of": "2026-09-27",
                        "capture_status": "captured",
                        "currency": "",
                        "directness": "primary",
                        "permalink": "sig:connector:test:osm",
                        "source": "src_osm",
                        "subject_id": "",
                        "title": "osm dump",
                        "touches_open_contradiction": False,
                        "answers_open_task": False,
                    }
                ]
                if two_compartments
                else []
            ),
        ],
        "claim_views": [],
    }
    (root / "web" / "evidence.json").write_text(json.dumps(evidence), encoding="utf-8")
    (root / "web" / "dossiers.json").write_text(
        json.dumps(
            [
                {
                    "asOf": {
                        "as_of_world": "2026-09-27",
                        "as_of_belief": "2026-09-27",
                        "belief_pinned": False,
                    },
                    "jurisdiction": "OK",
                    "rulesetVersion": "p27.3/1.0.0",
                    "sections": [
                        {"section_id": "at_a_glance"},
                        {
                            "rows": [{"label": "Sites", "value": "N"}],
                            "section_id": "what_is_deployed",
                        },
                    ],
                    "gaps": [{"kind": "NOT_RESEARCHED", "label": "Data-sharing partners"}],
                }
            ]
        ),
        encoding="utf-8",
    )
    # P35.39 (SIG-TRANSP-016): the PROV-O twin every real export carries at
    # the bundle root — D-P37.65a-11's route target.
    prov_doc = b'{"@context":{"prov":"http://www.w3.org/ns/prov#"},"@id":"sig:prov:test-run"}\n'
    (root / "provenance.jsonld").write_bytes(prov_doc)
    artifacts.append(
        {
            "path": "provenance.jsonld",
            "compartment": "metadata",
            "license": "CC-BY-4.0",
            "sha256": "x",
            "byte_size": len(prov_doc),
            "media_type": "application/ld+json",
        }
    )
    manifest = {
        "artifacts": artifacts,
        "concept_id": "c1",
        "content_key": "k1",
        "release_id": "sig-2026-09-27-test",
        "reproducibility_inputs": {
            "as_of_belief": "2026-09-27",
            "as_of_snapshot": "2026-09-27",
            "resolver_version": "0.1.0+g00000000",
            "ruleset_version": "p27.3/1.0.0",
        },
    }
    (root / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return root


def _build(tmp_path: Path, export: Path, name: str = "rel"):
    return build_release(export, tmp_path / name, renderer_revision=REVISION)


def _tree_bytes(root: Path) -> dict[str, bytes]:
    return {
        p.relative_to(root).as_posix(): p.read_bytes()
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


def _disposition(kind: TargetKind, tid: str, disp: Disposition, seq: int = 0):
    return new_disposition(
        target_kind=kind,
        target_id=tid,
        disposition=disp,
        reason_category=ReasonCategory.SAFETY_WITHDRAWAL,
        authority="test-authority",
        decided_at=datetime(2026, 9, 27, tzinfo=UTC),
        seq=seq,
    )


# --------------------------------------------------------------------------- #
# P35.45 — the release tree under keyed dossiers: records file under          #
# ``jurisdiction/<slug-path>/``, dossier pages mint at ``dossier/<path>/``,    #
# the honest unplaced report lives at ``dossier/unplaced/``, and old           #
# ``unresolved`` routes never mint again.                                     #
# --------------------------------------------------------------------------- #


def _placed_site_row(
    i: int,
    source: str,
    spdx: str,
    *,
    jkey: str | None,
    chain: list[str],
    check: str = "consistent",
    juris: str = "iso3166-2:US-CA",
) -> dict:
    """A site row carrying the placement@1 block a P35.45 export emits."""
    row = _site_row(i, source, spdx, juris)
    row["jurisdiction_key"] = jkey
    row["jurisdiction_chain"] = chain
    row["placement_basis"] = "point_in_polygon" if jkey else "none"
    row["placement_check"] = check
    row["declared_scheme"] = "us.state_abbr"
    row["declared_value"] = "CA"
    row["boundary_vintage"] = "tiger-2025"
    return row


def _keyed_dossier_doc(slug_path: str, jkey: str, name: str, level: str = "country") -> dict:
    return {
        "schema": "sig.dossier/2",
        "asOf": {
            "as_of_world": "2026-09-27",
            "as_of_belief": "2026-09-27",
            "belief_pinned": False,
        },
        "jurisdiction": jkey,
        "jurisdiction_key": jkey,
        "slug": slug_path,
        "slug_path": slug_path,
        "level": level,
        "name": name,
        "display_name": name,
        "rulesetVersion": "p27.3/1.0.0",
        "sections": [{"section_id": "at_a_glance"}],
        "gaps": [],
    }


def _write_keyed_export(root: Path) -> Path:
    """A placement-bound export shape: per-dossier ``web/dossiers/`` docs, the
    jurisdiction key map, and the unplaced report — no flat monolith."""
    _write_export(root, n_records=2, two_compartments=True)
    (root / "web" / "dossiers.json").unlink()

    # src_a row 0: placed at the county leaf; row 1: chainless → unplaced.
    a_rows = [
        _placed_site_row(
            0,
            "src_a",
            "CC-BY-4.0",
            jkey="us.census.geoid.county:06037",
            chain=[
                "iso3166-1:US",
                "iso3166-2:US-CA",
                "us.census.geoid.county:06037",
            ],
        ),
        _placed_site_row(
            1,
            "src_a",
            "CC-BY-4.0",
            jkey=None,
            chain=[],
            check="null_island",
            juris="unresolved",
        ),
    ]
    (root / "sig_graph" / "sites.jsonl").write_text(
        "".join(json.dumps(r) + "\n" for r in a_rows), encoding="utf-8"
    )
    osm_rows = [
        _placed_site_row(
            0,
            "src_osm",
            "ODbL-1.0",
            jkey="iso3166-2:US-CA",
            chain=["iso3166-1:US", "iso3166-2:US-CA"],
        ),
        _placed_site_row(
            1,
            "src_osm",
            "ODbL-1.0",
            jkey="iso3166-2:US-CA",
            chain=["iso3166-1:US", "iso3166-2:US-CA"],
        ),
    ]
    (root / "osm_physical" / "sites.jsonl").write_text(
        "".join(json.dumps(r) + "\n" for r in osm_rows), encoding="utf-8"
    )

    dossiers_dir = root / "web" / "dossiers"
    (dossiers_dir / "usa" / "ca").mkdir(parents=True)
    for doc in (
        _keyed_dossier_doc("usa", "iso3166-1:US", "United States"),
        _keyed_dossier_doc("usa/ca", "iso3166-2:US-CA", "California", "state_province"),
        _keyed_dossier_doc(
            "usa/ca/verdin-county-06037",
            "us.census.geoid.county:06037",
            "Verdin County",
            "county",
        ),
    ):
        (dossiers_dir / f"{doc['slug_path']}.json").write_text(json.dumps(doc), encoding="utf-8")
    (root / "web" / "jurisdiction_key_map.json").write_text(
        json.dumps(
            {
                "schema": "sig.jurisdiction-key-map/1",
                "entries": [
                    {
                        "jkey": "iso3166-1:US",
                        "slug_path": "usa",
                        "name": "United States",
                        "display_name": "United States",
                    },
                    {
                        "jkey": "iso3166-2:US-CA",
                        "slug_path": "usa/ca",
                        "name": "California",
                        "display_name": "California, United States",
                    },
                    {
                        "jkey": "us.census.geoid.county:06037",
                        "slug_path": "usa/ca/verdin-county-06037",
                        "name": "Verdin County",
                        "display_name": "Verdin County, California, United States",
                    },
                ],
            }
        ),
        encoding="utf-8",
    )
    (root / "web" / "unplaced.json").write_text(
        json.dumps(
            {
                "schema": "sig.unplaced-report/1",
                "kind": "data_quality_report",
                "name": "Not yet placed",
                "records": 1,
                "by_reason": {"null_island": 1},
                "excluded_from": ["jurisdiction counts"],
            }
        ),
        encoding="utf-8",
    )
    return root


def test_release_files_records_under_canonical_slug_paths(tmp_path: Path) -> None:
    """K4 §5.4: the record list tree keys on the dossier slug path — the
    county record lists under ``jurisdiction/usa/ca/verdin-county-06037/``,
    the chainless record under ``jurisdiction/unplaced/`` (never the legacy
    ``unresolved`` bucket)."""
    export = _write_keyed_export(tmp_path / "export")
    out = _build(tmp_path, export)
    tree = set(_tree_bytes(out.out_dir))
    pub = out.publication_id
    assert f"r/{pub}/c/sig_graph/jurisdiction/usa/ca/verdin-county-06037/1/index.html" in tree
    assert f"r/{pub}/c/sig_graph/jurisdiction/unplaced/1/index.html" in tree
    assert f"r/{pub}/c/osm_physical/jurisdiction/usa/ca/1/index.html" in tree
    assert not any("/jurisdiction/unresolved/" in p for p in tree)


def test_release_unplaced_report_page_and_slug_path_record(tmp_path: Path) -> None:
    """The honest data-quality page mints at ``dossier/unplaced/`` inside the
    release tree, and the chainless record's own page carries the
    ``unplaced`` slug_path — never a guessed jurisdiction."""
    export = _write_keyed_export(tmp_path / "export")
    out = _build(tmp_path, export)
    tree = _tree_bytes(out.out_dir)
    pub = out.publication_id
    page = f"r/{pub}/dossier/unplaced/index.html"
    assert page in tree
    body = tree[page].decode("utf-8")
    assert "Not yet placed" in body and "data-quality" in body
    # The placed dossier pages mint at their slug paths.
    assert f"r/{pub}/dossier/usa/ca/verdin-county-06037/index.html" in tree
    assert f"r/{pub}/dossier/usa/index.html" in tree
    # The record's jurisdiction block carries the canonical slug path.
    rec = [p for p in tree if p.startswith(f"r/{pub}/c/sig_graph/entity/") and p.endswith(".json")]
    rows = [json.loads(tree[p]) for p in rec]
    unplaced_rec = next(r for r in rows if r["entity_id"] == "ent-src_a-1")
    assert unplaced_rec["jurisdiction"]["slug_path"] == "unplaced"
    placed_rec = next(r for r in rows if r["entity_id"] == "ent-src_a-0")
    assert placed_rec["jurisdiction"]["slug_path"] == "usa/ca/verdin-county-06037"
    assert placed_rec["jurisdiction"]["jkey"] == "us.census.geoid.county:06037"


def test_keyed_dossier_chain_and_child_links_resolve_in_tree(tmp_path: Path) -> None:
    """D-P37.68d-3: a keyed dossier's ancestor crumb and child list link inside
    the release tree (``/r/<pub>/dossier/<slug>/``) and only to minted
    dossiers — a registry child with no page is named, unlinked — so the
    release's own link crawl passes on placement-bound exports."""
    export = _write_keyed_export(tmp_path / "export")
    ca = export / "web" / "dossiers" / "usa" / "ca.json"
    doc = json.loads(ca.read_text(encoding="utf-8"))
    doc["chain"] = [
        {"jkey": "iso3166-1:US", "slug_path": "usa", "name": "United States"},
        {"jkey": "iso3166-2:US-CA", "slug_path": "usa/ca", "name": "California"},
    ]
    doc["children"] = [
        {
            "jkey": "us.census.geoid.county:06037",
            "slug_path": "usa/ca/verdin-county-06037",
            "name": "Verdin County",
            "records": 1,
            "page": True,
        },
        {
            "jkey": "us.census.geoid.county:06099",
            "slug_path": "usa/ca/no-records-county-06099",
            "name": "No Records County",
            "records": 0,
            "page": False,
        },
    ]
    ca.write_text(json.dumps(doc), encoding="utf-8")
    out = _build(tmp_path, export)
    pub = out.publication_id
    body = (out.out_dir / f"r/{pub}/dossier/usa/ca/index.html").read_text(encoding="utf-8")
    assert f'href="/r/{pub}/dossier/usa/"' in body
    assert f'href="/r/{pub}/dossier/usa/ca/verdin-county-06037/"' in body
    assert "No Records County" in body and "no-records-county-06099/" not in body
    assert 'href="/dossier/usa' not in body
    assert validate_release(out.out_dir).state == "complete"


# --------------------------------------------------------------------------- #
# AC1 — identical inputs ⇒ identical namespace AND bytes                      #
# --------------------------------------------------------------------------- #


def test_publication_id_shape(tmp_path: Path) -> None:
    export = _write_export(tmp_path / "export")
    build = _build(tmp_path, export)
    assert PUBLICATION_RE.match(build.publication_id)


def test_build_is_deterministic(tmp_path: Path) -> None:
    export = _write_export(tmp_path / "export")
    a = build_release(export, tmp_path / "a", renderer_revision=REVISION)
    b = build_release(export, tmp_path / "b", renderer_revision=REVISION)
    assert a.publication_id == b.publication_id
    assert a.manifest_sha256 == b.manifest_sha256
    assert _tree_bytes(tmp_path / "a") == _tree_bytes(tmp_path / "b")


def test_descriptor_inputs_change_publication_id(tmp_path: Path) -> None:
    export = _write_export(tmp_path / "export")
    base = _build(tmp_path, export, name="base")
    # renderer change → new namespace
    alt = build_release(export, tmp_path / "alt", renderer_revision="cafe" * 16)
    assert alt.publication_id != base.publication_id
    # projection input change (a site label) → new namespace
    rows = list((export / "sig_graph" / "sites.jsonl").open())
    row = json.loads(rows[0])
    row["label"] = "renamed"
    rows[0] = json.dumps(row) + "\n"
    (export / "sig_graph" / "sites.jsonl").write_text("".join(rows))
    changed = build_release(export, tmp_path / "changed", renderer_revision=REVISION)
    assert changed.publication_id != base.publication_id
    # policy/temporal input change → new namespace
    m = json.loads((export / "manifest.json").read_text())
    m["reproducibility_inputs"]["as_of_belief"] = "2026-09-26"
    (export / "manifest.json").write_text(json.dumps(m))
    cut = build_release(export, tmp_path / "cut", renderer_revision=REVISION)
    assert cut.publication_id != base.publication_id


# --------------------------------------------------------------------------- #
# AC2/AC3 — same namespace different bytes refused; acyclic digest            #
# --------------------------------------------------------------------------- #


def test_integrity_manifest_is_external_and_acyclic(tmp_path: Path) -> None:
    export = _write_export(tmp_path / "export")
    build = _build(tmp_path, export)
    integrity = json.loads(
        (build.out_dir / f"releases/{build.publication_id}/integrity_manifest.json").read_text()
    )
    assert integrity["schema"] == INTEGRITY_SCHEMA
    assert integrity["publication_id"] == build.publication_id
    # the digest never appears inside a covered artifact (the acyclic rule)
    covered = {a["path"] for a in integrity["artifacts"]}
    assert f"releases/{build.publication_id}/integrity_manifest.json" not in covered
    assert f"releases/{build.publication_id}/catalog_entry.json" not in covered
    digest_text = build.manifest_sha256.encode()
    for a in integrity["artifacts"]:
        data = (build.out_dir / a["path"]).read_bytes()
        assert digest_text not in data, f"final digest embedded in {a['path']}"


def test_provenance_jsonld_route_emitted(tmp_path: Path) -> None:
    """D-P37.65a-11 (signed disposition cce12504 — "Emit a route for it"):
    the export's PROV-O twin lands at its published routes — the
    manifest-covered copy inside the release namespace and the corpus-root
    copy the latest view resolves ``/provenance.jsonld`` to — the export's
    own bytes, never re-rendered."""
    export = _write_export(tmp_path / "export")
    build = _build(tmp_path, export)
    pub = build.publication_id
    src = (export / "provenance.jsonld").read_bytes()
    assert (build.out_dir / f"releases/{pub}/provenance.jsonld").read_bytes() == src
    assert (build.out_dir / "provenance.jsonld").read_bytes() == src
    integrity = json.loads((build.out_dir / f"releases/{pub}/integrity_manifest.json").read_text())
    (row,) = [a for a in integrity["artifacts"] if a["path"].endswith("provenance.jsonld")]
    assert row["path"] == f"releases/{pub}/provenance.jsonld"
    # licence/compartment ride the export manifest's own artifact entry —
    # never recomputed (the same rule _export_compartments follows).
    assert row["compartment"] == "metadata"
    assert row["license"] == "CC-BY-4.0"
    assert row["media_type"] == "application/ld+json"
    assert validate_release(build.out_dir).state == "complete"


def test_provenance_jsonld_absent_on_pre_p35_39_export(tmp_path: Path) -> None:
    """An export carrying no ``provenance.jsonld`` emits no route — a
    recorded absence, never a phantom target (the dictionary page's
    named-not-linked contract)."""
    export = _write_export(tmp_path / "export")
    (export / "provenance.jsonld").unlink()
    build = _build(tmp_path, export)
    pub = build.publication_id
    assert not (build.out_dir / f"releases/{pub}/provenance.jsonld").exists()
    assert not (build.out_dir / "provenance.jsonld").exists()
    assert validate_release(build.out_dir).state == "complete"


def test_provenance_jsonld_staged_root_follows_the_pointer(tmp_path: Path) -> None:
    """The staged root copy is mutable like root ``release.json``: it names
    the ACTIVE release's bytes at activation and is absent again once the
    pointer clears — never a stale target."""
    export = _write_export(tmp_path / "export")
    build = _build(tmp_path, export)
    registry = tmp_path / "registry"
    activate(registry, build.out_dir)
    staged = registry / "staged"
    assert (staged / "provenance.jsonld").read_bytes() == (
        export / "provenance.jsonld"
    ).read_bytes()
    clear_latest_pointer(registry)
    assert not (staged / "provenance.jsonld").exists()


def test_reactivation_with_different_bytes_refused(tmp_path: Path) -> None:
    export = _write_export(tmp_path / "export")
    build = _build(tmp_path, export)
    registry = tmp_path / "registry"
    activate(registry, build.out_dir)

    # A second directory with the SAME namespace but different final bytes:
    # rebuild identical inputs, then rewrite one artifact + recompute the
    # integrity manifest so validation passes — activation must still refuse.
    tampered = tmp_path / "tampered"
    shutil.copytree(build.out_dir, tampered)
    pub = build.publication_id
    rec = tampered / f"r/{pub}/c/sig_graph/entity/deployment/ent-src_a-0.json"
    doc = json.loads(rec.read_text())
    doc["label"]["text"] = "tampered label"
    rec.write_bytes(canonical_json(doc))
    im_path = tampered / f"releases/{pub}/integrity_manifest.json"
    integrity = json.loads(im_path.read_text())
    import hashlib

    for a in integrity["artifacts"]:
        if a["path"] == f"r/{pub}/c/sig_graph/entity/deployment/ent-src_a-0.json":
            data = rec.read_bytes()
            a["sha256"] = hashlib.sha256(data).hexdigest()
            a["byte_size"] = len(data)
    im_path.write_bytes(canonical_json(integrity))
    ce_path = tampered / f"releases/{pub}/catalog_entry.json"
    ce = json.loads(ce_path.read_text())
    ce["manifest_sha256"] = hashlib.sha256(im_path.read_bytes()).hexdigest()
    ce_path.write_bytes(canonical_json(ce))

    assert validate_release(tampered).state == "complete"
    with pytest.raises(ReleaseError, match="different bytes under the same namespace"):
        activate(registry, tampered)


def test_reactivation_with_identical_bytes_is_idempotent(tmp_path: Path) -> None:
    export = _write_export(tmp_path / "export")
    build = _build(tmp_path, export)
    registry = tmp_path / "registry"
    first = activate(registry, build.out_dir)
    second = activate(registry, build.out_dir)
    assert first["manifest_sha256"] == second["manifest_sha256"]
    cat = ReleaseRegistry(registry).catalog()
    assert len(cat["publications"]) == 1


# --------------------------------------------------------------------------- #
# AC4 — a cited record beyond the old 500-slice resolves exact content        #
# --------------------------------------------------------------------------- #


def test_record_beyond_500_slice_resolves(tmp_path: Path) -> None:
    export = _write_export(tmp_path / "export", n_records=1200, two_compartments=False)
    build = _build(tmp_path, export)
    pub = build.publication_id
    # record #1000 — far beyond the old 500-row cap — resolves to exact bytes
    eid = "ent-src_a-999"
    rec_json = build.out_dir / f"r/{pub}/c/sig_graph/entity/deployment/{eid}.json"
    rec_html = build.out_dir / f"r/{pub}/c/sig_graph/entity/deployment/{eid}/index.html"
    assert rec_json.exists() and rec_html.exists()
    doc = json.loads(rec_json.read_text())
    assert doc["entity_id"] == eid
    assert doc["publication_id"] == pub
    assert doc["record_key"] == f"sig_graph:deployment:{eid}"
    html = rec_html.read_text()
    assert "Site src_a 999" in html and "<script" not in html
    # offline/no-JS completeness: every record route exists in the tree
    index = list((build.out_dir / f"r/{pub}/c/sig_graph").glob("entity/deployment/*.json"))
    assert len(index) == 1200
    # and a rebuild resolves the SAME bytes
    other = build_release(export, tmp_path / "again", renderer_revision=REVISION)
    assert (
        other.out_dir / rec_json.relative_to(build.out_dir)
    ).read_bytes() == rec_json.read_bytes()


def test_record_states_missing_label_and_point_honestly(tmp_path: Path) -> None:
    export = _write_export(tmp_path / "export", two_compartments=False)
    row = json.loads((export / "sig_graph" / "sites.jsonl").read_text().splitlines()[0])
    row["label"] = None
    row["geometry"] = None
    row["point_status"] = "unresolved"
    lines = (export / "sig_graph" / "sites.jsonl").read_text().splitlines()
    lines[0] = json.dumps(row)
    (export / "sig_graph" / "sites.jsonl").write_text("\n".join(lines) + "\n")
    build = _build(tmp_path, export)
    pub = build.publication_id
    rec = build.out_dir / f"r/{pub}/c/sig_graph/entity/deployment/ent-src_a-0.json"
    doc = json.loads(rec.read_text())
    assert doc["label"]["basis"] == "unlabelled"
    assert doc["location"]["kind"] == "unreported"
    html = (
        build.out_dir / f"r/{pub}/c/sig_graph/entity/deployment/ent-src_a-0/index.html"
    ).read_text()
    assert "not reported" in html or "Unnamed" in html


# --------------------------------------------------------------------------- #
# AC5 — invalid/unmatched legacy selectors never masquerade                   #
# --------------------------------------------------------------------------- #


def _activated_registry(tmp_path: Path) -> tuple[Path, str]:
    export = _write_export(tmp_path / "export")
    build = _build(tmp_path, export)
    registry = tmp_path / "registry"
    activate(registry, build.out_dir)
    return registry, build.publication_id


def test_resolve_selector_variants(tmp_path: Path) -> None:
    registry, pub = _activated_registry(tmp_path)
    # exact triple → redirect to the real release
    out = resolve_selector(
        registry,
        as_of_world="2026-09-27",
        as_of_belief="2026-09-27",
        ruleset="p27.3/1.0.0",
    )
    assert out["status"] == "redirect" and out["publication_id"] == pub
    # an ISO instant normalises to the same date
    out2 = resolve_selector(
        registry, as_of_world="2026-09-27T15:22:10Z", as_of_belief=None, ruleset=None
    )
    assert out2["status"] == "redirect"
    # record path maps into the release namespace
    out3 = resolve_selector(
        registry,
        as_of_world="2026-09-27",
        as_of_belief=None,
        ruleset=None,
        path="/entity/deployment/ent-src_a-0/",
    )
    assert out3["status"] == "redirect"
    assert out3["href"].startswith(f"/r/{pub}/c/sig_graph/entity/deployment/")
    # a record absent from that release → honest unavailable (no masquerade)
    out4 = resolve_selector(
        registry,
        as_of_world="2026-09-27",
        as_of_belief=None,
        ruleset=None,
        path="/entity/deployment/ent-nowhere/",
    )
    assert out4["status"] == "unavailable"
    # selectors no release covers → unavailable, never current content
    out5 = resolve_selector(registry, as_of_world="1999-01-01", as_of_belief=None, ruleset=None)
    assert out5["status"] == "unavailable"
    # unknown ruleset → unavailable, never "unchanged page labeled historical"
    out6 = resolve_selector(registry, as_of_world=None, as_of_belief=None, ruleset="ruleset/9.9.9")
    assert out6["status"] == "unavailable"
    # malformed → invalid
    out7 = resolve_selector(
        registry, as_of_world="definitely not a date", as_of_belief=None, ruleset=None
    )
    assert out7["status"] == "invalid"
    # no selectors → current convenience (never a citation)
    out8 = resolve_selector(registry, as_of_world=None, as_of_belief=None, ruleset=None)
    assert out8["status"] == "current" and out8["publication_id"] == pub


def test_resolve_ambiguous_when_two_releases_share_the_triple(tmp_path: Path) -> None:
    export = _write_export(tmp_path / "export")
    registry = tmp_path / "registry"
    a = _build(tmp_path, export, name="a")
    activate(registry, a.out_dir)
    b = build_release(export, tmp_path / "b", renderer_revision="f00d" * 16)
    activate(registry, b.out_dir)
    out = resolve_selector(
        registry,
        as_of_world="2026-09-27",
        as_of_belief="2026-09-27",
        ruleset="p27.3/1.0.0",
    )
    assert out["status"] == "ambiguous"
    assert sorted(out["candidates"]) == sorted([a.publication_id, b.publication_id])


# --------------------------------------------------------------------------- #
# AC6 — incomplete compartment/index fails staging                             #
# --------------------------------------------------------------------------- #


def test_validate_and_activate_fail_on_missing_record(tmp_path: Path) -> None:
    export = _write_export(tmp_path / "export")
    build = _build(tmp_path, export)
    pub = build.publication_id
    victim = build.out_dir / f"r/{pub}/c/sig_graph/entity/deployment/ent-src_a-0.json"
    victim.unlink()
    report = validate_release(build.out_dir)
    assert report.state == "incomplete"
    assert any("missing artifact" in f or "missing file" in f for f in report.failures)
    with pytest.raises(ReleaseError, match="failed validation"):
        activate(tmp_path / "registry", build.out_dir)
    assert not (tmp_path / "registry" / "latest.json").exists()


def test_validate_fails_on_undeclared_artifact(tmp_path: Path) -> None:
    export = _write_export(tmp_path / "export")
    build = _build(tmp_path, export)
    pub = build.publication_id
    extra = build.out_dir / f"r/{pub}/c/sig_graph/entity/deployment/sneaky.json"
    extra.write_bytes(b"{}")
    report = validate_release(build.out_dir)
    assert report.state == "incomplete"
    assert any("undeclared artifact" in f for f in report.failures)


def test_validate_fails_on_index_digest_mismatch(tmp_path: Path) -> None:
    export = _write_export(tmp_path / "export")
    build = _build(tmp_path, export)
    pub = build.publication_id
    idx = build.out_dir / f"r/{pub}/c/sig_graph/records.index.jsonl"
    idx.write_bytes(b'{"record_key":"x"}\n')
    report = validate_release(build.out_dir)
    assert report.state == "incomplete"


# --------------------------------------------------------------------------- #
# AC7/AC8 — rollback + tombstones + barrier before origin                      #
# --------------------------------------------------------------------------- #


def test_rollback_repoints_latest_and_overlay(tmp_path: Path) -> None:
    export = _write_export(tmp_path / "export")
    registry = tmp_path / "registry"
    a = _build(tmp_path, export, name="a")
    activate(registry, a.out_dir)
    b = build_release(export, tmp_path / "b", renderer_revision="f00d" * 16)
    activate(registry, b.out_dir)
    latest = json.loads((registry / "latest.json").read_text())
    assert latest["publication_id"] == b.publication_id
    out = rollback(registry, a.publication_id)
    latest = json.loads((registry / "latest.json").read_text())
    assert latest["publication_id"] == a.publication_id
    assert latest.get("rolled_back") is True
    stub = registry / "staged/entity/deployment/ent-src_a-0/index.html"
    assert f"/r/{a.publication_id}/" in stub.read_text()
    assert out["latest"] == a.publication_id


def test_rollback_refuses_unknown_release(tmp_path: Path) -> None:
    registry, _pub = _activated_registry(tmp_path)
    with pytest.raises(ReleaseError, match="not activated"):
        rollback(registry, "p-" + "0" * 64)


def test_withdrawal_tombstones_deterministic(tmp_path: Path) -> None:
    registry, pub = _activated_registry(tmp_path)
    staged = registry / "staged"
    rec = _disposition(TargetKind.ENTITY, "ent-src_a-1", Disposition.WITHDRAW)
    reg = ReleaseRegistry(registry)
    reg.save_withdrawals([rec])
    first = apply_withdrawals(staged, reg.withdrawals())
    html = (staged / f"r/{pub}/c/sig_graph/entity/deployment/ent-src_a-1/index.html").read_text()
    assert "withdrawn" in html
    assert "safety_withdrawal" in html
    assert "test-authority" in html
    assert "2026-09-27" in html
    assert "rationale" not in html  # privileged fields never publish
    tomb = json.loads(
        (staged / f"r/{pub}/c/sig_graph/entity/deployment/ent-src_a-1.json").read_text()
    )
    assert tomb["schema"] == "sig.tombstone/1"
    assert tomb["permitted"] is False
    assert tomb["reason_category"] == "safety_withdrawal"
    conf = (staged / "conf" / "withdrawn_routes.conf").read_text()
    assert f"location = /r/{pub}/c/sig_graph/entity/deployment/ent-src_a-1/" in conf
    assert conf.index("location =") >= 0
    # deterministic: same registry + same tree → identical result
    second = apply_withdrawals(staged, reg.withdrawals())
    assert second == first


def test_claim_withdrawal_denies_records_carrying_it(tmp_path: Path) -> None:
    registry, pub = _activated_registry(tmp_path)
    staged = registry / "staged"
    rec = _disposition(TargetKind.CLAIM, "claim-src_a-0-a", Disposition.WITHHOLD)
    reg = ReleaseRegistry(registry)
    reg.save_withdrawals([rec])
    apply_withdrawals(staged, reg.withdrawals())
    tomb = json.loads(
        (staged / f"r/{pub}/c/sig_graph/entity/deployment/ent-src_a-0.json").read_text()
    )
    assert tomb["schema"] == "sig.tombstone/1"
    assert (
        "Record withdrawn"
        in (staged / f"r/{pub}/c/sig_graph/entity/deployment/ent-src_a-0/index.html").read_text()
    )


def test_artifact_withdrawal_denies_evidence_page(tmp_path: Path) -> None:
    registry, pub = _activated_registry(tmp_path)
    staged = registry / "staged"
    rec = _disposition(TargetKind.ARTIFACT, "art-sig_graph", Disposition.WITHDRAW)
    reg = ReleaseRegistry(registry)
    reg.save_withdrawals([rec])
    apply_withdrawals(staged, reg.withdrawals())
    assert (
        "Record withdrawn"
        in (staged / f"r/{pub}/c/sig_graph/evidence/art-sig_graph/index.html").read_text()
    )


def test_release_withdrawal_denies_the_whole_namespace(tmp_path: Path) -> None:
    registry, pub = _activated_registry(tmp_path)
    staged = registry / "staged"
    rec = _disposition(TargetKind.RELEASE_ARTIFACT, pub, Disposition.WITHDRAW)
    reg = ReleaseRegistry(registry)
    reg.save_withdrawals([rec])
    out = apply_withdrawals(staged, reg.withdrawals())
    assert out["denied"] > 0
    html = (staged / f"r/{pub}/c/sig_graph/entity/deployment/ent-src_a-0/index.html").read_text()
    assert "Record withdrawn" in html
    # and the release landing is denied too
    assert (staged / f"releases/{pub}/index.html").exists()


def test_withdrawal_denies_under_rollback(tmp_path: Path) -> None:
    """A withhold recorded while R2 is latest still denies under an R1 rollback
    (ADR-124's access-time rule carried into the file layer)."""
    export = _write_export(tmp_path / "export")
    registry = tmp_path / "registry"
    a = _build(tmp_path, export, name="a")
    activate(registry, a.out_dir)
    b = build_release(export, tmp_path / "b", renderer_revision="f00d" * 16)
    activate(registry, b.out_dir)
    reg = ReleaseRegistry(registry)
    reg.save_withdrawals([_disposition(TargetKind.ENTITY, "ent-src_a-0", Disposition.WITHHOLD)])
    rollback(registry, a.publication_id)
    staged = registry / "staged"
    # the SAME record is denied under BOTH releases — the barrier is
    # current-disposition, not release-time
    assert (
        "Record withdrawn"
        in (
            staged / f"r/{a.publication_id}/c/sig_graph/entity/deployment/ent-src_a-0/index.html"
        ).read_text()
    )
    assert (
        "Record withdrawn"
        in (
            staged / f"r/{b.publication_id}/c/sig_graph/entity/deployment/ent-src_a-0/index.html"
        ).read_text()
    )


def test_route_access_check(tmp_path: Path) -> None:
    registry, pub = _activated_registry(tmp_path)
    route = f"r/{pub}/c/sig_graph/entity/deployment/ent-src_a-0/"
    out = route_access(registry, route)
    assert out["permitted"] is True
    reg = ReleaseRegistry(registry)
    reg.save_withdrawals([_disposition(TargetKind.ENTITY, "ent-src_a-0", Disposition.WITHDRAW)])
    out = route_access(registry, route)
    assert out["permitted"] is False
    assert out["tombstone"]["reason_category"] == "safety_withdrawal"
    assert out["tombstone"]["policy_version"] == "publication-eligibility/1"


def test_route_access_denies_routes_under_a_withdrawn_release(tmp_path: Path) -> None:
    """The namespace deny dominates: a route whose own target has no
    disposition is still denied under a withdrawn release (ADR-132)."""
    registry, pub = _activated_registry(tmp_path)
    reg = ReleaseRegistry(registry)
    reg.save_withdrawals([_disposition(TargetKind.RELEASE_ARTIFACT, pub, Disposition.WITHDRAW)])
    apply_withdrawals(registry / "staged", reg.withdrawals())
    for route in (
        f"r/{pub}/c/sig_graph/entity/deployment/ent-src_a-0/",
        f"r/{pub}/c/sig_graph/entity/deployment/ent-src_a-0.json",
        f"releases/{pub}/",
    ):
        out = route_access(registry, route)
        assert out["permitted"] is False, route
        assert out["tombstone"]["reason_category"] == "safety_withdrawal"


def test_route_access_denies_record_carrying_a_denied_claim(tmp_path: Path) -> None:
    """A claim-level withhold denies every record route asserting it — the
    serving check sees the same denial the deny map encodes (ADR-132)."""
    registry, pub = _activated_registry(tmp_path)
    reg = ReleaseRegistry(registry)
    reg.save_withdrawals([_disposition(TargetKind.CLAIM, "claim-src_a-0-a", Disposition.WITHHOLD)])
    apply_withdrawals(registry / "staged", reg.withdrawals())
    out = route_access(registry, f"r/{pub}/c/sig_graph/entity/deployment/ent-src_a-0/")
    assert out["permitted"] is False
    # a record NOT carrying the claim stays permitted
    other = route_access(registry, f"r/{pub}/c/sig_graph/entity/deployment/ent-src_a-1/")
    assert other["permitted"] is True


def test_rollback_to_a_withdrawn_release_is_refused(tmp_path: Path) -> None:
    """Latest must never retarget every convenience URL at a wholly-denied
    namespace — rollback to a release under a current deny is refused."""
    registry, pub = _activated_registry(tmp_path)
    reg = ReleaseRegistry(registry)
    reg.save_withdrawals([_disposition(TargetKind.RELEASE_ARTIFACT, pub, Disposition.WITHDRAW)])
    apply_withdrawals(registry / "staged", reg.withdrawals())
    with pytest.raises(ReleaseError, match="denied namespace|disposition"):
        rollback(registry, pub)
    # the earlier namespace stays reachable at its own routes — as tombstones
    latest = json.loads((registry / "latest.json").read_text())
    assert latest["publication_id"] == pub  # unchanged — still the only release


def test_withdraw_allow_lifts_a_denial(tmp_path: Path) -> None:
    registry, pub = _activated_registry(tmp_path)
    staged = registry / "staged"
    reg = ReleaseRegistry(registry)
    reg.save_withdrawals([_disposition(TargetKind.ENTITY, "ent-src_a-0", Disposition.WITHHOLD)])
    apply_withdrawals(staged, reg.withdrawals())
    out = route_access(registry, f"r/{pub}/c/sig_graph/entity/deployment/ent-src_a-0/")
    assert out["permitted"] is False
    # a later allow supersedes for access decisions (append-only override)
    reg.save_withdrawals(
        reg.withdrawals()
        + [_disposition(TargetKind.ENTITY, "ent-src_a-0", Disposition.ALLOW, seq=1)]
    )
    out = route_access(registry, f"r/{pub}/c/sig_graph/entity/deployment/ent-src_a-0/")
    assert out["permitted"] is True


# --------------------------------------------------------------------------- #
# Compartment + namespace coverage                                             #
# --------------------------------------------------------------------------- #


def test_routes_are_release_and_compartment_specific(tmp_path: Path) -> None:
    export = _write_export(tmp_path / "export")
    build = _build(tmp_path, export)
    pub = build.publication_id
    assert (build.out_dir / f"r/{pub}/c/sig_graph/entity/deployment/ent-src_a-0.json").exists()
    assert (build.out_dir / f"r/{pub}/c/osm_physical/entity/deployment/ent-src_osm-0.json").exists()
    sig_doc = json.loads(
        (
            build.out_dir
            / "r"
            / pub
            / "c"
            / "sig_graph"
            / "entity"
            / "deployment"
            / "ent-src_a-0.json"
        ).read_text()
    )
    osm_doc = json.loads(
        (
            build.out_dir
            / "r"
            / pub
            / "c"
            / "osm_physical"
            / "entity"
            / "deployment"
            / "ent-src_osm-0.json"
        ).read_text()
    )
    assert sig_doc["license"] == "CC-BY-4.0"
    assert osm_doc["license"] == "ODbL-1.0"
    assert sig_doc["record_key"].startswith("sig_graph:")
    assert osm_doc["record_key"].startswith("osm_physical:")
    # the ODbL record's claim anchors point at the ODbL slice only
    anchors = {a["claim_id"] for a in osm_doc["claim_anchors"]}
    assert all(cid.startswith("claim-src_osm-") for cid in anchors)
    # evidence anchors resolve under the same compartment route
    ev = build.out_dir / f"r/{pub}/c/osm_physical/evidence/art-osm_physical/index.html"
    assert ev.exists()


def test_evidence_and_dossier_pages_emitted(tmp_path: Path) -> None:
    export = _write_export(tmp_path / "export")
    build = _build(tmp_path, export)
    pub = build.publication_id
    ev = build.out_dir / f"r/{pub}/c/sig_graph/evidence/art-sig_graph/index.html"
    assert "sig:connector:test:sig" in ev.read_text()
    dos = build.out_dir / f"r/{pub}/dossier/OK/index.html"
    assert "Data-sharing partners" in dos.read_text()
    land = build.out_dir / f"releases/{pub}/index.html"
    assert "sig_graph" in land.read_text()


def test_record_html_has_no_scripts_and_links_latest_as_convenience(tmp_path: Path) -> None:
    export = _write_export(tmp_path / "export", two_compartments=False)
    build = _build(tmp_path, export)
    pub = build.publication_id
    html = (
        build.out_dir / f"r/{pub}/c/sig_graph/entity/deployment/ent-src_a-0/index.html"
    ).read_text()
    assert "<script" not in html
    assert "never cite" in html or "convenience" in html
    assert "/entity/deployment/ent-src_a-0/" in html
    assert f"/r/{pub}/" in html


def test_measure_build_reports_cost(tmp_path: Path) -> None:
    export = _write_export(tmp_path / "export")
    report = measure_build(export, tmp_path / "measured", renderer_revision=REVISION)
    assert report["records"] == 6
    assert report["files"] > 0 and report["bytes"] > 0
    assert report["wall_seconds"] >= 0 and report["peak_rss_bytes"] > 0
    assert (tmp_path / "measured" / "release" / "generation_measurement.json").exists()


# --------------------------------------------------------------------------- #
# Activation staging shape                                                     #
# --------------------------------------------------------------------------- #


def test_activation_stages_public_tree_and_overlay(tmp_path: Path) -> None:
    registry, pub = _activated_registry(tmp_path)
    staged = registry / "staged"
    assert (staged / f"r/{pub}/c/sig_graph/records.index.jsonl").exists()
    assert (staged / f"releases/{pub}/catalog_entry.json").exists()
    assert (staged / "releases/index.html").exists()
    assert (staged / "releases/catalog.json").exists()
    assert (staged / "entity/deployment/ent-src_a-0/index.html").exists()
    stub = (staged / "entity/deployment/ent-src_a-0/index.html").read_text()
    assert "convenience" in stub and (
        "never an immutable citation" in stub.lower() or "never cite" in stub
    )
    latest = json.loads((registry / "latest.json").read_text())
    assert latest["publication_id"] == pub
    compat = json.loads((registry / "compat_index.json").read_text())
    assert compat["entries"][0]["publication_id"] == pub
    act = json.loads((registry / f"activations/{pub}.json").read_text())
    assert act["activated_at"]  # real UTC instant lives in the receipt only


def test_activation_stamps_now_in_receipt_not_artifacts(tmp_path: Path) -> None:
    export = _write_export(tmp_path / "export")
    build = _build(tmp_path, export)
    registry = tmp_path / "registry"
    now = datetime(2026, 9, 28, 3, 4, 5, tzinfo=UTC)
    activate(registry, build.out_dir, now=now)
    act = json.loads((registry / f"activations/{build.publication_id}.json").read_text())
    assert act["activated_at"].startswith("2026-09-28")
    # nothing inside the hashed tree mentions the wall clock
    for art in (build.out_dir / "r").rglob("*.html"):
        assert "2026-09-28" not in art.read_text()


def test_cli_verbs(tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    from exports.cli import main

    export = _write_export(tmp_path / "export")
    out = tmp_path / "rel"
    assert (
        main(
            [
                "release",
                "build",
                "--export-dir",
                str(export),
                "--out",
                str(out),
                "--schema-version",
                "1",
                "--renderer-revision",
                REVISION,
            ]
        )
        == 0
    )
    assert main(["release", "validate", "--release", str(out)]) == 0
    registry = tmp_path / "registry"
    assert main(["release", "activate", "--registry", str(registry), "--release", str(out)]) == 0
    assert (
        main(
            [
                "release",
                "resolve",
                "--registry",
                str(registry),
                "--as-of-world",
                "bogus",
            ]
        )
        == 2
    )


# --------------------------------------------------------------------------- #
# P32.14 / ADR-133 (SIG-FIND-003) — per-compartment FTS5 search index artifacts #
# --------------------------------------------------------------------------- #


def test_release_emits_search_index_per_compartment(tmp_path: Path) -> None:
    export = _write_export(tmp_path / "export")
    build = _build(tmp_path, export)
    pub = build.publication_id
    integrity = json.loads((build.out_dir / f"releases/{pub}/integrity_manifest.json").read_text())
    artifact_paths = {a["path"] for a in integrity["artifacts"]}
    for comp in integrity["compartments"]:
        cid = comp["compartment"]
        assert f"r/{pub}/c/{cid}/search_index.sqlite" in artifact_paths
        assert f"r/{pub}/c/{cid}/search_index.json" in artifact_paths
        assert comp["search_index_sha256"]
        assert comp["search_indexed_records"] == comp["record_count"] == 3
        desc = json.loads((build.out_dir / f"r/{pub}/c/{cid}/search_index.json").read_text())
        assert desc["scope"]["indexed_records"] == 3
        assert desc["scope"]["eligible_records"] == 3
        # every released record is indexed — tail/id reachability proven by
        # records.index reconciliation + the index scope, never a 500-cap
        assert desc["scope"]["excluded_records_by_reason"] == {}


def test_validate_fails_on_tampered_search_index(tmp_path: Path) -> None:
    export = _write_export(tmp_path / "export")
    build = _build(tmp_path, export)
    pub = build.publication_id
    victim = build.out_dir / f"r/{pub}/c/sig_graph/search_index.sqlite"
    victim.write_bytes(victim.read_bytes() + b"tamper")
    report = validate_release(build.out_dir)
    assert report.state == "incomplete"
    assert any("search index" in f or "digest/size mismatch" in f for f in report.failures)


def test_validate_fails_on_missing_search_index_descriptor(tmp_path: Path) -> None:
    export = _write_export(tmp_path / "export")
    build = _build(tmp_path, export)
    pub = build.publication_id
    (build.out_dir / f"r/{pub}/c/sig_graph/search_index.json").unlink()
    report = validate_release(build.out_dir)
    assert report.state == "incomplete"


def test_search_index_is_withdrawal_denied_whole(tmp_path: Path) -> None:
    # A release-level withdrawal removes the index artifact bytes whole —
    # immutable artifacts are denied, never rewritten.
    registry, pub = _activated_registry(tmp_path)
    staged = registry / "staged"
    reg = ReleaseRegistry(registry)
    from policy.eligibility import new_disposition

    entries = reg.withdrawals() + [
        new_disposition(
            target_kind=TargetKind.RELEASE_ARTIFACT,
            target_id=pub,
            disposition=Disposition.WITHHOLD,
            reason_category=ReasonCategory.SAFETY_WITHDRAWAL,
            authority="test-authority",
            decided_at=datetime(2026, 9, 28, tzinfo=UTC),
        )
    ]
    reg.save_withdrawals(entries)
    out = apply_withdrawals(staged, reg.withdrawals())
    assert out["denied"] > 0
    # the artifact bytes are gone whole — a content-free tombstone may take
    # the route, but the indexed labels can never be re-served
    idx = staged / f"r/{pub}/c/sig_graph/search_index.sqlite"
    assert not idx.is_file()
    jidx = staged / f"r/{pub}/c/sig_graph/search_index.json"
    if jidx.is_file():
        # .json routes carry the sig.tombstone/1 body instead of bytes
        assert json.loads(jidx.read_text())["schema"] == "sig.tombstone/1"
    conf = (staged / "conf/withdrawn_routes.conf").read_text()
    assert f"location = /r/{pub}/c/sig_graph/search_index.sqlite" in conf


def test_duplicate_site_rows_dedupe_to_one_record(tmp_path: Path) -> None:
    """The portal-compartment shape: the same (entity_type, entity_id) row can
    appear twice in sites.jsonl (re-extraction through a second rights
    registration). One namespace = one record — the build merges claim ids,
    emits one record, counts the drop honestly, and validation stays clean."""
    export = _write_export(tmp_path / "export", n_records=2)
    sites = export / "sig_graph" / "sites.jsonl"
    rows = [json.loads(line) for line in sites.read_text().splitlines()]
    dupe = dict(rows[0])
    dupe["rights_id"] = "r2-different-registration"
    dupe["claim_ids"] = [rows[0]["claim_ids"][0], "claim-src_a-0-extra"]
    sites.write_text("".join(json.dumps(r) + "\n" for r in [*rows, dupe]))

    build = _build(tmp_path, export)
    pub = build.publication_id
    comp = next(c for c in build.report["compartments"] if c["compartment"] == "sig_graph")
    assert comp["record_count"] == 2
    assert comp["site_rows"] == 3
    assert comp["duplicate_rows_dropped"] == 1
    # one record at the namespace, carrying the merged claim union
    rec = json.loads(
        (build.out_dir / f"r/{pub}/c/sig_graph/entity/deployment/ent-src_a-0.json").read_text()
    )
    assert sorted(a["claim_id"] for a in rec["claim_anchors"]) == [
        "claim-src_a-0-a",
        "claim-src_a-0-b",
        "claim-src_a-0-extra",
    ]
    report = validate_release(build.out_dir)
    assert report.state == "complete", report.failures


# --------------------------------------------------------------------------- #
# P34.36 — completeness at 0 records + non-record compartments (NEW-29 part)   #
# --------------------------------------------------------------------------- #


def test_zero_record_completeness_is_not_evaluable(tmp_path: Path) -> None:
    """Completeness over zero published records is honest about itself:
    "not_evaluable", never a bare "complete" on an empty denominator. Build
    validation still passes — the release is verified, just unevaluable."""
    export = _write_export(tmp_path / "export", n_records=0)
    build = _build(tmp_path, export)
    pub = build.publication_id
    entry = json.loads((build.out_dir / f"releases/{pub}/catalog_entry.json").read_text())
    assert entry["record_count"] == 0
    assert entry["completeness"]["state"] == "not_evaluable"
    # the landing renders a human label, never the raw enum name
    landing = (build.out_dir / f"releases/{pub}/index.html").read_text()
    assert "not evaluable" in landing
    assert "not_evaluable" not in landing
    # validation of the emitted tree is unaffected
    assert validate_release(build.out_dir).state == "complete"
    # …and a non-empty release still reports "complete"
    export2 = _write_export(tmp_path / "export2", n_records=2)
    build2 = _build(tmp_path, export2, name="rel2")
    entry2 = json.loads(
        (build2.out_dir / f"releases/{build2.publication_id}/catalog_entry.json").read_text()
    )
    assert entry2["completeness"]["state"] == "complete"


def test_non_record_compartment_sites_are_refused(tmp_path: Path) -> None:
    """``web``/``metadata``/… are page surfaces — they never carry record
    routes. A sites.jsonl under a non-record compartment is a malformed input,
    and the build says so instead of minting a searchable record namespace."""
    export = _write_export(tmp_path / "export", n_records=2)
    (export / "web" / "sites.jsonl").write_text(
        json.dumps(_site_row(0, "src_a", "CC-BY-4.0")) + "\n", encoding="utf-8"
    )
    manifest = json.loads((export / "manifest.json").read_text())
    manifest["artifacts"].append(
        {
            "path": "web/sites.jsonl",
            "compartment": "web",
            "license": "CC-BY-4.0",
            "sha256": "x",
            "byte_size": 1,
            "media_type": "application/json",
        }
    )
    (export / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(ReleaseError):
        _build(tmp_path, export)


# --------------------------------------------------------------------------- #
# P34.41 (C4 NEW-14 / NEW-29) — the withdrawal barrier's bytes: a real          #
# sig.tombstone/1 on EVERY alias, entity stubs + page_index generated from the  #
# deny set, and the /r/<pub>/ namespace landing                                 #
# --------------------------------------------------------------------------- #

import re  # noqa: E402

_CONF_LINE = re.compile(r"^location = (\S+) \{ error_page 410 (\S+); return 410; \}$")


def _deny_entity(registry: Path, eid: str) -> None:
    reg = ReleaseRegistry(registry)
    reg.save_withdrawals([_disposition(TargetKind.ENTITY, eid, Disposition.WITHDRAW)])


def _conf_aliases(conf_text: str) -> dict[str, str]:
    """location URI → the error_page body path, asserting every line carries
    the tombstone-body redirect (a bare `return 410` is the generic nginx
    page — the exact failure P34.41 removes)."""
    out: dict[str, str] = {}
    for line in conf_text.splitlines():
        if line.startswith("location ="):
            m = _CONF_LINE.match(line)
            assert m is not None, f"deny line without a tombstone body: {line!r}"
            out[m.group(1)] = m.group(2)
    return out


def test_namespace_landing_replaces_the_403(tmp_path: Path) -> None:
    """``/r/<pub>/`` is a real emitted page — the citation visitor at the
    namespace root gets the landing, never a directory 403 (C4 NEW-29)."""
    export = _write_export(tmp_path / "export")
    build = _build(tmp_path, export)
    pub = build.publication_id
    landing = build.out_dir / f"r/{pub}/index.html"
    assert landing.exists()
    html = landing.read_text()
    assert '<meta name="description"' in html
    assert pub in html
    assert f"/r/{pub}/c/sig_graph/" in html
    assert f"/releases/{pub}/" in html
    # and the serving check agrees the namespace route is servable
    registry = tmp_path / "registry"
    activate(registry, build.out_dir)
    assert route_access(registry, f"r/{pub}/")["permitted"] is True
    assert route_access(registry, f"/r/{pub}/index.html")["permitted"] is True


def test_deny_map_serves_tombstone_body_on_every_alias(tmp_path: Path) -> None:
    """Every alias of a withdrawn record route denies 410 onto that route's
    own sig.tombstone/1 body — never a generic nginx error page."""
    registry, pub = _activated_registry(tmp_path)
    staged = registry / "staged"
    _deny_entity(registry, "ent-src_a-1")
    apply_withdrawals(staged, ReleaseRegistry(registry).withdrawals(), active_pub=pub)

    route = f"r/{pub}/c/sig_graph/entity/deployment/ent-src_a-1"
    aliases = _conf_aliases((staged / "conf/withdrawn_routes.conf").read_text())
    # the complete alias set: no-slash, trailing-slash, index.html, .json
    wanted = {f"/{route}", f"/{route}/", f"/{route}/index.html", f"/{route}.json"}
    assert wanted <= set(aliases)

    # every HTML alias serves the SAME staged tombstone page bytes
    html_body = staged / aliases[f"/{route}"].lstrip("/")
    assert aliases[f"/{route}/"] == aliases[f"/{route}"] == aliases[f"/{route}/index.html"]
    body = html_body.read_bytes()
    assert body == (staged / route / "index.html").read_bytes()
    assert b"ent-src_a-1" in body and b"withdrawn" in body

    # the .json alias serves the machine tombstone, not HTML
    json_body = staged / aliases[f"/{route}.json"].lstrip("/")
    assert json_body.suffix == ".json"
    doc = json.loads(json_body.read_text())
    assert doc["schema"] == "sig.tombstone/1"
    assert doc["permitted"] is False
    assert doc["route"] == f"{route}.json"
    assert doc["target_kind"] == "entity" and doc["target_id"] == "ent-src_a-1"
    assert doc["reason_class"] == "safety_withdrawal"
    assert doc["withdrawn_at"] == "2026-09-27T00:00:00+00:00"
    assert doc["disposition_ref"].startswith("sha256:")
    assert doc["release"] == "sig-2026-09-27-test"
    assert doc["corrections"] == "/corrections/"
    assert "superseded_by" in doc


def test_deny_map_alias_shape_file_vs_page(tmp_path: Path) -> None:
    """A file route denies as its ONE exact path (no index.html alias); a
    page route denies as the full alias triple (P34.41 alias completeness
    proven from the deny set itself)."""
    registry, pub = _activated_registry(tmp_path)
    staged = registry / "staged"
    _deny_entity(registry, "ent-src_a-0")
    out = apply_withdrawals(staged, ReleaseRegistry(registry).withdrawals(), active_pub=pub)
    aliases = _conf_aliases((staged / "conf/withdrawn_routes.conf").read_text())
    # the page route: exactly the three directory aliases
    base = f"/r/{pub}/c/sig_graph/entity/deployment/ent-src_a-0"
    page_forms = {a for a in aliases if a.rstrip("/") == base or a == f"{base}/index.html"}
    assert page_forms == {base, f"{base}/", f"{base}/index.html"}
    # the .json twin denies as one exact file route — never .json/ or
    # .json/index.html (a file path has no directory aliases)
    assert f"{base}.json" in aliases
    assert f"{base}.json/" not in aliases
    assert f"{base}.json/index.html" not in aliases
    # the deny set returned to callers names both shapes
    assert f"r/{pub}/c/sig_graph/entity/deployment/ent-src_a-0" in out["routes"]
    assert f"r/{pub}/c/sig_graph/entity/deployment/ent-src_a-0.json" in out["routes"]


def test_deny_map_is_deterministic(tmp_path: Path) -> None:
    """Same registry + same tree ⇒ byte-identical conf AND tombstone bodies
    (the deny set is deterministic end to end)."""
    registry, pub = _activated_registry(tmp_path)
    staged = registry / "staged"
    _deny_entity(registry, "ent-src_a-1")
    reg = ReleaseRegistry(registry)
    apply_withdrawals(staged, reg.withdrawals(), active_pub=pub)
    first = _tree_bytes(staged / "conf")
    apply_withdrawals(staged, reg.withdrawals(), active_pub=pub)
    assert _tree_bytes(staged / "conf") == first


def test_entity_stub_is_generated_from_the_deny_set(tmp_path: Path) -> None:
    """The /entity/<t>/<id>/ convenience stub is withdrawn with the record:
    stub page tombstoned, deny-map aliases emitted, route_access agreeing —
    all from the same deny set (P34.41 deliverable 2)."""
    registry, pub = _activated_registry(tmp_path)
    staged = registry / "staged"
    _deny_entity(registry, "ent-src_a-1")
    out = apply_withdrawals(staged, ReleaseRegistry(registry).withdrawals(), active_pub=pub)
    assert "entity/deployment/ent-src_a-1" in out["entity_stubs"]
    stub = (staged / "entity/deployment/ent-src_a-1/index.html").read_text()
    assert "not publicly available" in stub
    assert "ent-src_a-1" in stub
    assert "/corrections/" in stub
    aliases = _conf_aliases((staged / "conf/withdrawn_routes.conf").read_text())
    for alias in (
        "/entity/deployment/ent-src_a-1",
        "/entity/deployment/ent-src_a-1/",
        "/entity/deployment/ent-src_a-1/index.html",
    ):
        assert alias in aliases
    for q in (
        "entity/deployment/ent-src_a-1",
        "/entity/deployment/ent-src_a-1/",
        "entity/deployment/ent-src_a-1/index.html",
    ):
        assert route_access(registry, q)["permitted"] is False, q


def test_stub_denies_when_the_active_record_is_claim_denied(tmp_path: Path) -> None:
    """A claim-level deny (no entity disposition at all) still withdraws the
    convenience stub — the stub points at denied bytes under the ACTIVE
    release; the overlay + deny map + route_access all agree."""
    registry, pub = _activated_registry(tmp_path)
    staged = registry / "staged"
    reg = ReleaseRegistry(registry)
    reg.save_withdrawals([_disposition(TargetKind.CLAIM, "claim-src_a-0-a", Disposition.WITHHOLD)])
    # record_withdrawal is the registry-level path that scopes stubs to the
    # latest pointer — exercise it like the runbook does.
    from exports.release import record_withdrawal

    record_withdrawal(registry, [])
    stub = staged / "entity/deployment/ent-src_a-0/index.html"
    assert "not publicly available" in stub.read_text()
    assert route_access(registry, "entity/deployment/ent-src_a-0/")["permitted"] is False
    # an unaffected entity's stub still serves its pointer page
    other = staged / "entity/deployment/ent-src_a-2/index.html"
    assert "convenience" in other.read_text()
    assert route_access(registry, "entity/deployment/ent-src_a-2/")["permitted"] is True


def test_page_index_pages_deny_and_mark(tmp_path: Path) -> None:
    """A page_index page embedding a withdrawn record is denied whole —
    the route tombstones AND the staged index names the deny instead of
    silently listing denied bytes (P34.41 deliverable 2)."""
    registry, pub = _activated_registry(tmp_path)
    staged = registry / "staged"
    pi_dir = staged / f"s/{pub}"
    (pi_dir / "page" / "p1").mkdir(parents=True)
    (pi_dir / "page" / "p1" / "index.html").write_text("<h1>p1</h1>")
    (pi_dir / "page" / "p2").mkdir(parents=True)
    (pi_dir / "page" / "p2" / "index.html").write_text("<h1>p2</h1>")
    idx = pi_dir / "page_index.json"
    idx.write_text(
        json.dumps(
            {
                "schema": "sig.page-index/1",
                "pages": [
                    {
                        "route": f"s/{pub}/page/p1/",
                        "entity_ids": ["ent-src_a-1"],
                        "claim_ids": [],
                    },
                    {"route": f"s/{pub}/page/p2/", "entity_ids": ["ent-src_a-2"]},
                ],
            }
        )
    )
    _deny_entity(registry, "ent-src_a-1")
    out = apply_withdrawals(staged, ReleaseRegistry(registry).withdrawals(), active_pub=pub)
    assert f"s/{pub}/page/p1" in out["routes"]
    assert f"s/{pub}/page/p2" not in out["routes"]
    pages = {p["route"]: p for p in json.loads(idx.read_text())["pages"]}
    assert pages[f"s/{pub}/page/p1/"]["withdrawn"] is True
    assert "withdrawn" not in pages[f"s/{pub}/page/p2/"]
    aliases = _conf_aliases((staged / "conf/withdrawn_routes.conf").read_text())
    assert f"/s/{pub}/page/p1/" in aliases


def test_no_email_in_tombstones_or_stubs(tmp_path: Path) -> None:
    """No tombstone body, stub or deny-map page embeds an e-mail address —
    the corrections pointer is the /corrections/ route only (C4 NEW-14)."""
    registry, pub = _activated_registry(tmp_path)
    staged = registry / "staged"
    _deny_entity(registry, "ent-src_a-1")
    apply_withdrawals(staged, ReleaseRegistry(registry).withdrawals(), active_pub=pub)
    surfaces = [
        (staged / f"r/{pub}/c/sig_graph/entity/deployment/ent-src_a-1/index.html").read_bytes(),
        (staged / f"r/{pub}/c/sig_graph/entity/deployment/ent-src_a-1.json").read_bytes(),
        (staged / "entity/deployment/ent-src_a-1/index.html").read_bytes(),
        (staged / "conf/withdrawn_routes.conf").read_bytes(),
    ]
    surfaces += [p.read_bytes() for p in (staged / "conf/tombstone").glob("*")]
    assert surfaces, "tombstone body dir is empty"
    for blob in surfaces:
        assert b"@" not in blob and b"mailto:" not in blob


def test_route_access_normalizes_every_alias(tmp_path: Path) -> None:
    """route_access sees the same denial through every alias the deny map
    emits — slash, no-slash, index.html, .json, stub and namespace forms."""
    registry, pub = _activated_registry(tmp_path)
    _deny_entity(registry, "ent-src_a-1")
    apply_withdrawals(registry / "staged", ReleaseRegistry(registry).withdrawals(), active_pub=pub)
    base = f"r/{pub}/c/sig_graph/entity/deployment/ent-src_a-1"
    for q in (
        base,
        f"{base}/",
        f"/{base}",
        f"/{base}/",
        f"{base}/index.html",
        f"/{base}/index.html",
        f"{base}.json",
        f"/{base}.json",
        "entity/deployment/ent-src_a-1",
        "/entity/deployment/ent-src_a-1/",
        "/entity/deployment/ent-src_a-1/index.html",
    ):
        out = route_access(registry, q)
        assert out["permitted"] is False, q
        assert (
            out["tombstone"]["schema"] == "sig.tombstone/1"
            if "schema" in (out["tombstone"] or {})
            else out["tombstone"]["permitted"] is False
        )


def test_route_access_denies_namespace_aliases(tmp_path: Path) -> None:
    """A release deny dominates every namespace alias — /r/<pub>/, its
    index.html, the releases landing and the entity stubs (P34.41: the
    withdrawal reaches EVERY alias)."""
    registry, pub = _activated_registry(tmp_path)
    reg = ReleaseRegistry(registry)
    reg.save_withdrawals([_disposition(TargetKind.RELEASE_ARTIFACT, pub, Disposition.WITHDRAW)])
    apply_withdrawals(reg.root / "staged", reg.withdrawals(), active_pub=pub)
    for q in (
        f"r/{pub}",
        f"r/{pub}/",
        f"/r/{pub}/index.html",
        f"releases/{pub}/",
        f"/releases/{pub}/index.html",
        f"r/{pub}/c/sig_graph/records.index.jsonl",
        "entity/deployment/ent-src_a-0/",
    ):
        assert route_access(registry, q)["permitted"] is False, q


def test_release_deny_denies_file_routes_exactly(tmp_path: Path) -> None:
    """Under a release deny the whole namespace answers the barrier —
    .json/.jsonl/.sqlite file routes deny as exact paths, the namespace
    roots as pages, and the stub map covers the entity aliases."""
    registry, pub = _activated_registry(tmp_path)
    staged = registry / "staged"
    reg = ReleaseRegistry(registry)
    reg.save_withdrawals([_disposition(TargetKind.RELEASE_ARTIFACT, pub, Disposition.WITHDRAW)])
    apply_withdrawals(staged, reg.withdrawals(), active_pub=pub)
    aliases = _conf_aliases((staged / "conf/withdrawn_routes.conf").read_text())
    # the namespace roots deny as pages
    for route in (f"r/{pub}", f"releases/{pub}"):
        assert {f"/{route}", f"/{route}/", f"/{route}/index.html"} <= set(aliases)
    # file routes deny as exactly their path — no phantom directory aliases
    for f in (
        f"r/{pub}/c/sig_graph/records.index.jsonl",
        f"r/{pub}/c/sig_graph/search_index.sqlite",
        f"r/{pub}/c/sig_graph/search_index.json",
        f"releases/{pub}/catalog_entry.json",
    ):
        assert f"/{f}" in aliases
        assert f"/{f}/" not in aliases
        assert f"/{f}/index.html" not in aliases


def test_withdrawal_receipts_stay_json_serializable(tmp_path: Path) -> None:
    """The richer apply report (route→disposition stub map) never leaks
    non-JSON values into the activation/rollback receipts (P34.41)."""
    export = _write_export(tmp_path / "export")
    registry = tmp_path / "registry"
    a = _build(tmp_path, export, name="a")
    activate(registry, a.out_dir)
    reg = ReleaseRegistry(registry)
    reg.save_withdrawals([_disposition(TargetKind.ENTITY, "ent-src_a-0", Disposition.WITHDRAW)])
    b = build_release(export, tmp_path / "b", renderer_revision="f00d" * 16)
    activate(registry, b.out_dir)
    out = rollback(registry, a.publication_id)
    # every surface a caller can serialise round-trips through json
    json.dumps(out)
    act = json.loads((registry / f"activations/{b.publication_id}.json").read_text())
    json.dumps(act["withdrawals_applied"])
    receipts = list((registry / "activations").glob("rollback-*.json"))
    assert receipts, "rollback wrote no receipt"
    for rct_path in receipts:
        json.dumps(json.loads(rct_path.read_text())["withdrawals_applied"])
