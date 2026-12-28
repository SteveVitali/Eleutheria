# SPDX-License-Identifier: Apache-2.0
# Copyright (C) 2026 The SIG project. Code is Apache-2.0; data and documentation
# carry per-artifact licences — see LICENSE and docs/2_canonical_design_spec.md §42.

"""P36.54 (K6 VIZ-01a) — dossier map + locator figure emission.

The placement-bound export emits, per D-K4-3 page:

* the **restricted** ``sig.dossier-visuals/1`` geometry under
  ``inputs/dossier-visuals/<slug>.json`` — deterministic, present on disk
  via ``restricted_artifacts``, NEVER in ``web_artifacts`` or the manifest
  (SIG-UI-134 / DV12);
* the published ``figures[]`` metadata twin on each ``sig.dossier/2`` (id,
  caption, desc counts, links, rule — NO geometry, K6 §9.2);
* ``web/map/coverage_by_jurisdiction.json`` under the real
  ``declared-scope@1`` rule (D-K1-4 = yes, ADR-241 — P37.17 replaced the
  soft ``rule-pending@1`` posture);
* the ``sig.locator-symbols/1`` sheet + index and the country/admin-1
  standalone SVG downloads (D-K6-5);
* the ``sig.dossier-visuals-index/1`` size/time report.
"""

from __future__ import annotations

import importlib.util as _ilu
import json

import pytest
from placement_fixtures import build_placement_env
from test_spine_export import _build24, _fixture_claims

_needs_duckdb = pytest.mark.skipif(
    _ilu.find_spec("duckdb") is None,
    reason="duckdb is required for the placement engine",
)


@pytest.fixture(scope="module")
def env(tmp_path_factory: pytest.TempPathFactory):
    return build_placement_env(tmp_path_factory.mktemp("dossier_visuals"))


@pytest.fixture(scope="module")
def engine(env):
    from exports.placement import PlacementEngine

    return PlacementEngine(env.pack_dir, env.registry_path, spec_path=env.spec_path)


@pytest.fixture(scope="module")
def export(engine):
    from test_keyed_dossiers import _extra_claims

    return _build24(_fixture_claims() + _extra_claims(), placement=engine)


def _visuals(export) -> dict[str, dict]:
    out = {}
    for path, data in export.restricted_artifacts.items():
        if path.startswith("inputs/dossier-visuals/") and path.endswith(".json"):
            doc = json.loads(data.decode("utf-8"))
            if doc.get("schema") == "sig.dossier-visuals/1":
                out[doc["jurisdiction"]["slug_path"]] = doc
    return out


EXPECTED_PAGES = {
    "usa",
    "usa/ca",
    "usa/fl",
    "usa/ca/verdin-county-06037",
    "gbr",
    "idn",
}


@_needs_duckdb
def test_visuals_emit_restricted_and_never_published(export) -> None:
    """DV12/SIG-UI-134: the geometry docs exist ONLY as restricted inputs —
    never a ``web/`` artifact and never a manifest row."""
    docs = _visuals(export)
    assert set(docs) == EXPECTED_PAGES
    for path in export.restricted_artifacts:
        assert not path.startswith("web/")
    for path in export.web_artifacts:
        assert "dossier-visuals" not in path and "dossier_visuals" not in path
    manifest_paths = {a.path for a in export.manifest.artifacts}
    assert not any("dossier-visuals" in p for p in manifest_paths)


@_needs_duckdb
def test_figures_byte_deterministic(engine) -> None:
    """Rebuilding the same export yields byte-identical restricted docs."""
    from test_keyed_dossiers import _extra_claims

    a = _build24(_fixture_claims() + _extra_claims(), placement=engine)
    b = _build24(_fixture_claims() + _extra_claims(), placement=engine)
    # The size/time report's wall_seconds legitimately differs run to run —
    # every other byte (figure SVG, geometry, indexes) must be identical.
    a_docs = {k: v for k, v in a.restricted_artifacts.items() if not k.endswith("index.json")}
    b_docs = {k: v for k, v in b.restricted_artifacts.items() if not k.endswith("index.json")}
    assert a_docs == b_docs
    ra = json.loads(a.restricted_artifacts["inputs/dossier-visuals/index.json"])
    rb = json.loads(b.restricted_artifacts["inputs/dossier-visuals/index.json"])
    ra.pop("wall_seconds"), rb.pop("wall_seconds")
    assert ra == rb


