# SPDX-License-Identifier: Apache-2.0
"""P35.56 (REL-04a, SIG-REL-007 ``Also:``) — verification suite A, fixture-verified.

Covers the ticket's deliverable 11 verbatim:

* an honest fixture release (a real ``build_release`` v2 tree + synthesised
  ``v/``/``s/`` site trees with the §6.1 stamp) passes the suite in both
  modes over the §4.2 tree origin — the JSON result rows are written and
  shaped ``{check, mode, status, detail, evidence, duration}``;
* **each V-check fails a seeded defect** — the catalog AC: a tampered
  artifact (V1), an unpushed identity (V2), an unlisted route / a denied
  route answering (V3), a missing stamp (V4), a containment escape and a
  dead link (V5), a script on a content page / an oversized page / an axe
  violation (V11), a secret-shaped string (V12), a disclosure whose
  confirmed text never renders (V13);
* the **skip-blocks** rule — a check whose legs cannot run (no axe runner,
  no origin) records ``skip`` and the suite verdict is ``blocked``;
* the **waiver contract** — only ``class_s`` may carry one, V12 is never
  waivable, the record lands in the result + the applied event detail;
* ``verb_verify`` keeps its bounded staged==built scope under no ``--mode``,
  and ``--apply`` journals ``verified`` only on a green suite.

Everything runs on the tree origin — a fixture answer recorded as
``origin_kind: "tree"``, never claimed as a staging or public run.
"""

from __future__ import annotations

import dataclasses
import http.server
import json
import random
import sys
import threading
import urllib.parse
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from exports.release import build_release

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "ops" / "src"))

from ops import publish as _publish  # noqa: E402
from ops import release_pipeline as rp  # noqa: E402
from ops import release_verify as rv  # noqa: E402

T0 = datetime(2026, 10, 16, 12, 0, 0, tzinfo=UTC)
AS_OF_WORLD = "2026-10-16T00:00:00Z"
COMMIT = "0a1b2c3d4e5f60718293a4b5c6d7e8f90a1b2c3d"
LABEL = "sig-2026-10-16.1"

DISCLOSURE_ID = "live-api-line"
DISCLOSURE_TEXT = "The public API serves newer, unreleased records continuously."


# --------------------------------------------------------------------------- #
# The fixture — a real v2 release build + synthesised site trees              #
# --------------------------------------------------------------------------- #


#: The fixture's one geolocated record (site 1): a resolved point inside
#: Oklahoma, so V9's point legs (null-island, range, axis-swap, boundary)
#: evaluate a real point on the honest tree rather than passing on none
#: (SIG-ENG-042). Site 2 stays unlocated.
FIXTURE_POINT = (35.5, -97.5)  # (lat, lon)


def fixture_covers(_claim: str, lat: float, lon: float) -> bool:
    """V9's boundary oracle for the fixture: a box around Oklahoma. The
    fixture point is inside it; its axis swap (-97.5, 35.5) is not."""
    return 33.6 <= lat <= 37.0 and -103.0 <= lon <= -94.4


def _site_row(i: int) -> dict[str, Any]:
    row: dict[str, Any] = {
        "entity_type": "camera",
        "entity_id": f"ent-{i}",
        "source_id": "src_a",
        "label": f"Site {i}",
        "technology": "alpr",
        "jurisdiction": "OK",
        "claim_ids": [f"claim-{i}"],
        "geometry": None,
        "_rights": {
            "source_id": "src_a",
            "attribution_required": True,
            "attribution": "Test Source",
            "spdx": "CC-BY-4.0",
        },
    }
    if i == 1:
        lat, lon = FIXTURE_POINT
        row["geometry"] = {"type": "Point", "coordinates": [lon, lat]}
        row["point_status"] = "resolved"
    return row


