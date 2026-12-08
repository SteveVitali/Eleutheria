# SPDX-License-Identifier: Apache-2.0
# Copyright (C) 2026 The SIG project. Code is Apache-2.0; data and documentation
# carry per-artifact licences — see LICENSE and docs/2_canonical_design_spec.md §42.
"""P37.65b (G3 §4.1/§4.3, ADR-220, SIG-REL-010) — the promoted ``sig-api``
serves the release from the PRODUCTION bucket layout.

Production mounts the release bucket at ``/mnt/rel`` and runs
``sig-api serve --release-registry /mnt/rel/registry`` with the revision env
``SIG_CONF_GEN`` + ``SIG_LATEST_PUB`` that ``sig-ops release promote`` rolls
(ADR-220 D5). The pointer + promoted set therefore live in
``registry/conf/<gen>/`` and the bytes in the SIBLING ``staged/`` — not the
flat "root with latest.json + catalog.json + staged/" the composed stack, the
api fixtures and the V7 staging mount use.

The production-shape tree here is written by the REAL write side
(``ops.release_conf.compose_generation`` + ``write_generation`` over a
``LocalDirStore``) on top of the committed fixture's staged bytes, so the
read side is pinned to exactly what promote writes.
"""

from __future__ import annotations

import json
import shutil
from datetime import UTC, datetime
from pathlib import Path

import pytest
from api.release_bbox import ReleaseBboxError, ReleaseBboxStore
from api.release_layout import ServingLayout, parse_promoted_map
from api.release_search_v2 import ReleaseSearchV2Store, SearchQueryV2Error
from api.release_serving import ReleaseServingError, ReleaseServingStore
from exports.release import route_access
from starlette.testclient import TestClient

from api import create_app
from ops import release_conf as rc
from ops import release_pipeline as rp

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "release_registry"
PUB_A = "p-" + "a" * 64
PUB_B = "p-" + "b" * 64
PUB_C = "p-" + "c" * 64  # a staged candidate never promoted
LABEL_A = "sig-2026-10-01-fixture"
LABEL_B = "sig-2026-09-01-fixture"
NOW = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)


def _promote(store: rp.LocalDirStore, gen: int, pub: str, label: str) -> None:
    files = rc.compose_generation(
        store,
        gen=gen,
        pub=pub,
        label=label,
        release_class="class_r",
        approval_ref=None,
        meta=rc.read_release_meta(store, pub),
        api_image=None,
        web_image=None,
        now=NOW,
    )
    rc.write_generation(store, gen, files)


@pytest.fixture
def bucket(tmp_path: Path) -> Path:
    """``/mnt/rel`` in production shape: ``staged/`` + ``registry/`` siblings,
    two promote generations (gen 1 → B, gen 2 → A), the registry-root
    catalog empty (as live) and a staged-but-unpromoted candidate C."""
    root = tmp_path / "rel"
    shutil.copytree(FIXTURES / "staged", root / "staged")
    shutil.copytree(root / "staged" / "releases" / PUB_B, root / "staged" / "releases" / PUB_C)
    entry_c = root / "staged" / "releases" / PUB_C / "catalog_entry.json"
    entry_c.write_text(json.dumps({**json.loads(entry_c.read_text()), "publication_id": PUB_C}))
    reg = root / "registry"
    reg.mkdir()
    shutil.copy(FIXTURES / "withdrawals.json", reg / "withdrawals.json")
    (reg / "catalog.json").write_text(
        json.dumps({"schema": "sig.publication-catalog/1", "publications": []})
    )
    store = rp.LocalDirStore(root)
    _promote(store, 1, PUB_B, LABEL_B)
    _promote(store, 2, PUB_A, LABEL_A)
    return root


def _client(store, layout: ServingLayout) -> TestClient:
    serving = ReleaseServingStore(layout.registry_root, layout=layout)
    return TestClient(create_app(store, release_serving=serving))


def _layout(bucket: Path, gen: str = "2", pub: str = PUB_A) -> ServingLayout:
    return ServingLayout(bucket / "registry", conf_gen=gen, latest_pub=pub)


# --------------------------------------------------------------------------- #
# The layout decision                                                          #
# --------------------------------------------------------------------------- #