@_needs_duckdb
def test_map_figure_shape_and_honesty_counters(export) -> None:
    docs = _visuals(export)
    usa = docs["usa"]["map"]
    assert usa["schema"] == "sig.figure-geo-meta/1"
    assert usa["mode"] in ("points", "h3-areas")
    svg = usa["svg"]
    assert svg.startswith("<svg")
    assert 'class="sig-fig' in svg
    # DV12: no per-area numeric leak — no data-*, no per-area <title>.
    assert "data-" not in svg
    assert "<script" not in svg
    # The children layer: US states — the real declared-scope@1 rule
    # (D-K1-4 = yes, ADR-241; the P35.x `rule_pending` soft posture is gone):
    # a source's declared scope covers the child jkey and its descendants.
    kids = {c["jkey"]: c for c in usa["children"]}
    assert "us.census.geoid.county:06037" not in kids  # counties are grandchildren
    assert kids["iso3166-2:US-CA"]["coverage"] == "covered"
    assert kids["iso3166-2:US-CA"]["href"] == "/dossier/usa/ca/"
    # A state with no dossier page draws outline-only (no link).
    assert kids["iso3166-2:US-KS"]["href"] is None
    # The rule honestly distinguishes "looked" from "not looked": the
    # fixture's registry declares no scope covering Kansas.
    assert kids["iso3166-2:US-KS"]["coverage"] == "not_covered"


@_needs_duckdb
def test_not_drawn_counters_on_the_fixture(export) -> None:
    docs = _visuals(export)
    # CA dossier: B is declared-CA located-FL → located_elsewhere keyed on FL's leaf.
    ca = docs["usa/ca"]["map"]
    nd = ca["not_drawn"]
    assert [x["jkey"] for x in nd["located_elsewhere"]] == ["us.census.geoid.county:20100"] or any(
        j.startswith("us.census.geoid.county:") or j == "iso3166-2:US-FL"
        for j, _ in [(x["jkey"], x["records"]) for x in nd["located_elsewhere"]]
    )
    # E (declared CA, centroid-stamped → declared fallback, point withheld)
    # counts under `conflicting` — withheld coordinates, the K6 V-3 third
    # honesty line; the fixture carries no no-coordinate record, so
    # declared_no_point is the honest 0.
    assert nd["conflicting"] >= 1
    assert nd["declared_no_point"] == 0
    # GBR dossier: C (axis_swap_suspected) + D (null_island) are withheld → conflicting.
    gbr = docs["gbr"]["map"]
    assert gbr["not_drawn"]["conflicting"] == 2
    # Every drawable record's count reconciles: drawn + not-drawn = records_total.
    for doc in docs.values():
        m = doc["map"]
        if m.get("status") == "no_boundary":
            continue
        drawn = m["desc"]["records_drawn"]
        total_not_drawn = (
            m["not_drawn"]["declared_no_point"]
            + sum(x["records"] for x in m["not_drawn"]["located_elsewhere"])
            + m["not_drawn"]["conflicting"]
            + m["not_drawn"]["tier3"]
        )
        assert drawn + total_not_drawn == m["desc"]["records_total"], doc["jurisdiction"][
            "slug_path"
        ]


