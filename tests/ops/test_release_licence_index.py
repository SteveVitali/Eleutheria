# SPDX-License-Identifier: Apache-2.0
# Copyright (C) 2026 The SIG project. Code is Apache-2.0; data and documentation
# carry per-artifact licences — see LICENSE and docs/2_canonical_design_spec.md §42.
"""D-P37.65a-22 — the release candidate carries the compartment licence index.

V8's licence-index leg (``check_v8`` leg 2) reads ``{v,s}/<pub>/artifact/LICENCES.json``
when the origin does not answer ``/LICENCES.json``; before this fix the index was written
only into the ``publish-web`` public partition, so the leg skipped (a skip blocks).

Under test:

* ``release build`` derives the index from the export it builds from — the SAME public
  partition rule and the SAME writer ``publish-web`` uses (byte-identical for one export;
  restricted compartments never labelled; ODbL never merged with CC-BY, ADR-106 / §42.3);
* ``release sites`` drops byte-identical copies at both trees' ``artifact/LICENCES.json``;
* V8's leg 2 passes on the built candidate (not skip) and still skips with no index and
  fails on a malformed or licence-less one.
"""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime
from pathlib import Path

import pytest
from test_publish import _national_bundle
from test_release_verify import _build_candidate, _ctx
from test_release_verify import _write_export as _release_export

from ops import publish as P
from ops import release_pipeline as rp
from ops import release_verify as rv
from ops import site_trees as st

BUILD_NOW = datetime(2026, 10, 16, 13, 0, 0, tzinfo=UTC)


def _dist(root: Path, body: str) -> Path:
    root.mkdir(parents=True)
    (root / "index.html").write_text(body, encoding="utf-8")
    return root


def _build(tmp_path: Path) -> tuple[Path, Path, str]:
    """``(export, work_dir, pub)`` — a real ``release build`` over the release fixture."""
    export = _release_export(tmp_path / "export")
    work = tmp_path / "work"
    out = rp.verb_build(
        rp.LocalDirStore(tmp_path / "registry"),
        apply_=True,
        export_dir=export,
        work_dir=work,
        environment="production",
        now=BUILD_NOW,
    )
    return export, work, str(out["publication_id"])


# --------------------------------------------------------------------------- #
# The one writer — release derivation == publish-web bytes                    #
# --------------------------------------------------------------------------- #


def test_export_licence_index_is_byte_identical_to_publish_web(tmp_path: Path) -> None:
    export = _national_bundle(tmp_path / "national")
    # the publish-web path: partition → write_licence_index over the public root
    P.partition_export(export, tmp_path / "public", tmp_path / "restricted")
    published = P.write_licence_index(tmp_path / "public").read_bytes()
    # the release path: derived from the export manifest, no partition copy
    derived = P.write_export_licence_index(export, tmp_path / "side" / "LICENCES.json")
    assert derived.read_bytes() == published
    doc = json.loads(published)
    assert doc["schema"] == "sig/public-licence-index/1.0.0"
    by = {c["compartment"]: c for c in doc["compartments"]}
    # one entry per public compartment, each under its own single licence
    assert set(by) == {"sig_graph", "osm_physical", "portal", "web", "metadata"}
    assert by["osm_physical"]["license"] == "ODbL-1.0"
    assert "OpenStreetMap contributors" in by["osm_physical"]["attribution"]
    assert by["sig_graph"]["license"] == "CC-BY-4.0"
    # the restricted artifacts (mixed-licence map, UNDETERMINED stray) are never labelled
    indexed = {p for c in doc["compartments"] for p in c["paths"]}
    assert "web/map.json" not in indexed
    assert "mystery/x.csv" not in indexed
    assert "mystery" not in by


def test_public_manifest_matches_the_partition_manifest(tmp_path: Path) -> None:
    export = _national_bundle(tmp_path / "national")
    P.partition_export(export, tmp_path / "public", tmp_path / "restricted")
    assert P.public_manifest(P.read_manifest(export)) == P.read_manifest(tmp_path / "public")


def test_licence_index_document_refuses_a_merged_compartment() -> None:
    manifest = {
        "artifacts": [
            {"path": "g/a.csv", "compartment": "sig_graph", "license": "CC-BY-4.0"},
            {"path": "g/b.csv", "compartment": "sig_graph", "license": "ODbL-1.0"},
        ]
    }
    with pytest.raises(P.CompartmentLeak, match="mixes licences"):
        P.licence_index_document(manifest)


# --------------------------------------------------------------------------- #
# release build → side-car; release sites → both trees                        #
# --------------------------------------------------------------------------- #


def test_build_writes_the_licence_index_sidecar_outside_the_staged_tree(
    tmp_path: Path,
) -> None:
    export, work, pub = _build(tmp_path)
    side = work / rp.LICENCE_INDEX_SIDECAR
    assert side.is_file()
    doc = json.loads(side.read_bytes())
    by = {c["compartment"]: c for c in doc["compartments"]}
    assert set(by) == {"sig_graph", "metadata"}
    assert by["sig_graph"]["license"] == "CC-BY-4.0"
    assert by["sig_graph"]["paths"] == ["sig_graph/sites.jsonl"]
    assert all(c["attribution"].strip() for c in doc["compartments"])
    # the same bytes publish-web would write for this export
    P.partition_export(export, tmp_path / "public", tmp_path / "restricted")
    assert side.read_bytes() == P.write_licence_index(tmp_path / "public").read_bytes()
    # never staged by itself: it rides into v/ + s/ through `sites` only
    assert not any(name.endswith("LICENCES.json") for name, _ in rp._stage_plan(work, pub))