def test_env_pinned_generation_selects_the_bucket_layout(
    bucket: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SIG_CONF_GEN", "2")
    monkeypatch.setenv("SIG_LATEST_PUB", PUB_A)
    layout = ServingLayout(bucket / "registry")
    assert layout.generational
    assert layout.staged == bucket / "staged"
    assert layout.fault() is None
    state = layout.generation()
    assert state is not None and state.promoted == {PUB_A, PUB_B}
    # the env is read once — the store built from the env serves gen 2.
    serving = ReleaseServingStore(bucket / "registry")
    ident = serving.current_identity()
    assert ident is not None and ident.publication_id == PUB_A


def test_parse_promoted_map_matches_the_writer() -> None:
    body = rc.render_promoted_map({PUB_A, PUB_B}, gen=4).decode()
    assert parse_promoted_map(body) == rc.parse_promoted_map(body) == {PUB_A, PUB_B}


# --------------------------------------------------------------------------- #
# Serving from the promoted generation + sibling staged/                       #
# --------------------------------------------------------------------------- #


def test_slice_file_is_served_from_the_sibling_staged_tree(store, bucket: Path) -> None:
    client = _client(store, _layout(bucket))
    r = client.get("/v1/dossier/jurisdiction:okc")
    assert r.status_code == 200, r.json()
    assert r.headers["x-sig-basis"] == "release"
    assert r.headers["x-sig-release"] == f"{LABEL_A} {PUB_A}"
    body = r.json()
    assert body["title"] == "Oklahoma City (release A)"
    assert body["release"] == {
        "publication_id": PUB_A,
        "label": LABEL_A,
        "as_of_world": "2026-10-01",
    }
    # a prior promotion still in the generation's promoted set
    r = client.get(f"/v1/dossier/jurisdiction:okc?release={PUB_B}")
    assert r.status_code == 200
    assert r.json()["release"]["label"] == LABEL_B
    # the release's real catalog, verified against its integrity manifest
    r = client.get("/v1/export")
    assert r.status_code == 200
    assert r.json()["schema"] == "sig.download-listing/1"


def test_catalog_and_pointer_come_from_the_generation(store, bucket: Path) -> None:
    client = _client(store, _layout(bucket))
    r = client.get("/v1/releases")
    assert r.status_code == 200, r.json()
    body = r.json()
    # the registry-root catalog.json is empty — the generation answers.
    assert {p["publication_id"] for p in body["publications"]} == {PUB_A, PUB_B}
    labels = {p["publication_id"]: p["label"] for p in body["publications"]}
    assert labels == {PUB_A: LABEL_A, PUB_B: LABEL_B}
    assert body["latest"]["publication_id"] == PUB_A
    assert body["latest"]["label"] == LABEL_A
    r = client.get("/v1/releases/latest")
    assert r.status_code == 200
    latest = r.json()["latest"]
    # the generation's own pointer, verbatim (what /releases/latest.json serves)
    on_disk = json.loads((bucket / "registry/conf/2/latest.json").read_text())
    assert latest == on_disk
    assert latest["schema"] == rc.LATEST_SCHEMA_V2 and latest["conf_gen"] == 2
    assert r.json()["descriptor"]["data_release_id"] == LABEL_A


def test_an_older_generation_pins_its_own_pointer(store, bucket: Path) -> None:
    client = _client(store, _layout(bucket, gen="1", pub=PUB_B))
    r = client.get("/v1/releases")
    assert r.status_code == 200
    assert {p["publication_id"] for p in r.json()["publications"]} == {PUB_B}
    assert r.json()["latest"]["publication_id"] == PUB_B
    # A was promoted only in gen 2 — gen 1's revision cannot serve it.
    r = client.get(f"/v1/dossier/jurisdiction:okc?release={PUB_A}")
    assert r.status_code == 404
    assert r.json()["code"] == "unknown_publication"


def test_unpromoted_staged_candidate_stays_unreachable(store, bucket: Path) -> None:
    layout = _layout(bucket)
    assert layout.servable(PUB_A) and layout.servable(PUB_B)
    assert not layout.servable(PUB_C)  # staged, never promoted
    client = _client(store, layout)
    r = client.get(f"/v1/dossier/jurisdiction:okc?release={PUB_C}")
    assert r.status_code == 404
    assert r.json()["code"] == "unknown_publication"
    v2 = ReleaseSearchV2Store(bucket / "registry", cache_dir=bucket.parent / "v2", layout=layout)
    with pytest.raises(SearchQueryV2Error) as ei:
        v2.resolve(PUB_C)
    assert (ei.value.status, ei.value.code) == (404, "unknown_publication")
    assert v2.resolve("latest") == (PUB_A, True)
    bbox = ReleaseBboxStore(bucket / "registry", cache_dir=bucket.parent / "bb", layout=layout)
    with pytest.raises(ReleaseBboxError) as eb:
        bbox.resolve(PUB_C)
    assert (eb.value.status, eb.value.code) == (404, "unknown_publication")
    assert bbox.resolve("latest") == (PUB_A, True)


def test_withdrawal_registry_at_the_registry_root_still_dominates(store, bucket: Path) -> None:
    w_path = bucket / "registry" / "withdrawals.json"
    w = json.loads(w_path.read_text())
    w["entries"].append(
        {
            "target_kind": "release_artifact",
            "target_id": PUB_A,
            "disposition": "withdraw",
            "reason_category": "rights_withdrawal",
            "authority": "policy",
            "decided_at": "2026-12-01T00:00:00+00:00",
            "policy_version": "publication-eligibility/1",
            "seq": 1,
        }
    )
    w_path.write_text(json.dumps(w))
    r = _client(store, _layout(bucket)).get("/v1/dossier/jurisdiction:okc")
    assert r.status_code == 410
    assert r.json()["code"] == "withdrawn"


def test_claim_withdrawal_reads_the_sibling_staged_claim_index(bucket: Path) -> None:
    """route_access's claim barrier reads the staged claim index — in the
    bucket layout that is the registry root's SIBLING, never root/staged."""
    rel = f"r/{PUB_A}/c/fx/entity/camera/e1.json"
    idx = bucket / "staged" / f"r/{PUB_A}/c/fx/records.index.jsonl"
    idx.parent.mkdir(parents=True, exist_ok=True)
    idx.write_text(
        json.dumps(
            {
                "path": f"r/{PUB_A}/c/fx/entity/camera/e1/index.html",
                "json_path": rel,
                "claim_ids": ["claim-1"],
            }
        )
        + "\n"
    )
    w_path = bucket / "registry" / "withdrawals.json"
    w = json.loads(w_path.read_text())
    w["entries"].append(
        {
            "target_kind": "claim",
            "target_id": "claim-1",
            "disposition": "withdraw",
            "reason_category": "rights_withdrawal",
            "authority": "policy",
            "decided_at": "2026-12-01T00:00:00+00:00",
            "policy_version": "publication-eligibility/1",
            "seq": 1,
        }
    )
    w_path.write_text(json.dumps(w))
    layout = _layout(bucket)
    denied = route_access(bucket / "registry", rel, staged=layout.staged)
    assert denied["permitted"] is False
    # the default (flat) lookup finds no registry/staged — hence the override.
    assert route_access(bucket / "registry", rel)["permitted"] is True


# --------------------------------------------------------------------------- #
# Fail closed — typed absence, never a guess                                   #
# --------------------------------------------------------------------------- #


def test_absent_generation_is_no_current_release(store, bucket: Path) -> None:
    layout = _layout(bucket, gen="9")
    assert layout.generational
    assert "conf/9/latest.json" in (layout.fault() or "")
    client = _client(store, layout)
    r = client.get("/v1/dossier/jurisdiction:okc")
    assert r.status_code == 503
    assert r.json()["code"] == "no_current_release"
    assert "conf/9" in r.json()["detail"]
    r = client.get("/v1/releases")
    assert r.status_code == 503
    assert r.json()["code"] == "no_current_release"
    # a faulted generation promotes nothing — no ?release= escape hatch.
    r = client.get(f"/v1/dossier/jurisdiction:okc?release={PUB_A}")
    assert r.status_code == 404
    assert r.json()["code"] == "unknown_publication"
    assert not layout.servable(PUB_A)


def test_absent_generation_never_falls_back_to_a_root_pointer(store, bucket: Path) -> None:
    """A stray flat ``registry/latest.json`` (the reversal bridge's
    write-back) is never consulted by a generation-pinned revision."""
    shutil.copy(FIXTURES / "latest.json", bucket / "registry" / "latest.json")
    shutil.copy(FIXTURES / "catalog.json", bucket / "registry" / "catalog.json")
    serving = ReleaseServingStore(bucket / "registry", layout=_layout(bucket, gen="9"))
    assert serving.current_identity() is None
    with pytest.raises(ReleaseServingError) as ei:
        serving.resolve_publication(None)
    assert (ei.value.status, ei.value.code) == (503, "no_current_release")


@pytest.mark.parametrize(
    ("gen", "pub", "needle"),
    [
        ("2", PUB_B, "revision pins"),  # SIG_LATEST_PUB ≠ the generation's pointer
        ("1", PUB_A, "revision pins"),
        ("2", "none", "revision pins"),  # the clear-latest sentinel vs a live pointer
        ("2", "", "half-set"),  # SIG_CONF_GEN without SIG_LATEST_PUB
        ("../2", PUB_A, "not a generation number"),
    ],
)
def test_inconsistent_pin_refuses(store, bucket: Path, gen: str, pub: str, needle: str) -> None:
    layout = _layout(bucket, gen=gen, pub=pub)
    assert layout.generational
    assert needle in (layout.fault() or "")
    serving = ReleaseServingStore(bucket / "registry", layout=layout)
    assert serving.current_identity() is None
    with pytest.raises(ReleaseServingError) as ei:
        serving.api_document(None, "dossier", "jurisdiction:okc")
    assert (ei.value.status, ei.value.code) == (503, "no_current_release")
    r = _client(store, layout).get("/v1/releases/latest")
    assert r.status_code == 503
    assert r.json()["code"] == "no_current_release"


def test_pointer_declaring_another_generation_refuses(bucket: Path) -> None:
    conf = bucket / "registry" / "conf" / "2" / "latest.json"
    doc = json.loads(conf.read_text())
    conf.write_text(json.dumps({**doc, "conf_gen": 5}))
    assert "declares conf_gen 5" in (_layout(bucket).fault() or "")


def test_current_pub_without_a_staged_entry_refuses(bucket: Path) -> None:
    (bucket / "staged" / "releases" / PUB_A / "catalog_entry.json").unlink()
    assert "no staged catalog_entry.json" in (_layout(bucket).fault() or "")


def test_cleared_pointer_serves_no_current_but_keeps_the_archive(store, bucket: Path) -> None:
    """``release clear-latest`` pins ``SIG_LATEST_PUB=none`` over a
    generation whose pointer names no pub: no current release (typed 503),
    while ``?release=`` keeps answering for the promoted set."""
    store_ = rp.LocalDirStore(bucket)
    pointer = {
        "schema": rc.LATEST_SCHEMA_V2,
        "label": "no-current-release",
        "publication_id": None,
        "conf_gen": 3,
        "previous": PUB_A,
    }
    rc.write_generation(
        store_,
        3,
        {
            "promoted.map": (bucket / "registry/conf/2/promoted.map").read_bytes(),
            "latest.json": json.dumps(pointer).encode(),
        },
    )
    layout = _layout(bucket, gen="3", pub="none")
    assert layout.fault() is None
    client = _client(store, layout)
    r = client.get("/v1/dossier/jurisdiction:okc")
    assert r.status_code == 503
    assert r.json()["code"] == "no_current_release"
    r = client.get(f"/v1/dossier/jurisdiction:okc?release={PUB_A}")
    assert r.status_code == 200
    assert r.json()["release"]["publication_id"] == PUB_A


# --------------------------------------------------------------------------- #
# The flat layout is unchanged                                                 #
# --------------------------------------------------------------------------- #


def test_flat_layout_ignores_a_conf_gen_pin(
    store, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The V7 staging mount serves a flat mirror with ``SIG_CONF_GEN=0`` —
    a root carrying its own ``staged/`` stays flat whatever the env says."""
    flat = tmp_path / "flat"
    shutil.copytree(FIXTURES, flat)
    monkeypatch.setenv("SIG_CONF_GEN", "0")
    monkeypatch.setenv("SIG_LATEST_PUB", PUB_B)
    layout = ServingLayout(flat)
    assert not layout.generational
    assert layout.staged == flat / "staged"
    assert layout.fault() is None and layout.generation() is None
    serving = ReleaseServingStore(flat)
    ident = serving.current_identity()
    assert ident is not None and ident.publication_id == PUB_A  # flat latest.json
    client = TestClient(create_app(store, release_serving=serving))
    r = client.get("/v1/releases")
    assert r.status_code == 200
    assert {p["publication_id"] for p in r.json()["publications"]} == {PUB_A, PUB_B}
    r = client.get("/v1/dossier/jurisdiction:okc")
    assert r.status_code == 200
    assert r.json()["release"]["label"] == LABEL_A


def test_flat_layout_without_env_is_unchanged(tmp_path: Path) -> None:
    flat = tmp_path / "flat"
    shutil.copytree(FIXTURES, flat)
    layout = ServingLayout(flat, environ={})
    assert not layout.generational
    assert layout.servable(PUB_A) and layout.servable(PUB_B)
    assert not layout.servable(PUB_C)
    assert layout.registry().latest() == json.loads((flat / "latest.json").read_text())


# --------------------------------------------------------------------------- #
# Review fixes — structure decides the layout; read errors are not cached;     #
# the claim index is pub-scoped; a missing descriptor is a typed absence       #
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "environ",
    [{}, {"SIG_CONF_GEN": "", "SIG_LATEST_PUB": PUB_A}, {"SIG_CONF_GEN": "  "}],
)
def test_bucket_shape_without_a_pinned_gen_faults_never_goes_flat(
    store, bucket: Path, environ: dict[str, str]
) -> None:
    """An unset/empty SIG_CONF_GEN on the production mount must not read the
    flat ``registry/latest.json`` (release_reversal's write-back) nor look for
    bytes under ``registry/staged`` — it is a typed absence."""
    (bucket / "registry" / "latest.json").write_text(
        json.dumps({"publication_id": PUB_A, "data_release_id": "stray"})
    )
    layout = ServingLayout(bucket / "registry", environ=environ)
    assert layout.generational
    assert layout.staged == bucket / "staged"
    assert "unset" in (layout.fault() or "")
    client = _client(store, layout)
    for path in ("/v1/releases", "/v1/releases/latest", "/v1/dossier/jurisdiction:okc"):
        r = client.get(path)
        assert r.status_code == 503, (path, r.text)
        assert r.json()["code"] == "no_current_release"


def test_bucket_shape_before_the_first_promote_is_still_the_bucket(bucket: Path) -> None:
    """No conf/ yet (nothing promoted) — the sibling staged/ and a root with
    no staged/ of its own still mark the bucket; absent env → typed fault."""
    shutil.rmtree(bucket / "registry" / "conf")
    layout = ServingLayout(bucket / "registry", environ={})
    assert layout.generational and layout.fault() is not None
    assert not layout.servable(PUB_A)


def test_a_stray_staged_under_a_pinned_bucket_root_faults(store, bucket: Path) -> None:
    """registry/staged/ appearing beside conf/ never flips a pinned revision
    to the flat reading — the ambiguous shape refuses."""
    (bucket / "registry" / "staged").mkdir()
    shutil.copy(FIXTURES / "latest.json", bucket / "registry" / "latest.json")
    layout = _layout(bucket)
    assert layout.generational
    assert "ambiguous" in (layout.fault() or "")
    r = _client(store, layout).get("/v1/releases")
    assert r.status_code == 503
    assert r.json()["code"] == "no_current_release"


def test_unreadable_non_current_entry_is_not_cached(store, bucket: Path) -> None:
    """A torn/unreadable catalog_entry.json (a gcsfuse hiccup) omits that pub
    for THIS read only — a later read recovers it; an absent entry is a
    stable answer and the state caches."""
    entry_b = bucket / "staged" / "releases" / PUB_B / "catalog_entry.json"
    saved = entry_b.read_bytes()
    entry_b.write_bytes(saved[: len(saved) // 2])  # does not parse
    layout = _layout(bucket)
    state = layout.generation()
    assert state is not None and state.fault is None
    assert state.unreadable == {PUB_B}
    assert layout.generation() is not state  # never cached
    client = _client(store, layout)
    r = client.get(f"/v1/dossier/jurisdiction:okc?release={PUB_B}")
    assert r.status_code == 404
    entry_b.write_bytes(saved)
    r = client.get(f"/v1/dossier/jurisdiction:okc?release={PUB_B}")
    assert r.status_code == 200, r.text
    assert r.json()["release"]["publication_id"] == PUB_B
    cached = layout.generation()
    assert cached is layout.generation()  # complete now → cached


def test_unreadable_current_entry_faults(bucket: Path) -> None:
    (bucket / "staged" / "releases" / PUB_A / "catalog_entry.json").write_text("{")
    assert "unreadable" in (_layout(bucket).fault() or "")


def test_v1_search_refuses_an_unpromoted_staged_pub(bucket: Path) -> None:
    from api.release_search import ReleaseSearchStore

    from exports import search_index as si

    search = ReleaseSearchStore(bucket / "registry", layout=_layout(bucket))
    params = si.SearchParams(q_raw=None, q_tokens=[], filters={}, limit=10, cursor=None)
    with pytest.raises(si.SearchIndexError) as ei:
        search.search(PUB_C, "fx", params)
    assert (ei.value.status, ei.value.code) == (404, "unknown_publication")
    # a promoted pub passes the gate (and answers on its own merits)
    with pytest.raises(si.SearchIndexError) as ok:
        search.search(PUB_A, "fx", params)
    assert ok.value.code == "unknown_compartment"


def test_rollback_to_the_legacy_floor_generation(store, bucket: Path) -> None:
    """``release rollback --to legacy-<date>``: a pointer naming no pub (its
    ``legacy_floor`` the env label) over the full carried promoted set — no
    current release, every promoted pub still citable by id."""
    floor = "legacy-20260927"
    pointer = {
        "schema": rc.LATEST_SCHEMA_V2,
        "label": floor,
        "publication_id": None,
        "legacy_floor": floor,
        "conf_gen": 3,
        "previous": PUB_A,
        "rolled_back": True,
    }
    rc.write_generation(
        rp.LocalDirStore(bucket),
        3,
        {
            "promoted.map": (bucket / "registry/conf/2/promoted.map").read_bytes(),
            "latest.json": json.dumps(pointer).encode(),
        },
    )
    layout = _layout(bucket, gen="3", pub=floor)
    assert layout.fault() is None
    state = layout.generation()
    assert state is not None and state.promoted == {PUB_A, PUB_B}
    client = _client(store, layout)
    for path in ("/v1/dossier/jurisdiction:okc", "/v1/releases", "/v1/releases/latest"):
        r = client.get(path)
        assert r.status_code == 503, path
        assert r.json()["code"] == "no_current_release"
    for pub in (PUB_A, PUB_B):
        r = client.get(f"/v1/dossier/jurisdiction:okc?release={pub}")
        assert r.status_code == 200, (pub, r.text)
    # a pub pin against the floor pointer is a mismatch
    assert "revision pins" in (_layout(bucket, gen="3", pub=PUB_A).fault() or "")


def test_claim_index_is_scoped_to_the_requested_pub_and_tracks_rewrites(
    bucket: Path,
) -> None:
    def write_index(pub: str, body: str) -> Path:
        idx = bucket / "staged" / f"r/{pub}/c/fx/records.index.jsonl"
        idx.parent.mkdir(parents=True, exist_ok=True)
        idx.write_text(body)
        return idx

    rel = f"r/{PUB_A}/c/fx/entity/camera/e1.json"
    row = {
        "path": f"r/{PUB_A}/c/fx/entity/camera/e1/index.html",
        "json_path": rel,
        "claim_ids": ["claim-1"],
    }
    idx_a = write_index(PUB_A, json.dumps(row) + "\n")
    # another pub's index is never read for a PUB_A route — a body that
    # would not even parse proves it.
    write_index(PUB_C, "{not json\n")
    w_path = bucket / "registry" / "withdrawals.json"
    w = json.loads(w_path.read_text())
    w["entries"].append(
        {
            "target_kind": "claim",
            "target_id": "claim-1",
            "disposition": "withdraw",
            "reason_category": "rights_withdrawal",
            "authority": "policy",
            "decided_at": "2026-12-01T00:00:00+00:00",
            "policy_version": "publication-eligibility/1",
            "seq": 1,
        }
    )
    w_path.write_text(json.dumps(w))
    staged = bucket / "staged"
    assert route_access(bucket / "registry", rel, staged=staged)["permitted"] is False
    assert route_access(bucket / "registry", rel, staged=staged)["permitted"] is False
    # the index is rewritten (a test-only mutation; release bytes are
    # immutable) — the memo keys on mtime/size, so the answer follows.
    idx_a.write_text(json.dumps({**row, "claim_ids": ["claim-2", "claim-x"]}) + "\n")
    assert route_access(bucket / "registry", rel, staged=staged)["permitted"] is True


def test_missing_descriptor_is_a_typed_absence(store, bucket: Path) -> None:
    (bucket / "staged" / "releases" / PUB_A / "descriptor.json").unlink()
    client = _client(store, _layout(bucket))
    for path in ("/v1/releases/latest", f"/v1/releases/{PUB_A}"):
        r = client.get(path)
        assert r.status_code == 503, (path, r.text)
        assert r.json()["code"] == "release_artifact_absent"