@_needs_duckdb
def test_county_children_via_containment(export) -> None:
    """A US county's children are its census places (containment-derived —
    registry parentage names a place's STATE, never its county)."""
    county = _visuals(export)["usa/ca/verdin-county-06037"]["map"]
    kids = {c["jkey"]: c for c in county["children"]}
    assert set(kids) == {"us.census.geoid.place:0644000"}  # Verdin city only
    assert kids["us.census.geoid.place:0644000"]["coverage"] == "covered"
    # Below the D-K4-3 page threshold → outline drawn, no drill-down link.
    assert kids["us.census.geoid.place:0644000"]["href"] is None


@_needs_duckdb
def test_locator_geometry_and_symbols(export) -> None:
    docs = _visuals(export)
    # A state locates inside its country; a county inside its state; a
    # country has no parent context → typed absence, never a blank locator.
    ca = docs["usa/ca"]["locator"]
    assert ca["parent_symbol"].startswith("loc-")
    assert ca["parent_jkey"] == "iso3166-1:US"
    assert ca["child_d"].startswith("M")
    assert ca["viewbox"][0] == 160
    county = docs["usa/ca/verdin-county-06037"]["locator"]
    assert county["parent_jkey"] == "iso3166-2:US-CA"
    assert docs["usa"]["locator"]["status"] == "no_parent_context"
    # The public symbol sheet carries exactly the needed parents.
    sheet = json.loads(export.web_artifacts["web/figures/locator-symbols.json"])
    assert sheet["schema"] == "sig.locator-symbols/1"
    assert set(sheet["symbols"]) == {"iso3166-1:US", "iso3166-2:US-CA"}
    svg = export.web_artifacts["web/figures/locator-symbols.svg"].decode()
    assert "loc-iso3166-1-us" in svg and "loc-iso3166-2-us-ca" in svg


@_needs_duckdb
def test_coverage_layer_is_declared_scope(export) -> None:
    """The real ``declared-scope@1`` coverage table (D-K1-4 = yes, ADR-241 —
    P37.17 replaced the soft ``rule-pending@1`` emission)."""
    cov = json.loads(export.web_artifacts["web/map/coverage_by_jurisdiction.json"])
    assert cov["schema"] == "sig.jurisdiction-coverage/1"
    assert cov["rule_version"] == "declared-scope@1"
    assert cov["rule_decision"] == "D-K1-4"
    assert cov["pending"] is False
    assert cov["legend"] == (
        "Where SIG has looked: a source counts where it declares coverage; "
        "global crowdsourced sources (OSM, DeFlock) are listed but do not count"
    )
    # The corroboration legend names the L3 CONF-07b gap honestly (UXR-14).
    assert cov["corroboration_legend"] == ("2+ source records; republications not yet collapsed")
    rows = cov["jurisdictions"]
    # Declared scope covers a jkey and its descendants — the fixture's
    # declared CA scope covers the state, the county and Verdin city.
    assert rows["iso3166-2:US-CA"]["coverage"] == "covered"
    assert rows["us.census.geoid.county:06037"]["coverage"] == "covered"
    assert rows["us.census.geoid.place:0644000"]["coverage"] == "covered"
    # Nothing declares Kansas or Indonesia — honestly "not looked".
    assert rows["iso3166-2:US-KS"]["coverage"] == "not_covered"
    assert rows["iso3166-1:ID"]["coverage"] == "not_covered"
    for row in rows.values():
        assert row["coverage"] in ("covered", "not_covered")
        assert row["basis"] == "declared_scope"
        assert isinstance(row["observed_sources"], list)
        assert isinstance(row["sources"], list)
        assert isinstance(row["technologies"], list)
        # Crowdsourced/scope-less sources are listed, never counted (D-K1-4 (b)).
        assert isinstance(row["global_sources_not_counted"], list)


