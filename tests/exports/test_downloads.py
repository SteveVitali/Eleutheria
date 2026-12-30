# SPDX-License-Identifier: Apache-2.0
"""P36.50 (R11-K13-TX-10b / J3 §6, SIG-TRANSP-014/015/018, D-J3-8 = a): the
downloads-center artifacts — per-source slices, ATTRIBUTION/LICENCE.txt,
SHA256SUMS + the minisign pair, and the sig.download-listing/1 document.
"""

from __future__ import annotations

import csv
import gzip
import io
import json
import tempfile
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from exports.manifest import BuildSpec
from exports.shaping import ShapingClaim, build_shaped_dataset, parse_shaping_claims
from exports.spine_export import build_spine_export

from exports import downloads


def _claim(
    cid: str, sid: str, pred: str, val: str, source_id: str, spdx: str = "CC-BY-4.0"
) -> ShapingClaim:
    return ShapingClaim(
        claim_id=cid,
        subject_id=sid,
        predicate_id=pred,
        value_kind="value",
        value_text=val,
        value_num=None,
        raw_value=val,
        observed_at=date(2026, 11, 1),
        sensitivity_tier=0,
        source_id=source_id,
        connector_name="camreg",
        effective_rights_id=f"r-{source_id}",
        effective_spdx=spdx,
        effective_redistributable="yes",
        effective_derivative_permitted="yes",
        effective_attribution=f"© {source_id}",
        effective_terms_url="https://x/t",
    )


def _export(sources=("/src_a/",), spdx="CC-BY-4.0"):
    claims = [
        c
        for i, sid in enumerate(sources)
        for c in (
            _claim(f"c{i}", "S0", "camera_latitude", "35.5", sid, spdx),
            _claim(f"c{i}l", "S0", "camera_longitude", "-97.5", sid, spdx),
        )
    ]
    rows = [
        (
            c.claim_id,
            c.subject_id,
            c.predicate_id,
            c.value_kind,
            c.value_text,
            c.value_num,
            c.raw_value,
            c.observed_at,
            c.sensitivity_tier,
            c.source_id,
            c.connector_name,
            c.occurrence_capture_id,
            c.occurrence_retrieved_at,
            c.occurrence_bound_at,
            c.effective_rights_id,
            c.effective_spdx,
            c.effective_redistributable,
            c.effective_derivative_permitted,
            c.effective_attribution,
            c.effective_terms_url,
        )
        for c in claims
    ]
    raw = {
        "shaping_claims": rows,
        "subject_entities": [("S0", "deployment")],
        "source_stats": [],
        "source_runs": [],
        "sharing_edges": [],
        "spine_watermark": "claims=1",
    }
    ds = build_shaped_dataset(
        raw,
        as_of="2026-11-01",
        generated_at="2026-11-01T00:00:00Z",
        spine_label="unit",
    )
    return build_spine_export(
        ds,
        {},
        build_spec=BuildSpec(
            as_of_snapshot=date(2026, 11, 1),
            as_of_belief=date(2026, 11, 1),
            ruleset_version="r/1",
            resolver_version="v/1",
        ),
        generated_at="2026-11-01T00:00:00Z",
        claims=parse_shaping_claims(rows),
        entity_types={"S0": "deployment"},
    )


# --- unit-level ------------------------------------------------------------


def test_sha256sums_gnu_format() -> None:
    text = downloads.sha256sums_bytes([("b.txt", "a" * 64), ("a.txt", "b" * 64)])
    lines = text.decode().splitlines()
    assert lines[0] == f"{'b' * 64}  a.txt"  # sorted by path
    assert lines[1] == f"{'a' * 64}  b.txt"


def test_csv_and_jsonl_slices_filter_on_source_id() -> None:
    csv_bytes = b"source_id,name\na,x\nb,y\na,z\n"
    out, kept = downloads._csv_slice(csv_bytes, frozenset({"a"}))
    rows = list(csv.reader(io.StringIO(out.decode())))
    assert kept == 2 and rows[0] == ["source_id", "name"] and len(rows) == 3
    jl = b'{"source_id":"a","x":1}\n{"source_id":"b","x":2}\n{"source_id":"a","x":3}\n'
    out, kept = downloads._jsonl_slice(jl, frozenset({"a"}))
    assert kept == 2 and len(out.splitlines()) == 2