def test_build_dry_run_plans_the_licence_index(tmp_path: Path) -> None:
    out = rp.verb_build(
        rp.LocalDirStore(tmp_path / "registry"),
        apply_=False,
        export_dir=_release_export(tmp_path / "export"),
        work_dir=tmp_path / "work",
    )
    assert any(rp.LICENCE_INDEX_SIDECAR in line for line in out["plan"])
    assert not (tmp_path / "work").exists()


def test_sites_places_the_index_in_both_trees(tmp_path: Path) -> None:
    _export, work, pub = _build(tmp_path)
    latest = _dist(tmp_path / "latest", "<h1>v</h1>")
    snap = _dist(tmp_path / "snap", f'<a href="/s/{pub}/">s</a>')
    # a dist that already carries a file at the target: the copy must replace
    # the tree's hardlink, never write through it into the build output
    (latest / "artifact").mkdir()
    (latest / "artifact" / "LICENCES.json").write_text("dist bytes\n", encoding="utf-8")
    out = st.assemble_site_trees(work, pub, latest_dist=latest, snapshot_dist=snap)
    side = (work / rp.LICENCE_INDEX_SIDECAR).read_bytes()
    for ns in ("v", "s"):
        placed = work / ns / pub / st.LICENCE_INDEX_REL
        assert placed.read_bytes() == side
        assert out["trees"][ns]["licence_index"] == st.LICENCE_INDEX_REL
    assert (latest / "artifact" / "LICENCES.json").read_text(encoding="utf-8") == "dist bytes\n"
    # now staged under both namespaces
    staged = {name for name, _ in rp._stage_plan(work, pub)}
    assert f"staged/v/{pub}/artifact/LICENCES.json" in staged
    assert f"staged/s/{pub}/artifact/LICENCES.json" in staged


def test_sites_without_a_sidecar_places_no_index(tmp_path: Path) -> None:
    """A tree built before the side-car existed gets no copy — V8 records its
    honest skip, never a fabricated index."""
    _export, work, pub = _build(tmp_path)
    os.remove(work / rp.LICENCE_INDEX_SIDECAR)
    snap = _dist(tmp_path / "snap", f'<a href="/s/{pub}/">s</a>')
    out = st.assemble_site_trees(work, pub, snapshot_dist=snap)
    assert not (work / "s" / pub / st.LICENCE_INDEX_REL).exists()
    assert out["trees"]["s"]["licence_index"] is None


# --------------------------------------------------------------------------- #
# V8 leg 2 over the candidate                                                 #
# --------------------------------------------------------------------------- #


def _candidate_without_index(
    tmp_path: Path,
) -> tuple[Path, str, rp.LocalDirStore, rv.VerifyContext]:
    """The suite fixture candidate with the planted index + origin override removed —
    V8 must find the index in the tree or skip."""
    work_dir, pub, store = _build_candidate(tmp_path)
    for ns in ("v", "s"):
        (work_dir / ns / pub / st.LICENCE_INDEX_REL).unlink(missing_ok=True)
    ctx = _ctx(work_dir, pub, store)
    ctx.fetcher.overrides.pop("/LICENCES.json", None)
    return work_dir, pub, store, ctx


def test_v8_licence_leg_passes_on_the_built_candidate_index(tmp_path: Path) -> None:
    work_dir, pub, _store, ctx = _candidate_without_index(tmp_path)
    # the build's side-car, derived from the same fixture export, placed the way `sites` does
    P.write_export_licence_index(tmp_path / "export", work_dir / rp.LICENCE_INDEX_SIDECAR)
    for ns in ("v", "s"):
        assert st._place_licence_index(work_dir, work_dir / ns / pub)
    row = rv.check_v8(ctx)
    assert row["evidence"]["licence_index"] == f"v/{pub}/artifact/LICENCES.json"
    assert row["evidence"]["compartments"] == 2
    assert row["evidence"]["skipped_legs"] == []
    assert row["status"] == "pass", row["evidence"]["failures"]


def test_v8_licence_leg_still_skips_without_an_index(tmp_path: Path) -> None:
    _work_dir, _pub, _store, ctx = _candidate_without_index(tmp_path)
    row = rv.check_v8(ctx)
    assert row["status"] == "skip"
    assert row["evidence"]["licence_index"] is None
    assert any("no LICENCES.json" in s for s in row["evidence"]["skipped_legs"])


@pytest.mark.parametrize(
    ("body", "needle"),
    [
        ("{not json", "unreadable licence index"),
        ("[]", "not a JSON object"),
        ('{"compartments": []}', "declares no compartments"),
        ('{"compartments": [{"compartment": "osm_physical"}]}', "no licence"),
    ],
)
def test_v8_licence_leg_fails_on_a_malformed_tree_index(
    tmp_path: Path, body: str, needle: str
) -> None:
    work_dir, pub, _store, ctx = _candidate_without_index(tmp_path)
    target = work_dir / "v" / pub / st.LICENCE_INDEX_REL
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(body, encoding="utf-8")
    row = rv.check_v8(ctx)
    assert row["status"] == "fail"
    assert any(needle in f for f in row["evidence"]["failures"])
    assert row["evidence"]["skipped_legs"] == []