@_needs_duckdb
def test_standalone_downloads_d_k6_5_scope(export) -> None:
    """Standalone SVGs exist for country + admin-1 dossiers ONLY (D-K6-5)."""
    svgs = sorted(p for p in export.web_artifacts if p.startswith("web/figures/dossier/"))
    assert svgs == [
        "web/figures/dossier/gbr.svg",
        "web/figures/dossier/idn.svg",
        "web/figures/dossier/usa.svg",
        "web/figures/dossier/usa/ca.svg",
        "web/figures/dossier/usa/fl.svg",
    ]
    for path in svgs:
        svg = export.web_artifacts[path].decode()
        assert svg.startswith('<?xml version="1.0" encoding="UTF-8"?>')
        assert "<style>" in svg  # the standalone document's permitted block
        assert "prefers-color-scheme" in svg
        # DV12: no per-area numeric leak — no data-* ATTRIBUTE (the
        # --fig-data-* CSS variable names inside the style block are fine).
        import re as _re

        assert _re.search(r"\sdata-[a-zA-Z]", svg) is None
        assert "<script" not in svg
    # The county dossier earns no download (D-K6-5).
    assert "web/figures/dossier/usa/ca/verdin-county-06037.svg" not in export.web_artifacts


@_needs_duckdb
def test_dossier_doc_figures_twin_no_geometry(export) -> None:
    """The published twin carries id/caption/desc/links/rule — no geometry."""
    for path, data in export.web_artifacts.items():
        if not (
            path.startswith("web/dossiers/")
            and path.endswith(".json")
            and not path.endswith("index.json")
        ):
            continue
        doc = json.loads(data)
        figs = doc.get("figures")
        assert figs and figs[0]["figure_id"] == "fig-map"
        row = figs[0]
        assert row["caption_drafted"].startswith("agent-drafted")
        assert row["links"]["sites"] == f"/dossier/{doc['slug_path']}/sites/"
        # 'rule pending' posture is stated on the soft layer.
        if row["caption"] is not None:
            assert "rule pending" in row["caption"]
        assert "svg" not in row["meta"] and "outline_d" not in row["meta"]
        # Download link only for country/admin-1 (D-K6-5).
        if doc["slug_path"].count("/") >= 2:
            assert row["links"]["download"] is None


@_needs_duckdb
def test_visuals_index_report(export) -> None:
    rep = json.loads(export.restricted_artifacts["inputs/dossier-visuals/index.json"])
    assert rep["schema"] == "sig.dossier-visuals-index/1"
    assert rep["dossier_figures"] == len(EXPECTED_PAGES)
    assert rep["standalone_svgs"] == 5
    assert rep["locator_parent_symbols"] == 2
    assert rep["wall_seconds"] >= 0
    by_slug = {r["slug_path"]: r for r in rep["rows"]}
    assert set(by_slug) == EXPECTED_PAGES
    for row in rep["rows"]:
        assert row["bytes"] > 0 and row["gzip_bytes"] > 0
        assert row["path"].startswith("inputs/dossier-visuals/")


@_needs_duckdb
def test_no_placement_no_visuals() -> None:
    """No engine bound → honest degrade: no visuals, no coverage layer, no
    restricted artifacts, and the pre-keyed flat dossiers stay byte-stable."""
    export = _build24(_fixture_claims())
    assert export.restricted_artifacts == {}
    assert "web/map/coverage_by_jurisdiction.json" not in export.web_artifacts
    assert "web/figures/locator-symbols.json" not in export.web_artifacts


@_needs_duckdb
def test_spec_children_all_carry_a_real_coverage_verdict(export) -> None:
    """Every emitted child in every figure carries a closed-vocabulary
    ``declared-scope@1`` verdict — ``covered``/``not_covered``, never the
    retired soft ``rule_pending`` placeholder (D-K1-4 = yes, ADR-241)."""
    for doc in _visuals(export).values():
        m = doc["map"]
        for child in m.get("children", []):
            assert child["coverage"] in ("covered", "not_covered")


# --- D-P37.68d-3: the once-per-export county→place containment index -------------


def _square(x0: float, y0: float, x1: float, y1: float) -> tuple:
    return (((x0, y0), (x1, y0), (x1, y1), (x0, y1)),)