def test_slice_source_ids_groups_rights_suffixed_ids() -> None:
    m = downloads.slice_source_ids(
        [{"source_id": "src@r1"}, {"source_id": "src@r2"}, {"source_id": "other"}]
    )
    assert m["src"] == frozenset({"src@r1", "src@r2"})
    assert m["other"] == frozenset({"other"})


def test_attribution_txt_carries_terms_and_basis() -> None:
    payload = {
        "license": "LicenseRef",
        "license_url": None,
        "attribution_required": True,
        "publication_basis": "basis",
        "note": "n",
        "sources": [
            {
                "source_id": "s1",
                "name": "S One",
                "rows": 3,
                "license": "LicenseRef",
                "attribution_required": True,
                "attribution": "© S One",
                "terms_url": "https://t",
                "captured_terms_verbatim": "verbatim terms",
                "captured_terms_evidence": "cap/1",
                "publication_basis": "accepted",
            }
        ],
    }
    txt = downloads.attribution_txt(payload, title="t").decode()
    assert "verbatim terms" in txt and downloads.ADR_183_BASIS in txt
    with pytest.raises(downloads.DownloadError):
        downloads.attribution_txt(None, title="x")  # type: ignore[arg-type]


def test_emit_source_slice_refuses_empty_attribution() -> None:
    with pytest.raises(downloads.DownloadError):
        downloads.emit_source_slice(
            "s1",
            sites_csv=b"source_id\ns1\n",
            statements_jsonl=b"",
            slice_ids=frozenset({"s1"}),
            attribution_payload=None,
            license_id="CC-BY-4.0",
            license_url="https://u",
        )


# --- the built export ------------------------------------------------------


def test_export_emits_slices_txt_and_listing() -> None:
    ex = _export(sources=("src_a",))
    paths = {a.path for a in ex.manifest.artifacts}
    assert "by-source/src_a/statements.jsonl.gz" in paths
    assert "by-source/src_a/ATTRIBUTION.txt" in paths
    assert "by-source/src_a/LICENCE.txt" in paths
    assert "sig_graph/ATTRIBUTION.txt" in paths
    assert "sig_graph/LICENCE.txt" in paths
    assert "web/downloads.json" in paths
    doc = json.loads(ex.metadata_artifacts["web/downloads.json"])
    assert doc["schema"] == "sig.download-listing/1"
    assert doc["signature"]["state"] == "unsigned"
    assert doc["signature"]["reason"]
    assert doc["mirror"]["base_url"].startswith("https://")
    src_groups = [g for g in doc["groups"] if g["kind"] == "source"]
    assert src_groups and src_groups[0]["files"]
    # every file row carries the J3 §6.1 fieldset
    for f in doc["files"]:
        assert (
            f["license"]
            and f["sha256"]
            and f["href"].startswith("https://files.surveillancegraph.org/")
        )
    # the slice's statements rows decompress to sig.statement/1 rows only
    for a in ex.manifest.artifacts:
        if a.path == "by-source/src_a/statements.jsonl.gz":
            rows = [
                json.loads(line)
                for line in gzip.decompress(ex.web_artifacts[a.path]).decode().splitlines()
                if line.strip()
            ]
            assert rows and all(r["schema"] == "sig.statement/1" for r in rows)
            assert all(r["source_id"].startswith("src_a") for r in rows)
            break
    else:
        pytest.fail("statements slice missing")


def test_write_integrity_files_and_verify() -> None:
    ex = _export(sources=("src_a",))
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        ex.write_to(root)
        sums = (root / downloads.SHA256SUMS_FILE).read_text()
        for line in sums.splitlines():
            sha, path = line.split("  ", 1)
            assert len(sha) == 64
        assert "manifest.json" in sums
        rep = downloads.verify_downloads(root)
        assert rep["state"] == "unsigned" and not rep["failures"]
        # signed export verifies
        from exports.minisign import generate_keypair

        pub, secret = generate_keypair()
        ex.write_to(root, signing_secret_b64=secret)
        assert (root / downloads.MINISIG_FILE).is_file()
        assert (root / downloads.PUBKEY_FILE).read_text() == pub
        rep = downloads.verify_downloads(root)
        assert rep["state"] == "signed" and not rep["failures"]
        # tamper → incomplete, loudly
        f = root / "sig_graph" / "LICENCE.txt"
        f.write_bytes(f.read_bytes() + b"x")
        rep = downloads.verify_downloads(root)
        assert rep["state"] == "incomplete"
        assert any("LICENCE.txt" in x for x in rep["failures"])


