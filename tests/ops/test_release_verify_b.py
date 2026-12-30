# SPDX-License-Identifier: Apache-2.0
"""P35.58 (REL-04b / SIG-REL-007) — verification suite B: V6–V10, V14, V15, P1.

Suite A (P35.56, ``test_release_verify.py``) landed V1–V5 + V11–V13. This
file covers the suite-B checks over the SAME real-built-release fixture
(a defect planted per check, the honest tree staying green) plus the
post-promote auto-rollback path through ``release_conf.verb_promote``:

* V6 number truth — a planted ``data-figure-value``/pointer/artifact
  defect fails; a figure whose artifact is not manifest-listed fails.
* V7 API parity — ``api_parity_check`` is the verdict owner (hosted, never
  re-implemented); the served legs compare the API's answers byte-equal
  as canonical JSON; an absent API fetcher is a recorded skip that blocks.
* V8 attribution — empty attribution under an attribution-required
  licence, a licence-less compartment, an attribution-less map page, a
  bare-identifier or handle-shaped source render all fail.
* V9 jurisdiction-coordinate sanity — null-island / out-of-range points,
  the ``covers`` oracle's axis-swap leg, out-of-boundary survivors
  rendered without a disclosed conflict, dossier-rollup recompute lies.
* V10 withdrawal barrier — the current disposition set re-derives to the
  served ``withdrawn.conf``; every alias answers 410 with that route's
  own ``sig.tombstone/1`` body under the recorded ``X-SIG-Conf-Gen``.
* V14 diff sanity — the §7.3 drift bounds (−5 %/+50 % per compartment,
  a dropped source) are failures; the deltas emit as evidence.
* V15 quality gate — ``exports.quality.run_release_gate`` is the hosted
  hook: enforce failures / not-evaluable enforce checks / ratchet
  regressions fail, the last surfacing the Class-S signal.
* P1 — latest.json ↔ release.json parity, the 35-day freshness bound,
  served==recorded conf generation, and the cadence declarations.
* auto-rollback — a failed post-promote check journals ``failed``,
  invokes ``verb_rollback``/``verb_clear_latest`` under the standing
  D-G3-8/B-9 authority (a NEW immutable generation — history is never
  rewritten), fires the recorded alert, and appends the incident note.

Everything here is a fixture/tree answer — ``origin_kind == "tree"`` rows
are fixture evidence, never a hosted/public leg (``live_verification=
false``; the real legs are later release rows').
"""

from __future__ import annotations

import json
import re
import shutil
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "ops" / "src"))
sys.path.insert(0, str(REPO / "tests" / "ops"))

from test_release_verify import (  # noqa: E402
    T0,
    _ApiFixture,
    _build_candidate,
    _ctx,
    _quality_report,
)

from ops import release_conf as rc  # noqa: E402
from ops import release_pipeline as rp  # noqa: E402
from ops import release_reversal as rr  # noqa: E402
from ops import release_verify as rv  # noqa: E402
from ops import scheduled as S  # noqa: E402

_NOW = T0