def _containment_case():
    from types import SimpleNamespace

    from exports import static_map as sm

    county = "us.census.geoid.county:99001"
    rows: dict[str, dict] = {county: {"level": "county"}}
    # a concave county: an L-shape (bbox corner (5..10, 5..10) is OUTSIDE it)
    outlines: dict[str, tuple] = {
        county: (((0.0, 0.0), (10.0, 0.0), (10.0, 5.0), (5.0, 5.0), (5.0, 10.0), (0.0, 10.0)),)
    }
    pts = {
        "p-inside": [2.0, 2.0],
        "p-inside-arm": [2.0, 8.0],
        "p-bbox-notch": [7.5, 7.5],  # inside the bbox, outside the L
        "p-east": [10.0 + 1e-3, 2.0],
        "p-west": [-1e-3, 2.0],
        "p-north": [2.0, 10.0 + 1e-3],
        "p-nan": [float("nan"), 2.0],
        "p-far": [50.0, 50.0],
    }
    for k, pt in pts.items():
        rows[k] = {"level": "municipality", "internal_point": pt}
    # one place without internal_point → its outline's vertex centroid (1.5, 1.5)
    rows["p-centroid"] = {"level": "municipality"}
    outlines["p-centroid"] = _square(1.0, 1.0, 2.0, 2.0)
    # a non-municipality row inside the county never counts
    rows["s-state"] = {"level": "state_province", "internal_point": [3.0, 3.0]}
    keyed = SimpleNamespace(keys={county: SimpleNamespace(level="county")}, children={})
    return sm, county, rows, outlines, keyed


def test_containment_index_matches_the_unindexed_scan() -> None:
    sm, county, rows, outlines, keyed = _containment_case()
    idx = sm.municipality_index(rows, outlines)
    with_idx = sm.figure_children(
        county, keyed=keyed, registry_rows=rows, outlines=outlines, index=idx
    )
    without = sm.figure_children(county, keyed=keyed, registry_rows=rows, outlines=outlines)
    # the original per-place scan, verbatim, as the oracle
    oracle = sorted(
        c
        for c, r in rows.items()
        if str(r.get("level")) == "municipality"
        and (pt := sm._representative_point(c, rows, outlines)) is not None
        and sm.point_in_outline(pt[0], pt[1], outlines[county])
    )
    assert with_idx == without == oracle == ["p-centroid", "p-inside", "p-inside-arm"]


def test_containment_index_drops_nan_points_and_sorts_by_lon() -> None:
    sm, _county, rows, outlines, _keyed = _containment_case()
    idx = sm.municipality_index(rows, outlines)
    names = [e[2] for e in idx.entries]
    assert "p-nan" not in names and "s-state" not in names
    assert list(idx.xs) == sorted(idx.xs) and len(idx.xs) == len(idx.entries)


def test_containment_bbox_margin_defers_to_the_ray_cast() -> None:
    """A point inside the widened margin but outside the ring is still asked
    of the unchanged ray cast (and answered False) — the prefilter only skips."""
    sm, county, rows, outlines, keyed = _containment_case()
    rows["p-edge-east"] = {"level": "municipality", "internal_point": [10.0 + 5e-8, 2.0]}
    idx = sm.municipality_index(rows, outlines)
    kids = sm.figure_children(county, keyed=keyed, registry_rows=rows, outlines=outlines, index=idx)
    assert "p-edge-east" not in kids
    assert sm.point_in_outline(10.0 + 5e-8, 2.0, outlines[county]) is False