def _write_export(root: Path, *, as_of: str = AS_OF_WORLD) -> Path:
    comp = "sig_graph"
    (root / comp).mkdir(parents=True)
    (root / "web").mkdir(parents=True)
    (root / comp / "sites.jsonl").write_text(
        "".join(json.dumps(_site_row(i)) + "\n" for i in (1, 2)), encoding="utf-8"
    )
    (root / comp / "record_claims.jsonl").write_text(
        "".join(
            json.dumps(
                {
                    "claim_id": f"claim-{i}",
                    "entity_id": f"ent-{i}",
                    "source_id": "src_a",
                    "evidence_artifact_ids": [],
                }
            )
            + "\n"
            for i in (1, 2)
        ),
        encoding="utf-8",
    )
    (root / "web" / "evidence.json").write_text(
        json.dumps({"artifacts": [], "claim_views": []}), encoding="utf-8"
    )
    # P35.39 (SIG-TRANSP-016): the PROV-O twin at the bundle root —
    # D-P37.65a-11's emitted route target.
    prov_doc = b'{"@context":{"prov":"http://www.w3.org/ns/prov#"},"@id":"sig:prov:fixture-run"}\n'
    (root / "provenance.jsonld").write_bytes(prov_doc)
    manifest = {
        "artifacts": [
            {
                "path": f"{comp}/sites.jsonl",
                "compartment": comp,
                "license": "CC-BY-4.0",
                "sha256": "0" * 64,
                "byte_size": 1,
                "media_type": "application/json",
            },
            {
                "path": "provenance.jsonld",
                "compartment": "metadata",
                "license": "CC-BY-4.0",
                "sha256": "0" * 64,
                "byte_size": len(prov_doc),
                "media_type": "application/ld+json",
            },
        ],
        "concept_id": "sig",
        "content_key": "a" * 64,
        "release_id": "sig-export-20261016T000000Z-deadbeef",
        "reproducibility_inputs": {
            "as_of_belief": "2026-10-16",
            "as_of_snapshot": "2026-10-16",
            "resolver_version": "0.1.0+g00000000",
            "ruleset_version": "p27.3/1.0.0",
        },
        "snapshot": {
            "as_of_world": as_of,
            "as_of_belief": as_of,
            "belief_pinned": False,
            "spine_watermark": "claims=42 closed=0 bump=42",
            "materialize_run": None,
            "sqitch_head": "p35.56-test-head",
            "restore_point": None,
        },
        "environment": "fixture",
    }
    (root / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return root


def _stamp_fields(site_release: dict[str, Any]) -> dict[str, str]:
    """The field set the §6.1 stamp renders — label/pub/commit8/as-of
    verbatim (the same values ``release_pages.release_stamp_view``
    projects)."""
    pub = str(site_release["publication_id"])
    return {
        "label": str(site_release["label"]),
        "pub": pub,
        "pub_short": f"{pub[:10]}…",
        "commit8": str(site_release["code"]["commit"])[:8],
        "as_of": "2026-10-16 00:00 UTC",
        "built": "2026-10-16 12:00 UTC",
    }


def _site_page(
    fields: dict[str, str],
    describedby: str,
    *,
    basis: str,
    chrome: str | None = "full",
) -> str:
    """A minimal stamped page — the §6.1 contract's markup verbatim:
    one ``sig-release`` meta, one ``describedby`` link, one stamp block,
    the mut-basis line carrying the "API is live" sentence, and one J3
    §5.4 figure element (``data-artifact``/``data-pointer``/
    ``data-figure-value``) whose pointer must recompute — the V6 leg.

    ``chrome`` mirrors the ``data-sig-chrome`` marker ``BaseLayout`` and
    the standalone print/curate shells emit on ``<html>``; the basis
    sentence renders only on ``chrome == "full"`` pages (the
    ``chrome === "full"`` footer gate — D-P37.65a-6), ``None`` emits no
    marker at all (the ``r/`` archive emitter's shape). The Astro stamp
    rides P35.39's describedby pair — the identity link plus the
    publication-bound ``releases/<pub>/datapackage.json`` overlay route —
    and the visible ``<p class="stamp">`` block only where the footer
    actually renders (full chrome and the archive chrome; error/print
    pages carry the machine stamp only — D-P37.65a-9)."""
    chrome_attr = f' data-sig-chrome="{chrome}"' if chrome is not None else ""
    basis_line = f'<p class="stamp mut">{basis}</p>' if chrome == "full" else ""
    datapackage_link = (
        f'<link rel="describedby" type="application/json" '
        f'href="/releases/{fields["pub"]}/datapackage.json">'
        if chrome is not None
        else ""
    )
    catalog_link = (
        '<link rel="alternate" type="application/ld+json" href="/releases/catalog.jsonld">'
        if chrome is not None
        else ""
    )
    stamp_block = (
        '<p class="stamp">Release '
        f"{fields['label']} · data as of {fields['as_of']} · "
        f"built {fields['built']} from code "
        f"<code>{fields['commit8']}</code> · "
        f"<code>{fields['pub_short']}</code> · "
        f'<a href="{describedby}"><code>release.json</code></a></p>'
        if chrome in ("full", None)
        else ""
    )
    return (
        f'<!DOCTYPE html><html lang="en"{chrome_attr}><head><meta charset="utf-8">'
        "<title>fixture — SIG released record</title>"
        f'<meta name="sig-release" content="{fields["label"]} {fields["pub"]}">'
        f'<link rel="describedby" type="application/json" href="{describedby}">'
        f"{datapackage_link}"
        f"{catalog_link}"
        "</head><body><main><h1>fixture</h1><p>fixture page</p>"
        '<figure data-figure-id="sites-total" data-artifact="web/coverage.json" '
        'data-pointer="/totals/sites" data-figure-value="2">2 sites</figure>'
        "</main><footer>"
        f"{stamp_block}"
        f"{basis_line}"
        "</footer></body></html>"
    )


#: The required branded error pages — ``BaseLayout`` renders them
#: ``chrome="minimal"`` (P34.13/QW-11): stamped, but outside the §6.1
#: basis-sentence's full-chrome scope.
_ERROR_PAGES = frozenset({"404.html", "403.html", "410.html", "500.html"})

_LIVE_BASIS = 'The public API also serves newer, unreleased records, labelled "live".'
_LATEST_BASIS = (
    "This is the latest view. Cite the fixed copy. "
    'The public API also serves newer, unreleased records, labelled "live".'
)


def _write_site_tree(
    work_dir: Path,
    pub: str,
    site_release: dict[str, Any],
) -> None:
    """The ``v/<pub>/`` + ``s/<pub>/`` site trees the pipeline's Astro legs
    emit: every allow-list ``required`` entry, the stamp on every page, the
    ``release.json`` copy, ``page-types.json``, the ``s/`` tree's J3 §8.1
    ``page_index.json`` withdrawal index, the ``/entity/`` convenience
    stubs + ``compat_index.json`` in the latest view (the §4.2 serving map
    lands them under ``v/<latest>``), and the ``s/<pub>/`` tree
    self-contained under its prefix (§5.3)."""
    from exports.release_pages import entity_stub, release_stamp_view

    fields = _stamp_fields(site_release)
    allowed = _publish.load_allowlist()
    site_rel = (work_dir / f"releases/{pub}/release.json").read_bytes()
    page_types = json.dumps(
        {
            "schema": "sig.page-types-manifest/1",
            "routes": [
                {"path": "/", "type": "T1"},
                {"path": "/map/", "type": "T2"},
                {"path": "/network/", "type": "T2"},
                {"path": "/search/", "type": "T2"},
            ],
        }
    )
    for ns in ("v", "s"):
        root = work_dir / ns / pub
        describedby = "/release.json" if ns == "v" else f"/s/{pub}/release.json"
        basis = (
            _LATEST_BASIS
            if ns == "v"
            else (
                f"This is the fixed copy of this page in release {LABEL}; "
                "the latest view is here. "
                'The public API also serves newer, unreleased records, labelled "live".'
            )
        )
        root.mkdir(parents=True, exist_ok=True)
        for entry in allowed.required:
            if entry in ("index.html", "page-types.json"):
                continue  # written below
            if entry.endswith(".html"):
                # the chrome error pages are stamped pages too — V4's
                # "every HTML page" criterion is verbatim — but they emit
                # ``data-sig-chrome="minimal"`` and never the basis
                # sentence (P34.13; D-P37.65a-6's legitimate exclusion)
                chrome = "minimal" if entry in _ERROR_PAGES else "full"
                (root / entry).write_text(
                    _site_page(fields, describedby, basis=basis, chrome=chrome),
                    encoding="utf-8",
                )
            elif "." in entry or entry in ("403", "410"):
                (root / entry).write_text(f"fixture {entry}\n", encoding="utf-8")
            elif entry == "_astro":
                # an assets dir, never a page — a real build holds hashed
                # css/js and no index.html (the composed nginx would 404
                # ``/_astro/``); assets are written below
                continue
            else:
                (root / entry).mkdir(parents=True, exist_ok=True)
                (root / entry / "index.html").write_text(
                    _site_page(fields, describedby, basis=basis), encoding="utf-8"
                )
        (root / "_astro").mkdir(exist_ok=True)
        (root / "_astro" / "app.css").write_text("body{}\n", encoding="utf-8")
        (root / "page-types.json").write_text(page_types, encoding="utf-8")
        (root / "release.json").write_bytes(site_rel)
        # D-P37.65a-11: the ``provenance.jsonld`` route — the per-tree copy
        # ``assemble_site_trees`` drops (byte-identical to the immutable
        # copy inside ``releases/<pub>/``) plus the dictionary page that
        # links it under the tree's own base.
        prov_src = work_dir / f"releases/{pub}/provenance.jsonld"
        if prov_src.is_file():
            (root / "provenance.jsonld").write_bytes(prov_src.read_bytes())
            prov_href = "/provenance.jsonld" if ns == "v" else f"/s/{pub}/provenance.jsonld"
            dict_dir = root / "data" / "dictionary"
            dict_dir.mkdir(parents=True, exist_ok=True)
            (dict_dir / "index.html").write_text(
                _site_page(fields, describedby, basis=basis).replace(
                    "</main>",
                    f'<p><a href="{prov_href}"><code>provenance.jsonld</code></a></p></main>',
                ),
                encoding="utf-8",
            )
        if ns == "s":
            # the J3 §8.1 withdrawal index ``assemble_site_trees`` writes
            # into every snapshot tree — V3's s/ allow-list names it
            # (pipeline-emitted like release.json, D-P37.65a-4)
            (root / "page_index.json").write_text(
                json.dumps({"schema": "sig.page-index/1", "publication_id": pub, "pages": []})
                + "\n",
                encoding="utf-8",
            )
        (root / "index.html").write_text(
            _site_page(fields, describedby, basis=basis), encoding="utf-8"
        )
        # Suite-B surfaces (P35.58): the J3 artifacts V6's figure contract
        # recomputes (``coverage.json`` is the page figure's
        # ``data-artifact``; ``unplaced.json`` is the geometry-less
        # records' dossier rollup V9 recomputes) and the sources index
        # V8's attribution legs read.
        for stem, body in {
            "web/coverage.json": {
                "as_of_world": AS_OF_WORLD,
                "totals": {"sites": 2},
            },
            "web/sources.json": {
                "schema": "sig.source-licence-table/1",
                "as_of_world": AS_OF_WORLD,
                "rows": [
                    {
                        "sourceId": "src_a",
                        "attribution": "Ohio DOT",
                        "attributionRequired": True,
                        "licenses": ["CC-BY-4.0"],
                        "compartments": ["sig_graph"],
                        "rows": 2,
                    }
                ],
            },
            # P37.65a (D-P37.65a-14): the rendered source registry V8's
            # bare-render leg reads — the sig.source-row/1 artifact (the
            # licence table above carries credit lines, not names).
            "transparency/sources.json": {
                "schema": "sig.source-row/1",
                "as_of": AS_OF_WORLD,
                "sources": [
                    {
                        "source_id": "src_a",
                        "name": "Ohio DOT",
                        "lifecycle_state": "active",
                        "lane": "raw-ok",
                    }
                ],
            },
            "web/dossiers/unplaced.json": {
                "schema": "sig.dossier-rollup/1",
                "slug_path": "unplaced",
                "jurisdiction_key": None,
                "rollup": {"records": 2, "records_placed_only_here": 2},
                "page_refs": ["dossier/unplaced/"],
            },
            # V8's compartment licence index — the published copy under
            # artifact/ (the bucket-root /LICENCES.json route is the same
            # bytes through the publish layer)
            "LICENCES.json": {
                "schema": "sig.licences-index/1",
                "compartments": [
                    {
                        "compartment": "sig_graph",
                        "license": "CC-BY-4.0",
                        "attribution": "Ohio DOT",
                    }
                ],
            },
        }.items():
            f = root / "artifact" / stem
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(json.dumps(body), encoding="utf-8")
        # the map page's attribution element names every holder the
        # rendered style declares (V8's upstream-holder leg reads
        # map/style*.json — the drawn compartments' attribution strings)
        (root / "map").mkdir(exist_ok=True)
        (root / "map" / "style.json").write_text(
            json.dumps(
                {
                    "version": 8,
                    "sources": {"sig_sig_graph": {"type": "vector", "attribution": "Ohio DOT"}},
                }
            ),
            encoding="utf-8",
        )
        map_page = root / "map" / "index.html"
        if map_page.is_file():
            map_page.write_text(
                map_page.read_text(encoding="utf-8").replace(
                    "</main>",
                    '<p class="map-attribution">Map data © Ohio DOT and contributors</p></main>',
                ),
                encoding="utf-8",
            )
    # the latest-view overlays: entity convenience stubs + the compat index
    # (G3 §4.2: ``/entity/`` and ``/compat_index.json`` resolve inside
    # ``v/<latest>``)
    vroot = work_dir / "v" / pub
    stamp = release_stamp_view(site_release, describedby="/release.json", variant="latest")
    for i in (1, 2):
        (vroot / "entity" / "camera" / f"ent-{i}").mkdir(parents=True, exist_ok=True)
        (vroot / "entity" / "camera" / f"ent-{i}" / "index.html").write_bytes(
            entity_stub(
                entity_type="camera",
                entity_id=f"ent-{i}",
                latest_publication=pub,
                record_href=f"/r/{pub}/c/sig_graph/entity/camera/ent-{i}/index.html",
                stamp=stamp,
            )
        )
    (vroot / "compat_index.json").write_text(
        json.dumps({"schema": "sig.compat-index/1", "entries": []}), encoding="utf-8"
    )


#: The previously-promoted release the fixture registry records — the
#: "second promotion" posture (a real staging origin always serves the
#: current conf generation; a first-ever release would 404 ``/releases/``,
#: which V5 would honestly flag).
_OLD_PUB = "p-" + "a" * 64
_OLD_LABEL = "sig-2026-09-30.1"
_OLD_AS_OF = "2026-09-30T00:00:00Z"


def _write_registry(
    root: Path, pub: str, old_pub: str = _OLD_PUB, *, promoted: bool
) -> rp.LocalDirStore:
    """The release-root registry: labels + catalog + a conf gen. ``promoted``
    poses the post-promotion posture (gen 2 names the candidate latest and
    carries it in promoted.map); the default poses pre-promotion staging
    (gen 1 names the previous release — the candidate's ``as_of_world``
    monotonicity has a real predecessor to compare against)."""
    store = rp.LocalDirStore(root)
    reg = root / "registry"
    reg.mkdir(parents=True, exist_ok=True)
    (reg / "labels.json").write_text(
        json.dumps(
            {
                "schema": "sig.release-labels/1",
                "labels": [
                    {"label": _OLD_LABEL, "publication_id": old_pub},
                    {"label": LABEL, "publication_id": pub},
                ],
            }
        ),
        encoding="utf-8",
    )
    (reg / "catalog.json").write_text(
        json.dumps(
            {
                "schema": "sig.publication-catalog/2",
                "publications": [
                    {
                        "publication_id": old_pub,
                        "label": _OLD_LABEL,
                        "as_of_world": _OLD_AS_OF,
                        "state": "promoted",
                    },
                    {
                        "publication_id": pub,
                        "label": LABEL,
                        "as_of_world": AS_OF_WORLD,
                        "state": "promoted" if promoted else "staged",
                    },
                ],
            }
        ),
        encoding="utf-8",
    )
    gen_n = 2 if promoted else 1
    latest_pub, latest_label = (pub, LABEL) if promoted else (old_pub, _OLD_LABEL)
    latest_doc = {
        "schema": "sig.latest-pointer/2",
        "publication_id": latest_pub,
        "label": latest_label,
        "conf_gen": gen_n,
        # P1's freshness leg — the activation stamp a real generation writes
        "activated_at": T0.isoformat(),
    }
    (reg / "latest.json").write_text(json.dumps(latest_doc), encoding="utf-8")
    gen = reg / "conf" / str(gen_n)
    (gen / "releases").mkdir(parents=True)
    promoted_set = {old_pub, pub} if promoted else {old_pub}
    (gen / "promoted.map").write_text(
        "".join(f"{p} 1;\n" for p in sorted(promoted_set)), encoding="utf-8"
    )
    (gen / "latest.json").write_text(json.dumps(latest_doc), encoding="utf-8")
    (gen / "withdrawn.conf").write_text("# empty barrier\n", encoding="utf-8")
    (gen / "selectors.conf").write_text("# empty selector routes\n", encoding="utf-8")
    label_aliases = f"location = /releases/{_OLD_LABEL} {{ return 301 /releases/{old_pub}/; }}\n"
    if promoted:
        label_aliases += f"location = /releases/{LABEL} {{ return 301 /releases/{pub}/; }}\n"
    (gen / "labels.conf").write_text(label_aliases, encoding="utf-8")
    (gen / "releases" / "index.html").write_text(
        '<!doctype html><html lang="en"><head><title>Releases</title></head>'
        "<body><main><h1>Releases</h1><p>releases index fixture</p></main></body></html>",
        encoding="utf-8",
    )
    (gen / "releases" / "catalog.json").write_text(
        (reg / "catalog.json").read_text(), encoding="utf-8"
    )
    (gen / "releases" / "latest.json").write_text(json.dumps(latest_doc), encoding="utf-8")
    # the activation-overlay objects the nginx `/releases/` prefix maps to
    # the staged root — the DCAT series catalog every v2 landing links
    staged_rel = root / "staged" / "releases"
    staged_rel.mkdir(parents=True, exist_ok=True)
    (staged_rel / "catalog.jsonld").write_text(
        json.dumps({"@context": "https://www.w3.org/ns/dcat3.jsonld", "dataset": []}),
        encoding="utf-8",
    )
    return store


def _build_candidate(
    tmp_path: Path,
    *,
    promoted: bool = False,
    disclosures: list[dict[str, Any]] | None = None,
) -> tuple[Path, str, rp.LocalDirStore]:
    """``(work_dir, pub, store)`` — a real built v2 tree + site trees +
    staged objects + registry, ready for a verify. The registry's prior
    latest is a REAL staged release (V14's diff baseline re-reads its
    catalog_entry/descriptor/record JSONs from ``staged/``)."""
    export = _write_export(tmp_path / "export")
    work_dir = tmp_path / "rel"
    build = build_release(
        export,
        work_dir,
        descriptor_version=2,
        label=LABEL,
        environment="production",
        code_commit=COMMIT,
        code_tree="clean",
        built_at=T0,
        ontology_generated_sha256="b" * 64,
        evaluation={"status": "deferred"},
        disclosures=disclosures,
    )
    pub = build.publication_id
    site_release = json.loads((work_dir / f"releases/{pub}/release.json").read_bytes())
    _write_site_tree(work_dir, pub, site_release)
    # the prior promoted release — same fixture shape, the older as_of
    old_export = _write_export(tmp_path / "export_old", as_of=_OLD_AS_OF)
    old_dir = tmp_path / "rel_old"
    old_build = build_release(
        old_export,
        old_dir,
        descriptor_version=2,
        label=_OLD_LABEL,
        environment="production",
        code_commit=COMMIT,
        code_tree="clean",
        built_at=datetime(2026, 9, 30, 12, 0, 0, tzinfo=UTC),
        ontology_generated_sha256="b" * 64,
        evaluation={"status": "deferred"},
    )
    old_pub = old_build.publication_id
    store = _write_registry(tmp_path / "relroot", pub, old_pub, promoted=promoted)
    # the staged objects the bounded leg re-proves (staged/*/{pub}/) — the
    # previous release's tree staged first, exactly as its own promote left it
    rp.verb_stage(store, apply_=True, work_dir=old_dir, now=T0)
    rp.verb_stage(store, apply_=True, work_dir=work_dir, now=T0)
    if promoted:
        # the activation overlay _emit_activation_metadata writes into the
        # staged tree at activation — the publication-bound Frictionless
        # descriptor every stamped page's second describedby names
        # (D-P37.65a-9). Absent pre-activation by design; present once the
        # fixture poses the promoted posture.
        dp = work_dir / "releases" / pub / "datapackage.json"
        dp.write_text(
            json.dumps(
                {
                    "profile": "data-package",
                    "name": pub,
                    "version": pub,
                    "created": T0.isoformat(),
                    "resources": [],
                }
            ),
            encoding="utf-8",
        )
        rp.verb_stage(store, apply_=True, work_dir=work_dir, now=T0)
    return work_dir, pub, store


class _ApiFixture:
    """The served-API fetcher (V7's ``api_fetcher``) — ``/`` + ``/health``
    name the release, ``/terms`` carries the live-spine basis header, and
    any slice document declared under ``r/<pub>/api/index.json`` answers
    the release's own bytes (a defect seeds a wrong answer)."""

    def __init__(
        self,
        work_dir: Path,
        pub: str,
        *,
        named_pub: str | None = None,
        terms_basis: str = "live-spine",
        missing: frozenset[str] = frozenset(),
        tampered: frozenset[str] = frozenset(),
        envelope: bool = False,
        release_over: dict[str, Any] | None = None,
    ) -> None:
        self.work_dir = work_dir
        self.pub = pub
        self.named_pub = named_pub or pub
        self.terms_basis = terms_basis
        self.missing = missing
        self.tampered = tampered
        # ``envelope`` serves slice documents the way sig-api does
        # (D-P37.65a-27): the basis middleware adds a ``basis`` block and
        # ``_serve_document`` re-stamps ``release`` with the registry identity
        # (``as_of_world`` at date grain). ``release_over`` overrides keys of
        # that stamped block to seed a defect.
        self.envelope = envelope
        self.release_over = release_over

    def get(self, path: str) -> rv.FetchResult:
        norm = "/" + path.lstrip("/")
        if norm in ("/", "/health"):
            return rv.FetchResult(
                200,
                {"X-SIG-Basis": "live-spine"},
                json.dumps(
                    {"service": "sig-api", "release": {"publication_id": self.named_pub}}
                ).encode(),
            )
        index = self.work_dir / "r" / self.pub / "api" / "index.json"
        docs: dict[str, str] = {}
        if index.is_file():
            for d in json.loads(index.read_bytes()).get("documents") or []:
                docs[str(d.get("route") or "")] = str(d.get("path") or "")
        if norm in docs:
            if norm in self.missing:
                return rv.FetchResult(404, {}, b"not found")
            body = (self.work_dir / docs[norm]).read_bytes()
            if norm in self.tampered:
                doc = json.loads(body)
                doc["tampered"] = True
                body = json.dumps(doc).encode()
            if self.envelope:
                doc = json.loads(body)
                embedded = doc.get("release") or {}
                stamped: dict[str, Any] = {"publication_id": self.named_pub}
                if embedded.get("label"):
                    stamped["label"] = embedded["label"]
                if embedded.get("as_of_world"):
                    stamped["as_of_world"] = str(embedded["as_of_world"])[:10]
                stamped.update(self.release_over or {})
                doc["release"] = stamped
                doc["basis"] = {"kind": "release", "release": stamped, "notices": []}
                body = json.dumps(doc).encode()
            return rv.FetchResult(
                200,
                {"X-SIG-Basis": "release", "X-SIG-Basis-Release": self.named_pub},
                body,
            )
        return rv.FetchResult(
            200,
            {"X-SIG-Basis": self.terms_basis},
            json.dumps({"route": norm, "basis": "live-spine"}).encode(),
        )


#: A green ``sig.quality-report/1`` — the shape
#: ``exports.quality.build_quality_report`` emits; V15's gate consumes it.
def _quality_report(**over: Any) -> dict[str, Any]:
    doc: dict[str, Any] = {
        "version": "sig.quality-report/1",
        "generated_at": T0.isoformat(),
        "placement": "S",
        "target": "fixture",
        "checks": [
            {
                "id": "q.coverage",
                "mode": "enforce",
                "outcome": "pass",
                "regression": False,
                "evaluated": True,
            }
        ],
        "summary": {"class_s_trigger": False},
    }
    doc.update(over)
    return doc


def _ctx(
    work_dir: Path,
    pub: str,
    store: rp.LocalDirStore,
    *,
    mode: str = "S",
    axe_runner: Any = lambda _url, _paths: {},  # noqa: E731 - a clean scan
    pushed: bool | None = True,
    tree_clean: bool | None = True,
    api_fetcher: Any = ...,
    quality_report: Any = ...,
    **kw: Any,
) -> rv.VerifyContext:
    reg = work_dir.parent / "relroot" / "registry"
    gen_n = 2 if mode == "P" else 1
    gen = reg / "conf" / str(gen_n)
    # the prior release's pub — the registry's pre-promotion latest (S) or
    # the catalog's other promoted entry (P)
    latest_pub = str(json.loads(store.read("registry/latest.json")).get("publication_id") or "")
    old_pub = latest_pub
    if mode == "P" and old_pub == pub:
        for e in json.loads(store.read("registry/catalog.json")).get("publications"):
            if e.get("publication_id") != pub and e.get("state") == "promoted":
                old_pub = str(e["publication_id"])
    overrides = {
        "/releases/": (gen / "releases" / "index.html").read_bytes(),
        "/releases/index.html": (gen / "releases" / "index.html").read_bytes(),
        "/releases/catalog.json": (gen / "releases" / "catalog.json").read_bytes(),
        "/releases/latest.json": (gen / "releases" / "latest.json").read_bytes(),
        # V8's licence index — the bucket-root route the publish layer serves
        "/LICENCES.json": json.dumps(
            {
                "schema": "sig.licences-index/1",
                "compartments": [
                    {
                        "compartment": "sig_graph",
                        "license": "CC-BY-4.0",
                        "attribution": "Ohio DOT",
                    }
                ],
            }
        ).encode(),
    }
    if mode == "S":
        # the DCAT series catalog — nginx's gated `location /releases/` maps
        # it to staged/releases/catalog.jsonld; staging never gates (GT-9)
        # so it serves on S legs. On P legs the same prefix is deny-gated
        # for non-pub paths → a real 404 publicly (D-P35.56-1); the fixture
        # carries the public answer faithfully, not a smoothed 200.
        overrides["/releases/catalog.jsonld"] = (
            work_dir.parent / "relroot" / "staged" / "releases" / "catalog.jsonld"
        ).read_bytes()
    kw.setdefault("covers", fixture_covers)
    kw.setdefault("previous_pub", old_pub)
    kw.setdefault("previous_dir", work_dir.parent / "relroot" / "staged")
    kw.setdefault("repo_root", REPO)
    return rv.VerifyContext(
        mode=mode,
        work_dir=work_dir,
        pub=pub,
        fetcher=rv.TreeFetcher(
            work_dir,
            pub,
            promoted=(frozenset({pub, old_pub}) if mode == "P" else None),
            staging=(mode == "S"),
            release_header=f"{LABEL} {pub}",
            conf_gen_header=str(gen_n),
            overrides=overrides,
            deny_conf=(gen / "withdrawn.conf").read_bytes(),
            tombstone_root=work_dir.parent / "relroot" / "staged",
        ),
        api_fetcher=_ApiFixture(work_dir, pub) if api_fetcher is ... else api_fetcher,
        quality_report=_quality_report() if quality_report is ... else quality_report,
        origin=f"tree:{work_dir}",
        origin_kind="tree",
        store=store,
        pushed=pushed,
        tree_clean=tree_clean,
        axe_runner=axe_runner,
        now=T0,
        **kw,
    )


def _results(suite: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {r["check"]: r for r in suite["results"]}


# --------------------------------------------------------------------------- #
# The honest fixture is green — every check passes over the tree origin       #
# --------------------------------------------------------------------------- #


def test_suite_a_green_over_the_tree_origin(tmp_path: Path) -> None:
    work_dir, pub, store = _build_candidate(tmp_path)
    ctx = _ctx(work_dir, pub, store)
    suite = rv.run_suite(ctx)
    rows = _results(suite)
    assert suite["schema"] == rv.RESULT_SCHEMA
    assert suite["mode"] == "S" and suite["publication_id"] == pub
    assert list(rows) == list(rv.CHECKS_S)
    fails = {k: r for k, r in rows.items() if r["status"] != "pass"}
    assert not fails, json.dumps(fails, indent=1)[:4000]
    assert suite["verdict"] == "pass" and not suite["promotion_blocked"]

    # and the P-mode subset over the post-promotion posture (a second
    # fixture — promoted=True writes the gen-2 conf naming the candidate)
    work_dir2, pub2, store2 = _build_candidate(tmp_path / "p", promoted=True)
    ctx_p = _ctx(work_dir2, pub2, store2, mode="P")
    suite_p = rv.run_suite(ctx_p)
    rows_p = _results(suite_p)
    assert list(rows_p) == list(rv.CHECKS_P), "the P table is the §5.5 subset verbatim"
    # the faithful tree mirror surfaces the same real serving gap the
    # composed nginx proves: stamped pages link /releases/catalog.jsonld
    # (release_pages' ld+json alternate) but the public deny gate 404s it —
    # V5's only tolerated finding is exactly that recorded defect
    # (D-P35.56-1); anything beyond it is a real failure.
    fails_p = {k: r for k, r in rows_p.items() if r["status"] != "pass"}
    assert set(fails_p) == {"V5"}, json.dumps(
        {k: (r["status"], r["detail"]) for k, r in fails_p.items()}, indent=1
    )[:2000]
    dead = fails_p["V5"]["evidence"].get("dead_or_undeclared", {})
    assert dead == {404: ["/releases/catalog.jsonld"]}, json.dumps(dead, indent=1)


def test_result_rows_are_written_as_json(tmp_path: Path) -> None:
    work_dir, pub, store = _build_candidate(tmp_path)
    suite = rv.run_suite(_ctx(work_dir, pub, store))
    out = tmp_path / "results"
    written = rv.write_results(suite, out)
    assert len(written) == len(rv.CHECKS_S) + 1
    (suite_doc,) = list(out.glob("suite-S-*.json"))
    doc = json.loads(suite_doc.read_text())
    assert doc["schema"] == rv.RESULT_SCHEMA
    for path in out.glob("S-V*.json"):
        row = json.loads(path.read_text())
        assert row["status"] in ("pass", "fail", "skip")
        assert {"check", "mode", "status", "detail", "duration"} <= set(row)
        assert row["origin_kind"] == "tree"


# --------------------------------------------------------------------------- #
# The seeded-defect catalog — one planted defect per check (deliverable 11)   #
# --------------------------------------------------------------------------- #


def test_v1_fails_on_a_tampered_artifact(tmp_path: Path) -> None:
    work_dir, pub, store = _build_candidate(tmp_path)
    integrity = json.loads((work_dir / f"releases/{pub}/integrity_manifest.json").read_bytes())
    victim = next(a["path"] for a in integrity["artifacts"] if a["path"].startswith("r/"))
    p = work_dir / victim
    p.write_bytes(p.read_bytes() + b"tampered")
    # the tampered local bytes are what the tree origin serves
    row = rv.check_v1(_ctx(work_dir, pub, store))
    assert row["status"] == "fail"
    assert row["evidence"]["validation_state"] == "incomplete" or row["evidence"]["mismatched"]


def test_v1_v_tree_links_resolve_against_the_served_base(tmp_path: Path) -> None:
    """D-P37.65a-18 — the v/<pub>/ namespace fix: a v/ page serves at the
    site root, so its root-absolute hrefs resolve INSIDE the ``v/<pub>/``
    tree (the work/ root never held those bytes — the blind spot that
    counted 13.4M machinery links as unresolved on p-9624930d), while
    ``/r/``/``/s/``/``/releases/`` routes keep their staged prefixes at
    the work root and a relative href stays inside the v/ tree."""
    work_dir, pub, store = _build_candidate(tmp_path)
    vroot = work_dir / "v" / pub
    (vroot / "favicon.svg").write_text("<svg></svg>\n", encoding="utf-8")
    probe = vroot / "v1-ns-probe" / "index.html"
    sibling = vroot / "v1-ns-probe" / "sibling" / "index.html"
    sibling.parent.mkdir(parents=True)
    sibling.write_text("<!DOCTYPE html><html><body>sibling</body></html>", encoding="utf-8")
    probe.write_text(
        "<!DOCTYPE html><html><body>"
        '<a href="/favicon.svg">icon</a>'
        '<a href="/_astro/app.css">css</a>'
        '<a href="sibling/">sibling</a>'
        f'<a href="/r/{pub}/">records</a>'
        f'<a href="/s/{pub}/">snapshot</a>'
        f'<a href="/releases/{pub}/">release</a>'
        "</body></html>",
        encoding="utf-8",
    )
    row = rv.check_v1(_ctx(work_dir, pub, store))
    assert row["status"] == "pass", json.dumps(row["evidence"], indent=1)[:4000]
    assert row["evidence"]["validation_state"] == "complete"
    assert row["evidence"]["failures_total"] == 0


def test_v1_v_tree_missing_asset_still_fails(tmp_path: Path) -> None:
    """The served-base fix never masks a genuinely dead v/ link —
    ``/gone.css`` resolves inside ``v/<pub>/`` where no such file
    exists, and ``failures_total`` carries the honest count the [:20]
    ``validation_failures`` sample truncates."""
    work_dir, pub, store = _build_candidate(tmp_path)
    vroot = work_dir / "v" / pub
    probe = vroot / "v1-ns-probe" / "index.html"
    probe.parent.mkdir(parents=True)
    probe.write_text(
        '<!DOCTYPE html><html><body><a href="/gone.css">gone</a></body></html>',
        encoding="utf-8",
    )
    row = rv.check_v1(_ctx(work_dir, pub, store))
    assert row["status"] == "fail"
    ev = row["evidence"]
    assert ev["failures_total"] >= 1
    assert len(ev["validation_failures"]) == min(20, ev["failures_total"])
    # the failure names the page's tree path and the SERVED route —
    # the link crawl reports the site route, not the resolved file
    assert any("(route /gone.css/)" in f for f in ev["validation_failures"])


@pytest.mark.parametrize(("refusals", "expected"), [(2, 200), (9, 429)])
def test_http_fetcher_waits_out_the_page_limit(refusals: int, expected: int) -> None:
    """ADR-267: a 429 is waited out as ``Retry-After`` says, a bounded number
    of times; one that persists comes back as a 429, which no check passes."""
    seen: list[str] = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            seen.append(self.path)
            refused = len(seen) <= refusals
            self.send_response(429 if refused else 200)
            if refused:
                self.send_header("Retry-After", "7")
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"ok")

        def log_message(self, format: str, *args: Any) -> None:
            pass

    waits: list[float] = []
    with http.server.HTTPServer(("127.0.0.1", 0), Handler) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        fetcher = rv.HttpFetcher(f"http://127.0.0.1:{server.server_port}", sleep=waits.append)
        assert fetcher.get("/place/").status == expected
        server.shutdown()
    assert waits == [7.0] * min(refusals, rv.RATE_LIMIT_WAITS)
    assert len(seen) == len(waits) + 1


@pytest.mark.parametrize(
    ("headers", "seconds"),
    [({}, 60.0), ({"retry-after": "5"}, 5.0), ({"Retry-After": "soon"}, 60.0)]
    + [({"Retry-After": "0"}, 1.0), ({"Retry-After": "86400"}, rv.RATE_LIMIT_MAX_WAIT_S)],
)
def test_retry_after_is_bounded(headers: dict[str, str], seconds: float) -> None:
    assert rv._retry_after_seconds(headers) == seconds


class _CountingFetcher:
    """Wraps the tree origin: counts GETs per route and can serve one
    route's bytes tampered (the served-hash leg alone sees it — the local
    tree, and so ``validate_release``, stays intact)."""

    def __init__(self, inner: Any, tamper: str | None = None) -> None:
        self.inner = inner
        self.tamper = tamper
        self.gets: dict[str, int] = {}

    def get(self, path: str) -> rv.FetchResult:
        self.gets[path] = self.gets.get(path, 0) + 1
        res = self.inner.get(path)
        if path == self.tamper and res.status == 200:
            return rv.FetchResult(res.status, res.headers, res.body + b"tampered")
        return res


def _small_record_artifact(work_dir: Path, pub: str) -> str:
    integrity = json.loads((work_dir / f"releases/{pub}/integrity_manifest.json").read_bytes())
    return next(
        str(a["path"])
        for a in integrity["artifacts"]
        if str(a["path"]).startswith(f"r/{pub}/")
        and int(a.get("byte_size") or 0) < rv.SMALL_ARTIFACT_BYTES
    )


def test_v1_s_mode_fetches_each_artifact_at_most_once(tmp_path: Path) -> None:
    """A small ``r/<pub>/`` record file is in both halves of the S-mode
    selection (every artifact < 1 MiB, and the record-file sample pool) —
    it is fetched + hashed once, and ``artifacts_fetched`` never exceeds
    ``artifacts_total`` (the eighth re-cut's 474,189 > 464,973)."""
    work_dir, pub, store = _build_candidate(tmp_path)
    victim = _small_record_artifact(work_dir, pub)
    base = _ctx(work_dir, pub, store)
    counting = _CountingFetcher(base.fetcher)
    row = rv.check_v1(dataclasses.replace(base, fetcher=counting))
    assert row["status"] == "pass", json.dumps(row["evidence"], indent=1)[:4000]
    ev = row["evidence"]
    integrity = json.loads((work_dir / f"releases/{pub}/integrity_manifest.json").read_bytes())
    manifest_paths = {f"/{a['path']}" for a in integrity["artifacts"]}
    artifact_gets = {p: n for p, n in counting.gets.items() if p in manifest_paths}
    assert counting.gets[f"/{victim}"] == 1
    assert max(artifact_gets.values()) == 1, artifact_gets
    # every artifact is small in the fixture → all fetched, each once
    assert ev["artifacts_fetched"] == ev["artifacts_total"] == len(artifact_gets)
    # the overlap is real in this fixture and recorded, not silent
    assert ev["sample_picks_already_small"] >= 1
    assert ev["sample_picks_already_small"] <= ev["sample_picks"]
    assert f"{ev['artifacts_fetched']}/{ev['artifacts_total']}" in row["detail"]


def test_v1_s_mode_dedupe_still_detects_a_served_mismatch(tmp_path: Path) -> None:
    """The dedupe drops only the second fetch — a small record file
    served with the wrong bytes still fails V1, named exactly once."""
    work_dir, pub, store = _build_candidate(tmp_path)
    victim = _small_record_artifact(work_dir, pub)
    base = _ctx(work_dir, pub, store)
    counting = _CountingFetcher(base.fetcher, tamper=f"/{victim}")
    row = rv.check_v1(dataclasses.replace(base, fetcher=counting))
    assert row["status"] == "fail"
    assert row["evidence"]["validation_state"] == "complete"  # served-hash leg alone
    assert row["evidence"]["mismatched"] == [victim]
    assert counting.gets[f"/{victim}"] == 1


def test_v1_s_mode_large_artifacts_keep_the_stratified_sample(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With the size threshold lowered so every artifact is "large", the
    selection is the stratified sample alone — the union semantics keep
    the sample's picks (non-record large files included) unchanged."""
    work_dir, pub, store = _build_candidate(tmp_path)
    monkeypatch.setattr(rv, "SMALL_ARTIFACT_BYTES", 0)
    integrity = json.loads((work_dir / f"releases/{pub}/integrity_manifest.json").read_bytes())
    paths = [str(a["path"]) for a in integrity["artifacts"]]
    want = rv._stratified_sample(paths, rv.SAMPLE_RATE)
    base = _ctx(work_dir, pub, store)
    counting = _CountingFetcher(base.fetcher)
    row = rv.check_v1(dataclasses.replace(base, fetcher=counting))
    ev = row["evidence"]
    assert ev["artifacts_fetched"] == len(want) == ev["sample_picks"]
    assert ev["sample_picks_already_small"] == 0
    assert sorted(p for p in counting.gets if p.lstrip("/") in set(paths)) == sorted(
        f"/{p}" for p in want
    )


def test_v2_fails_on_an_unpushed_commit(tmp_path: Path) -> None:
    work_dir, pub, store = _build_candidate(tmp_path)
    row = rv.check_v2(_ctx(work_dir, pub, store, pushed=False))
    assert row["status"] == "fail"
    assert any("pushed" in f for f in row["evidence"]["failures"])


def test_v2_fails_on_a_non_production_environment(tmp_path: Path) -> None:
    """V2's environment=production rule — a descriptor minted for staging
    fails (it also fails V1's integrity leg, since the pub no longer
    recomputes — the defect is genuinely blocking)."""
    export = _write_export(tmp_path / "export")
    work_dir = tmp_path / "rel"
    build = build_release(
        export,
        work_dir,
        descriptor_version=2,
        label=LABEL,
        environment="staging",  # ← the defect
        code_commit=COMMIT,
        code_tree="clean",
        built_at=T0,
        ontology_generated_sha256="b" * 64,
        evaluation={"status": "deferred"},
    )
    pub = build.publication_id
    site_release = json.loads((work_dir / f"releases/{pub}/release.json").read_bytes())
    _write_site_tree(work_dir, pub, site_release)
    store = _write_registry(tmp_path / "relroot", pub, promoted=False)
    row = rv.check_v2(_ctx(work_dir, pub, store))
    assert row["status"] == "fail"
    assert any("environment" in f for f in row["evidence"]["failures"])


def test_v3_fails_on_an_unlisted_route(tmp_path: Path) -> None:
    work_dir, pub, store = _build_candidate(tmp_path)
    (work_dir / "v" / pub / "internal").mkdir(parents=True)
    (work_dir / "v" / pub / "internal" / "index.html").write_text("<html>x</html>")
    row = rv.check_v3(_ctx(work_dir, pub, store))
    assert row["status"] == "fail"
    assert any("internal" in f for f in row["evidence"]["failures"])


def test_v3_fails_when_a_denied_route_answers(tmp_path: Path) -> None:
    work_dir, pub, store = _build_candidate(tmp_path)
    # seed /curate/ inside the snapshot tree — it answers on staging, where
    # nothing gates (the allow-list check on v/ stays clean: the route is
    # planted under s/ where the denied probe still hits it? — no: denied
    # probes are site-root routes; plant it in v/).
    (work_dir / "v" / pub / "curate").mkdir(parents=True)
    (work_dir / "v" / pub / "curate" / "index.html").write_text("<html>curate</html>")
    row = rv.check_v3(_ctx(work_dir, pub, store))
    assert row["status"] == "fail"
    assert any("/curate/" in f for f in row["evidence"]["failures"])


def test_v3_allows_the_page_index_withdrawal_index(tmp_path: Path) -> None:
    """D-P37.65a-4 (P37.65a finding 1) — ``s/<pub>/page_index.json`` is the
    J3 §8.1 withdrawal index ``assemble_site_trees`` emits: V3's effective
    ``s/`` allow-list names it (allow-listed, never ``required``), while an
    actually-unlisted top-level entry still fails the same check."""
    work_dir, pub, store = _build_candidate(tmp_path)
    sroot = work_dir / "s" / pub
    assert (sroot / "page_index.json").is_file()  # the fixture emits it like the pipeline
    row = rv.check_v3(_ctx(work_dir, pub, store))
    assert row["status"] == "pass", row["evidence"]["failures"]
    (sroot / "unlisted").mkdir()
    (sroot / "unlisted" / "index.html").write_text("<html>x</html>")
    row = rv.check_v3(_ctx(work_dir, pub, store))
    assert row["status"] == "fail"
    assert any("unlisted" in f for f in row["evidence"]["failures"])


def test_v4_fails_on_a_missing_stamp(tmp_path: Path) -> None:
    work_dir, pub, store = _build_candidate(tmp_path)
    victim = work_dir / "v" / pub / "index.html"
    victim.write_text(victim.read_text().replace('name="sig-release"', 'name="x-release"'))
    row = rv.check_v4(_ctx(work_dir, pub, store))
    assert row["status"] == "fail"
    assert any("sig-release" in f for f in row["evidence"]["failures"])


def test_v4_fails_on_a_wrong_release_header(tmp_path: Path) -> None:
    work_dir, pub, store = _build_candidate(tmp_path)
    ctx = _ctx(work_dir, pub, store)
    ctx.fetcher = rv.TreeFetcher(
        work_dir,
        pub,
        staging=True,
        release_header=f"{LABEL} p-{'9' * 64}",  # the revision env drifts
    )
    row = rv.check_v4(ctx)
    assert row["status"] == "fail"
    assert any("X-SIG-Release" in f for f in row["evidence"]["failures"])


def test_v4_fails_on_a_wrong_datapackage_describedby(tmp_path: Path) -> None:
    """D-P37.65a-9: the P35.39 datapackage describedby must resolve to the
    candidate's own overlay route — a drift to another publication's is
    flagged, never exempted (the target is verified by contract, not
    fetched: the file cannot exist pre-activation)."""
    work_dir, pub, store = _build_candidate(tmp_path)
    victim = work_dir / "s" / pub / "index.html"
    victim.write_text(
        victim.read_text().replace(
            f"/releases/{pub}/datapackage.json",
            f"/releases/p-{'0' * 64}/datapackage.json",
        )
    )
    row = rv.check_v4(_ctx(work_dir, pub, store))
    assert row["status"] == "fail"
    assert any("datapackage" in f for f in row["evidence"]["failures"])


def test_v5_fails_on_a_containment_escape(tmp_path: Path) -> None:
    work_dir, pub, store = _build_candidate(tmp_path)
    victim = work_dir / "s" / pub / "index.html"
    victim.write_text(victim.read_text().replace("</main>", '</main><a href="/map/">escape</a>'))
    row = rv.check_v5(_ctx(work_dir, pub, store))
    assert row["status"] == "fail"
    assert row["evidence"]["containment_escapes"]


def test_v5_fails_on_a_dead_link(tmp_path: Path) -> None:
    work_dir, pub, store = _build_candidate(tmp_path)
    victim = work_dir / "v" / pub / "index.html"
    victim.write_text(
        victim.read_text().replace("</main>", '</main><a href="/no-such-route/">dead</a>')
    )
    row = rv.check_v5(_ctx(work_dir, pub, store))
    assert row["status"] == "fail"
    assert "404" in json.dumps(row["evidence"]["dead_or_undeclared"])


def test_v5_resolves_activation_overlay_routes_by_contract(tmp_path: Path) -> None:
    """D-P37.65a-9/-11: the releases index + the pub-parametric overlay
    objects (``releases/<pub>/{datapackage.json,catalog.jsonld}``) cannot
    exist in the pre-activation staged tree by design — S-mode resolves
    them by contract and counts them in ``contract_resolved``, never
    silent. A non-overlay sibling still fails."""
    work_dir, pub, store = _build_candidate(tmp_path)
    victim = work_dir / "v" / pub / "index.html"
    victim.write_text(
        victim.read_text().replace(
            "</main>",
            '</main><a href="/releases/">all releases</a>'
            f'<a href="/releases/{pub}/datapackage.json">dp</a>'
            f'<a href="/releases/{pub}/catalog.jsonld">cat</a>',
        )
    )
    row = rv.check_v5(_ctx(work_dir, pub, store))
    assert row["status"] == "pass", row["evidence"].get("failures")
    resolved = row["evidence"]["contract_resolved"]
    assert f"/releases/{pub}/datapackage.json" in resolved
    assert f"/releases/{pub}/catalog.jsonld" in resolved
    # the bare index route is overlay-owned — the conf generation serves
    # releases/index.html, so the directory link resolves by the same
    # contract (D-P37.65a-11). The fixture's conf overrides already answer
    # /releases/ with 200, so the unit check binds the contract directly.
    assert rv._overlay_or_shell_route("/releases/", mode="S")
    assert rv._overlay_or_shell_route("/releases/catalog.jsonld", mode="S")
    assert not rv._overlay_or_shell_route("/releases/", mode="P")
    assert not rv._overlay_or_shell_route("/releases/missing.json", mode="S")
    # a non-overlay sibling under the same dir still fails
    victim.write_text(
        victim.read_text().replace("</main>", '</main><a href="/releases/missing.json">x</a>')
    )
    row = rv.check_v5(_ctx(work_dir, pub, store))
    assert row["status"] == "fail"


def test_v5_referrer_sets_are_resident_bounded(tmp_path: Path) -> None:
    """D-P37.65a-8 (P37.65a finding 5) — referrer accumulation keeps only
    the ``cap`` smallest witnesses: the exact prefix
    ``sorted(full_set)[:cap]``, with the full referrer set never resident
    (O(routes), not O(edges)). Duplicates and late arrivals never grow the
    window."""
    referrers = [f"/v/p-x/page-{i:05d}/" for i in range(2_000)]
    rng = random.Random(20261125)
    rng.shuffle(referrers)
    bag: dict[str, list[str]] = {}
    for ref in referrers + referrers:  # duplicates ride along
        rv._witness_add(bag, "/target/", ref)
    assert bag["/target/"] == sorted(set(referrers))[: rv._WITNESS_CAP]
    assert len(bag["/target/"]) == rv._WITNESS_CAP
    # the cap-1 form — the containment min-referrer
    one: dict[str, list[str]] = {}
    for ref in referrers:
        rv._witness_add(one, "/target/", ref, cap=1)
    assert one["/target/"] == [min(referrers)]


def test_v5_escape_witnesses_stay_bounded(tmp_path: Path) -> None:
    """A dead route linked from more pages than the witness cap still
    fails — bounded accumulation drops only *redundant* referrers, never
    the violation; the recorded escape witness is the smallest referrer."""
    work_dir, pub, store = _build_candidate(tmp_path)
    for rel in ("index.html", "map/index.html", "search/index.html"):
        page = work_dir / "s" / pub / rel
        page.write_text(
            page.read_text(encoding="utf-8").replace(
                "</main>", '</main><a href="/gone/">escape</a>'
            ),
            encoding="utf-8",
        )
    row = rv.check_v5(_ctx(work_dir, pub, store))
    assert row["status"] == "fail"
    # containment leg: one escape, witnessed by the smallest s/ referrer
    escapes = row["evidence"]["containment_escapes"]
    assert escapes == [f"/s/{pub}/ → /gone/"], escapes
    # dead-link leg: the same route still surfaces as dead, not dropped
    assert "/gone/" in row["evidence"]["dead_or_undeclared"].get(404, [])


def test_html_files_streams_in_sorted_order(tmp_path: Path) -> None:
    """``_html_files`` is a lazy iterator — never the materialised
    whole-corpus list — in full-path string order: a directory's
    children rank under ``<name>/`` (``.`` sorts before ``/``), non-HTML
    files are skipped, absent roots contribute nothing."""
    root = tmp_path / "s" / "p-x"
    (root / "a").mkdir(parents=True)
    (root / "a" / "b.html").write_text("x")
    (root / "a.txt.html").write_text("x")  # sorts before a/'s children
    (root / "z.html").write_text("x")
    (root / "notes.txt").write_text("x")
    result = rv._html_files(root, tmp_path / "v" / "p-x")  # v/ absent
    assert iter(result) is result  # an iterator, not a list
    assert [p.relative_to(root).as_posix() for p in result] == [
        "a.txt.html",
        "a/b.html",
        "z.html",
    ]
    # a second call re-walks — the consumed iterator is honestly spent
    assert not list(result)


#: Sibling names whose characters sort below ``/`` (``-``, ``+``, ``,``,
#: space, ``!``, ``.``) next to a same-stem directory, plus dotfiles — the
#: shapes where full-path string order and ``Path`` (parts) order part.
#: All lower-case: the fixture must not collide on a case-insensitive FS.
_TRICKY_TREE = (
    "a/b.html",
    "a/b-c/d.html",
    "a/b.html.d/e.html",
    "a/b/c.html",
    "a-b.html",
    "a-b/x.html",
    "a+b.html",
    "a+b/x.html",
    "a,b.html",
    "a,b/x.html",
    "a b.html",
    "a!.html",
    "a.b.html",
    "a.b/x.html",
    "a.html",
    "a0.html",
    ".hid.html",
    ".hid/x.html",
    "_z.html",
    "~t/x.html",
    "b.html",
    "a/notes.txt",
    "a-b/notes.txt",
)


def test_walk_sorted_yields_sorted_full_posix_path_order(tmp_path: Path) -> None:
    """``_walk_sorted`` streams per directory yet yields exactly
    ``sorted()`` over the full relative POSIX path strings — the order
    its docstring promises — on names where a per-directory key could
    drift from it."""
    root = tmp_path / "tree"
    for rel in _TRICKY_TREE:
        f = root / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("x")
    walked = [p.relative_to(root).as_posix() for p in rv._walk_sorted(root)]
    expected = sorted(r for r in _TRICKY_TREE if r.endswith(".html"))
    assert walked == expected
    # the tricky pairs, literally: '-', '+', ',', ' ', '!', '.' all rank
    # below '/', so each name precedes the same-stem directory's subtree
    for before in ("a-b.html", "a+b.html", "a,b.html", "a b.html", "a!.html", "a.b.html"):
        assert walked.index(before) < walked.index("a/b.html"), before
    assert walked.index("a/b-c/d.html") < walked.index("a/b.html")
    assert walked.index("a/b.html.d/e.html") < walked.index("a/b/c.html")
    assert walked[0] == ".hid.html" and walked[1] == ".hid/x.html"
    # ... and it is deliberately NOT ``sorted(rglob)``'s parts order
    by_parts = [
        p.relative_to(root).as_posix()
        for p in sorted(root.rglob("*"))
        if p.is_file() and p.suffix == ".html"
    ]
    assert sorted(by_parts) == walked and by_parts != walked


_RANDOM_NAMES = ("a", "a-b", "a+b", "a,b", "a.b", "a b", "a!", "a0", ".h", "_z", "~t", "b")


def _random_tree(rng: random.Random, base: Path, depth: int) -> list[Path]:
    """Build a random tree of ``.html`` files under ``base`` over the
    tricky alphabet; return the files written."""
    out: list[Path] = []
    for n in rng.sample(_RANDOM_NAMES, rng.randint(1, 6)):
        if depth < 3 and rng.random() < 0.5:
            (base / n).mkdir(exist_ok=True)
            out.extend(_random_tree(rng, base / n, depth + 1))
        elif not (base / f"{n}.html").exists():
            (base / f"{n}.html").write_text("x")
            out.append(base / f"{n}.html")
    return out


def test_walk_sorted_matches_sorted_on_random_trees(tmp_path: Path) -> None:
    """Randomised trees over the tricky alphabet — the per-directory key
    never drifts from ``sorted()`` of full paths, at any depth."""
    rng = random.Random(1365)
    for trial in range(40):
        root = tmp_path / f"t{trial}"
        root.mkdir()
        files = [p.relative_to(root).as_posix() for p in _random_tree(rng, root, 0)]
        walked = [p.relative_to(root).as_posix() for p in rv._walk_sorted(root)]
        assert walked == sorted(files), trial


def test_v11_fails_on_a_script_tag(tmp_path: Path) -> None:
    work_dir, pub, store = _build_candidate(tmp_path)
    victim = work_dir / "v" / pub / "index.html"
    victim.write_text(
        victim.read_text().replace("</body>", '<script src="/_astro/x.js"></script></body>')
    )
    row = rv.check_v11(_ctx(work_dir, pub, store))
    assert row["status"] == "fail"
    assert row["evidence"]["legs"]["zero_js"] == "fail"


def test_v11_fails_on_an_oversized_content_page(tmp_path: Path) -> None:
    work_dir, pub, store = _build_candidate(tmp_path)
    victim = work_dir / "v" / pub / "index.html"
    victim.write_text(victim.read_text() + "<!--" + "x" * 200_000 + "-->")
    row = rv.check_v11(_ctx(work_dir, pub, store))
    assert row["status"] == "fail"
    assert row["evidence"]["budget_violations"]


# --------------------------------------------------------------------------- #
# D-P37.65a-13 machinery — the measured_gaps consumer + the zero_js          #
# allow-list (ADR-254, ADR-224)                                                #
# --------------------------------------------------------------------------- #


def _record_page_path(work_dir: Path, pub: str) -> Path:
    """One emitted T0 record dossier — ``/r/<pub>/c/<comp>/entity/<t>/<id>/``."""
    page = work_dir / "r" / pub / "c" / "sig_graph" / "entity" / "camera" / "ent-1" / "index.html"
    assert page.is_file(), "the fixture release emits record pages"
    return page


def test_v11_records_a_measured_gap_for_a_bound_record_page(tmp_path: Path) -> None:
    """ADR-254: an ``/r/**``-class record page over the ratified 153,600 B
    ceiling but under the recorded 4,194,304 B regression bound is a
    recorded measured-gap — reported loud in evidence, never a violation."""
    work_dir, pub, store = _build_candidate(tmp_path)
    victim = _record_page_path(work_dir, pub)
    victim.write_text(victim.read_text() + "<!--" + "x" * 200_000 + "-->")
    row = rv.check_v11(_ctx(work_dir, pub, store))
    assert row["status"] == "pass", row["evidence"].get("budget_violations")
    assert row["evidence"]["legs"]["budgets"] == "pass"
    ev = row["evidence"]
    assert ev["measured_gaps_recorded"] == 1
    (report,) = ev["measured_gap_reports"]
    assert report["route"] == f"/r/{pub}/c/sig_graph/entity/camera/ent-1/"
    assert report["metric"] == "documentMaxBytes"
    assert report["ratified"] == 153600 and report["bound"] == 4194304
    assert report["deferral"] == "D-P37.65a-13"
    (gap_row,) = [r for r in ev["measured_gap_rows"] if r["route"] == "/r/**"]
    assert gap_row["pages_bound"] == 2  # both fixture record pages bind
    assert gap_row["pages_over_ratified"] == 1
    assert gap_row["max_measured"] > 153600


def test_v11_fails_a_record_page_over_the_regression_bound(tmp_path: Path) -> None:
    """The recorded bound is the hard gate — a record page exceeding
    ``regression_bound`` fails; the ratified ceiling is still reported."""
    work_dir, pub, store = _build_candidate(tmp_path)
    victim = _record_page_path(work_dir, pub)
    victim.write_text(victim.read_text() + "<!--" + "x" * 4_200_000 + "-->")
    row = rv.check_v11(_ctx(work_dir, pub, store))
    assert row["status"] == "fail"
    assert row["evidence"]["legs"]["budgets"] == "fail"
    violations = row["evidence"]["budget_violations"]
    assert any("regression bound" in v and "D-P37.65a-13" in v for v in violations)
    assert row["evidence"]["measured_gaps_recorded"] == 0


def test_v11_fails_an_oversized_r_index_page_the_gap_does_not_cover(
    tmp_path: Path,
) -> None:
    """The ceiling still governs uncovered pages: the ``/r/**`` row binds
    the per-record dossier family only — a compartment index page over
    153,600 B fails the ratified ceiling verbatim (ADR-254 decision 2)."""
    work_dir, pub, store = _build_candidate(tmp_path)
    victim = work_dir / "r" / pub / "c" / "sig_graph" / "index.html"
    assert victim.is_file()
    victim.write_text(victim.read_text() + "<!--" + "x" * 200_000 + "-->")
    row = rv.check_v11(_ctx(work_dir, pub, store))
    assert row["status"] == "fail"
    assert row["evidence"]["legs"]["budgets"] == "fail"
    violations = row["evidence"]["budget_violations"]
    assert any(
        f"/r/{pub}/c/sig_graph/" in v and "153600" in v and "ceiling" in v for v in violations
    )


# ADR-257 — national release-tree class rows bind through the page-type
# manifest's classifying pattern (a page in another class keeps the ceiling).


def _classified_page(work_dir: Path, pub: str, route: str, pattern: str, pad: int) -> None:
    """Emit ``route`` in both site trees, padded by ``pad`` bytes, and list it
    in each tree's ``page-types.json`` under ``pattern`` (type T1)."""
    for ns in ("v", "s"):
        root = work_dir / ns / pub
        page = root / route.strip("/") / "index.html"
        page.parent.mkdir(parents=True, exist_ok=True)
        page.write_text(
            (root / "index.html").read_text() + "<!--" + "x" * pad + "-->", encoding="utf-8"
        )
        manifest = json.loads((root / "page-types.json").read_text())
        manifest["routes"].append({"path": route, "type": "T1", "pattern": pattern})
        (root / "page-types.json").write_text(json.dumps(manifest), encoding="utf-8")


def test_v11_binds_a_release_tree_class_row_by_the_manifest_pattern(tmp_path: Path) -> None:
    work_dir, pub, store = _build_candidate(tmp_path)
    _classified_page(work_dir, pub, "/sources/sort/claims/asc/", "/sources/sort/**", 200_000)
    row = rv.check_v11(_ctx(work_dir, pub, store))
    assert row["evidence"]["legs"]["budgets"] == "pass", row["evidence"]["budget_violations"]
    reports = [
        r for r in row["evidence"]["measured_gap_reports"] if r["deferral"] == "D-P37.65a-30"
    ]
    assert {r["route"] for r in reports} == {
        "/sources/sort/claims/asc/",
        f"/s/{pub}/sources/sort/claims/asc/",
    }
    assert {r["bound"] for r in reports} == {245000}


def test_v11_fails_a_release_tree_class_page_over_its_bound(tmp_path: Path) -> None:
    work_dir, pub, store = _build_candidate(tmp_path)
    _classified_page(work_dir, pub, "/sources/sort/claims/asc/", "/sources/sort/**", 260_000)
    row = rv.check_v11(_ctx(work_dir, pub, store))
    assert row["evidence"]["legs"]["budgets"] == "fail"
    assert any(
        "/sources/sort/claims/asc/" in v and "245000" in v and "D-P37.65a-30" in v
        for v in row["evidence"]["budget_violations"]
    )


def test_v11_keeps_the_ceiling_on_a_page_in_another_class(tmp_path: Path) -> None:
    """``/sources/sort/x/`` classified by a different pattern is not the
    ``/sources/sort/**`` class: the manifest decides, never a path prefix."""
    work_dir, pub, store = _build_candidate(tmp_path)
    _classified_page(work_dir, pub, "/sources/sort/", "/sources/*/", 200_000)
    row = rv.check_v11(_ctx(work_dir, pub, store))
    assert row["evidence"]["legs"]["budgets"] == "fail"
    assert any(
        v.startswith("/sources/sort/:") and "153600" in v
        for v in row["evidence"]["budget_violations"]
    )


@pytest.mark.parametrize(
    ("pattern", "route", "matches"),
    [
        ("/releases/*/data/**", "/releases/p-abc/data/", True),
        ("/releases/*/data/**", "/releases/p-abc/data/catalog/", True),
        ("/releases/*/data/**", "/releases/p-abc/", False),
        ("/dossier/**/sources/", "/dossier/usa/ok/sources/", True),
        ("/dossier/**/sources/", "/dossier/sources/", True),
        ("/dossier/**/sources/", "/dossier/usa/sources/sort/name/", False),
        ("/dossier/**/sources/sort/*/", "/dossier/unresolved/sources/sort/conflicts/", True),
        ("/dossier/**/sources/sort/*/", "/dossier/unresolved/sources/sort/a/page/2/", False),
        ("/sources/sort/**", "/sources/sort/", True),
        ("/sources/sort/**", "/sources/by/status/", False),
        ("/watch/**", "/watch/item/w-1/", True),
        ("/sources/*/", "/sources/a/b/", False),
    ],
)
def test_registry_pattern_matches_mirrors_the_site_registry(
    pattern: str, route: str, matches: bool
) -> None:
    assert rv._registry_pattern_matches(pattern, route) is matches


def test_gap_class_binding_prefers_the_manifest_and_keeps_the_r_binder() -> None:
    assert rv._gap_route_binds("/watch/**", "/watch/item/w-1/", "/watch/**")
    assert not rv._gap_route_binds("/sources/sort/**", "/sources/sort/", "/sources/*/")
    assert rv._gap_route_binds("/sources/sort/**", "/sources/sort/", None)  # glob fallback
    # /r/** keeps ADR-254's record-dossier binder, whatever the pattern says
    assert not rv._gap_route_binds("/r/**", "/r/p-abc/c/x/", None)
    assert rv._gap_route_binds("/r/**", "/r/p-abc/c/x/entity/camera/e-1/", None)
    assert rv._gap_route_binds("/data/", "/data/") and not rv._gap_route_binds("/data/", "/x/")


def test_v11_admits_allow_listed_kit_modules_on_t1(tmp_path: Path) -> None:
    """The ``/_kit/sig-*.js`` module mounts ADR-224 admits page-locally on
    T1 — the leg consults ``t1-module-entries.json``, never its own copy."""
    work_dir, pub, store = _build_candidate(tmp_path)
    victim = work_dir / "v" / pub / "index.html"  # route "/" is T1 in the manifest
    kit = "".join(
        f'<script type="module" src="{src}"></script>'
        for src in (
            "/_kit/sig-cite.js",
            "/_kit/sig-copy.js",
            "/_kit/sig-details.js",
            "/_kit/sig-table.js",
        )
    )
    victim.write_text(victim.read_text().replace("</body>", f"{kit}</body>"))
    row = rv.check_v11(_ctx(work_dir, pub, store))
    assert row["evidence"]["legs"]["zero_js"] == "pass", row["evidence"]["zero_js_violations"]
    assert row["evidence"]["t1_module_entries"] == 6


def test_v11_fails_an_unlisted_module_src_on_t1(tmp_path: Path) -> None:
    """A ``type="module"`` src not in the allow-list is still a violation
    on T1 — allow-list blindness was the defect, not allow-list breadth."""
    work_dir, pub, store = _build_candidate(tmp_path)
    victim = work_dir / "v" / pub / "index.html"
    victim.write_text(
        victim.read_text().replace(
            "</body>", '<script type="module" src="/_kit/sig-evil.js"></script></body>'
        )
    )
    row = rv.check_v11(_ctx(work_dir, pub, store))
    assert row["status"] == "fail"
    assert row["evidence"]["legs"]["zero_js"] == "fail"
    assert any("sig-evil.js" in v for v in row["evidence"]["zero_js_violations"])


def test_v11_fails_an_inline_script_on_t1(tmp_path: Path) -> None:
    """An inline body hashing to no recorded Astro bootstrap is still a
    violation on T1."""
    work_dir, pub, store = _build_candidate(tmp_path)
    victim = work_dir / "v" / pub / "index.html"
    victim.write_text(victim.read_text().replace("</body>", "<script>void 0</script></body>"))
    row = rv.check_v11(_ctx(work_dir, pub, store))
    assert row["status"] == "fail"
    assert row["evidence"]["legs"]["zero_js"] == "fail"
    assert any("inline" in v for v in row["evidence"]["zero_js_violations"])


def test_v11_fails_a_non_module_src_on_t1(tmp_path: Path) -> None:
    """A classic (non-module) src'd script violates T1 even at an
    allow-listed path — only ``type="module"`` kit mounts are admitted."""
    work_dir, pub, store = _build_candidate(tmp_path)
    victim = work_dir / "v" / pub / "index.html"
    victim.write_text(
        victim.read_text().replace("</body>", '<script src="/_kit/sig-cite.js"></script></body>')
    )
    row = rv.check_v11(_ctx(work_dir, pub, store))
    assert row["status"] == "fail"
    assert row["evidence"]["legs"]["zero_js"] == "fail"


def _t1_mount(src: str, *, typ: str = "module") -> str:
    return f'type="{typ}" src="{src}"'


@pytest.mark.parametrize(
    ("src", "typ", "admitted"),
    [
        ("/s/p-1/_kit/sig-cite.js", "module", True),
        ("/_kit/sig-cite.js", "module", False),  # unprefixed on a snapshot page
        ("/s/p-2/_kit/sig-cite.js", "module", False),  # another publication's base
        ("/s/p-1/x/_kit/sig-cite.js", "module", False),  # a deeper prefix
        ("/s/p-1/_kit/sig-evil.js", "module", False),  # unregistered entry
        ("/s/p-1/s/p-1/_kit/sig-cite.js", "module", False),  # doubled base
        ("https://e.test/s/p-1/_kit/sig-cite.js", "module", False),
        ("/s/p-1/_kit/sig-cite.js", "text/javascript", False),
    ],
)
def test_t1_admission_on_a_snapshot_page_is_exactly_base_plus_entry(
    src: str, typ: str, admitted: bool
) -> None:
    got = rv._t1_script_admitted(
        _t1_mount(src, typ=typ), "", frozenset({"/_kit/sig-cite.js"}), frozenset(), base="/s/p-1"
    )
    assert got is admitted


def test_t1_admission_on_a_v_page_never_accepts_the_snapshot_base() -> None:
    entries = frozenset({"/_kit/sig-cite.js"})
    assert rv._t1_script_admitted(_t1_mount("/_kit/sig-cite.js"), "", entries, frozenset())
    assert not rv._t1_script_admitted(
        _t1_mount("/s/p-1/_kit/sig-cite.js"), "", entries, frozenset()
    )


def test_v11_admits_base_prefixed_kit_modules_on_a_snapshot_t1_page(tmp_path: Path) -> None:
    """``s/<pub>/`` pages emit ``/s/<pub>/_kit/…`` — the leg binds the page's
    own base, so the v/ form on an s/ page still fails."""
    work_dir, pub, store = _build_candidate(tmp_path)
    victim = work_dir / "s" / pub / "index.html"
    orig = victim.read_text()
    kit = f'<script type="module" src="/s/{pub}/_kit/sig-cite.js"></script>'
    victim.write_text(orig.replace("</body>", f"{kit}</body>"))
    row = rv.check_v11(_ctx(work_dir, pub, store))
    assert row["evidence"]["legs"]["zero_js"] == "pass", row["evidence"]["zero_js_violations"]
    bad = '<script type="module" src="/_kit/sig-cite.js"></script>'
    victim.write_text(orig.replace("</body>", f"{bad}</body>"))
    row = rv.check_v11(_ctx(work_dir, pub, store))
    assert row["evidence"]["legs"]["zero_js"] == "fail"


def test_v11_still_fails_an_allow_listed_src_on_t0(tmp_path: Path) -> None:
    """T0 ships no ``<script>`` of any kind — the kit allow-list is a T1
    admission only."""
    work_dir, pub, store = _build_candidate(tmp_path)
    victim = work_dir / "r" / pub / "index.html"
    assert victim.is_file()
    victim.write_text(
        victim.read_text().replace(
            "</body>",
            '<script type="module" src="/_kit/sig-cite.js"></script></body>',
        )
    )
    row = rv.check_v11(_ctx(work_dir, pub, store))
    assert row["status"] == "fail"
    assert row["evidence"]["legs"]["zero_js"] == "fail"
    assert any("T0" in v for v in row["evidence"]["zero_js_violations"])


def test_v11_fails_on_a_serious_axe_violation(tmp_path: Path) -> None:
    work_dir, pub, store = _build_candidate(tmp_path)
    bad_runner = lambda _url, paths: {  # noqa: E731
        p: [{"id": "color-contrast", "impact": "serious", "nodes": 2}] for p in paths
    }
    row = rv.check_v11(_ctx(work_dir, pub, store, axe_runner=bad_runner))
    assert row["status"] == "fail"
    assert row["evidence"]["legs"]["axe"] == "fail"


#: A credential-shaped literal the V12 seeded defect plants. Written as an
#: explicit concatenation so the file bytes never carry the contiguous key
#: shape — the repo secret gate (``AKIA[0-9A-Z]{16}``) scans literals;
#: ``find_secrets`` scans the fixture file the test writes at runtime and
#: sees the joined value.
FAKE_AWS_KEY = "AKIA" + "IOSFODNN7EXAMPLE"


def test_v12_fails_on_a_secret(tmp_path: Path) -> None:
    work_dir, pub, store = _build_candidate(tmp_path)
    victim = work_dir / "v" / pub / "sources" / "index.html"
    victim.write_text(victim.read_text() + FAKE_AWS_KEY)
    row = rv.check_v12(_ctx(work_dir, pub, store))
    assert row["status"] == "fail"
    assert row["evidence"]["hits"]


def _retired_aliases(monkeypatch: pytest.MonkeyPatch, *, released: bool = False) -> str:
    """Install a synthetic alias table (D-P37.65a-26) whose owner-redaction
    list holds one made-up token; returns that token. Never a real handle."""
    from policy import source_aliases as sa

    token = "owner_testacct"
    doc = {
        "schema": sa.ALIAS_SCHEMA,
        "redaction_aliases": {sa.digest_token(token): "[account withheld]"},
    }
    if released:
        doc["released_redactions"] = [{"digest": sa.digest_token(token), "adr": "ADR-256"}]
    aliases = sa._validate(doc, "fixture")
    monkeypatch.setattr(sa, "load_source_aliases", lambda path=None: aliases)
    return token


def test_v12_fails_on_a_retired_identifier_and_never_names_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    token = _retired_aliases(monkeypatch)
    work_dir, pub, store = _build_candidate(tmp_path)
    victim = work_dir / "v" / pub / "sources" / "index.html"
    victim.write_text(victim.read_text() + f"<p>Registry ({token} ArcGIS layer)</p>")
    row = rv.check_v12(_ctx(work_dir, pub, store))
    assert row["status"] == "fail"
    files = row["evidence"]["retired_identifier_files"]
    assert files == [f"v/{pub}/sources/index.html: 1 retired identifier(s)"]
    assert row["evidence"]["retired_identifier_files_total"] == 1
    assert token not in json.dumps(row)


def test_v12_scans_gzip_members_for_retired_identifiers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import gzip

    token = _retired_aliases(monkeypatch)
    work_dir, pub, store = _build_candidate(tmp_path)
    gz = work_dir / "r" / pub / "runs.jsonl.gz"
    gz.write_bytes(gzip.compress(f'{{"attribution": "by {token}"}}\n'.encode()))
    row = rv.check_v12(_ctx(work_dir, pub, store))
    assert row["status"] == "fail"
    assert row["evidence"]["retired_identifier_files"] == [
        f"r/{pub}/runs.jsonl.gz: 1 retired identifier(s)"
    ]


def test_v12_reads_sqlite_text_and_counts_binary_containers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import sqlite3

    token = _retired_aliases(monkeypatch)
    work_dir, pub, store = _build_candidate(tmp_path)
    db = work_dir / "r" / pub / "sites.sqlite"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE sites (id TEXT, operator TEXT, n INTEGER)")
    con.execute("INSERT INTO sites VALUES ('s1', ?, 3)", (f"{token}",))
    con.commit()
    con.close()
    (work_dir / "r" / pub / "sites.parquet").write_bytes(b"PAR1" + token.encode() + b"PAR1")
    row = rv.check_v12(_ctx(work_dir, pub, store))
    assert row["status"] == "fail"
    assert row["evidence"]["retired_identifier_files"] == [
        f"r/{pub}/sites.sqlite: 1 retired identifier(s)"
    ]
    assert row["evidence"]["binary_containers_not_scanned_for_retired"] >= 1


def test_v12_passes_a_released_redaction(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """ADR-256: a digest the operator ruled is not a handle no longer fails."""
    token = _retired_aliases(monkeypatch, released=True)
    work_dir, pub, store = _build_candidate(tmp_path)
    victim = work_dir / "v" / pub / "sources" / "index.html"
    victim.write_text(victim.read_text() + f"<p>{token}</p>")
    row = rv.check_v12(_ctx(work_dir, pub, store))
    assert row["status"] == "pass", row["evidence"]
    assert row["evidence"]["retired_identifier_files_total"] == 0


def test_v13_fails_on_an_unrendered_disclosure(tmp_path: Path) -> None:
    toml = tmp_path / "disclosures.toml"
    toml.write_text(
        'schema = "sig.disclosures/1"\n'
        "[[disclosures]]\n"
        f'id = "{DISCLOSURE_ID}"\n'
        f'text = "{DISCLOSURE_TEXT}"\n'
        'targets = ["/corrections/"]\n'
    )
    work_dir, pub, store = _build_candidate(
        tmp_path,
        disclosures=[{"id": DISCLOSURE_ID, "text": DISCLOSURE_TEXT}],
    )
    ctx = _ctx(work_dir, pub, store, disclosures_path=toml)
    row = rv.check_v13(ctx)
    assert row["status"] == "fail"
    assert any(DISCLOSURE_ID in f for f in row["evidence"]["failures"])


def test_v13_passes_when_the_disclosure_renders(tmp_path: Path) -> None:
    toml = tmp_path / "disclosures.toml"
    toml.write_text(
        'schema = "sig.disclosures/1"\n'
        "[[disclosures]]\n"
        f'id = "{DISCLOSURE_ID}"\n'
        f'text = "{DISCLOSURE_TEXT}"\n'
        'targets = ["/corrections/"]\n'
    )
    work_dir, pub, store = _build_candidate(
        tmp_path,
        disclosures=[{"id": DISCLOSURE_ID, "text": DISCLOSURE_TEXT}],
    )
    for ns in ("v", "s"):
        page = work_dir / ns / pub / "corrections" / "index.html"
        page.write_text(page.read_text().replace("</main>", f"{DISCLOSURE_TEXT}</main>"))
    row = rv.check_v13(_ctx(work_dir, pub, store, disclosures_path=toml))
    assert row["status"] == "pass", row["evidence"].get("failures")


def test_v13_passes_when_every_full_chrome_page_carries_the_live_line(
    tmp_path: Path,
) -> None:
    """The green fixture — every ``data-sig-chrome="full"`` stamped page
    carries the basis sentence; the excluded classes are counted, not
    silent (D-P37.65a-6's evidence contract)."""
    work_dir, pub, store = _build_candidate(tmp_path)
    row = rv.check_v13(_ctx(work_dir, pub, store))
    assert row["status"] == "pass", row["evidence"].get("failures")
    assert row["evidence"]["live_line_missing"] == []
    evidence = row["evidence"]
    # the fixture's stamped set partitions cleanly: evaluated full-chrome
    # pages + counted exclusions (the minimal-chrome error pages, the
    # marker-less r/ archive + v/ entity stubs)
    assert evidence["stamped_pages"] > evidence["chrome_excluded"] > 0
    assert f"{evidence['chrome_excluded']} chrome-excluded" in row["detail"]


def test_v13_fails_when_a_full_chrome_page_lacks_the_live_line(tmp_path: Path) -> None:
    """Fail-closed inside scope (D-P37.65a-6): a ``data-sig-chrome="full"``
    stamped page without the basis sentence is still a V13 violation."""
    work_dir, pub, store = _build_candidate(tmp_path)
    victim = work_dir / "s" / pub / "about" / "index.html"
    body = victim.read_text()
    assert rv.LIVE_API_LINE in body
    victim.write_text(body.replace(rv.LIVE_API_LINE, ""), encoding="utf-8")
    row = rv.check_v13(_ctx(work_dir, pub, store))
    assert row["status"] == "fail"
    assert row["evidence"]["live_line_missing"] == [f"s/{pub}/about/index.html"]
    assert any("API is live" in f for f in row["evidence"]["failures"])


def test_v13_excludes_non_full_chrome_pages_without_failing(tmp_path: Path) -> None:
    """D-P37.65a-6 (the 2026-11-26 "Full-chrome, stamp v/ too" decision):
    a stamped page of any other or absent chrome class is out of the
    basis-sentence contract's scope — counted ``chrome_excluded``, never
    a failure, never smoothed. Fixture pages per class: ``minimal``,
    ``print``, ``curate``, and no marker at all."""
    work_dir, pub, store = _build_candidate(tmp_path)
    baseline = rv.check_v13(_ctx(work_dir, pub, store))
    assert baseline["status"] == "pass", baseline["evidence"].get("failures")

    site_release = json.loads((work_dir / f"releases/{pub}/release.json").read_bytes())
    fields = _stamp_fields(site_release)
    root = work_dir / "s" / pub
    for name, chrome in (
        ("print-dossier", "print"),
        ("curate-shell", "curate"),
        ("minimal-extra", "minimal"),
        ("no-chrome-marker", None),
    ):
        page_dir = root / name
        page_dir.mkdir()
        (page_dir / "index.html").write_text(
            _site_page(
                fields,
                f"/s/{pub}/release.json",
                basis=_LIVE_BASIS,
                chrome=chrome,
            ),
            encoding="utf-8",
        )
    row = rv.check_v13(_ctx(work_dir, pub, store))
    assert row["status"] == "pass", row["evidence"].get("failures")
    assert row["evidence"]["live_line_missing"] == []
    assert row["evidence"]["stamped_pages"] == baseline["evidence"]["stamped_pages"] + 4
    assert row["evidence"]["chrome_excluded"] == baseline["evidence"]["chrome_excluded"] + 4


# --------------------------------------------------------------------------- #
# Skip-blocks + the waiver contract                                            #
# --------------------------------------------------------------------------- #


def test_v8_fails_on_a_bare_registry_name(tmp_path: Path) -> None:
    """P37.65a (D-P37.65a-14): the bare-render leg reads the
    ``sig.source-row/1`` registry — a ``name`` equal to the ``source_id``
    is the bare-id render the check exists to refuse."""
    work_dir, pub, store = _build_candidate(tmp_path)
    p = work_dir / f"v/{pub}/artifact/transparency/sources.json"
    doc = json.loads(p.read_text())
    doc["sources"][0]["name"] = doc["sources"][0]["source_id"]
    p.write_text(json.dumps(doc), encoding="utf-8")
    row = rv.check_v8(_ctx(work_dir, pub, store))
    assert row["status"] == "fail"
    assert any("bare id" in f for f in row["evidence"]["failures"])


def test_v8_fails_on_a_required_but_empty_licence_credit(tmp_path: Path) -> None:
    """P37.65a (D-P37.65a-14): a ``sig.source-licence-table/1`` row whose
    licence demands attribution but ships a null credit is the licence
    table's own bare render (a null credit on an
    ``attributionRequired: false`` row stays the declared absence)."""
    work_dir, pub, store = _build_candidate(tmp_path)
    p = work_dir / f"v/{pub}/artifact/web/sources.json"
    doc = json.loads(p.read_text())
    doc["rows"][0]["attribution"] = None
    p.write_text(json.dumps(doc), encoding="utf-8")
    row = rv.check_v8(_ctx(work_dir, pub, store))
    assert row["status"] == "fail"
    assert any("bare id" in f for f in row["evidence"]["failures"])
    # flip the row to declared-absence — the empty credit is now honest
    doc["rows"][0]["attributionRequired"] = False
    p.write_text(json.dumps(doc), encoding="utf-8")
    row = rv.check_v8(_ctx(work_dir, pub, store))
    assert not any("bare id" in f for f in row["evidence"]["failures"])


def test_v8_fails_when_the_map_page_omits_a_style_holder(tmp_path: Path) -> None:
    """P37.65a (D-P37.65a-14): the upstream-holder set is the rendered
    ``map/style*.json`` attribution strings — a holder absent from the
    map page's text is a real omission."""
    work_dir, pub, store = _build_candidate(tmp_path)
    p = work_dir / f"v/{pub}/map/style.json"
    doc = json.loads(p.read_text())
    doc["sources"]["sig_sig_graph"]["attribution"] = "Oklahoma County Assessor"
    p.write_text(json.dumps(doc), encoding="utf-8")
    row = rv.check_v8(_ctx(work_dir, pub, store))
    assert row["status"] == "fail"
    assert any("omits 'Oklahoma County Assessor'" in f for f in row["evidence"]["failures"])


def test_v9_fails_on_a_null_island_point(tmp_path: Path) -> None:
    """P37.65a (D-P37.65a-14): a shipped (0,0) point is the defect the
    placement contract withholds — V9 names it."""
    work_dir, pub, store = _build_candidate(tmp_path)
    rec = next(p for p in (work_dir / f"r/{pub}/c").rglob("*.json") if "/entity/" in p.as_posix())
    doc = json.loads(rec.read_text())
    doc["location"] = {"kind": "point", "lat": 0.0, "lon": 0.0}
    rec.write_text(json.dumps(doc), encoding="utf-8")
    row = rv.check_v9(_ctx(work_dir, pub, store))
    assert row["status"] == "fail"
    assert any("null-island" in f for f in row["evidence"]["failures"])


def test_v7_passes_with_the_emitted_api_slice(tmp_path: Path) -> None:
    """P37.65a (D-P37.65a-14): the release build now emits the
    ``r/<pub>/api/`` slice — the fixture's release carries a sig.api-slice/1
    index whose declared documents are pinned, on disk and parseable."""
    work_dir, pub, store = _build_candidate(tmp_path)
    index_path = work_dir / f"r/{pub}/api/index.json"
    assert index_path.is_file(), "build_release did not emit the api-slice index"
    index = json.loads(index_path.read_text())
    assert index["schema"] == "sig.api-slice/1"
    assert index["publication_id"] == pub
    for d in index["documents"]:
        assert (work_dir / d["path"]).is_file(), d["path"]
    row = rv.check_v7(_ctx(work_dir, pub, store))
    assert row["evidence"]["staged_parity"] == "pass"


def test_a_skip_blocks_promotion(tmp_path: Path) -> None:
    """An absent axe runner is an honest skip — and the suite's verdict
    blocks promotion (SIG-ENG-042, not a silent pass)."""
    work_dir, pub, store = _build_candidate(tmp_path)
    suite = rv.run_suite(_ctx(work_dir, pub, store, axe_runner=None))
    assert _results(suite)["V11"]["status"] == "skip"
    assert suite["verdict"] == "blocked" and suite["promotion_blocked"]


def test_no_origin_records_every_check_skipped(tmp_path: Path) -> None:
    work_dir, pub, store = _build_candidate(tmp_path)
    out = rp.verb_verify(
        store,
        apply_=False,
        work_dir=work_dir,
        mode="S",
        pushed=True,
        tree_clean=True,
    )
    assert out["verdict"] == "failed"
    suite = out["suites"][0]
    assert suite["origin_kind"] == "none"
    assert all(r["status"] == "skip" for r in suite["results"])


def test_waiver_only_under_class_s_and_never_v12(tmp_path: Path) -> None:
    work_dir, pub, store = _build_candidate(tmp_path)

    # a failed V11 (inline script planted — no src, so no V5 link leg)
    victim = work_dir / "v" / pub / "index.html"
    victim.write_text(victim.read_text().replace("</body>", "<script>void 0</script></body>"))
    ctx_r = _ctx(work_dir, pub, store, release_class="class_r", waivers=("V11=readout/1",))
    suite_r = rv.run_suite(ctx_r)
    assert suite_r["verdict"] == "blocked"
    assert suite_r["waivers"] == []
    assert suite_r["waivers_ignored"]

    # the same under class_s — the waiver is recorded and unblocks
    ctx_s = _ctx(work_dir, pub, store, release_class="class_s", waivers=("V11=readout/1",))
    suite_s = rv.run_suite(ctx_s)
    assert suite_s["verdict"] == "waived" and not suite_s["promotion_blocked"]
    assert suite_s["waivers"] == [{"check": "V11", "ref": "readout/1", "class": "class_s"}]

    # and V12 can never be waived even under class_s
    secret_page = work_dir / "v" / pub / "sources" / "index.html"
    secret_page.write_text(secret_page.read_text() + FAKE_AWS_KEY)
    ctx_v12 = _ctx(work_dir, pub, store, release_class="class_s", waivers=("V12=readout/1",))
    suite_v12 = rv.run_suite(ctx_v12)
    assert suite_v12["verdict"] == "blocked"
    assert _results(suite_v12)["V12"]["status"] == "fail"


# --------------------------------------------------------------------------- #
# The verb wiring — bounded default, suite under --mode, the apply journal    #
# --------------------------------------------------------------------------- #


def test_verb_verify_bounded_scope_without_mode(tmp_path: Path) -> None:
    work_dir, pub, store = _build_candidate(tmp_path)
    out = rp.verb_verify(store, apply_=False, work_dir=work_dir)
    assert out["verdict"] == "verified"
    assert "suites" not in out
    assert "bounded" in out["scope"]


def test_verb_verify_suite_mode_journals_verified_on_green(tmp_path: Path) -> None:
    work_dir, pub, store = _build_candidate(tmp_path)
    out = rp.verb_verify(
        store,
        apply_=True,
        work_dir=work_dir,
        mode="S",
        tree_origin=True,
        pushed=True,
        tree_clean=True,
        results_dir=tmp_path / "results",
        axe_runner=lambda _url, _paths: {},
        api_fetcher=_ApiFixture(work_dir, pub),
        covers=fixture_covers,  # V9's oracle: the fixture ships one point
        quality_report=_quality_report(),
    )
    assert out["verdict"] == "verified" and out["applied"]
    assert out["event"].startswith("registry/events/")
    assert "verified" in out["event"]
    suite = out["suites"][0]
    assert suite["origin_kind"] == "tree" and suite["verdict"] == "pass"
    assert out["results_written"] == len(rv.CHECKS_S) + 1


def test_verb_verify_apply_journals_failed_on_a_seeded_defect(tmp_path: Path) -> None:
    work_dir, pub, store = _build_candidate(tmp_path)
    victim = work_dir / "v" / pub / "sources" / "index.html"
    victim.write_text(victim.read_text() + FAKE_AWS_KEY)
    with pytest.raises(rp.PipelineError) as err:
        rp.verb_verify(
            store,
            apply_=True,
            work_dir=work_dir,
            mode="S",
            tree_origin=True,
            pushed=True,
            tree_clean=True,
            results_dir=tmp_path / "results",
            axe_runner=lambda _url, _paths: {},
            api_fetcher=_ApiFixture(work_dir, pub),
            quality_report=_quality_report(),
        )
    assert err.value.code == "verify-failed"
    # the journal records the failure — promotion sees no `verified` event
    events = [e for e in rp.list_events(store) if e.get("verb") == "failed"]
    assert events, "a failing verify must journal `failed`"


def test_verb_verify_tree_p_mode_gates_unpromoted_namespaces(tmp_path: Path) -> None:
    """P-mode over the tree: the promoted map gates — a staged-but-
    unpromoted pub 404s by construction (the §4.2 default-0). The tree
    mirror is faithful to the gated ``/releases/`` prefix too, so the
    recorded catalog.jsonld public gap (D-P35.56-1) is the suite's one
    tolerated finding here — anything else is a real failure."""
    work_dir, pub, store = _build_candidate(tmp_path, promoted=True)
    out = rp.verb_verify(
        store,
        apply_=False,
        work_dir=work_dir,
        mode="P",
        tree_origin=True,
        pushed=True,
        tree_clean=True,
        results_dir=tmp_path / "results",
        api_fetcher=_ApiFixture(work_dir, pub),
        quality_report=_quality_report(),
        now=T0,
    )
    non_pass = {
        (r["check"], r["status"], r.get("detail"))
        for s in out["suites"]
        for r in s["results"]
        if r["status"] != "pass"
    }
    assert out["verdict"] == "failed"  # the recorded gap blocks, honestly
    assert {r[0] for r in non_pass} == {"V5"}, json.dumps(sorted(non_pass), indent=1)
    dead = [
        r["evidence"]["dead_or_undeclared"]
        for s in out["suites"]
        for r in s["results"]
        if r["check"] == "V5"
    ]
    assert dead == [{404: ["/releases/catalog.jsonld"]}]


# --------------------------------------------------------------------------- #
# D-P37.65a-1 — staged==built from one prefix listing, not a stat per artifact #
# --------------------------------------------------------------------------- #


class _StatOnlyStore:
    """A store fake with ``stat`` but no ``details`` — the pre-listing shape;
    verify must fall back to today's per-object stat."""

    def __init__(self, inner: Any) -> None:
        self.inner = inner
        self.stats: list[str] = []

    def describe(self) -> str:
        return str(self.inner.describe())

    def read(self, name: str) -> bytes | None:
        return self.inner.read(name)

    def stat(self, name: str) -> dict[str, Any] | None:
        self.stats.append(name)
        return self.inner.stat(name)


class _CountingListingStore(_StatOnlyStore):
    """The same, plus the bulk ``details`` listing, each prefix recorded."""

    def __init__(self, inner: Any) -> None:
        super().__init__(inner)
        self.listed: list[str] = []

    def details(self, prefix: str) -> dict[str, dict[str, Any]]:
        self.listed.append(prefix)
        return self.inner.details(prefix)


def _artifact_paths(work_dir: Path) -> list[str]:
    integrity = next(work_dir.glob("releases/*/integrity_manifest.json"))
    return [str(a["path"]) for a in json.loads(integrity.read_bytes())["artifacts"]]


def _seed_staged_defects(store: rp.LocalDirStore, paths: list[str]) -> tuple[str, str]:
    """Delete one staged artifact and rewrite another — one missing, one
    mismatched, the rest equal."""
    gone, changed = f"staged/{paths[0]}", f"staged/{paths[1]}"
    (store.root / gone).unlink()
    (store.root / changed).write_bytes(b"not the built bytes")
    return gone, changed


def _bounded(out: dict[str, Any]) -> tuple[Any, ...]:
    return (
        out["verdict"],
        out["validation_state"],
        out["artifacts_checked"],
        out["missing"],
        out["mismatched"],
    )


def test_verify_listing_path_equals_per_object_stats(tmp_path: Path) -> None:
    """The bulk listing and the per-object stat decide identically — equal,
    missing and mismatched artifacts alike — and the listing pays no stat."""
    work_dir, _pub, store = _build_candidate(tmp_path)
    paths = _artifact_paths(work_dir)
    gone, changed = _seed_staged_defects(store, paths)

    bulk = _CountingListingStore(store)
    fallback = _StatOnlyStore(store)
    out_bulk = rp.verb_verify(bulk, apply_=False, work_dir=work_dir)
    out_fall = rp.verb_verify(fallback, apply_=False, work_dir=work_dir)

    assert out_bulk == out_fall
    assert out_bulk["verdict"] == "failed"
    assert out_bulk["missing"] == [gone]
    assert out_bulk["mismatched"] == [changed]
    assert out_bulk["artifacts_checked"] == len(paths) - 2
    # the bulk path: no per-artifact stat, one listing per namespace/pub
    assert bulk.stats == []
    assert bulk.listed and len(bulk.listed) == len(set(bulk.listed))
    assert all(p.startswith("staged/") and p.endswith("/") for p in bulk.listed)
    assert len(bulk.listed) <= len({tuple(p.split("/")[:2]) for p in paths})
    # the fallback (no ``details``): exactly today's stat per artifact
    assert fallback.stats == [f"staged/{p}" for p in paths]


def test_verify_listing_green_on_an_honest_candidate(tmp_path: Path) -> None:
    work_dir, _pub, store = _build_candidate(tmp_path)
    bulk = _CountingListingStore(store)
    out = rp.verb_verify(bulk, apply_=False, work_dir=work_dir)
    assert _bounded(out) == _bounded(rp.verb_verify(store, apply_=False, work_dir=work_dir))
    assert out["verdict"] == "verified"
    assert out["artifacts_checked"] == len(_artifact_paths(work_dir))
    assert bulk.stats == []


def test_staged_listing_lists_the_narrowest_prefixes_once() -> None:
    seen: list[str] = []

    class _Lister:
        def details(self, prefix: str) -> dict[str, dict[str, Any]]:
            seen.append(prefix)
            return {}

    arts = [
        {"path": "r/p-1/a/b.json"},
        {"path": "r/p-1/c.json"},
        {"path": "releases/p-1/integrity_manifest.json"},
        {"path": "top.json"},
    ]
    assert rp._staged_listing(_Lister(), arts) == {}
    # ``top.json`` sits at the staged root, so ``staged/`` covers everything
    assert seen == ["staged/"]
    seen.clear()
    rp._staged_listing(_Lister(), arts[:3])
    assert seen == ["staged/r/p-1/", "staged/releases/p-1/"]
    assert rp._staged_listing(_Lister(), []) is None
    assert rp._staged_listing(_StatOnlyStore(None), arts) is None


class _FakeGcsApi:
    """An opener over an in-memory bucket — objects.list (paged at
    ``page`` items, ``nextPageToken`` an offset) + objects.get metadata —
    recording every request URL. No network."""

    def __init__(self, objects: dict[str, bytes], *, page: int = 3) -> None:
        self.objects = objects
        self.page = page
        self.urls: list[str] = []

    def __call__(self, req: Any, timeout: float) -> tuple[int, bytes]:
        url = req.full_url
        self.urls.append(url)
        parts = urllib.parse.urlsplit(url)
        q = urllib.parse.parse_qs(parts.query)
        head = "/storage/v1/b/b/o"
        if parts.path == head:
            prefix = q.get("prefix", [""])[0]
            names = sorted(n for n in self.objects if n.startswith(prefix))
            start = int(q.get("pageToken", ["0"])[0])
            chunk = names[start : start + self.page]
            doc: dict[str, Any] = {
                "items": [
                    {
                        "name": n,
                        "md5Hash": rp._md5_b64(self.objects[n]),
                        "size": str(len(self.objects[n])),
                    }
                    for n in chunk
                ]
            }
            if start + self.page < len(names):
                doc["nextPageToken"] = str(start + self.page)
            return 200, json.dumps(doc).encode()
        name = urllib.parse.unquote(parts.path[len(head) + 1 :])
        if name not in self.objects:
            return 404, b""
        body = self.objects[name]
        if q.get("alt") == ["media"]:
            return 200, body
        meta = {"name": name, "md5Hash": rp._md5_b64(body), "size": str(len(body))}
        return 200, json.dumps(meta).encode()

    def meta_gets(self) -> int:
        return sum(1 for u in self.urls if "/o/" in u)

    def lists(self) -> list[str]:
        return [u for u in self.urls if "/o?" in u]


def _gcs_store(api: _FakeGcsApi) -> rp.GcsStore:
    from ops import gcs as G

    client = G.GcsBucket("b", token_provider=lambda: "t", opener=api)
    return rp.GcsStore("b", "rel", client=client)


def test_gcs_store_details_paginates_with_the_pinned_fields() -> None:
    objects = {f"rel/staged/r/p-1/o{i}.json": f"{i}".encode() for i in range(5)}
    objects["rel/staged/r/p-2/other.json"] = b"x"
    api = _FakeGcsApi(objects, page=3)
    got = _gcs_store(api).details("staged/r/p-1/")

    assert sorted(got) == [f"staged/r/p-1/o{i}.json" for i in range(5)]  # prefix stripped
    assert got["staged/r/p-1/o4.json"]["md5Hash"] == rp._md5_b64(b"4")
    lists = api.lists()
    assert len(lists) == 2  # two pages, then no nextPageToken
    first = urllib.parse.parse_qs(urllib.parse.urlsplit(lists[0]).query)
    second = urllib.parse.parse_qs(urllib.parse.urlsplit(lists[1]).query)
    assert first["prefix"] == ["rel/staged/r/p-1/"]
    assert first["fields"] == ["items(name,md5Hash,size),nextPageToken"]
    assert first["maxResults"] == ["1000"]
    assert "pageToken" not in first
    assert second["pageToken"] == ["3"] and second["prefix"] == first["prefix"]
    assert api.meta_gets() == 0


def test_verify_over_gcs_lists_instead_of_a_get_per_artifact(tmp_path: Path) -> None:
    """Over the GCS store the staged==built leg is a handful of paged
    listings, never one metadata GET per artifact — with the identical
    missing/mismatched/checked verdict the per-object path reaches."""
    work_dir, _pub, local = _build_candidate(tmp_path)
    paths = _artifact_paths(work_dir)
    gone, changed = _seed_staged_defects(local, paths)
    objects = {f"rel/{n}": local.root.joinpath(n).read_bytes() for n in local.list("staged/")}

    api_bulk = _FakeGcsApi(objects, page=7)
    out_bulk = rp.verb_verify(_gcs_store(api_bulk), apply_=False, work_dir=work_dir)
    api_stat = _FakeGcsApi(objects, page=7)
    out_stat = rp.verb_verify(_StatOnlyStore(_gcs_store(api_stat)), apply_=False, work_dir=work_dir)

    assert _bounded(out_bulk) == _bounded(out_stat)
    assert out_bulk["missing"] == [gone] and out_bulk["mismatched"] == [changed]
    assert api_bulk.meta_gets() == 0
    assert len(api_bulk.lists()) < len(paths)
    assert api_stat.meta_gets() == len(paths)