def test_listing_mirror_href_content_hash_form() -> None:
    href = downloads.download_href(
        "https://files.surveillancegraph.org", "rel-1", "comp/a.csv", "ab" * 32
    )
    assert href.startswith("https://files.surveillancegraph.org/rel-1/comp/a.")
    assert href.endswith(".csv")
    assert "." + ("ab" * 32)[:12] + "." in href


def test_release_emits_immutable_downloads_listing() -> None:
    """`/releases/<pub>/data/` — bound listing + T0 page + integrity copies."""
    from exports.release import build_release

    ex = _export(sources=("src_a",))
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        export_dir = root / "export"
        ex.write_to(export_dir)
        rel = build_release(
            export_dir,
            root / "rel",
            renderer_revision="rev" * 8,
        )
        pub = rel.publication_id
        base = root / "rel" / "releases" / pub / "data"
        listing = json.loads((base / "download_listing.json").read_text(encoding="utf-8"))
        assert listing["schema"] == "sig.download-listing/1"
        assert listing["publication_id"] == pub
        assert (base / "index.html").is_file()
        html = (base / "index.html").read_text(encoding="utf-8")
        assert "<script" not in html  # T0: no script, ever
        assert "SHA256SUMS" in html and "/data/" in html
        assert (base / "SHA256SUMS").is_file()
        assert not (base / "SHA256SUMS.minisig").exists()  # unsigned is honest
        # integrity-listed: every emitted byte is in the release manifest
        manifest = json.loads(
            (root / "rel" / "releases" / pub / "integrity_manifest.json").read_text(
                encoding="utf-8"
            )
        )
        names = {a["path"] for a in manifest["artifacts"]}
        assert f"releases/{pub}/data/download_listing.json" in names
        assert f"releases/{pub}/data/index.html" in names
        assert f"releases/{pub}/data/SHA256SUMS" in names


def test_release_without_listing_is_back_compat() -> None:
    """A pre-P36.50 export (no web/downloads.json) emits no data page."""
    from exports.release import build_release

    ex = _export(sources=("src_a",))
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        export_dir = root / "export"
        ex.write_to(export_dir)
        (export_dir / "web" / "downloads.json").unlink()
        rel = build_release(
            export_dir,
            root / "rel",
            renderer_revision="rev" * 8,
        )
        pub = rel.publication_id
        assert not (root / "rel" / "releases" / pub / "data").exists()


# --- P36.53 (DSRC-03 / K5 §6, SIG-DSRC-007): per-dossier slices --------------


def test_emit_dossier_slice_files_and_attribution() -> None:
    payload = {
        "license": "CC-BY-4.0",
        "license_url": "https://u",
        "attribution_required": True,
        "sources": [
            {"source_id": "s1", "name": "S1", "rows": 3, "license": "CC-BY-4.0"},
            {"source_id": "s2", "name": "S2", "rows": 1, "license": "CC-BY-4.0"},
        ],
    }
    files, counts = downloads.emit_dossier_slice(
        "usa/ok",
        "sig_graph",
        sites_csv=b"entity_id,source_id\nS0,s1\nS1,s2\n",
        statements_jsonl=(
            b'{"entity_id":"S0","source_id":"s1"}\n{"entity_id":"S1","source_id":"s2"}\n'
        ),
        subject_ids=frozenset({"S0"}),
        source_ids=frozenset({"s1"}),
        permitted_source_ids=frozenset({"s1", "s2"}),
        attribution_payload=payload,
        license_id="CC-BY-4.0",
        license_url="https://u",
    )
    assert set(files) == {
        "by-dossier/usa/ok/sig_graph/sites.csv.gz",
        "by-dossier/usa/ok/sig_graph/statements.jsonl.gz",
        "by-dossier/usa/ok/sig_graph/ATTRIBUTION.txt",
        "by-dossier/usa/ok/sig_graph/LICENCE.txt",
    }
    assert counts["by-dossier/usa/ok/sig_graph/sites.csv.gz"] == 1
    assert counts["by-dossier/usa/ok/sig_graph/statements.jsonl.gz"] == 1
    attr = files["by-dossier/usa/ok/sig_graph/ATTRIBUTION.txt"].decode()
    assert "S1" in attr and "S2" not in attr  # filtered to contributing sources


