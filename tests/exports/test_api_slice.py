# SPDX-License-Identifier: Apache-2.0
# Copyright (C) 2026 The SIG project. Code is Apache-2.0; data and documentation
# carry per-artifact licences — see LICENSE and docs/2_canonical_design_spec.md §42.
"""P37.65a (D-P37.65a-14 — the emit half of D-P35.57-1): the release's
``r/<pub>/api/`` slice — the ``sig.api-slice/1`` index V7 reads, the
``sig.source-index/1``/``sig.source-page/2``/``sig.source-runs/1`` source
family, and the dossier + coverage docs ``api.release_serving`` serves."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from exports import api_slice

PUB = "p-" + "ab" * 32
LABEL = "sig-2026-01-01.1"
AS_OF = "2026-01-01T00:00:00Z"


def _export_dir(tmp: Path, *, sources: list[dict] | None = None) -> Path:
    ed = tmp / "export"
    (ed / "transparency").mkdir(parents=True)
    if sources is not None:
        (ed / "transparency" / "sources.json").write_text(
            json.dumps(
                {
                    "schema": "sig.source-row/1",
                    "as_of": "2026-01-01",
                    "registry_source": "connectors/sources.toml",
                    "sources": sources,
                }
            ),
            encoding="utf-8",
        )
    return ed


def _write_jsonl(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")


def _build(ed: Path, **kw) -> dict[str, dict]:
    out = api_slice.build_api_slice(
        export_dir=ed,
        publication_id=PUB,
        dossiers=kw.pop("dossiers", []),
        unplaced_report=kw.pop("unplaced_report", None),
        scope_records=kw.pop("scope_records", {}),
        source_entities=kw.pop("source_entities", {}),
        release_label=kw.pop("release_label", LABEL),
        as_of_world=kw.pop("as_of_world", AS_OF),
        **kw,
    )
    return {rel: json.loads(data) for rel, data in out.items()}


def test_index_declares_every_emitted_document(tmp_path: Path) -> None:
    ed = _export_dir(
        tmp_path,
        sources=[
            {
                "source_id": "src_a",
                "name": "Ohio DOT",
                "lifecycle_state": "active",
                "lane": "raw-ok",
            }
        ],
    )
    docs = _build(
        ed,
        dossiers=[{"slug": "iso3166-1-ok", "jurisdiction": "iso3166-1:OK", "title": "OK"}],
        scope_records={"iso3166-1:OK": 12},
        source_entities={"src_a": 4},
    )
    index = docs[f"r/{PUB}/api/index.json"]
    assert index["schema"] == "sig.api-slice/1"
    assert index["publication_id"] == PUB
    paths = {d["path"] for d in index["documents"]}
    # every declared path is emitted, and every emitted path but the index
    # itself is declared (V7's pin/declare contract).
    assert paths == set(docs) - {f"r/{PUB}/api/index.json"}
    for d in index["documents"]:
        assert d["route"].startswith("/v1/")
        assert d["path"].startswith(f"r/{PUB}/api/") and d["path"].endswith(".json")


def test_slice_docs_embed_the_serve_equal_release_block(tmp_path: Path) -> None:
    ed = _export_dir(tmp_path, sources=[])
    docs = _build(ed, dossiers=[{"slug": "unasserted", "title": "Unasserted"}])
    for rel, doc in docs.items():
        if rel.endswith("/api/index.json"):
            continue
        assert doc["release"] == {
            "publication_id": PUB,
            "label": LABEL,
            "as_of_world": AS_OF,
        }, rel
    # the serving layer fills the same fields — a v1 release (no label/
    # as_of_world) embeds the publication id only.
    docs = _build(ed, dossiers=[], release_label=None, as_of_world=None)
    page = docs[f"r/{PUB}/api/index.json"]
    assert page["publication_id"] == PUB


def test_dossier_scopes_cover_keyed_jkey_and_sentinel_buckets(tmp_path: Path) -> None:
    ed = _export_dir(tmp_path, sources=[])
    dossiers = [
        {"slug_path": "usa", "jurisdiction_key": "iso3166-1:US", "title": "United States"},
        {"slug": "iso3166-1-bd", "jurisdiction": "iso3166-1:BD", "title": "Bangladesh"},
        {"slug": "unasserted", "jurisdiction": "(unasserted)", "title": "Unasserted"},
        {"slug": "unresolved", "jurisdiction": "unresolved", "title": "Unresolved"},
    ]
    docs = _build(ed, dossiers=dossiers, scope_records={"iso3166-1:US": 3})
    assert api_slice.api_path(PUB, "dossier", "jurisdiction:iso3166-1:US") in docs
    assert api_slice.api_path(PUB, "dossier", "jurisdiction:iso3166-1:BD") in docs
    assert api_slice.api_path(PUB, "dossier", "slug:unasserted") in docs
    assert api_slice.api_path(PUB, "dossier", "slug:unresolved") in docs
    cov = docs[api_slice.api_path(PUB, "coverage", "jurisdiction:iso3166-1:US")]
    assert cov["schema"] == "sig.api-coverage/1"
    assert cov["coverage"] == {"subject": "jurisdiction:iso3166-1:US", "records": 3}
    # the dossier doc IS the site twin — the dossier's own fields verbatim,
    # plus the scope token the route names.
    doc = docs[api_slice.api_path(PUB, "dossier", "jurisdiction:iso3166-1:US")]
    assert doc["title"] == "United States"
    assert doc["scope"] == "jurisdiction:iso3166-1:US"


def test_unplaced_report_lands_under_the_slug_scope(tmp_path: Path) -> None:
    ed = _export_dir(tmp_path, sources=[])
    docs = _build(
        ed,
        unplaced_report={"slug_path": "unplaced", "rollup": {"records": 3}},
        scope_records={"unplaced": 3},
    )
    assert api_slice.api_path(PUB, "dossier", "slug:unplaced") in docs
    cov = docs[api_slice.api_path(PUB, "coverage", "slug:unplaced")]
    assert cov["coverage"]["records"] == 3


def test_dossier_without_a_scopeable_name_is_an_emit_defect(tmp_path: Path) -> None:
    ed = _export_dir(tmp_path, sources=[])
    with pytest.raises(ValueError, match="cannot scope"):
        _build(ed, dossiers=[{"title": "mystery"}])


def test_api_path_rejects_unsafe_segments() -> None:
    with pytest.raises(ValueError):
        api_slice.api_path(PUB, "dossier", "jurisdiction:../../escape")
    with pytest.raises(ValueError):
        api_slice.api_path(PUB, "dossier", "slug:has/slash")
    assert api_slice.api_path(PUB, "sources", "src:runs") == (f"r/{PUB}/api/sources/src/runs.json")


def test_source_family_mirrors_the_site_twin(tmp_path: Path) -> None:
    ed = _export_dir(
        tmp_path,
        sources=[
            {
                "source_id": "src_a",
                "name": "Ohio DOT",
                "lifecycle_state": "active",
                "lane": "raw-ok",
                "contributions": [{"dossier_jkey": "iso3166-1:US", "records": 2}],
            },
            {
                "source_id": "src_gated",
                "name": "Gated",
                "lifecycle_state": "gated",
                "lane": "raw-ok",
            },
            {
                "source_id": "dot_511_ky@01a0b0ca-16f8-7523-9f38-37b4152c16e6",
                "name": "KY 511",
                "lifecycle_state": "active",
                "lane": "raw-ok",
            },
        ],
    )
    _write_jsonl(
        ed / "transparency/sources/src_a/executions.jsonl",
        [
            {"source_id": "src_a", "started_at": "2026-01-01T00:00:00Z"},
            {"source_id": "src_a", "started_at": "2026-01-03T00:00:00Z"},
            {"source_id": "src_a", "started_at": "2026-01-02T00:00:00Z"},
        ],
    )
    _write_jsonl(
        ed / "transparency/captures.jsonl",
        [
            {
                "source_id": "src_a",
                "target": "https://b.example",
                "retrieved_at": "2026-01-02T00:00:00Z",
                "changed_vs_prior": "changed",
            },
            {
                "source_id": "src_a",
                "target": "https://a.example",
                "retrieved_at": "2026-01-01T00:00:00Z",
                "changed_vs_prior": "first",
            },
        ],
    )
    (ed / "transparency" / "sources" / "src_a" / "versions.json").write_text(
        json.dumps(
            {
                "schema": "sig.source-versions/1",
                "source_id": "src_a",
                "entry_count": 2,
                "entries": [{"release": "sig-2025-12-01.1"}, {"release": "sig-2026-01-01.1"}],
            }
        ),
        encoding="utf-8",
    )
    _write_jsonl(
        ed / "transparency/issues.jsonl",
        [
            {"source_id": "src_a", "closed_at": None},
            {"source_id": "src_a", "closed_at": "2026-01-02T00:00:00Z"},
        ],
    )
    docs = _build(ed, source_entities={"src_a": 2})

    index = docs[api_slice.api_path(PUB, "sources")]
    assert index["schema"] == "sig.source-index/1"
    assert index["as_of"] == "2026-01-01"
    assert [r["source_id"] for r in index["sources"]] == [
        "src_a",
        "src_gated",
        "dot_511_ky@01a0b0ca-16f8-7523-9f38-37b4152c16e6",
    ]

    page = docs[api_slice.api_path(PUB, "sources", "src_a")]
    assert page["schema"] == "sig.source-page/2"
    assert page["registry_only"] is False
    # started_at-desc order, the twin's latest 20
    assert [e["started_at"] for e in page["latest_executions"]] == [
        "2026-01-03T00:00:00Z",
        "2026-01-02T00:00:00Z",
        "2026-01-01T00:00:00Z",
    ]
    # sortedCaptures order — target asc, then retrieved_at desc
    assert [c["target"] for c in page["latest_captures"]] == [
        "https://a.example",
        "https://b.example",
    ]
    assert page["versions"] == {
        "entry_count": 2,
        "latest": {"release": "sig-2026-01-01.1"},
    }
    assert page["open_issues"] == 1
    assert page["links"] == {
        "runs": "sources/src_a/runs/",
        "captures": "sources/src_a/captures/",
        "changes": "sources/src_a/captures/changes/",
        "versions": "sources/src_a/versions/",
        "entities": "sources/src_a/entities/",
        "dossiers": "sources/src_a/dossiers/",
        "changelog": "sources/src_a/changelog/",
    }

    runs = docs[api_slice.api_path(PUB, "sources", "src_a:runs")]
    assert runs["schema"] == "sig.source-runs/1"
    assert runs["execution_count"] == 3

    gated = docs[api_slice.api_path(PUB, "sources", "src_gated")]
    assert gated["registry_only"] is True
    assert gated["links"] == {}
    # no executions artifact → no runs document (the route answers the
    # honest absence instead)
    assert api_slice.api_path(PUB, "sources", "src_gated:runs") not in docs

    # an @-keyed source id names no servable segment — the slice keeps the
    # index row but declares no page doc (its route answers the typed
    # absence either way)
    assert not any("dot_511_ky@" in rel for rel in docs)


def test_no_registry_artifact_is_the_honest_absence(tmp_path: Path) -> None:
    ed = _export_dir(tmp_path)  # no transparency/sources.json at all
    docs = _build(ed, dossiers=[{"slug": "unresolved", "jurisdiction": "unresolved"}])
    assert api_slice.api_path(PUB, "sources") not in docs
    # the slice index still declares the dossier coverage
    assert api_slice.api_path(PUB, "dossier", "slug:unresolved") in docs


def test_record_member_keys_cover_placed_declared_and_unplaced() -> None:
    assert api_slice.record_member_keys(
        {"jkey": "iso3166-2:US-OK", "chain": ["iso3166-1:US", "iso3166-2:US-OK"], "id": "OK"}
    ) == {"iso3166-1:US", "iso3166-2:US-OK", "OK"}
    assert api_slice.record_member_keys({"id": "unresolved"}) == {"unresolved"}
    assert api_slice.record_member_keys({}) == {"unplaced"}