def _seed_entity_deny(
    tmp_path: Path,
    work_dir: Path,
    store: rp.LocalDirStore,
    *,
    gen_n: int = 1,
    write_served_conf: bool = True,
) -> bytes:
    """Seed a real entity-level withdrawal and (optionally) write the
    re-derived barrier into the served generation — the exact bytes
    ``apply_withdrawals`` emits, including the ``staged/conf/tombstone/``
    bodies the deny lines name."""
    relroot = work_dir.parent / "relroot"
    (relroot / "registry" / "withdrawals.json").write_text(
        json.dumps(
            {
                "schema": "sig.withdrawal-registry/1",
                "entries": [
                    {
                        "target_kind": "entity",
                        "target_id": "ent-1",
                        "disposition": "withdraw",
                        "reason_category": "safety_withdrawal",
                        "authority": "ord-1",
                        "decided_at": T0.isoformat(),
                        "seq": 1,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    # the barrier derives against the generation's own serving pub (the
    # same ``active_pub`` check_v10 will use)
    served_pub = str(
        json.loads(store.read(f"registry/conf/{gen_n}/latest.json")).get("publication_id") or ""
    )
    work = tmp_path / "v10-view"
    work.mkdir()
    conf = rr.derive_withdrawal_barrier(store, work, active_pub=served_pub)
    if write_served_conf:
        (relroot / "registry" / "conf" / str(gen_n) / "withdrawn.conf").write_bytes(conf)
    for p in (work / "registry-view" / "staged" / "conf" / "tombstone").rglob("*"):
        if p.is_file():
            dst = relroot / "staged" / "conf" / "tombstone" / p.name
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(p.read_bytes())
    return conf


def _record_json(work_dir: Path, pub: str, eid: str = "ent-1") -> Path:
    return work_dir / "r" / pub / "c" / "sig_graph" / "entity" / "camera" / f"{eid}.json"


# --------------------------------------------------------------------------- #
# V6 — number truth (the J3 §5.4 figure contract)                              #
# --------------------------------------------------------------------------- #


def test_v6_fails_on_a_recomputed_value_mismatch(tmp_path: Path) -> None:
    work_dir, pub, store = _build_candidate(tmp_path)
    page = work_dir / "v" / pub / "index.html"
    page.write_text(page.read_text().replace('data-figure-value="2"', 'data-figure-value="7"'))
    row = rv.check_v6(_ctx(work_dir, pub, store))
    assert row["status"] == "fail"
    assert any("!= recomputed" in f for f in row["evidence"]["failures"])


def test_v6_fails_on_an_unmanifested_artifact(tmp_path: Path) -> None:
    work_dir, pub, store = _build_candidate(tmp_path)
    page = work_dir / "v" / pub / "index.html"
    page.write_text(page.read_text().replace("web/coverage.json", "web/made_up.json"))
    row = rv.check_v6(_ctx(work_dir, pub, store))
    assert row["status"] == "fail"
    assert any("not manifest-listed" in f for f in row["evidence"]["failures"])


def test_v6_fails_on_a_missing_artifact(tmp_path: Path) -> None:
    work_dir, pub, store = _build_candidate(tmp_path)
    (work_dir / "v" / pub / "artifact" / "web" / "coverage.json").unlink()
    row = rv.check_v6(_ctx(work_dir, pub, store))
    assert row["status"] == "fail"
    assert any("not in v/" in f for f in row["evidence"]["failures"])


def test_v6_fails_on_a_pointer_miss(tmp_path: Path) -> None:
    work_dir, pub, store = _build_candidate(tmp_path)
    page = work_dir / "s" / pub / "index.html"
    page.write_text(
        page.read_text().replace('data-pointer="/totals/sites"', 'data-pointer="/totals/nope"')
    )
    row = rv.check_v6(_ctx(work_dir, pub, store))
    assert row["status"] == "fail"
    assert any("misses" in f for f in row["evidence"]["failures"])


def test_v6_fails_on_a_stale_artifact_as_of(tmp_path: Path) -> None:
    work_dir, pub, store = _build_candidate(tmp_path)
    art = work_dir / "v" / pub / "artifact" / "web" / "coverage.json"
    doc = json.loads(art.read_text())
    doc["as_of_world"] = "2026-09-01T00:00:00Z"  # older than the release's as_of
    art.write_text(json.dumps(doc))
    row = rv.check_v6(_ctx(work_dir, pub, store))
    assert row["status"] == "fail"
    assert any("as-of" in f for f in row["evidence"]["failures"])


def _plant_denominator_figure(work_dir: Path, pub: str, *, pointer: str, value: str) -> None:
    """Give ``web/coverage.json`` a prose ``denominator`` + its numeric
    ``denominator_count`` twin (the ``sig/analytics-provenance/1`` surface-row
    shape) and point the index page's figure at ``pointer``."""
    art = work_dir / "v" / pub / "artifact" / "web" / "coverage.json"
    doc = json.loads(art.read_text())
    doc["denominator"] = "2836954 publishable tier-0 claims carrying the epistemic axes"
    doc["denominator_count"] = 2836954
    art.write_text(json.dumps(doc), encoding="utf-8")
    page = work_dir / "v" / pub / "index.html"
    page.write_text(
        page.read_text().replace(
            'data-pointer="/totals/sites" data-figure-value="2"',
            f'data-pointer="{pointer}" data-figure-value="{value}"',
        )
    )


def test_v6_passes_when_the_denominator_figure_points_at_the_numeric_twin(
    tmp_path: Path,
) -> None:
    """D-P37.65a-19 — the denominator-seam resolution: the artifact carries a
    bare-value ``denominator_count`` cell beside the prose ``denominator``,
    and the figure's pointer names the NUMBER, so the rendered value
    recomputes verbatim."""
    work_dir, pub, store = _build_candidate(tmp_path)
    _plant_denominator_figure(work_dir, pub, pointer="/denominator_count", value="2836954")
    row = rv.check_v6(_ctx(work_dir, pub, store))
    assert row["status"] == "pass", json.dumps(row["evidence"], indent=1)[:2000]


def test_v6_fails_when_a_figure_points_at_a_prose_cell(tmp_path: Path) -> None:
    """D-P37.65a-19 — the contract the seam pinned: a figure points at a bare
    value, never a sentence. A pointer naming the prose ``denominator`` cell
    whose leading numeral the page rendered keeps failing — the emit's job is
    to point at the numeric twin, and the check does not learn numeral
    extraction to cover a mis-pointed figure."""
    work_dir, pub, store = _build_candidate(tmp_path)
    _plant_denominator_figure(work_dir, pub, pointer="/denominator", value="2836954")
    row = rv.check_v6(_ctx(work_dir, pub, store))
    assert row["status"] == "fail"
    assert any("!= recomputed" in f for f in row["evidence"]["failures"])


# --------------------------------------------------------------------------- #
# V7 — API parity (release_publish_verify.api_parity_check owns the verdict)   #
# --------------------------------------------------------------------------- #


def test_v7_passes_over_the_fixture_api(tmp_path: Path) -> None:
    work_dir, pub, store = _build_candidate(tmp_path)
    row = rv.check_v7(_ctx(work_dir, pub, store))
    assert row["status"] == "pass", json.dumps(row["evidence"], indent=1)[:2000]


def test_v7_skips_without_an_api_fetcher(tmp_path: Path) -> None:
    work_dir, pub, store = _build_candidate(tmp_path)
    row = rv.check_v7(_ctx(work_dir, pub, store, api_fetcher=None))
    assert row["status"] == "skip"
    suite = rv.run_suite(_ctx(work_dir, pub, store, api_fetcher=None))
    assert suite["verdict"] == "blocked" and "V7" in suite["uncovered"]


def test_v7_fails_when_the_api_names_another_release(tmp_path: Path) -> None:
    work_dir, pub, store = _build_candidate(tmp_path)
    api = _ApiFixture(work_dir, pub, named_pub="p-" + "9" * 64)
    row = rv.check_v7(_ctx(work_dir, pub, store, api_fetcher=api))
    assert row["status"] == "fail"
    assert any("names release" in f for f in row["evidence"]["failures"])


def test_v7_fails_on_a_live_spine_route_missing_its_basis(tmp_path: Path) -> None:
    work_dir, pub, store = _build_candidate(tmp_path)
    api = _ApiFixture(work_dir, pub, terms_basis="release")
    row = rv.check_v7(_ctx(work_dir, pub, store, api_fetcher=api))
    assert row["status"] == "fail"
    assert any("live-spine" in f for f in row["evidence"]["failures"])


def _declare_slice_document(work_dir: Path, pub: str) -> None:
    """Declare one ``/v1/release/coverage`` document in the release's api
    slice. Since D-P37.65a-14 ``build_release`` emits ``r/<pub>/api/``
    itself (``exports.api_slice``) — the fixture's export carries no
    registry rows or dossiers, so the emitted ``sig.api-slice/1`` index is
    honest but empty. The document is appended to that emitted index
    rather than a hand-written slice replacing it."""
    api_dir = work_dir / "r" / pub / "api"
    index_path = api_dir / "index.json"
    assert index_path.is_file(), "build_release did not emit the api-slice index"
    index = json.loads(index_path.read_text())
    assert index["schema"] == "sig.api-slice/1" and index["publication_id"] == pub
    (api_dir / "coverage.json").write_text(json.dumps({"totals": {"sites": 2}}))
    index["documents"] = [
        *index.get("documents", []),
        {"route": "/v1/release/coverage", "path": f"r/{pub}/api/coverage.json"},
    ]
    index_path.write_text(json.dumps(index))


def test_v7_fails_on_a_served_slice_mismatch(tmp_path: Path) -> None:
    """A declared slice document the API answers with DIFFERENT bytes — the
    canonical-JSON compare catches it."""
    work_dir, pub, store = _build_candidate(tmp_path)
    _declare_slice_document(work_dir, pub)
    api = _ApiFixture(work_dir, pub, tampered=frozenset({"/v1/release/coverage"}))
    row = rv.check_v7(_ctx(work_dir, pub, store, api_fetcher=api))
    assert row["status"] == "fail"
    assert any("canonical" in f for f in row["evidence"]["failures"])


def test_v7_fails_when_the_api_slice_route_404s(tmp_path: Path) -> None:
    work_dir, pub, store = _build_candidate(tmp_path)
    _declare_slice_document(work_dir, pub)
    api = _ApiFixture(work_dir, pub, missing=frozenset({"/v1/release/coverage"}))
    row = rv.check_v7(_ctx(work_dir, pub, store, api_fetcher=api))
    assert row["status"] == "fail"
    assert any("HTTP 404" in f for f in row["evidence"]["failures"])


def _declare_released_document(
    work_dir: Path, pub: str, *, extra: dict[str, Any] | None = None
) -> None:
    """Declare one slice document that embeds the build-time ``release``
    block, as every real ``r/<pub>/api/`` document does (D-P37.65a-27)."""
    _declare_slice_document(work_dir, pub)
    doc = {
        "totals": {"sites": 2},
        "release": {
            "publication_id": pub,
            "label": "sig-2026-01-01.1",
            "as_of_world": "2026-01-01T09:37:44Z",
        },
        **(extra or {}),
    }
    (work_dir / "r" / pub / "api" / "coverage.json").write_text(json.dumps(doc))


def test_v7_passes_through_the_declared_api_envelope(tmp_path: Path) -> None:
    """D-P37.65a-27: sig-api adds ``basis`` and re-stamps ``release`` at date
    grain; with only that envelope removed the served bytes equal the file."""
    work_dir, pub, store = _build_candidate(tmp_path)
    _declare_released_document(work_dir, pub)
    api = _ApiFixture(work_dir, pub, envelope=True)
    row = rv.check_v7(_ctx(work_dir, pub, store, api_fetcher=api))
    # The hand-declared fixture document is not pinned by the integrity
    # manifest, so leg 1 (api_parity_check) refuses it, as in the other
    # declared-document tests; the served leg is what this test judges.
    served_failures = [
        f for f in row["evidence"]["failures"] if not f.startswith("api_parity_check")
    ]
    assert served_failures == [], served_failures
    assert row["evidence"]["slice_docs_compared"] == 1


def test_v7_envelope_never_hides_a_changed_value(tmp_path: Path) -> None:
    work_dir, pub, store = _build_candidate(tmp_path)
    _declare_released_document(work_dir, pub)
    api = _ApiFixture(work_dir, pub, envelope=True, tampered=frozenset({"/v1/release/coverage"}))
    row = rv.check_v7(_ctx(work_dir, pub, store, api_fetcher=api))
    assert row["status"] == "fail"
    assert any("declared envelope removed" in f for f in row["evidence"]["failures"])
    assert row["evidence"]["failures_total"] == len(row["evidence"]["failures"])


@pytest.mark.parametrize(
    ("over", "needle"),
    [
        ({"label": "sig-2026-01-01.2"}, "served label"),
        ({"as_of_world": "2026-01-02"}, "as_of_world"),
        ({"as_of_world": "2026-01-01T09:37:45Z"}, "as_of_world"),
        ({"publication_id": "p-" + "9" * 64}, "served release block names"),
        ({"build": "x"}, "undeclared keys"),
    ],
)
def test_v7_fails_on_a_release_stamp_that_disagrees(
    tmp_path: Path, over: dict[str, Any], needle: str
) -> None:
    work_dir, pub, store = _build_candidate(tmp_path)
    _declare_released_document(work_dir, pub)
    api = _ApiFixture(work_dir, pub, envelope=True, release_over=over)
    row = rv.check_v7(_ctx(work_dir, pub, store, api_fetcher=api))
    assert row["status"] == "fail"
    assert any(needle in f for f in row["evidence"]["failures"]), row["evidence"]["failures"]


def test_v7_keeps_a_basis_the_file_itself_carries(tmp_path: Path) -> None:
    """``basis`` is removed only as the API's addition; a document whose own
    bytes carry a ``basis`` key is compared on it."""
    work_dir, pub, store = _build_candidate(tmp_path)
    _declare_released_document(work_dir, pub, extra={"basis": {"kind": "file"}})
    api = _ApiFixture(work_dir, pub, envelope=True)
    row = rv.check_v7(_ctx(work_dir, pub, store, api_fetcher=api))
    assert row["status"] == "fail"
    assert any("canonical compare" in f for f in row["evidence"]["failures"])


def test_v7_unenvelope_is_identity_without_an_envelope() -> None:
    doc = {"a": 1, "release": {"publication_id": "p-1", "label": "l"}}
    s, w, err = rv._v7_unenvelope(doc, doc, "p-1")
    assert err is None and s == w == {"a": 1}
    s, w, err = rv._v7_unenvelope([1], [1], "p-1")
    assert err is None and s == w == [1]


# --------------------------------------------------------------------------- #
# V8 — attribution sanity                                                     #
# --------------------------------------------------------------------------- #


def test_v8_fails_on_an_empty_required_attribution(tmp_path: Path) -> None:
    work_dir, pub, store = _build_candidate(tmp_path)
    idx = work_dir / "r" / pub / "c" / "sig_graph" / "records.index.jsonl"
    idx.write_text(
        idx.read_text()
        + json.dumps(
            {
                "record_key": "sig_graph:camera:ent-1",
                "_rights": {
                    "source_id": "src_a",
                    "attribution_required": True,
                    "attribution": "   ",
                },
            }
        )
        + "\n"
    )
    row = rv.check_v8(_ctx(work_dir, pub, store))
    assert row["status"] == "fail"
    assert any("attribution" in f for f in row["evidence"]["failures"])


def test_v8_fails_on_a_record_source_without_attribution(tmp_path: Path) -> None:
    work_dir, pub, store = _build_candidate(tmp_path)
    rec = _record_json(work_dir, pub)
    doc = json.loads(rec.read_bytes())
    doc["source_refs"] = [{"source_id": "src_a", "attribution": ""}]
    rec.write_text(json.dumps(doc))
    row = rv.check_v8(_ctx(work_dir, pub, store))
    assert row["status"] == "fail"
    assert any("carries no attribution" in f for f in row["evidence"]["failures"])


def test_v8_fails_on_a_licence_less_compartment(tmp_path: Path) -> None:
    work_dir, pub, store = _build_candidate(tmp_path)
    ctx = _ctx(work_dir, pub, store)
    ctx.fetcher.overrides["/LICENCES.json"] = json.dumps(
        {"schema": "sig.licences-index/1", "compartments": [{"compartment": "sig_graph"}]}
    ).encode()
    row = rv.check_v8(ctx)
    assert row["status"] == "fail"
    assert any("no licence" in f for f in row["evidence"]["failures"])


def test_v8_fails_when_a_map_page_carries_no_attribution(tmp_path: Path) -> None:
    work_dir, pub, store = _build_candidate(tmp_path)
    for ns in ("v", "s"):
        page = work_dir / ns / pub / "map" / "index.html"
        page.write_text(
            page.read_text().replace(
                '<p class="map-attribution">Map data © Ohio DOT and contributors</p>', ""
            )
        )
    row = rv.check_v8(_ctx(work_dir, pub, store))
    assert row["status"] == "fail"
    assert any("no attribution element" in f for f in row["evidence"]["failures"])
    assert any("omits 'Ohio DOT'" in f for f in row["evidence"]["failures"])


def test_v8_map_leg_ignores_a_place_whose_name_starts_with_map(tmp_path: Path) -> None:
    work_dir, pub, store = _build_candidate(tmp_path)
    before = rv.check_v8(_ctx(work_dir, pub, store))["evidence"]["map_pages"]
    page = work_dir / "v" / pub / "dossier" / "usa" / "mn" / "maplewood-city" / "index.html"
    page.parent.mkdir(parents=True)
    page.write_text("<!doctype html><title>Maplewood</title><p>No map here.</p>")
    row = rv.check_v8(_ctx(work_dir, pub, store))
    assert before > 0
    assert row["evidence"]["map_pages"] == before
    assert not any("maplewood" in f for f in row["evidence"]["failures"])


def test_v6_admits_the_accented_dossier_slugs_figures_ts_admits() -> None:
    slug = "usa/ca/la-ca\u00f1ada-flintridge-city-0639003"
    assert rv._manifest_listed(f"web/dossiers/{slug}.json", set())
    assert rv._manifest_listed(f"web/dossier_sources/{slug}.json", set())
    # still a pattern, not a wildcard
    assert not rv._manifest_listed("web/dossiers/index.json", set())
    assert not rv._manifest_listed("web/dossiers/usa/../secrets.json", set())
    assert not rv._manifest_listed("web/dossiers/usa/a_b.json", set())


def test_v8_fails_on_a_source_rendered_as_a_bare_id(tmp_path: Path) -> None:
    work_dir, pub, store = _build_candidate(tmp_path)
    # the rendered registry (sig.source-row/1) — D-P37.65a-14 retargeted the
    # leg off artifact/web/sources.json, which is the licence table
    src = work_dir / "v" / pub / "artifact" / "transparency" / "sources.json"
    doc = json.loads(src.read_text())
    assert doc["sources"][0]["source_id"] == "src_a"
    doc["sources"][0]["name"] = "src_a"  # the source's own id — never a render
    src.write_text(json.dumps(doc))
    row = rv.check_v8(_ctx(work_dir, pub, store))
    assert row["status"] == "fail"
    assert any("bare id" in f for f in row["evidence"]["failures"])


def test_v8_fails_on_a_handle_shaped_source_render(tmp_path: Path) -> None:
    work_dir, pub, store = _build_candidate(tmp_path)
    for ns in ("v", "s"):
        src = work_dir / ns / pub / "artifact" / "transparency" / "sources.json"
        doc = json.loads(src.read_text())
        doc["sources"][0]["name"] = "@OhioDOT"  # a personal/social handle
        src.write_text(json.dumps(doc))
    row = rv.check_v8(_ctx(work_dir, pub, store))
    assert row["status"] == "fail"
    assert any("handle-shaped" in f for f in row["evidence"]["failures"])


# --------------------------------------------------------------------------- #
# V9 — jurisdiction-coordinate sanity                                         #
# --------------------------------------------------------------------------- #


def _plant_point(work_dir: Path, pub: str, lat: float, lon: float, eid: str = "ent-1") -> Path:
    rec = _record_json(work_dir, pub, eid)
    doc = json.loads(rec.read_bytes())
    doc["location"] = {"kind": "point", "lat": lat, "lon": lon}
    rec.write_text(json.dumps(doc))
    return rec


def test_v9_fails_on_a_null_island_point(tmp_path: Path) -> None:
    work_dir, pub, store = _build_candidate(tmp_path)
    _plant_point(work_dir, pub, 0.0, 0.0)
    row = rv.check_v9(_ctx(work_dir, pub, store))
    assert row["status"] == "fail"
    assert any("null-island" in f for f in row["evidence"]["failures"])


def test_v9_fails_on_an_out_of_range_point(tmp_path: Path) -> None:
    work_dir, pub, store = _build_candidate(tmp_path)
    _plant_point(work_dir, pub, 95.0, -97.5)
    row = rv.check_v9(_ctx(work_dir, pub, store))
    assert row["status"] == "fail"
    assert any("out-of-range" in f for f in row["evidence"]["failures"])


def test_v9_catches_an_axis_swap(tmp_path: Path) -> None:
    """The mark43 regression class: the shipped pair is outside the claimed
    jurisdiction but the SWAPPED pair is inside it — only the injected
    boundary oracle sees that."""
    work_dir, pub, store = _build_candidate(tmp_path)
    _plant_point(work_dir, pub, 40.0, -97.5)
    # the oracle answers "inside" only for the swapped coordinate order
    covers = lambda _claim, lat, lon: (lat, lon) == (-97.5, 40.0)  # noqa: E731
    row = rv.check_v9(_ctx(work_dir, pub, store, covers=covers))
    assert row["status"] == "fail"
    assert any("axis swap" in f for f in row["evidence"]["failures"])


def test_v9_skips_when_points_exist_without_an_oracle(tmp_path: Path) -> None:
    work_dir, pub, store = _build_candidate(tmp_path)
    _plant_point(work_dir, pub, 35.5, -97.5)
    row = rv.check_v9(_ctx(work_dir, pub, store, covers=None))
    assert row["status"] == "skip"
    assert any("no covers oracle" in s for s in row["evidence"]["skipped_legs"])


def test_v9_fails_on_an_undisclosed_out_of_boundary_point(tmp_path: Path) -> None:
    """A point outside its claimed jurisdiction that still renders on the
    site without a disclosed-conflict marking fails — the withheld or
    disclosed renderings are the only permitted answers."""
    work_dir, pub, store = _build_candidate(tmp_path)
    _plant_point(work_dir, pub, 40.0, -97.5)
    covers = lambda _claim, _lat, _lon: False  # noqa: E731 — nothing is inside
    row = rv.check_v9(_ctx(work_dir, pub, store, covers=covers))
    assert row["status"] == "fail"
    assert any("disclosed-conflict" in f for f in row["evidence"]["failures"])


def test_v9_fails_when_a_dossier_rollup_lies(tmp_path: Path) -> None:
    work_dir, pub, store = _build_candidate(tmp_path)
    d = work_dir / "v" / pub / "artifact" / "web" / "dossiers" / "unplaced.json"
    doc = json.loads(d.read_text())
    doc["rollup"]["records"] = 5  # recomputes to 2
    d.write_text(json.dumps(doc))
    row = rv.check_v9(_ctx(work_dir, pub, store))
    assert row["status"] == "fail"
    assert any("rollup.records" in f for f in row["evidence"]["failures"])


def test_v9_compares_published_rows_where_records_were_merged(tmp_path: Path) -> None:
    """A dossier counts member records; the tree publishes one row per camera.
    The named published rows must recount exactly, and the member counts may
    exceed the recount only by the records merged away."""
    work_dir, pub, store = _build_candidate(tmp_path)
    d = work_dir / "v" / pub / "artifact" / "web" / "dossiers" / "unplaced.json"
    base = json.loads(d.read_text())

    def failures(records: int, placed_here: int, published: int) -> list[str]:
        doc = json.loads(json.dumps(base))
        doc["rollup"].update(
            records=records,
            records_placed_only_here=placed_here,
            dossier_inflation_vs_lineage_roots={"published_rows": published, "measured": 1.0},
        )
        d.write_text(json.dumps(doc))
        return rv.check_v9(_ctx(work_dir, pub, store))["evidence"]["failures"]

    assert failures(3, 3, 2) == []  # three records, one merged, two cameras published
    assert any("published_rows 3 != recomputed 2" in f for f in failures(3, 3, 3))
    assert any("placed_only_here 4" in f for f in failures(3, 4, 2))
    assert any("placed_only_here 1" in f for f in failures(3, 1, 2))
    assert any("records 1 < published_rows 2" in f for f in failures(1, 2, 2))


def _strip_keyed_dossiers(work_dir: Path, pub: str) -> None:
    """Leave only the flat ``dossiers/index.json`` list — the shape an
    export that is not placement-bound ships (the eighth re-cut's tree)."""
    for ns in ("v", "s"):
        droot = work_dir / ns / pub / "artifact" / "web" / "dossiers"
        if droot.is_dir():
            shutil.rmtree(droot)
        droot.mkdir(parents=True)
        (droot / "index.json").write_text(json.dumps({"dossiers": []}), encoding="utf-8")


_ZERO_DOSSIER_SKIP = "0 keyed dossiers to check"


def test_v9_green_with_keyed_dossiers_records_no_dossier_skip(tmp_path: Path) -> None:
    """D-P37.65a-23: dossiers present → the recompute leg runs and the
    honest fixture stays green, with no skip recorded."""
    work_dir, pub, store = _build_candidate(tmp_path)
    row = rv.check_v9(_ctx(work_dir, pub, store))
    assert row["status"] == "pass", json.dumps(row["evidence"], indent=1)
    assert row["evidence"]["dossiers_checked"] > 0
    assert row["evidence"]["skipped_legs"] == []


def test_v9_skips_when_there_are_no_keyed_dossiers(tmp_path: Path) -> None:
    """D-P37.65a-23 (SIG-ENG-042): 0 keyed dossiers is not a vacuous pass —
    the dossier leg records an honest skip, and V9 folds to ``skip`` (any
    skip blocks, SIG-REL-007) when no other leg fails."""
    work_dir, pub, store = _build_candidate(tmp_path)
    _strip_keyed_dossiers(work_dir, pub)
    row = rv.check_v9(_ctx(work_dir, pub, store))
    assert row["status"] == "skip", json.dumps(row["evidence"], indent=1)
    assert row["evidence"]["dossiers_checked"] == 0
    assert row["evidence"]["failures"] == []
    skips = row["evidence"]["skipped_legs"]
    assert len(skips) == 1 and skips[0].startswith(_ZERO_DOSSIER_SKIP), skips
    assert "not placement-bound" in skips[0]


def test_v9_skips_on_zero_dossiers_even_with_a_covers_oracle(tmp_path: Path) -> None:
    """With the boundary oracle supplied and every point inside, the
    boundary legs pass — the empty dossier set alone makes V9 a skip."""
    work_dir, pub, store = _build_candidate(tmp_path)
    _plant_point(work_dir, pub, 35.5, -97.5)
    _strip_keyed_dossiers(work_dir, pub)
    covers = lambda _claim, lat, lon: (lat, lon) == (35.5, -97.5)  # noqa: E731
    row = rv.check_v9(_ctx(work_dir, pub, store, covers=covers))
    assert row["status"] == "skip", json.dumps(row["evidence"], indent=1)
    assert row["evidence"]["boundary_oracle"] == "injected"
    skips = row["evidence"]["skipped_legs"]
    assert len(skips) == 1 and skips[0].startswith(_ZERO_DOSSIER_SKIP), skips


def test_v9_still_fails_on_zero_dossiers_when_another_leg_fails(tmp_path: Path) -> None:
    """The skip never masks a failure: any fail → fail."""
    work_dir, pub, store = _build_candidate(tmp_path)
    _plant_point(work_dir, pub, 0.0, 0.0)
    _strip_keyed_dossiers(work_dir, pub)
    row = rv.check_v9(_ctx(work_dir, pub, store))
    assert row["status"] == "fail"
    assert any("null-island" in f for f in row["evidence"]["failures"])
    assert any(s.startswith(_ZERO_DOSSIER_SKIP) for s in row["evidence"]["skipped_legs"])


# --------------------------------------------------------------------------- #
# No leg passes on empty input (SIG-REL-007 / SIG-ENG-042) — V8 + V9           #
# --------------------------------------------------------------------------- #


def _skips(row: dict[str, Any]) -> list[str]:
    return list(row["evidence"]["skipped_legs"])


def _drop_record_jsons(work_dir: Path, pub: str) -> None:
    """Remove every published-record JSON (``r/<pub>/c/<comp>/entity/``)."""
    for ent in (work_dir / "r" / pub / "c").glob("*/entity"):
        shutil.rmtree(ent)


def _unlocate(work_dir: Path, pub: str, eid: str = "ent-1") -> None:
    rec = _record_json(work_dir, pub, eid)
    doc = json.loads(rec.read_bytes())
    doc["location"] = {"kind": "unreported"}
    rec.write_text(json.dumps(doc))


def test_v9_point_legs_evaluate_the_fixture_point(tmp_path: Path) -> None:
    """Present input → unchanged: the honest fixture ships one resolved
    point inside its jurisdiction and the default fixture oracle, so the
    point legs run on it and V9 passes with no skipped leg."""
    work_dir, pub, store = _build_candidate(tmp_path)
    row = rv.check_v9(_ctx(work_dir, pub, store))
    assert row["status"] == "pass", json.dumps(row["evidence"], indent=1)
    assert row["evidence"]["point_records"] == 1
    assert row["evidence"]["boundary_oracle"] == "injected"
    assert row["evidence"]["unparseable_json"] == {"count": 0, "examples": []}
    assert _skips(row) == []


def test_v9_skips_with_zero_point_records(tmp_path: Path) -> None:
    """Records but no point among them → the null-island/range/axis-swap/
    boundary legs checked nothing: a recorded skip, so V9 is ``skip``."""
    work_dir, pub, store = _build_candidate(tmp_path)
    _unlocate(work_dir, pub)
    row = rv.check_v9(_ctx(work_dir, pub, store))
    assert row["status"] == "skip", json.dumps(row["evidence"], indent=1)
    assert row["evidence"]["point_records"] == 0
    assert row["evidence"]["failures"] == []
    (skip,) = _skips(row)
    assert skip.startswith("0 point records to check"), skip
    assert "none of the 2 parseable record JSON(s)" in skip


def test_v9_skips_zero_points_even_without_an_oracle(tmp_path: Path) -> None:
    """0 points and no oracle → the 0-point skip, not the oracle skip
    (there is nothing for an oracle to judge)."""
    work_dir, pub, store = _build_candidate(tmp_path)
    _unlocate(work_dir, pub)
    row = rv.check_v9(_ctx(work_dir, pub, store, covers=None))
    assert row["status"] == "skip"
    (skip,) = _skips(row)
    assert skip.startswith("0 point records to check"), skip
    assert row["evidence"]["boundary_oracle"] == "unused"


def test_v9_skips_with_no_record_jsons(tmp_path: Path) -> None:
    """No record JSON at all → the 0-point skip names that, beside the
    0-dossier skip once the dossiers are gone too."""
    work_dir, pub, store = _build_candidate(tmp_path)
    _drop_record_jsons(work_dir, pub)
    _strip_keyed_dossiers(work_dir, pub)
    row = rv.check_v9(_ctx(work_dir, pub, store))
    assert row["status"] == "skip", json.dumps(row["evidence"], indent=1)
    assert row["evidence"]["record_jsons"] == 0
    skips = _skips(row)
    assert len(skips) == 2, skips
    assert skips[0].startswith("0 point records to check")
    assert "no parseable record JSON" in skips[0]
    assert skips[1].startswith(_ZERO_DOSSIER_SKIP)


def test_v9_fails_on_an_unparseable_record_json(tmp_path: Path) -> None:
    """A published record that is not valid JSON is a defect: V9 fails and
    names it (it was stepped over silently before)."""
    work_dir, pub, store = _build_candidate(tmp_path)
    bad = _record_json(work_dir, pub, "ent-2")
    bad.write_text("{not json", encoding="utf-8")
    row = rv.check_v9(_ctx(work_dir, pub, store))
    assert row["status"] == "fail"
    rel = bad.relative_to(work_dir).as_posix()
    assert row["evidence"]["unparseable_json"] == {"count": 1, "examples": [rel]}
    first = row["evidence"]["failures"][0]
    assert first.startswith("1 published record/dossier JSON file(s) do not parse"), first
    assert rel in first


def test_v9_fails_on_an_unparseable_or_non_object_dossier(tmp_path: Path) -> None:
    work_dir, pub, store = _build_candidate(tmp_path)
    v_dossier = work_dir / "v" / pub / "artifact" / "web" / "dossiers" / "unplaced.json"
    s_dossier = work_dir / "s" / pub / "artifact" / "web" / "dossiers" / "unplaced.json"
    v_dossier.write_text("", encoding="utf-8")  # truncated
    s_dossier.write_text("[]", encoding="utf-8")  # valid JSON, not an object
    row = rv.check_v9(_ctx(work_dir, pub, store))
    assert row["status"] == "fail"
    unparseable = row["evidence"]["unparseable_json"]
    assert unparseable["count"] == 2
    assert set(unparseable["examples"]) == {
        v_dossier.relative_to(work_dir).as_posix(),
        s_dossier.relative_to(work_dir).as_posix(),
    }
    # neither file is counted as a checked dossier → the 0-dossier skip is
    # recorded too, but the failure decides the status
    assert row["evidence"]["dossiers_checked"] == 0
    assert any(s.startswith(_ZERO_DOSSIER_SKIP) for s in _skips(row))


def test_v9_unparseable_failure_caps_its_examples(tmp_path: Path) -> None:
    work_dir, pub, store = _build_candidate(tmp_path)
    for i in range(12):
        _record_json(work_dir, pub, f"bad-{i:02d}").write_text("<html>", encoding="utf-8")
    row = rv.check_v9(_ctx(work_dir, pub, store))
    assert row["status"] == "fail"
    unparseable = row["evidence"]["unparseable_json"]
    assert unparseable["count"] == 12
    assert len(unparseable["examples"]) == rv._V9_UNPARSEABLE_EXAMPLES == 10
    first = row["evidence"]["failures"][0]
    assert first.startswith("12 published record/dossier JSON file(s)") and "(+2 more)" in first


def test_v8_honest_fixture_passes_with_no_skipped_legs(tmp_path: Path) -> None:
    """Present inputs → unchanged: records, map pages, holders and source
    rows are all there, so no leg records a skip."""
    work_dir, pub, store = _build_candidate(tmp_path)
    row = rv.check_v8(_ctx(work_dir, pub, store))
    assert row["status"] == "pass", json.dumps(row["evidence"], indent=1)
    ev = row["evidence"]
    assert ev["records_scanned"] == 2 and ev["map_pages"] == 2
    assert ev["upstream_holders"] == ["Ohio DOT"]
    assert ev["source_tables"] == 4 and ev["source_rows"] > 0
    assert _skips(row) == []


def test_v8_skips_leg_1_with_zero_records(tmp_path: Path) -> None:
    work_dir, pub, store = _build_candidate(tmp_path)
    _drop_record_jsons(work_dir, pub)
    row = rv.check_v8(_ctx(work_dir, pub, store))
    assert row["status"] == "skip", json.dumps(row["evidence"], indent=1)
    assert row["evidence"]["records_scanned"] == 0
    assert row["evidence"]["failures"] == []
    (skip,) = _skips(row)
    assert skip.startswith("0 records to check"), skip


def test_v8_skips_leg_3_with_zero_map_pages(tmp_path: Path) -> None:
    work_dir, pub, store = _build_candidate(tmp_path)
    for ns in ("v", "s"):
        (work_dir / ns / pub / "map" / "index.html").unlink()
    row = rv.check_v8(_ctx(work_dir, pub, store))
    assert row["status"] == "skip", json.dumps(row["evidence"], indent=1)
    assert row["evidence"]["map_pages"] == 0
    (skip,) = _skips(row)
    assert skip.startswith("0 map pages to check"), skip


def test_v8_skips_leg_3_when_the_style_declares_no_holder(tmp_path: Path) -> None:
    """Map pages present but the style names no attributed source → the
    holder-naming leg compared nothing: a skip, distinct from 0 pages."""
    work_dir, pub, store = _build_candidate(tmp_path)
    for ns in ("v", "s"):
        style = work_dir / ns / pub / "map" / "style.json"
        doc = json.loads(style.read_text())
        for source in doc["sources"].values():
            source.pop("attribution", None)
        style.write_text(json.dumps(doc))
    row = rv.check_v8(_ctx(work_dir, pub, store))
    assert row["status"] == "skip", json.dumps(row["evidence"], indent=1)
    assert row["evidence"]["upstream_holders"] == []
    (skip,) = _skips(row)
    assert skip.startswith("0 upstream holders found for 2 map page(s)"), skip
    assert "2 map/style*.json file(s) declare no attributed source" in skip


def test_v8_skips_leg_3_with_no_holder_input_at_all(tmp_path: Path) -> None:
    work_dir, pub, store = _build_candidate(tmp_path)
    for ns in ("v", "s"):
        (work_dir / ns / pub / "map" / "style.json").unlink()
    row = rv.check_v8(_ctx(work_dir, pub, store))
    assert row["status"] == "skip", json.dumps(row["evidence"], indent=1)
    (skip,) = _skips(row)
    assert skip.startswith("0 upstream holders found"), skip
    assert "no map/style*.json and no artifact/web/sources.json map_contributor row" in skip


def test_v8_leg_3_still_fails_a_page_without_an_attribution_element(tmp_path: Path) -> None:
    """The 0-holder skip never masks the per-page element check."""
    work_dir, pub, store = _build_candidate(tmp_path)
    for ns in ("v", "s"):
        (work_dir / ns / pub / "map" / "style.json").unlink()
        page = work_dir / ns / pub / "map" / "index.html"
        page.write_text(
            page.read_text().replace(
                '<p class="map-attribution">Map data © Ohio DOT and contributors</p>', ""
            )
        )
    row = rv.check_v8(_ctx(work_dir, pub, store))
    assert row["status"] == "fail"
    assert any("no attribution element" in f for f in row["evidence"]["failures"])
    assert any(s.startswith("0 upstream holders found") for s in _skips(row))


def test_v8_skips_leg_4_with_no_source_table(tmp_path: Path) -> None:
    work_dir, pub, store = _build_candidate(tmp_path)
    for ns in ("v", "s"):
        for rel in ("artifact/transparency/sources.json", "artifact/web/sources.json"):
            (work_dir / ns / pub / rel).unlink()
    row = rv.check_v8(_ctx(work_dir, pub, store))
    assert row["status"] == "skip", json.dumps(row["evidence"], indent=1)
    assert row["evidence"]["source_tables"] == 0
    (skip,) = _skips(row)
    assert skip.startswith("no source table"), skip


def test_v8_skips_leg_4_with_empty_source_tables(tmp_path: Path) -> None:
    work_dir, pub, store = _build_candidate(tmp_path)
    for ns in ("v", "s"):
        for rel in ("artifact/transparency/sources.json", "artifact/web/sources.json"):
            (work_dir / ns / pub / rel).write_text(json.dumps({"sources": []}))
    row = rv.check_v8(_ctx(work_dir, pub, store))
    assert row["status"] == "skip", json.dumps(row["evidence"], indent=1)
    assert row["evidence"]["source_rows"] == 0
    (skip,) = _skips(row)
    assert skip.startswith("0 source rows to check in 4 source table(s)"), skip


def test_v8_empty_leg_skip_never_masks_a_failure(tmp_path: Path) -> None:
    work_dir, pub, store = _build_candidate(tmp_path)
    for ns in ("v", "s"):
        for rel in ("artifact/transparency/sources.json", "artifact/web/sources.json"):
            (work_dir / ns / pub / rel).unlink()
    rec = _record_json(work_dir, pub)
    doc = json.loads(rec.read_bytes())
    doc["source_refs"] = [{"source_id": "src_a", "attribution": ""}]
    rec.write_text(json.dumps(doc))
    row = rv.check_v8(_ctx(work_dir, pub, store))
    assert row["status"] == "fail"
    assert any("carries no attribution" in f for f in row["evidence"]["failures"])
    assert any(s.startswith("no source table") for s in _skips(row))


# --------------------------------------------------------------------------- #
# V9 — the out-of-boundary disclosure leg reads the real record surfaces      #
# --------------------------------------------------------------------------- #
#
# A point record is a site record (T0): its served page is the released
# record page its own ``href`` names (``r/<pub>/c/<comp>/entity/<type>/<id>/``,
# emitted beside the JSON). The ``v/<pub>/entity/<type>/<id>/`` file is the
# convenience stub — a pointer that renders neither the point nor any
# disclosure — and point records have no ``entity/<url_type>/<slug>--<hash>/``
# page (sites are never an entity-page kind). The pre-fix leg read the stub
# and counted a missing stub as "withheld".

_OUTSIDE = (40.0, -97.5)  # (lat, lon) — outside every claim under _nothing_inside
_nothing_inside = lambda _claim, _lat, _lon: False  # noqa: E731


def _render_record(
    work_dir: Path, pub: str, *, check: str | None, eid: str = "ent-1"
) -> tuple[Path, Path]:
    """Re-emit ``eid``'s record JSON + record page through the exporter's own
    projection (``record_from_site_row``) and renderer (``record_page``) with
    an outside-boundary point and, when ``check`` is given, the placement@1
    verdict — so V9 reads exactly what a placement-bound build serves. No
    ``jurisdiction_key``: the record stays ``unplaced`` (the R6 shape), so
    the fixture's dossier rollup is unchanged."""
    from exports.published_record import record_from_site_row
    from exports.release_pages import record_page
    from test_release_verify import _site_row

    lat, lon = _OUTSIDE
    row = _site_row(int(eid.rsplit("-", 1)[1]))
    row["geometry"] = {"type": "Point", "coordinates": [lon, lat]}
    row["point_status"] = "resolved"
    row["site_id"] = f"site-{eid}"  # the dedup block → the page's quality basis
    if check is not None:
        row["placement_check"] = check
    record = record_from_site_row(row, compartment="sig_graph", license_id="CC-BY-4.0").bind(pub)
    rec = _record_json(work_dir, pub, eid)
    page = rec.with_suffix("") / "index.html"
    rec.write_bytes(record.json_bytes())
    page.write_bytes(record_page(record, latest_stub=f"/entity/camera/{eid}/"))
    return rec, page


def _disclosure_failures(row: dict[str, Any]) -> list[str]:
    return [f for f in row["evidence"]["failures"] if "out-of-boundary point record(s)" in f]


def test_v9_record_page_is_the_records_own_href(tmp_path: Path) -> None:
    """The page resolves from the record's ``href`` to the file beside its
    JSON; a record with no ``href`` resolves there too; an ``href`` that
    escapes ``/r/<pub>/`` or names another page is unmappable, with a reason."""
    work_dir, pub, _store = _build_candidate(tmp_path)
    rec = _record_json(work_dir, pub)
    doc = json.loads(rec.read_bytes())
    sibling = rec.with_suffix("") / "index.html"
    assert sibling.is_file()  # the exporter emits the page beside the JSON
    assert doc["href"] == f"/r/{pub}/c/sig_graph/entity/camera/ent-1/"
    assert rv._v9_record_page(rec, doc, work_dir, pub) == (sibling, None)
    assert rv._v9_record_page(rec, {}, work_dir, pub) == (sibling, None)
    for bad in (
        f"/r/{pub}/c/sig_graph/entity/camera/ent-1/../../../../../../v/{pub}/entity/camera/ent-1/",
        "/entity/camera/ent-1/",
        "https://example.org/r/x/",
        42,
    ):
        page, why = rv._v9_record_page(rec, {"href": bad}, work_dir, pub)
        assert page is None and why and "names no record page under /r/<pub>/" in why, bad
    page, why = rv._v9_record_page(
        rec, {"href": f"/r/{pub}/c/sig_graph/entity/camera/ent-2/"}, work_dir, pub
    )
    assert page is None and why and "other than the one beside its JSON" in why


def test_v9_outside_checks_are_placement_vocabulary() -> None:
    from exports.placement import PLACEMENT_CHECKS

    assert rv._V9_OUTSIDE_CHECKS <= set(PLACEMENT_CHECKS)


@pytest.mark.parametrize("check", ["outside_all_boundaries", "outside_declared"])
def test_v9_passes_a_point_disclosed_on_record_and_page(tmp_path: Path, check: str) -> None:
    """Flagged in the record JSON and rendered as a conflict on its record
    page (the real exporter renderer) → the disclosure leg passes."""
    work_dir, pub, store = _build_candidate(tmp_path)
    _render_record(work_dir, pub, check=check)
    row = rv.check_v9(_ctx(work_dir, pub, store, covers=_nothing_inside))
    disclosure = row["evidence"]["out_of_boundary_disclosure"]
    assert disclosure == {
        "out_of_boundary": 1,
        "record_flagged": 1,
        "page_disclosed": 1,
        "page_absent": 0,
        "undisclosed": 0,
    }, json.dumps(row["evidence"], indent=1)
    assert _disclosure_failures(row) == []
    if check == "outside_all_boundaries":
        # the R6 shape leaves the fixture's unplaced rollup intact → green
        assert row["status"] == "pass", json.dumps(row["evidence"], indent=1)
        assert _skips(row) == []


def test_v9_fails_a_flagged_point_whose_record_page_shows_no_disclosure(tmp_path: Path) -> None:
    """The real-scheme page is found and served without the disclosure →
    fail naming the page. A disclosure planted on the convenience stub (the
    page the pre-fix leg read) does not count: the stub renders no point."""
    work_dir, pub, store = _build_candidate(tmp_path)
    rec, page = _render_record(work_dir, pub, check="outside_all_boundaries")
    page.write_text(
        page.read_text(encoding="utf-8").replace("Location check: outside_all_boundaries", ""),
        encoding="utf-8",
    )
    stub = work_dir / "v" / pub / "entity" / "camera" / "ent-1" / "index.html"
    assert stub.is_file()
    stub.write_text(
        stub.read_text(encoding="utf-8").replace(
            "</body>", "<p>Disclosed conflict: located outside the claim.</p></body>"
        ),
        encoding="utf-8",
    )
    row = rv.check_v9(_ctx(work_dir, pub, store, covers=_nothing_inside))
    assert row["status"] == "fail"
    (fail,) = _disclosure_failures(row)
    assert fail.startswith("1 out-of-boundary point record(s) served without a disclosed-conflict")
    assert f"its record page {page.relative_to(work_dir).as_posix()} renders no" in fail
    assert "record JSON carries no" not in fail  # the record itself is flagged
    assert row["evidence"]["out_of_boundary_disclosure"]["record_flagged"] == 1
    assert row["evidence"]["out_of_boundary_disclosure"]["page_disclosed"] == 0


def test_v9_fails_a_point_the_record_json_does_not_flag(tmp_path: Path) -> None:
    """The JSON serves the point whatever the page shows: an unflagged
    record fails the record-file leg (DR-C3-05 / SIG-JUR-003) even when its
    page renders the conflict sentence."""
    work_dir, pub, store = _build_candidate(tmp_path)
    rec, _page = _render_record(work_dir, pub, check="outside_declared")
    doc = json.loads(rec.read_bytes())
    doc["jurisdiction"].pop("check")
    rec.write_text(json.dumps(doc), encoding="utf-8")
    row = rv.check_v9(_ctx(work_dir, pub, store, covers=_nothing_inside))
    assert row["status"] == "fail"
    (fail,) = _disclosure_failures(row)
    assert "the record JSON carries no outside-boundary jurisdiction.check (got 'none'" in fail
    assert row["evidence"]["out_of_boundary_disclosure"]["record_flagged"] == 0


def test_v9_absent_record_page_is_a_skip_never_withheld(tmp_path: Path) -> None:
    """A truly absent record page withholds nothing — the JSON still serves
    the point. With the record flagged, the page leg records a skip naming
    the record (V9 → ``skip``, which blocks); with the record unflagged, the
    record-file leg fails as well."""
    work_dir, pub, store = _build_candidate(tmp_path)
    rec, page = _render_record(work_dir, pub, check="outside_all_boundaries")
    page.unlink()
    row = rv.check_v9(_ctx(work_dir, pub, store, covers=_nothing_inside))
    assert row["status"] == "skip", json.dumps(row["evidence"], indent=1)
    assert _disclosure_failures(row) == []
    (skip,) = _skips(row)
    assert skip.startswith("1 out-of-boundary point record(s) have no record page in the tree")
    assert page.relative_to(work_dir).as_posix() in skip and "not withheld" in skip
    assert row["evidence"]["out_of_boundary_disclosure"]["page_absent"] == 1

    doc = json.loads(rec.read_bytes())
    doc["jurisdiction"].pop("check")
    rec.write_text(json.dumps(doc), encoding="utf-8")
    row = rv.check_v9(_ctx(work_dir, pub, store, covers=_nothing_inside))
    assert row["status"] == "fail"
    (fail,) = _disclosure_failures(row)
    assert "record JSON carries no outside-boundary jurisdiction.check" in fail
    assert any("have no record page" in s for s in _skips(row))


def test_v9_fails_a_point_whose_record_page_cannot_be_mapped(tmp_path: Path) -> None:
    work_dir, pub, store = _build_candidate(tmp_path)
    rec, _page = _render_record(work_dir, pub, check="outside_all_boundaries")
    doc = json.loads(rec.read_bytes())
    doc["href"] = "/entity/camera/ent-1/"  # the convenience stub, not the record
    rec.write_text(json.dumps(doc), encoding="utf-8")
    row = rv.check_v9(_ctx(work_dir, pub, store, covers=_nothing_inside))
    assert row["status"] == "fail"
    (fail,) = _disclosure_failures(row)
    assert "its record page cannot be resolved" in fail


def test_v9_undisclosed_failure_caps_its_examples(tmp_path: Path) -> None:
    work_dir, pub, store = _build_candidate(tmp_path)
    template = json.loads(_record_json(work_dir, pub).read_bytes())
    for i in range(12):
        doc = dict(template, entity_id=f"oob-{i:02d}")
        doc["location"] = {"kind": "point", "lat": _OUTSIDE[0], "lon": _OUTSIDE[1]}
        doc.pop("href")  # → the page beside the JSON, which is absent here
        _record_json(work_dir, pub, f"oob-{i:02d}").write_text(json.dumps(doc), encoding="utf-8")
    row = rv.check_v9(_ctx(work_dir, pub, store, covers=_nothing_inside))
    assert row["status"] == "fail"
    (fail,) = _disclosure_failures(row)
    # the fixture's own point (ent-1) is outside under this oracle too
    assert fail.startswith("13 out-of-boundary point record(s)") and "(+3 more)" in fail
    assert row["evidence"]["out_of_boundary_disclosure"]["undisclosed"] == 13


# --------------------------------------------------------------------------- #
# V8 — published inputs that do not parse fail by name                         #
# --------------------------------------------------------------------------- #


def test_v8_fails_on_unparseable_row_stream_lines(tmp_path: Path) -> None:
    """Leg 1: a row-stream line that is not a JSON object is counted and
    named — it was stepped over silently before."""
    work_dir, pub, store = _build_candidate(tmp_path)
    idx = work_dir / "r" / pub / "c" / "sig_graph" / "records.index.jsonl"
    n_before = len(idx.read_text().splitlines())
    idx.write_text(idx.read_text() + "{not json\n" + "[1, 2]\n")
    row = rv.check_v8(_ctx(work_dir, pub, store))
    assert row["status"] == "fail"
    rel = idx.relative_to(work_dir).as_posix()
    want = [f"{rel}:{n_before + 1}", f"{rel}:{n_before + 2}"]
    assert row["evidence"]["unparseable_row_stream_lines"] == {"count": 2, "examples": want}
    (fail,) = [f for f in row["evidence"]["failures"] if "row-stream line(s)" in f]
    assert fail.startswith("2 row-stream line(s) under r/<pub>/ do not read or parse")
    assert all(w in fail for w in want)


def test_v8_row_stream_failure_caps_its_examples(tmp_path: Path) -> None:
    work_dir, pub, store = _build_candidate(tmp_path)
    idx = work_dir / "r" / pub / "c" / "sig_graph" / "records.index.jsonl"
    idx.write_text(idx.read_text() + "garbage\n" * 12)
    row = rv.check_v8(_ctx(work_dir, pub, store))
    assert row["status"] == "fail"
    bad = row["evidence"]["unparseable_row_stream_lines"]
    assert bad["count"] == 12 and len(bad["examples"]) == rv._V8_UNPARSEABLE_EXAMPLES == 10
    assert any(
        f.startswith("12 row-stream line(s)") and "(+2 more)" in f
        for f in row["evidence"]["failures"]
    )


def test_v8_honest_fixture_has_no_unparseable_row_stream_lines(tmp_path: Path) -> None:
    work_dir, pub, store = _build_candidate(tmp_path)
    row = rv.check_v8(_ctx(work_dir, pub, store))
    assert row["evidence"]["unparseable_row_stream_lines"] == {"count": 0, "examples": []}


@pytest.mark.parametrize("body", ["{", "[]"])
def test_v8_fails_naming_a_map_style_that_does_not_parse(tmp_path: Path, body: str) -> None:
    """Leg 3: a style that does not parse to an object fails by name (it
    was skipped silently, losing the holders it declares)."""
    work_dir, pub, store = _build_candidate(tmp_path)
    broken = work_dir / "v" / pub / "map" / "style-dark.json"
    broken.write_text(body, encoding="utf-8")
    row = rv.check_v8(_ctx(work_dir, pub, store))
    assert row["status"] == "fail"
    rel = broken.relative_to(work_dir).as_posix()
    assert f"{rel}: map style does not read or parse as a JSON object" in " ".join(
        row["evidence"]["failures"]
    )
    # the other styles still feed the holder set
    assert row["evidence"]["upstream_holders"] == ["Ohio DOT"]


@pytest.mark.parametrize("body", ['{"sources": [', '"a string"'])
def test_v8_fails_naming_a_source_table_that_does_not_parse(tmp_path: Path, body: str) -> None:
    """Leg 4: a source table that does not parse fails by name — it raised
    out of the check before (caught upstream as a generic, nameless fail)."""
    work_dir, pub, store = _build_candidate(tmp_path)
    broken = work_dir / "v" / pub / "artifact" / "transparency" / "sources.json"
    broken.write_text(body, encoding="utf-8")
    row = rv.check_v8(_ctx(work_dir, pub, store))
    assert row["status"] == "fail"
    rel = broken.relative_to(work_dir).as_posix()
    named = [f for f in row["evidence"]["failures"] if f.startswith(rel)]
    assert named == [f"{rel}: source table does not read or parse as a JSON object"]
    assert row["evidence"]["source_tables"] == 4  # counted, never crashed past


def test_v8_names_an_unparseable_fallback_licence_table_once(tmp_path: Path) -> None:
    """Leg 3's ``map_contributor`` fallback and leg 4 read the same
    ``artifact/web/sources.json``: an unparseable copy fails once, by name."""
    work_dir, pub, store = _build_candidate(tmp_path)
    for ns in ("v", "s"):
        (work_dir / ns / pub / "map" / "style.json").unlink()  # forces the fallback
    broken = work_dir / "v" / pub / "artifact" / "web" / "sources.json"
    broken.write_text("{", encoding="utf-8")
    row = rv.check_v8(_ctx(work_dir, pub, store))
    assert row["status"] == "fail"
    rel = broken.relative_to(work_dir).as_posix()
    assert [f for f in row["evidence"]["failures"] if f.startswith(rel)] == [
        f"{rel}: source table does not read or parse as a JSON object"
    ]


# --------------------------------------------------------------------------- #
# V10 — the withdrawal barrier                                                #
# --------------------------------------------------------------------------- #


def test_v10_green_over_a_seeded_deny(tmp_path: Path) -> None:
    work_dir, pub, store = _build_candidate(tmp_path)
    conf = _seed_entity_deny(tmp_path, work_dir, store)
    assert rv._parse_deny_map(conf)  # the header comment also says "location ="
    row = rv.check_v10(_ctx(work_dir, pub, store))
    assert row["status"] == "pass", json.dumps(row["evidence"], indent=1)[:3000]
    assert row["evidence"]["expected_aliases"] == row["evidence"]["served_aliases"] > 0
    assert row["evidence"]["probed"], "the deny aliases must actually be probed"


def test_v10_fails_when_the_served_generation_lacks_the_deny(tmp_path: Path) -> None:
    """The registry carries a disposition but conf gen 1's withdrawn.conf
    was never re-derived — every missing alias is a failure."""
    work_dir, pub, store = _build_candidate(tmp_path)
    _seed_entity_deny(tmp_path, work_dir, store, write_served_conf=False)
    row = rv.check_v10(_ctx(work_dir, pub, store))
    assert row["status"] == "fail"
    assert any("not denied by the served generation" in f for f in row["evidence"]["failures"])


def test_v10_fails_when_the_tombstone_body_is_wrong(tmp_path: Path) -> None:
    work_dir, pub, store = _build_candidate(tmp_path)
    conf = _seed_entity_deny(tmp_path, work_dir, store)
    # clobber one tombstone body — the 410 still answers, with the wrong body
    tomb = next((work_dir.parent / "relroot" / "staged" / "conf" / "tombstone").rglob("*"))
    tomb.write_bytes(b"<html>generic 410</html>")
    assert rv._parse_deny_map(conf)  # the header comment also says "location ="
    row = rv.check_v10(_ctx(work_dir, pub, store))
    assert row["status"] == "fail"
    assert any("own sig.tombstone/1 body" in f for f in row["evidence"]["failures"])


def test_v10_fails_when_the_conf_gen_header_lies(tmp_path: Path) -> None:
    work_dir, pub, store = _build_candidate(tmp_path)
    _seed_entity_deny(tmp_path, work_dir, store)
    ctx = _ctx(work_dir, pub, store)
    ctx.fetcher.conf_gen_header = "9"  # the origin claims a generation the registry never wrote
    row = rv.check_v10(ctx)
    assert row["status"] == "fail"
    assert any("X-SIG-Conf-Gen" in f for f in row["evidence"]["failures"])


def test_v10_p_mode_probes_new_since_last_release(tmp_path: Path) -> None:
    """P mode: every alias new since the prior generation plus a bounded
    sample of the rest — the new-deny lands in gen 2's conf."""
    work_dir, pub, store = _build_candidate(tmp_path, promoted=True)
    conf = _seed_entity_deny(tmp_path, work_dir, store, gen_n=2)
    ctx = _ctx(work_dir, pub, store, mode="P")
    row = rv.check_v10(ctx)
    assert row["status"] == "pass", json.dumps(row["evidence"], indent=1)[:3000]
    sample = row["evidence"].get("p_sample") or {}
    assert sample.get("new", 0) > 0 and sample.get("new") == len(row["evidence"]["probed"])
    assert rv._parse_deny_map(conf)  # the header comment also says "location ="


def test_v10_leaves_no_temp_view_behind(tmp_path: Path, monkeypatch: Any) -> None:
    """The view V10 derives over is removed when the check ends."""
    work_dir, pub, store = _build_candidate(tmp_path)
    _seed_entity_deny(tmp_path, work_dir, store)
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    monkeypatch.setattr("tempfile.tempdir", str(scratch))
    row = rv.check_v10(_ctx(work_dir, pub, store))
    assert row["evidence"]["expected_aliases"] > 0
    assert list(scratch.iterdir()) == []


def test_v10_barrier_derivation_lists_nothing_without_a_disposition(
    tmp_path: Path, monkeypatch: Any
) -> None:
    """No disposition, nothing to deny: the staged releases (over a million
    objects each) are neither listed nor mirrored."""
    _work_dir, pub, store = _build_candidate(tmp_path)
    listed: list[str] = []
    real = store.list
    monkeypatch.setattr(store, "list", lambda prefix: (listed.append(prefix), real(prefix))[1])
    work = tmp_path / "v10-empty"
    conf = rr.derive_withdrawal_barrier(store, work, active_pub=pub)
    assert rv._parse_deny_map(conf) == {}
    assert "staged/" not in listed
    staged = work / "registry-view" / "staged"
    assert {p.name for p in staged.iterdir()} <= {"conf"}


def test_v10_barrier_derivation_carries_names_and_metadata_only(tmp_path: Path) -> None:
    """D-P37.65a-12: the barrier's staged view is a NAMES-AND-METADATA
    materialisation — the names a disposition can match land (payloads as
    empty markers), only ``records.index.jsonl`` / ``page_index.json`` /
    ``catalog_entry.json`` carry real bytes, and the derived conf is
    byte-identical to an ``apply_withdrawals`` over a full-byte tree."""
    from exports.release import apply_withdrawals

    work_dir, pub, store = _build_candidate(tmp_path)
    _seed_entity_deny(tmp_path, work_dir, store, write_served_conf=False)
    work = tmp_path / "v10-view-bounded"
    conf = rr.derive_withdrawal_barrier(store, work, active_pub=pub)
    staged = work / "registry-view" / "staged"

    # an object naming no disposition target never lands
    assert "staged/v/" + pub + "/index.html" in set(store.list("staged/"))
    assert not (staged / "v" / pub / "index.html").exists()
    # one that names a target lands as a marker — its bytes were never mirrored
    marker = tmp_path / "marker"
    marker.mkdir()
    rr._staged_metadata_mirror(store, marker / "staged", frozenset({"ent-1"}))
    named = [
        p
        for p in (marker / "staged" / "r" / pub).rglob("*")
        if p.is_file() and "ent-1" in p.as_posix()
    ]
    assert named and all(p.stat().st_size == 0 for p in named)
    # … while the metadata kinds the deny derivation reads carry real bytes
    meta = staged / "r" / pub / "c" / "sig_graph" / "records.index.jsonl"
    assert meta.is_file() and meta.stat().st_size > 0
    for p in [
        *staged.rglob("page_index.json"),
        *staged.glob("releases/*/catalog_entry.json"),
    ]:
        assert p.stat().st_size > 0
    assert rv._parse_deny_map(conf)  # the header comment also says "location ="

    # byte-identical to the full-byte apply over a real tree copy
    ref_view = rr.registry_view(store, tmp_path / "v10-ref", link_staged=False)
    ref_staged = ref_view / "staged"
    shutil.rmtree(ref_staged)
    shutil.copytree(Path(store.root) / "staged", ref_staged)
    apply_withdrawals(ref_staged, rr.ReleaseRegistry(ref_view).withdrawals(), active_pub=pub)
    ref_conf = (ref_staged / "conf" / "withdrawn_routes.conf").read_bytes()
    assert conf == ref_conf
    # and the tombstone bodies the conf names derive identically
    for body in (staged / "conf" / "tombstone").rglob("*"):
        if body.is_file():
            assert (ref_staged / body.relative_to(staged)).read_bytes() == body.read_bytes()
            assert body.stat().st_size > 0


def test_v6_artifact_loads_are_bounded_and_deduped(tmp_path: Path, monkeypatch: Any) -> None:
    """D-P37.65a-12: figure evaluation streams the page walk — repeated
    ``data-artifact`` refs parse their artifact ONCE (LRU-bounded), and a
    ``.jsonl`` figure resolves its served ``.json`` rows-array twin whose
    ``/`` pointer is a derivation root, never a doc-equality failure."""
    work_dir, pub, store = _build_candidate(tmp_path)
    vroot = work_dir / "v" / pub
    page = (vroot / "index.html").read_text()
    # a .jsonl figure's served artifact is the rows-array twin
    (vroot / "artifact" / "transparency").mkdir(parents=True, exist_ok=True)
    (vroot / "artifact" / "transparency" / "freshness.json").write_text(
        json.dumps([{"source_id": "a"}, {"source_id": "b"}, {"source_id": "c"}])
    )
    page = page.replace(
        "</main>",
        '<figure data-figure-id="fresh" data-artifact="transparency/freshness.jsonl" '
        'data-pointer="/" data-figure-value="3">3</figure>'
        '<figure data-figure-id="rollup" data-artifact="web/coverage.json" '
        'data-pointer="/totals" data-figure-value="99">99</figure></main>',
    )
    (vroot / "index.html").write_text(page)
    for i in range(8):  # the same coverage figure on many pages
        d = vroot / f"extra-{i}"
        d.mkdir()
        (d / "index.html").write_text(page)

    loads: list[str] = []
    orig = rv._load_json
    monkeypatch.setattr(rv, "_load_json", lambda p: loads.append(Path(p).name) or orig(Path(p)))
    row = rv.check_v6(_ctx(work_dir, pub, store))
    assert row["status"] == "pass", json.dumps(row["evidence"], indent=1)[:3000]
    # one parse per (namespace, artifact) — not one per figure element
    assert loads.count("coverage.json") == 2
    assert loads.count("freshness.json") == 1
    ev = row["evidence"]
    # the "/"-into-array + "/totals"-into-object figures are derivation
    # roots: resolution audited, doc-equality inapplicable — not failures
    assert ev["figures_derivation"] >= 2
    assert ev["failures_total"] == 0


def test_v6_stream_figure_pointer_miss_still_fails(tmp_path: Path) -> None:
    """A figure whose pointer does not resolve into the served rows-array
    twin is the same honest failure as any other pointer miss."""
    work_dir, pub, store = _build_candidate(tmp_path)
    vroot = work_dir / "v" / pub
    (vroot / "artifact" / "transparency").mkdir(parents=True, exist_ok=True)
    (vroot / "artifact" / "transparency" / "freshness.json").write_text(
        json.dumps([{"source_id": "a"}])
    )
    page = (vroot / "index.html").read_text()
    (vroot / "index.html").write_text(
        page.replace(
            "</main>",
            '<figure data-figure-id="robots" data-artifact="transparency/freshness.jsonl" '
            'data-pointer="/robots" data-figure-value="6">6</figure></main>',
        )
    )
    row = rv.check_v6(_ctx(work_dir, pub, store))
    assert row["status"] == "fail"
    assert any("misses" in f for f in row["evidence"]["failures"])


def test_v6_failure_evidence_is_capped_with_an_honest_total(tmp_path: Path) -> None:
    """The retained failure strings cap at ``_V6_FAILURE_CAP``; the full
    count survives in ``failures_total`` — bounded-resident evidence."""
    work_dir, pub, store = _build_candidate(tmp_path)
    vroot = work_dir / "v" / pub
    page = (vroot / "index.html").read_text()
    for i in range(rv._V6_FAILURE_CAP + 5):
        d = vroot / f"bad-{i}"
        d.mkdir()
        (d / "index.html").write_text(
            page.replace('data-pointer="/totals/sites"', f'data-pointer="/totals/nope{i}"')
        )
    row = rv.check_v6(_ctx(work_dir, pub, store))
    assert row["status"] == "fail"
    assert len(row["evidence"]["failures"]) == rv._V6_FAILURE_CAP
    assert row["evidence"]["failures_total"] >= rv._V6_FAILURE_CAP + 5


# --------------------------------------------------------------------------- #
# V14 — diff sanity (the §7.3 drift bounds)                                   #
# --------------------------------------------------------------------------- #


def test_v14_green_against_the_staged_prior_release(tmp_path: Path) -> None:
    work_dir, pub, store = _build_candidate(tmp_path)
    row = rv.check_v14(_ctx(work_dir, pub, store))
    assert row["status"] == "pass", json.dumps(row["evidence"], indent=1)[:3000]
    deltas = row["evidence"]["deltas"]
    assert deltas["baseline"]["publication_id"] != pub
    assert deltas["records"]["total"]["current"] == deltas["records"]["total"]["previous"] == 2


def test_v14_fails_on_a_compartment_record_breach(tmp_path: Path) -> None:
    work_dir, pub, store = _build_candidate(tmp_path)
    cat = work_dir / "releases" / pub / "catalog_entry.json"
    doc = json.loads(cat.read_bytes())
    doc["compartments"][0]["record_count"] = 10  # 2 → 10: +400 %, past §7.3's +50 %
    cat.write_text(json.dumps(doc))
    row = rv.check_v14(_ctx(work_dir, pub, store))
    assert row["status"] == "fail"
    assert any("sig_graph" in f for f in row["evidence"]["failures"])
    assert any("total records" in f for f in row["evidence"]["failures"])


def test_v14_fails_on_a_dropped_source(tmp_path: Path) -> None:
    """A source that carried records last release and carries none now is
    the §7.3 flag — seed source_refs onto the PRIOR release's records."""
    work_dir, pub, store = _build_candidate(tmp_path)
    staged = work_dir.parent / "relroot" / "staged"
    old_pub = str(json.loads(store.read("registry/latest.json"))["publication_id"])
    rec_dir = staged / "r" / old_pub / "c" / "sig_graph" / "entity" / "camera"
    for rec_path in rec_dir.glob("*.json"):
        doc = json.loads(rec_path.read_bytes())
        doc["source_refs"] = (doc.get("source_refs") or []) + [{"source_id": "src_dropped"}]
        rec_path.write_text(json.dumps(doc))
    row = rv.check_v14(_ctx(work_dir, pub, store))
    assert row["status"] == "fail"
    assert any("dropped" in f or "loses" in f for f in row["evidence"]["failures"])


def test_v14_records_a_first_release_skip(tmp_path: Path) -> None:
    work_dir, pub, store = _build_candidate(tmp_path)
    ctx = _ctx(work_dir, pub, store)
    ctx.store = None
    ctx.previous_pub = None
    ctx.previous_dir = None
    row = rv.check_v14(ctx)
    assert row["status"] == "skip"
    assert "baseline absent" in row["detail"] or row["evidence"]["skipped_legs"]


# --------------------------------------------------------------------------- #
# V15 — the quality gate hook (exports.quality.run_release_gate owns it)      #
# --------------------------------------------------------------------------- #


def test_v15_green_on_a_clean_report(tmp_path: Path) -> None:
    work_dir, pub, store = _build_candidate(tmp_path)
    row = rv.check_v15(_ctx(work_dir, pub, store))
    assert row["status"] == "pass", json.dumps(row["evidence"], indent=1)


def test_v15_fails_on_an_enforce_failure(tmp_path: Path) -> None:
    work_dir, pub, store = _build_candidate(tmp_path)
    report = _quality_report()
    report["checks"][0]["outcome"] = "fail"
    row = rv.check_v15(_ctx(work_dir, pub, store, quality_report=report))
    assert row["status"] == "fail"
    assert row["evidence"]["gate"]["enforce_failures"] == ["q.coverage"]


def test_v15_fails_on_a_not_evaluable_enforce_check(tmp_path: Path) -> None:
    work_dir, pub, store = _build_candidate(tmp_path)
    report = _quality_report()
    report["checks"][0]["outcome"] = "not_evaluable"
    row = rv.check_v15(_ctx(work_dir, pub, store, quality_report=report))
    assert row["status"] == "fail"
    assert row["evidence"]["gate"]["not_evaluable_enforce"] == ["q.coverage"]


def test_v15_ratchet_regression_fails_and_surfaces_class_s(tmp_path: Path) -> None:
    """The ratchet→Class-S surface: a regression fails the gate AND the
    report's own class_s_trigger rides the evidence verbatim."""
    work_dir, pub, store = _build_candidate(tmp_path)
    report = _quality_report()
    report["checks"][0]["regression"] = True
    report["summary"]["class_s_trigger"] = True
    row = rv.check_v15(_ctx(work_dir, pub, store, quality_report=report))
    assert row["status"] == "fail"
    assert row["evidence"]["gate"]["ratchet_regressions"] == ["q.coverage"]
    assert row["evidence"]["class_s_signal"] is True
    assert "Class S" in row["detail"]


def test_v15_skips_on_an_absent_report_and_the_skip_blocks(tmp_path: Path) -> None:
    work_dir, pub, store = _build_candidate(tmp_path)
    row = rv.check_v15(_ctx(work_dir, pub, store, quality_report=None))
    assert row["status"] == "skip"
    suite = rv.run_suite(_ctx(work_dir, pub, store, quality_report=None))
    assert suite["verdict"] == "blocked" and "V15" in suite["uncovered"]


def test_v15_report_from_a_path(tmp_path: Path) -> None:
    work_dir, pub, store = _build_candidate(tmp_path)
    rp_path = tmp_path / "q.json"
    rp_path.write_text(json.dumps(_quality_report()))
    row = rv.check_v15(_ctx(work_dir, pub, store, quality_report=rp_path))
    assert row["status"] == "pass"


# --------------------------------------------------------------------------- #
# P1 — the hosted probes (P-mode row)                                         #
# --------------------------------------------------------------------------- #


def test_p1_green_over_the_promoted_tree(tmp_path: Path) -> None:
    work_dir, pub, store = _build_candidate(tmp_path, promoted=True)
    row = rv.check_p1(_ctx(work_dir, pub, store, mode="P"))
    assert row["status"] == "pass", json.dumps(row["evidence"], indent=1)[:3000]


def test_p1_fails_on_a_pointer_mismatch(tmp_path: Path) -> None:
    work_dir, pub, store = _build_candidate(tmp_path, promoted=True)
    ctx = _ctx(work_dir, pub, store, mode="P")
    ctx.fetcher.overrides["/release.json"] = json.dumps(
        {"schema": "sig.site-release/1", "publication_id": "p-" + "9" * 64}
    ).encode()
    row = rv.check_p1(ctx)
    assert row["status"] == "fail"
    assert any("/release.json names" in f for f in row["evidence"]["failures"])


def test_p1_fails_on_a_stale_release(tmp_path: Path) -> None:
    work_dir, pub, store = _build_candidate(tmp_path, promoted=True)
    # stale BEFORE ctx construction — the served override reads
    # conf/2/releases/latest.json (the activation-overlay object)
    gen = work_dir.parent / "relroot" / "registry" / "conf" / "2" / "releases" / "latest.json"
    doc = json.loads(gen.read_text())
    doc["activated_at"] = "2026-01-01T00:00:00Z"  # > 35 days before T0
    gen.write_text(json.dumps(doc))
    row = rv.check_p1(_ctx(work_dir, pub, store, mode="P"))
    assert row["status"] == "fail"
    assert any("exceeds" in f for f in row["evidence"]["failures"])


def test_p1_fails_on_a_conf_gen_mismatch(tmp_path: Path) -> None:
    work_dir, pub, store = _build_candidate(tmp_path, promoted=True)
    ctx = _ctx(work_dir, pub, store, mode="P")
    ctx.fetcher.conf_gen_header = "9"
    row = rv.check_p1(ctx)
    assert row["status"] == "fail"
    assert any("conf-gen 9" in f for f in row["evidence"]["failures"])


def test_p1_fails_when_cadence_lacks_the_release_targets(tmp_path: Path) -> None:
    work_dir, pub, store = _build_candidate(tmp_path, promoted=True)
    bare = tmp_path / "cadence.toml"
    bare.write_text('[probes]\ntargets = []\n[runs]\nsink = "gs://x"\n')
    row = rv.check_p1(_ctx(work_dir, pub, store, mode="P", cadence_path=bare))
    assert row["status"] == "fail"
    assert any("probe target" in f for f in row["evidence"]["failures"])


# --------------------------------------------------------------------------- #
# The scheduled probe kinds — P1's cadence surface (scheduled.py)             #
# --------------------------------------------------------------------------- #


def test_cadence_toml_declares_the_p1_targets() -> None:
    cfg = S.load_cadence(REPO / "ops" / "cadence.toml")
    kinds = {t.kind for t in cfg.probe_targets}
    for want in S.RELEASE_PROBE_KINDS:
        assert want in kinds, f"cadence.toml declares no {want} probe"
    age = next(t for t in cfg.probe_targets if t.kind == "sig-release-age")
    assert age.max_age_days == S.RELEASE_AGE_MAX_DAYS == 35
    assert any(t.name.startswith("absent-api-release") for t in cfg.probe_targets)


def test_probe_hosted_dispatches_the_release_kinds() -> None:
    """probe_hosted routes the sig-release-* kinds to check_release (the
    injected fixture seam) and carries the declared trigger severity."""
    calls: list[tuple[str, str]] = []

    def fake_release(kind: str, url: str) -> tuple[bool, str]:
        calls.append((kind, url))
        return False, f"{kind} red"

    specs = {t.name: t for t in S.load_cadence(REPO / "ops" / "cadence.toml").probe_targets}
    targets = [
        (n, k, "https://web.example")
        for n, k in (
            ("sig-release-pointer", "sig-release-pointer"),
            ("sig-release-age", "sig-release-age"),
            ("sig-conf-gen", "sig-conf-gen"),
        )
    ]
    rows = S.probe_hosted(targets, check_release_fn=fake_release, specs=specs)
    assert [r.service for r in rows] == [t[0] for t in targets]
    assert all(not r.ok for r in rows)
    assert {k for k, _u in calls} == set(S.RELEASE_PROBE_KINDS)
    # the declared trigger severity rides the spec
    assert specs["sig-release-age"].trigger == "alarm"
    assert specs["sig-conf-gen"].trigger == "critical"


def test_check_release_pointer_parity() -> None:
    """check_release's three kinds over a canned HTTP layer."""
    answers: dict[str, tuple[int, dict[str, str], bytes]] = {
        "https://web/releases/latest.json": (
            200,
            {},
            json.dumps({"publication_id": "p-" + "a" * 64, "conf_gen": 3}).encode(),
        ),
        "https://web/release.json": (
            200,
            {},
            json.dumps({"publication_id": "p-" + "a" * 64}).encode(),
        ),
        "https://web/": (200, {"X-SIG-Conf-Gen": "3"}, b"<html>ok</html>"),
    }

    def fake_get(url: str, *, timeout: float = 15.0) -> tuple[int, dict[str, str], bytes]:
        return answers.get(url, (404, {}, b""))

    orig = S._http_get
    S._http_get = fake_get
    try:
        ok, detail = S.check_release("sig-release-pointer", "https://web")
        assert ok, detail
        ok, detail = S.check_release("sig-conf-gen", "https://web")
        assert ok, detail
        # pointer mismatch fails
        answers["https://web/release.json"] = (
            200,
            {},
            json.dumps({"publication_id": "p-" + "b" * 64}).encode(),
        )
        ok, detail = S.check_release("sig-release-pointer", "https://web")
        assert not ok and "names" in detail
        # a served conf-gen ahead of the record fails (RR-7's alarm class)
        answers["https://web/"] = (200, {"X-SIG-Conf-Gen": "4"}, b"")
        ok, detail = S.check_release("sig-conf-gen", "https://web")
        assert not ok and "conf-gen" in detail
    finally:
        S._http_get = orig


def test_check_release_age_bound() -> None:
    fresh = datetime.now(UTC).isoformat()
    stale = "2020-01-01T00:00:00+00:00"
    body = {"value": None}

    def fake_get(url: str, *, timeout: float = 15.0) -> tuple[int, dict[str, str], bytes]:
        return 200, {}, json.dumps({"activated_at": body["value"]}).encode()

    orig = S._http_get
    S._http_get = fake_get
    try:
        body["value"] = fresh
        ok, detail = S.check_release("sig-release-age", "https://web/releases/latest.json")
        assert ok, detail
        body["value"] = stale
        ok, detail = S.check_release("sig-release-age", "https://web/releases/latest.json")
        assert not ok and "age" in detail
        body["value"] = None
        ok, detail = S.check_release("sig-release-age", "https://web/releases/latest.json")
        assert not ok
    finally:
        S._http_get = orig


# --------------------------------------------------------------------------- #
# The auto-rollback (REL-04b): failed post-check → rollback → alert → note    #
# --------------------------------------------------------------------------- #

_PUB_A = "p-" + "a" * 64
_PUB_B = "p-" + "b" * 64
_EID = "ent-1"


def _arb_store(tmp_path: Path) -> rp.LocalDirStore:
    return rp.LocalDirStore(tmp_path)


def _arb_put(store: rp.Store, name: str, doc: dict[str, Any]) -> None:
    store.insert(name, json.dumps(doc, sort_keys=True).encode(), content_type="application/json")


def _arb_seed_pub(store: rp.Store, pub: str, label: str) -> None:
    """A staged release namespace set + descriptor/catalog-entry — the same
    shape test_release_reversal's _seed_pub poses."""
    _arb_put(
        store,
        f"staged/releases/{pub}/catalog_entry.json",
        {
            "schema": "sig.catalog-entry/1",
            "publication_id": pub,
            "data_release_id": label,
            "label": label,
            "compartments": [{"compartment": "sig_graph", "record_count": 2}],
            "compat": {"as_of_world": "2026-10-20"},
        },
    )
    _arb_put(
        store,
        f"staged/releases/{pub}/descriptor.json",
        {"schema": "sig.release-descriptor/2", "label": label, "code": {"commit": "0" * 40}},
    )
    _arb_put(
        store,
        f"staged/releases/{pub}/release.json",
        {"schema": "sig.site-release/1", "data_release_id": label},
    )
    for ns in ("r", "v", "s"):
        store.insert(f"staged/{ns}/{pub}/index.html", f"<html>{ns}:{pub[:10]}</html>".encode())
    # one entity route so the barrier has something to scope
    store.insert(
        f"staged/r/{pub}/c/sig_graph/entity/camera/{_EID}/index.html",
        f"<html>{_EID}</html>".encode(),
    )
    store.insert(
        f"staged/r/{pub}/c/sig_graph/entity/camera/{_EID}.json",
        json.dumps({"entity_id": _EID, "entity_type": "camera"}).encode(),
    )


def _arb_seed_registry(store: rp.Store, pub: str, label: str) -> None:
    """One prior generation: pub promoted + latest, withdrawals/labels
    registries present (the rollback machinery's inputs)."""
    _arb_put(
        store,
        "registry/catalog.json",
        {
            "schema": "sig.publication-catalog/1",
            "publications": [
                {
                    "publication_id": pub,
                    "data_release_id": label,
                    "label": label,
                    "compartments": [{"compartment": "sig_graph"}],
                    "manifest_sha256": "0" * 64,
                    "descriptor_sha256": "1" * 64,
                    "compat": {"as_of_world": "2026-10-20"},
                }
            ],
        },
    )
    _arb_put(
        store,
        "registry/withdrawals.json",
        {"schema": "sig.withdrawal-registry/1", "entries": []},
    )
    _arb_put(
        store,
        "registry/labels.json",
        {
            "schema": "sig.label-map/1",
            "labels": [{"publication_id": pub, "label": label}],
        },
    )
    latest = {
        "schema": rc.LATEST_SCHEMA_V2,
        "publication_id": pub,
        "label": label,
        "activated_at": _NOW.isoformat(),
        "conf_gen": 1,
        "previous": None,
        "rolled_back": False,
        "withdrawals_sha256": rr.withdrawals_sha256(store),
    }
    for name, body in {
        "promoted.map": rc.render_promoted_map({pub}, gen=1),
        "latest.json": json.dumps(latest, sort_keys=True).encode(),
        "withdrawn.conf": rr._deny_map_bytes(Path("/nonexistent")),
        "selectors.conf": rc._empty_selectors(1),
        "labels.conf": rc.render_labels_conf({}, gen=1),
        "releases/index.html": b"<html>releases</html>",
        "releases/catalog.json": b"{}",
        "releases/latest.json": json.dumps(latest, sort_keys=True).encode(),
    }.items():
        store.insert(f"registry/conf/1/{name}", body)


def _arb_seed_promotable(store: rp.Store, pub: str) -> None:
    """The journal records promote needs: verified + classified."""
    rp.emit_event(store, "verified", pub, {"outcome": "recorded"}, now=_NOW)
    rp.emit_event(
        store,
        "classified",
        pub,
        {"outcome": "recorded", "class": "class_r"},
        now=_NOW,
    )
    _arb_put(
        store,
        "registry/approvals/go.json",
        {
            "schema": "sig.promotion-approval/1",
            "kind": "standing_go",
            "class": "class_r",
            "ref": "GATE-G4 §4",
            "approved_at": "2026-10-09T17:32:00Z",
        },
    )
    _arb_put(
        store,
        "registry/authorities/d-g3-8",
        {
            "schema": rr.AUTHORITY_SCHEMA,
            "kind": "go",
            "ref": "D-G3-8/B-9",
            "issued_at": "2026-10-23T00:00:00Z",
        },
    )


def _arb_promote(root: Path, pub: str, **kw: Any) -> dict[str, Any]:
    kw.setdefault("approval", "go.json")
    kw.setdefault("api_image", "gcr.io/sig/sig-api@sha256:" + "1" * 64)
    kw.setdefault("web_image", "gcr.io/sig/sig-web@sha256:" + "2" * 64)
    kw.setdefault("project", "sig-fixture")
    kw.setdefault("region", "us-central1")
    kw.setdefault("now", _NOW)
    kw.setdefault("alert_hook", lambda alert: "captured")
    kw.setdefault("apply_", True)
    return rc.verb_promote(_arb_store(root), publication_id=pub, **kw)


def _failing_checks(_store: rp.Store, *, gen: int, pub: str) -> list[dict[str, Any]]:
    return [{"id": "p1.release-pointer", "status": "fail", "detail": "the check says no"}]


def _conf_doc(root: Path, gen: int, name: str) -> dict[str, Any]:
    return json.loads((root / "registry" / "conf" / str(gen) / name).read_bytes())


def test_failed_post_check_rolls_back_to_the_prior_latest(tmp_path: Path) -> None:
    """The REL-04b acceptance path end-to-end over the fixture registry:
    failed post-check → failed event → verb_rollback under the standing
    authority → conf/<gen+1> names the prior latest → alert + incident."""
    store = _arb_store(tmp_path)
    _arb_seed_pub(store, _PUB_A, "sig-2026-10-01.1")
    _arb_seed_pub(store, _PUB_B, "sig-2026-10-02.1")
    _arb_seed_registry(store, _PUB_A, "sig-2026-10-01.1")
    _arb_seed_promotable(store, _PUB_B)
    gen2_before = (tmp_path / "registry" / "conf" / "1").stat().st_mtime_ns
    fired: list[Any] = []

    with pytest.raises(rp.PipelineError) as exc:
        _arb_promote(
            tmp_path,
            _PUB_B,
            post_checks=_failing_checks,
            alert_hook=lambda a: fired.append(a) or "recorded",
        )
    assert exc.value.code == "post-check-failed"

    # a NEW generation, naming the prior latest — history is never edited
    assert (tmp_path / "registry" / "conf" / "3" / "latest.json").is_file()
    latest3 = _conf_doc(tmp_path, 3, "latest.json")
    assert latest3["publication_id"] == _PUB_A
    assert latest3.get("rolled_back") is True
    # conf/2 — the failed promotion's generation — still names PUB_B and is
    # byte-intact (append-only: a failed promote is a fact, never erased)
    latest2 = _conf_doc(tmp_path, 2, "latest.json")
    assert latest2["publication_id"] == _PUB_B
    assert (tmp_path / "registry" / "conf" / "1").stat().st_mtime_ns == gen2_before

    # the journal: failed → rolled-back (+ rolled-back-from on PUB_B) → incident
    verbs = [e["verb"] for e in rp.list_events(_arb_store(tmp_path))]
    assert "failed" in verbs and "rolled-back" in verbs and "incident" in verbs
    rb = next(e for e in rp.list_events(_arb_store(tmp_path)) if e["verb"] == "rolled-back")
    assert rb.get("detail", rb).get("conf_gen") == 3 or "conf_gen" in str(rb)

    # the alert fired through the injected seam — recorded verbatim
    assert fired and fired[0].kind == "release-auto-rollback"
    assert fired[0].severity == "critical"

    # the incident note is an append-only registry/incidents/ object
    incidents = sorted((tmp_path / "registry" / "incidents").glob("*.json"))
    assert incidents
    note = json.loads(incidents[-1].read_bytes())
    assert note["schema"] == "sig.release-incident/1"
    assert note["publication_id"] == _PUB_B
    assert note["restored_publication_id"] == _PUB_A
    assert note["failed_checks"][0]["id"] == "p1.release-pointer"
    assert note["authority_decision"] == "D-G3-8/B-9"
    assert note["rollback"]["outcome"] == "rolled-back"
    assert note["rollback"]["conf_gen"] == 3


def test_failed_post_check_without_a_prior_release_clears_latest(tmp_path: Path) -> None:
    """First-release promote whose post-check fails: there is no prior
    publication to roll to — the verb clear-latest path takes the latest
    pointer down and the barrier still serves (§8.2)."""
    store = _arb_store(tmp_path)
    _arb_seed_pub(store, _PUB_A, "sig-2026-10-01.1")
    _arb_seed_promotable(store, _PUB_A)
    # no prior generation — registry shell only
    _arb_put(
        store,
        "registry/withdrawals.json",
        {"schema": "sig.withdrawal-registry/1", "entries": []},
    )
    _arb_put(
        store,
        "registry/catalog.json",
        {"schema": "sig.publication-catalog/1", "publications": []},
    )
    _arb_put(store, "registry/labels.json", {"schema": "sig.label-map/1", "labels": []})

    with pytest.raises(rp.PipelineError) as exc:
        _arb_promote(tmp_path, _PUB_A, post_checks=_failing_checks)
    assert exc.value.code == "post-check-failed"
    latest2 = _conf_doc(tmp_path, 2, "latest.json")
    # the cleared pointer — the archive-only sentinel, never pub A
    assert latest2["publication_id"] in (None, "", "none")
    incidents = sorted((tmp_path / "registry" / "incidents").glob("*.json"))
    assert incidents
    note = json.loads(incidents[-1].read_bytes())
    assert note["rollback"]["outcome"] in ("cleared-latest", "cleared")


def test_failed_post_check_over_a_floor_serve_restores_the_floor(tmp_path: Path) -> None:
    """The prior serving generation can be a legacy-floor serve — its
    latest.json carries ``publication_id: None`` + ``legacy_floor`` (§8.5).
    A failed promote on top must roll back ``to`` the floor label
    (``verb_rollback`` resolves ``legacy-<date>``), never clear-latest into
    an archive-only posture the operator did not choose."""
    store = _arb_store(tmp_path)
    floor = "legacy-20261001"
    # the imported floor: registry/floor.json + the staged v/ tree
    _arb_put(
        store,
        "registry/floor.json",
        {
            "schema": "sig.legacy-floor/1",
            "floors": [
                {
                    "label": floor,
                    "namespace": f"v/{floor}",
                    "imported_at": _NOW.isoformat(),
                    "source": "fixture",
                    "objects": 1,
                    "bytes": 24,
                }
            ],
        },
    )
    store.insert(f"staged/v/{floor}/index.html", b"<html>floor</html>")
    # a floor-serving generation: publication_id None, legacy_floor the label
    _arb_put(
        store,
        "registry/catalog.json",
        {"schema": "sig.publication-catalog/1", "publications": []},
    )
    _arb_put(
        store,
        "registry/withdrawals.json",
        {"schema": "sig.withdrawal-registry/1", "entries": []},
    )
    _arb_put(store, "registry/labels.json", {"schema": "sig.label-map/1", "labels": []})
    latest = {
        "schema": rc.LATEST_SCHEMA_V2,
        "publication_id": None,
        "label": floor,
        "legacy_floor": floor,
        "activated_at": _NOW.isoformat(),
        "conf_gen": 1,
        "previous": None,
        "rolled_back": True,
        "withdrawals_sha256": rr.withdrawals_sha256(store),
    }
    for name, body in {
        "promoted.map": rc.render_promoted_map(set(), gen=1),
        "latest.json": json.dumps(latest, sort_keys=True).encode(),
        "withdrawn.conf": rr._deny_map_bytes(Path("/nonexistent")),
        "selectors.conf": rc._empty_selectors(1),
        "labels.conf": rc.render_labels_conf({}, gen=1),
        "releases/index.html": b"<html>releases</html>",
        "releases/catalog.json": b"{}",
        "releases/latest.json": json.dumps(latest, sort_keys=True).encode(),
    }.items():
        store.insert(f"registry/conf/1/{name}", body)
    _arb_seed_pub(store, _PUB_B, "sig-2026-10-02.1")
    _arb_seed_promotable(store, _PUB_B)

    with pytest.raises(rp.PipelineError) as exc:
        _arb_promote(tmp_path, _PUB_B, post_checks=_failing_checks)
    assert exc.value.code == "post-check-failed"
    detail = exc.value.detail or {}
    assert detail["auto_rollback"]["outcome"] == "rolled-back"
    assert detail["auto_rollback"]["target"] == floor
    latest3 = _conf_doc(tmp_path, 3, "latest.json")
    assert latest3["publication_id"] is None
    assert latest3["legacy_floor"] == floor
    incidents = sorted((tmp_path / "registry" / "incidents").glob("*.json"))
    note = json.loads(incidents[-1].read_bytes())
    assert note["restored_publication_id"] == floor


def test_failed_post_check_with_a_refused_rollback_is_still_recorded(tmp_path: Path) -> None:
    """No authority record → the rollback refuses honestly; the refusal is
    recorded in the incident note and the promote still raises
    post-check-failed — the operator sees BOTH facts."""
    store = _arb_store(tmp_path)
    _arb_seed_pub(store, _PUB_A, "sig-2026-10-01.1")
    _arb_seed_pub(store, _PUB_B, "sig-2026-10-02.1")
    _arb_seed_registry(store, _PUB_A, "sig-2026-10-01.1")
    _arb_seed_promotable(store, _PUB_B)
    # remove the standing authority — the rollback must refuse
    (tmp_path / "registry" / "authorities" / "d-g3-8").unlink()

    with pytest.raises(rp.PipelineError) as exc:
        _arb_promote(tmp_path, _PUB_B, post_checks=_failing_checks)
    assert exc.value.code == "post-check-failed"
    detail = exc.value.detail or {}
    assert detail["auto_rollback"]["outcome"] == "refused"
    assert "authority-absent" in detail["auto_rollback"]["error"]
    incidents = sorted((tmp_path / "registry" / "incidents").glob("*.json"))
    assert incidents
    note = json.loads(incidents[-1].read_bytes())
    assert note["rollback"]["outcome"] == "refused"


def test_resumed_promote_failure_rolls_back_to_the_prior_release(tmp_path: Path) -> None:
    """A crashed promote (generation written, checks never ran, no events)
    resumes — and when the resumed checks fail the rollback must restore
    the PREVIOUS release, not refuse `same-latest` on the failed pub: the
    failed generation's own latest.json records `previous` for exactly
    this."""
    store = _arb_store(tmp_path)
    _arb_seed_pub(store, _PUB_A, "sig-2026-10-01.1")
    _arb_seed_pub(store, _PUB_B, "sig-2026-10-02.1")
    _arb_seed_registry(store, _PUB_A, "sig-2026-10-01.1")
    _arb_seed_promotable(store, _PUB_B)

    def crash_checks(_s: rp.Store, *, gen: int, pub: str) -> list[dict[str, Any]]:
        raise RuntimeError("simulated crash after the generation write")

    with pytest.raises(RuntimeError):
        _arb_promote(tmp_path, _PUB_B, post_checks=crash_checks)
    # the half-finished generation is the current one now
    assert _conf_doc(tmp_path, 2, "latest.json")["publication_id"] == _PUB_B

    # a real crash leaves the promote lock held — the operator breaks it
    # (recorded into the fresh lock) and the resume completes the verb
    with pytest.raises(rp.PipelineError) as exc:
        _arb_promote(
            tmp_path,
            _PUB_B,
            post_checks=_failing_checks,
            break_lock="operator break after the crash",
        )
    assert exc.value.code == "post-check-failed"
    latest3 = _conf_doc(tmp_path, 3, "latest.json")
    assert latest3["publication_id"] == _PUB_A  # restored, not a same-latest refusal
    detail = exc.value.detail or {}
    assert detail["auto_rollback"]["outcome"] == "rolled-back"
    incidents = sorted((tmp_path / "registry" / "incidents").glob("*.json"))
    note = json.loads(incidents[-1].read_bytes())
    assert note["restored_publication_id"] == _PUB_A


def test_dry_run_never_touches_the_rollback_path(tmp_path: Path) -> None:
    store = _arb_store(tmp_path)
    _arb_seed_pub(store, _PUB_A, "sig-2026-10-01.1")
    _arb_seed_pub(store, _PUB_B, "sig-2026-10-02.1")
    _arb_seed_registry(store, _PUB_A, "sig-2026-10-01.1")
    _arb_seed_promotable(store, _PUB_B)
    out = _arb_promote(tmp_path, _PUB_B, apply_=False, post_checks=_failing_checks)
    assert out["dry_run"] is True and out["applied"] is False
    assert not (tmp_path / "registry" / "incidents").exists()
    assert not (tmp_path / "registry" / "conf" / "2").exists()


def test_auto_rollback_disabled_keeps_the_old_posture(tmp_path: Path) -> None:
    """auto_rollback=False — the pre-P35.58 journal-and-refuse shape; the
    alert + incident note still record what the operator must see."""
    store = _arb_store(tmp_path)
    _arb_seed_pub(store, _PUB_A, "sig-2026-10-01.1")
    _arb_seed_pub(store, _PUB_B, "sig-2026-10-02.1")
    _arb_seed_registry(store, _PUB_A, "sig-2026-10-01.1")
    _arb_seed_promotable(store, _PUB_B)
    with pytest.raises(rp.PipelineError) as exc:
        _arb_promote(tmp_path, _PUB_B, post_checks=_failing_checks, auto_rollback=False)
    assert exc.value.code == "post-check-failed"
    assert not (tmp_path / "registry" / "conf" / "3").exists()
    assert "auto-rollback: disabled" in str(exc.value)
    incidents = sorted((tmp_path / "registry" / "incidents").glob("*.json"))
    assert incidents  # the note is still append-only evidence


def test_injected_rollback_runner_is_recorded_verbatim(tmp_path: Path) -> None:
    """The test seam: an injected runner's return rides the incident note
    verbatim — the machinery never pretends it ran the real verb."""
    store = _arb_store(tmp_path)
    _arb_seed_pub(store, _PUB_A, "sig-2026-10-01.1")
    _arb_seed_pub(store, _PUB_B, "sig-2026-10-02.1")
    _arb_seed_registry(store, _PUB_A, "sig-2026-10-01.1")
    _arb_seed_promotable(store, _PUB_B)
    seen: dict[str, Any] = {}

    def runner(store: rp.Store, *, to: str, reason: str, go: str) -> dict[str, Any]:
        seen["to"] = to
        seen["reason"] = reason
        seen["go"] = go
        return {"outcome": "rolled-back", "conf_gen": 3}

    with pytest.raises(rp.PipelineError) as exc:
        _arb_promote(tmp_path, _PUB_B, post_checks=_failing_checks, rollback_runner=runner)
    assert exc.value.code == "post-check-failed"
    assert seen["to"] == _PUB_A and seen["go"] == "d-g3-8"
    detail = exc.value.detail or {}
    assert detail["auto_rollback"]["runner"] == "injected"


# --------------------------------------------- V6 text cells (D-P37.65a-28)


_DOSSIER_ROWS = [
    {"value": "447 of 500 evaluable geolocated site observations in iso3166-1:BD"},
    {"value": "unknown", "note": "not 'currently shares with 147' (§12.2)"},
    {"value": "3 rows", "note": "about 99 more pending"},
    {"value": "no count recorded"},
]
_BASIS = "I accept the express-terms risk for all ≈8,088 currently public rows."


def _text_cell_candidate(tmp_path: Path, figures: list[tuple[str, str, str, str]]) -> Any:
    """The V6 candidate with the two site-declared text-cell artifacts added
    (``web/dossiers.json`` rows, ``web/terms_disclosure.json`` basis) plus the
    same prose copied into ``web/coverage.json``, and one ``<figure>`` per
    ``(id, artifact, pointer, rendered value)``."""
    work_dir, pub, store = _build_candidate(tmp_path)
    vroot = work_dir / "v" / pub
    web = vroot / "artifact" / "web"
    (web / "dossiers.json").write_text(json.dumps([{"sections": [{"rows": _DOSSIER_ROWS}]}]))
    (web / "terms_disclosure.json").write_text(json.dumps({"basis": {"adopted_sentence": _BASIS}}))
    cov = json.loads((web / "coverage.json").read_text())
    cov["sections"] = [{"rows": _DOSSIER_ROWS}]
    cov["basis"] = {"adopted_sentence": _BASIS}
    (web / "coverage.json").write_text(json.dumps(cov))
    page = (vroot / "index.html").read_text()
    figs = "".join(
        f'<figure data-figure-id="{fid}" data-artifact="{art}" '
        f'data-pointer="{ptr}" data-figure-value="{val}">{val}</figure>'
        for fid, art, ptr, val in figures
    )
    (vroot / "index.html").write_text(page.replace("</main>", figs + "</main>"))
    return rv.check_v6(_ctx(work_dir, pub, store))


_DOSSIERS = "web/dossiers.json"
_TERMS = "web/terms_disclosure.json"


def test_v6_a_text_cell_figure_carries_its_first_material_numeral(tmp_path: Path) -> None:
    """At the two cells the site's registries define as the text's first
    material numeral (``firstNumeral``; a dossier row's note supplies it when
    the value has none), V6 recomputes exactly that."""
    row = _text_cell_candidate(
        tmp_path,
        [
            ("deployed", _DOSSIERS, "/0/sections/0/rows/0/value", "447"),
            ("shares", _DOSSIERS, "/0/sections/0/rows/1/value", "147"),
            ("basis", _TERMS, "/basis/adopted_sentence", "8,088"),
        ],
    )
    assert row["status"] == "pass", json.dumps(row["evidence"], indent=1)[:3000]
    assert row["evidence"]["figures_text_cell_numeral"] == 3
    assert row["evidence"]["failures_total"] == 0


@pytest.mark.parametrize(
    ("artifact", "pointer", "rendered", "why"),
    [
        (_DOSSIERS, "/0/sections/0/rows/0/value", "500", "a later numeral is not the figure"),
        (_DOSSIERS, "/0/sections/0/rows/0/value", "446", "a wrong number"),
        (_DOSSIERS, "/0/sections/0/rows/2/value", "99", "the note never overrides the value"),
        (_DOSSIERS, "/0/sections/0/rows/3/value", "0", "no numeral recomputes nothing"),
        (_TERMS, "/basis/adopted_sentence", "8088", "compared as the site renders it"),
        # D-P37.65a-19: any other prose pointer still fails, even with the
        # same text and its correct leading numeral
        ("web/coverage.json", "/sections/0/rows/0/value", "447", "not a declared cell"),
        ("web/coverage.json", "/basis/adopted_sentence", "8,088", "not a declared cell"),
        (_DOSSIERS, "/0/sections/0/rows/0/note", "447", "not a row value"),
    ],
)
def test_v6_a_text_cell_figure_still_fails_on_any_other_value(
    tmp_path: Path, artifact: str, pointer: str, rendered: str, why: str
) -> None:
    row = _text_cell_candidate(tmp_path, [("bad", artifact, pointer, rendered)])
    assert row["status"] == "fail", why
    assert row["evidence"]["failures_total"] == 1, why
    assert row["evidence"]["figures_text_cell_numeral"] == 0, why


def test_v6_numeral_pattern_matches_the_site() -> None:
    """``_MATERIAL_NUMERAL`` is the site's ``MATERIAL_NUMERAL_PATTERN``
    verbatim — the two must never drift."""
    ts = (REPO / "web/src/lib/dossier-figures.ts").read_text(encoding="utf-8")
    m = re.search(r'MATERIAL_NUMERAL_PATTERN =\s*"((?:[^"\\]|\\.)*)"', ts)
    assert m, "MATERIAL_NUMERAL_PATTERN not found in dossier-figures.ts"
    assert json.loads(f'"{m.group(1)}"') == rv._MATERIAL_NUMERAL.pattern
    assert rv._MATERIAL_NUMERAL.flags & re.ASCII