def test_emit_dossier_slice_refuses_unflipped_source() -> None:
    """The gate pin: a slice naming a source outside the compartment's
    gated set is refused — an unflipped source never reaches a download."""
    with pytest.raises(downloads.DownloadError, match="unflipped"):
        downloads.emit_dossier_slice(
            "usa/ok",
            "sig_graph",
            sites_csv=b"entity_id\nS0\n",
            statements_jsonl=b'{"entity_id":"S0"}\n',
            subject_ids=frozenset({"S0"}),
            source_ids=frozenset({"unflipped_source"}),
            permitted_source_ids=frozenset({"s1"}),
            attribution_payload={"license": "CC0-1.0", "sources": [{"source_id": "s1"}]},
            license_id="CC0-1.0",
            license_url=None,
        )


def test_emit_dossier_slice_refuses_missing_attribution() -> None:
    with pytest.raises(downloads.DownloadError):
        downloads.emit_dossier_slice(
            "usa/ok",
            "sig_graph",
            sites_csv=b"entity_id\nS0\n",
            statements_jsonl=b'{"entity_id":"S0"}\n',
            subject_ids=frozenset({"S0"}),
            source_ids=frozenset({"s1"}),
            permitted_source_ids=frozenset({"s1"}),
            attribution_payload={"license": "CC0-1.0", "sources": []},
            license_id="CC0-1.0",
            license_url=None,
        )


def test_emit_dossier_slice_empty_compartment_emits_nothing() -> None:
    files, counts = downloads.emit_dossier_slice(
        "usa/ok",
        "sig_graph",
        sites_csv=b"entity_id\nOTHER\n",
        statements_jsonl=b'{"entity_id":"OTHER"}\n',
        subject_ids=frozenset({"S0"}),
        source_ids=frozenset({"s1"}),
        permitted_source_ids=frozenset({"s1"}),
        attribution_payload=None,
        license_id="CC0-1.0",
        license_url=None,
    )
    assert files == {} and counts == {}


_SLICE_PAYLOAD = {
    "license": "ODbL-1.0",
    "license_url": "https://u",
    "attribution_required": True,
    "sources": [{"source_id": "osm", "name": "OSM", "rows": 2, "license": "ODbL-1.0"}],
}


def test_dossier_slice_statements_only_member_is_attributed() -> None:
    """D-P37.68d-3 (GCE-11 attempt 8, ``by-dossier/mex/nle/osm_physical``): a
    member whose statements sit in the compartment with no site row there
    gives the dossier no site-derived source; its statements' own (attributed,
    permitted) source must carry the bundle's attribution, not refuse it."""
    files, counts = downloads.emit_dossier_slice(
        "mex/nle",
        "osm_physical",
        sites_csv=b"entity_id,source_id\nOTHER,osm\n",
        statements_jsonl=b'{"entity_id":"E1","source_id":"osm"}\n',
        subject_ids=frozenset({"E1"}),
        source_ids=frozenset(),
        permitted_source_ids=frozenset({"osm"}),
        attribution_payload=_SLICE_PAYLOAD,
        license_id="ODbL-1.0",
        license_url="https://u",
    )
    assert counts == {"by-dossier/mex/nle/osm_physical/statements.jsonl.gz": 1}
    assert "OSM" in files["by-dossier/mex/nle/osm_physical/ATTRIBUTION.txt"].decode()


def test_dossier_slice_drops_unattributed_or_ungated_statements() -> None:
    """A member statement from a source with no attribution row, or outside
    the compartment's gated set, never reaches a dossier download (HG-03 E4,
    SIG-TRANSP-015) — the 2026-12-07 export's ``public_record`` carries such a
    statements-only source."""
    files, counts = downloads.emit_dossier_slice(
        "usa/mn",
        "public_record",
        sites_csv=b"entity_id,source_id\nE1,osm\n",
        statements_jsonl=(
            b'{"entity_id":"E1","source_id":"osm"}\n'
            b'{"entity_id":"E1","source_id":"no_attr"}\n'
            b'{"entity_id":"E1","source_id":"osm@r2"}\n'
        ),
        subject_ids=frozenset({"E1"}),
        source_ids=frozenset({"osm"}),
        permitted_source_ids=frozenset({"osm", "no_attr"}),
        attribution_payload=_SLICE_PAYLOAD,
        license_id="ODbL-1.0",
        license_url="https://u",
    )
    body = gzip.decompress(files["by-dossier/usa/mn/public_record/statements.jsonl.gz"])
    assert body == (
        b'{"entity_id":"E1","source_id":"osm"}\n{"entity_id":"E1","source_id":"osm@r2"}\n'
    )
    assert counts["by-dossier/usa/mn/public_record/statements.jsonl.gz"] == 2