def test_locator_context_memo_is_output_identical() -> None:
    """D-P37.68d-3: the memoised context half returns exactly what the
    unmemoised computation does — cold, warm, and against a re-derivation."""
    from exports.figures.paths import outline_to_path
    from exports.figures.projection import fit_bounds, outline_bounds, project_outline

    from exports import static_map as sm

    state = (((-100.0, 30.0), (-90.0, 30.0), (-90.0, 40.0), (-95.0, 41.0), (-100.0, 40.0)),)
    county = (((-96.0, 34.0), (-95.0, 34.0), (-95.0, 35.0), (-96.0, 35.0)),)
    sm._locator_context.cache_clear()
    cold = sm.locator_geometry(state, county)
    warm = sm.locator_geometry(state, county)
    assert sm._locator_context.cache_info().hits >= 1
    ctx = project_outline(state)
    frame = fit_bounds(
        outline_bounds([ctx]), sm.LOCATOR_WIDTH, sm.LOCATOR_HEIGHT, sm.LOCATOR_PADDING
    )
    ref_ctx_d = outline_to_path(tuple(tuple(frame.point(x, y) for x, y in r) for r in ctx))
    assert cold == warm
    assert cold["context_d"] == ref_ctx_d
    assert cold["viewbox"] == [frame.width, frame.height]


# D-P37.68d-3 — national-scale locator cases the fixture scale never hit.
_STATE = (((-100.0, 30.0), (-90.0, 30.0), (-90.0, 40.0), (-100.0, 40.0)),)


def test_locator_tiny_focus_draws_point_mark() -> None:
    """A focus collapsing under the 1.0px perimeter rule (a small town in a
    big frame) is drawn as a square point mark at its bbox centre, labelled
    ``child_mark == "point"`` — never a crash, never a dropped locator."""
    from exports import static_map as sm

    town = (((-95.0, 35.0), (-94.9999, 35.0), (-94.9999, 35.0001), (-95.0, 35.0001)),)
    geo = sm.locator_geometry(_STATE, town)
    assert geo["child_mark"] == "point"
    assert geo["child_d"].startswith("M")
    normal = (((-96.0, 34.0), (-95.0, 34.0), (-95.0, 35.0), (-96.0, 35.0)),)
    assert sm.locator_geometry(_STATE, normal)["child_mark"] == "outline"


def test_locator_subpixel_overshoot_is_inside() -> None:
    """Independently simplified outlines overshoot by float noise (Alaska vs
    the US outline ≈0.04px) — drawn, not refused."""
    from exports import static_map as sm

    edge = (((-100.00001, 30.0), (-99.0, 30.0), (-99.0, 31.0), (-100.00001, 31.0)),)
    assert sm.locator_geometry(_STATE, edge)["child_mark"] == "outline"


def test_locator_focus_outside_parent_is_typed() -> None:
    """A focus genuinely outside its parent's bbox (a US territory vs the
    admin-0 US outline) raises the typed LocatorFocusOutside — a
    StaticMapError subclass, so a context collapse still fails closed."""
    from exports import static_map as sm

    island = (((-80.0, 18.0), (-79.0, 18.0), (-79.0, 19.0), (-80.0, 19.0)),)
    with pytest.raises(sm.LocatorFocusOutside):
        sm.locator_geometry(_STATE, island)
    assert issubclass(sm.LocatorFocusOutside, sm.StaticMapError)


def test_locator_archipelago_context_draws_island_marks() -> None:
    """A parent whose every island collapses at its own fit (Saint Helena,
    the US Minor Outlying Islands) is drawn as one mark per island."""
    from exports import static_map as sm

    def isle(x: float, y: float) -> tuple:
        return ((x, y), (x + 1e-4, y), (x + 1e-4, y + 1e-4), (x, y + 1e-4))

    archipelago = (isle(-170.0, -10.0), isle(-150.0, 5.0), isle(-160.0, 20.0))
    sm._locator_context.cache_clear()
    geo = sm.locator_geometry(archipelago, (isle(-150.0, 5.0),))
    assert geo["context_d"].count("M") == 3
    assert geo["child_mark"] == "point"
    svg, index = sm.build_locator_symbols([("iso3166-1:UM", archipelago)])
    assert "iso3166-1:UM" in index["symbols"] and '<path d="M' in svg