def test_dossier_slice_index_reuse_matches_fresh_build() -> None:
    """One :class:`DossierSliceIndex` per compartment yields the same bytes as
    a fresh build per dossier, rows in stream order."""
    sites = b'entity_id,source_id,name\nB,osm,"x, y"\nA,osm,a\nB,osm,b2\n'
    stm = b'{"entity_id":"B","source_id":"osm"}\n\n{"entity_id":"A","source_id":"osm"}\n'
    index = downloads.DossierSliceIndex.build(sites, stm)
    for subjects in ({"A"}, {"B"}, {"A", "B"}, {"Z"}):
        kw: dict[str, Any] = {
            "sites_csv": sites,
            "statements_jsonl": stm,
            "subject_ids": frozenset(subjects),
            "source_ids": frozenset({"osm"}) if subjects & {"A", "B"} else frozenset(),
            "permitted_source_ids": frozenset({"osm"}),
            "attribution_payload": _SLICE_PAYLOAD,
            "license_id": "ODbL-1.0",
            "license_url": None,
        }
        assert downloads.emit_dossier_slice("a/b", "c", index=index, **kw) == (
            downloads.emit_dossier_slice("a/b", "c", **kw)
        )
    data, kept = index.sites(frozenset({"A", "B"}))
    assert kept == 3 and data == sites


def test_listing_groups_dossier_slices() -> None:
    arts = [
        {
            "path": "by-dossier/usa/ok/sig_graph/statements.jsonl.gz",
            "license": "CC-BY-4.0",
            "compartment": "sig_graph",
            "byte_size": 10,
            "sha256": "a" * 64,
        },
        {
            "path": "by-dossier/usa/ok/sig_graph/ATTRIBUTION.txt",
            "license": "CC-BY-4.0",
            "compartment": "sig_graph",
            "byte_size": 5,
            "sha256": "b" * 64,
        },
    ]
    doc = downloads.download_listing(
        arts,
        release_id="rel-1",
        generated_at="2026-11-03T00:00:00Z",
        mirror={"base_url": "https://files.surveillancegraph.org"},
        signed=False,
        dossier_names={"usa/ok": "Oklahoma"},
    )
    dg = [g for g in doc["groups"] if g["kind"] == "dossier"]
    assert dg and dg[0]["dossier_slug"] == "usa/ok" and dg[0]["title"] == "Oklahoma"
    assert doc["counts"]["dossier_slices"] == 1
    assert doc["files"][0]["kind"] == "dossier-slice"
    assert doc["files"][0]["dossier_compartment"] == "sig_graph"


def test_the_listing_page_folds_a_folder_of_per_place_documents() -> None:
    """D-P37.68d-3: 22,000 national files made this page 15 MB — a folder of
    per-place documents is one row, and each place's slices are one row."""
    from exports.release_pages import downloads_listing_page

    def _art(path: str, compartment: str) -> dict[str, object]:
        return {
            "path": path,
            "license": "CC-BY-4.0",
            "compartment": compartment,
            "byte_size": 1024,
            "sha256": "a" * 64,
        }

    arts = [_art(f"web/dossiers/usa/tx/town-{i}.json", "web") for i in range(3000)]
    arts.append(_art("web/stats.json", "web"))
    arts.append(_art("by-dossier/usa/ok/sig_graph/statements.jsonl.gz", "sig_graph"))
    doc = downloads.download_listing(
        arts,
        release_id="rel-1",
        generated_at="2026-11-03T00:00:00Z",
        mirror={"base_url": "https://files.surveillancegraph.org"},
        signed=False,
        dossier_names={"usa/ok": "Oklahoma"},
    )
    page = downloads_listing_page(doc)
    html = page.decode()
    assert len(page) < 150 * 1024
    assert "<code>web/dossiers/</code> — 3000 files" in html
    assert "2.9 M" in html
    assert "town-17.json" not in html
    assert "web/stats.json</code></a>" in html
    assert "<td>Oklahoma</td><td>1</td>" in html
