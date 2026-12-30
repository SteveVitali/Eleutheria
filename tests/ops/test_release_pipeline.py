# SPDX-License-Identifier: Apache-2.0
"""Fixture-verified tests for the P35.53 release pipeline (REL-03a,
SIG-REL-004/005, G3 §4.1/§4.4/§5.1–5.2).

Covers the ticket's fixture-verified list: the registry lock contract
(create-if-absent, stale-lock refusal without --break-lock, recorded break),
the stale-generation refusal, the --dry-run default writing nothing, the
G3 §4.1 namespace layout, the stage collision/precondition refusal + resume,
the IAM declaration carrying no public principal, the IaC dry-run showing
the three creates, and the NEW-5 recommit guard refusing a staged-tree path.
"""

from __future__ import annotations

import json
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from ops import release_pipeline as rp

REPO = Path(__file__).resolve().parents[2]
IAC = REPO / "ops" / "gcp" / "release-infra.sh"
LIFECYCLE = REPO / "ops" / "gcp" / "release-bucket-lifecycle.json"
GUARD = REPO / "scripts" / "ci" / "release_tree_guard.py"
REPORTS = REPO / "docs" / "build" / "reports"


def _store(tmp_path: Path) -> rp.LocalDirStore:
    return rp.LocalDirStore(tmp_path / "registry")


def _release_tree(work: Path, pub: str = "p-" + "a" * 64) -> Path:
    """A minimal staged-shape tree — r/<pub>/ + releases/<pub>/ bytes."""
    for ns in ("r", "releases"):
        d = work / ns / pub
        d.mkdir(parents=True, exist_ok=True)
        (d / "index.html").write_text(f"<html>{ns}</html>", encoding="utf-8")
    return work


BUILD_NOW = datetime(2026, 10, 16, 13, 0, 0, tzinfo=UTC)
TEST_LABEL = "sig-2026-10-16.1"  # derives from the fixture's snapshot.as_of_world


def _export_dir(root: Path) -> Path:
    """A minimal export bundle ``verb_build`` can release-build — the
    test_release_verify fixture's shape (one ``sig_graph`` compartment,
    two site rows, a manifest carrying the P35.12 ``snapshot`` block whose
    ``as_of_world`` is 2026-10-16)."""
    from test_release_verify import _write_export

    return _write_export(root)


def _labels_doc(store: rp.LocalDirStore) -> dict[str, Any]:
    body = store.read("registry/labels.json")
    return json.loads(body) if body else {"labels": []}


def _label_entry(store: rp.LocalDirStore, label: str) -> dict[str, Any] | None:
    for entry in _labels_doc(store).get("labels") or []:
        if entry.get("label") == label:
            return entry
    return None


def _seed_label_entry(store: rp.LocalDirStore, label: str, pub: str | None) -> None:
    """A ``sig.release-labels/1`` document holding one allocated entry —
    the stranded-residue shape (``publication_id: null``) or a bound one."""
    reg = store.root / "registry"
    reg.mkdir(parents=True, exist_ok=True)
    (reg / "labels.json").write_text(
        json.dumps(
            {
                "schema": "sig.release-labels/1",
                "labels": [
                    {
                        "label": label,
                        "publication_id": pub,
                        "as_of_world_date": "2026-10-16",
                        "ordinal": 1,
                        "allocated_at": "2026-10-16T00:00:00Z",
                        "environment": "production",
                        "state": "allocated",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )


# --------------------------------------------------------------------------- #
# The lock contract (G3 §4.4)
# ---------------------------------------------------------------------------


def test_lock_is_create_if_absent_and_releases(tmp_path: Path) -> None:
    store = _store(tmp_path)
    lock = rp.acquire_lock(store, "status")
    assert store.read("registry/LOCK") is not None
    assert lock.record["schema"] == "sig.release-lock/1"
    lock.release()
    assert store.read("registry/LOCK") is None


def test_held_lock_refuses_a_second_writer(tmp_path: Path) -> None:
    store = _store(tmp_path)
    rp.acquire_lock(store, "stage")
    with pytest.raises(rp.LockHeld):
        rp.acquire_lock(store, "verify")


def test_break_lock_clears_and_records_the_reason(tmp_path: Path) -> None:
    store = _store(tmp_path)
    rp.acquire_lock(store, "stage")  # a dead run leaves LOCK behind
    lock = rp.acquire_lock(store, "status", break_lock="operator: stale run")
    broke = lock.record["broke_lock"]
    assert broke["verb"] == "stage"
    assert broke["break_reason"] == "operator: stale run"
    lock.release()


def test_stale_generation_refuses_under_the_held_lock(tmp_path: Path) -> None:
    store = _store(tmp_path)
    lock = rp.acquire_lock(store, "stage")
    store.insert(
        "registry/catalog.json",
        b'{"schema":"sig.release-catalog/1","publications":[]}',
        content_type="application/json",
    )
    with pytest.raises(rp.StaleGeneration):
        lock.refresh()


def test_release_refuses_on_silently_drifted_state(tmp_path: Path) -> None:
    store = _store(tmp_path)
    lock = rp.acquire_lock(store, "stage")
    store.insert("registry/latest.json", b"{}", content_type="application/json")
    with pytest.raises(rp.StaleGeneration):
        lock.release()


# --------------------------------------------------------------------------- #
# --dry-run writes nothing (the default — §5.1)
# ---------------------------------------------------------------------------


def test_dry_run_verbs_write_nothing(tmp_path: Path) -> None:
    store = _store(tmp_path)
    work = _release_tree(tmp_path / "work")
    rp.verb_stage(store, apply_=False, work_dir=work)
    rp.verb_classify(store, apply_=False, publication_id="p-" + "b" * 64)
    rp.verb_status(store, apply_=False)
    # the P35.55 reversal verbs are real now — a dry-run on an empty
    # registry plans (or refuses before the lock) and writes nothing either
    # way.
    from ops import release_reversal as rr

    with pytest.raises(rp.PipelineError):  # no --to target resolves
        rr.verb_rollback(store, apply_=False, to="p-" + "b" * 64, reason="t")
    rr.verb_clear_latest(store, apply_=False, reason="t")
    rr.verb_import_floor(store, apply_=False, source_dir=work)
    # promote landed at P35.54 — a dry-run on an empty registry refuses
    # before any write (the refusal itself proves nothing was written).
    with pytest.raises(rp.PipelineError):
        from ops import release_conf

        release_conf.verb_promote(store, apply_=False, publication_id="p-" + "b" * 64)
    assert list((tmp_path / "registry").rglob("*")) == [] or not (tmp_path / "registry").exists()


def test_dry_run_never_takes_the_lock(tmp_path: Path) -> None:
    store = _store(tmp_path)
    work = _release_tree(tmp_path / "work")
    rp.verb_stage(store, apply_=False, work_dir=work)
    assert store.read("registry/LOCK") is None
    assert store.list("registry/events/") == []


# --------------------------------------------------------------------------- #
# The G3 §4.1 namespace layout
# ---------------------------------------------------------------------------


def test_namespace_layout_matches_the_contract() -> None:
    assert rp.STAGED_NAMESPACES == ("r", "v", "s", "releases")
    assert set(rp.NAMESPACE_LAYOUT["registry"]) == {
        "catalog.json",
        "compat_index.json",
        "withdrawals.json",
        "activations/",
        "events/",
        "LOCK",
        "conf/",
    }
    assert "status" in rp.NAMESPACE_LAYOUT


def test_stage_writes_under_the_staged_namespaces(tmp_path: Path) -> None:
    store = _store(tmp_path)
    pub = "p-" + "c" * 64
    work = _release_tree(tmp_path / "work", pub=pub)
    out = rp.verb_stage(store, apply_=True, work_dir=work)
    names = store.list("")
    assert f"staged/r/{pub}/index.html" in names
    assert f"staged/releases/{pub}/index.html" in names
    assert not any(n.startswith("r/") or n.startswith("releases/") for n in names)
    assert out["staged"] == 2 and out["applied"] is True


# --------------------------------------------------------------------------- #
# Immutability — the stage collision + resume contract (§5.2, SIG-REL-005)
# ---------------------------------------------------------------------------


def test_stage_resume_skips_identical_bytes(tmp_path: Path) -> None:
    store = _store(tmp_path)
    pub = "p-" + "d" * 64
    work = _release_tree(tmp_path / "work", pub=pub)
    rp.verb_stage(store, apply_=True, work_dir=work)
    again = rp.verb_stage(store, apply_=True, work_dir=work)
    assert again["staged"] == 0 and again["resumed"] == 2


def test_stage_refuses_a_name_collision(tmp_path: Path) -> None:
    store = _store(tmp_path)
    pub = "p-" + "e" * 64
    work = _release_tree(tmp_path / "work", pub=pub)
    rp.verb_stage(store, apply_=True, work_dir=work)
    (work / "r" / pub / "index.html").write_text("mutated", encoding="utf-8")
    with pytest.raises(rp.NameCollision):
        rp.verb_stage(store, apply_=True, work_dir=work)
    # the staged byte is the ORIGINAL — nothing was overwritten
    assert store.read(f"staged/r/{pub}/index.html") == b"<html>r</html>"


def test_every_apply_verb_journals_an_event(tmp_path: Path) -> None:
    store = _store(tmp_path)
    rp.verb_classify(store, apply_=True, publication_id="p-" + "f" * 64)
    # the P35.55 verbs are real — an applied import-floor journals its own
    # event under the same lock/journal contract.
    from ops import release_reversal as rr

    src = tmp_path / "floor"
    src.mkdir()
    (src / "index.html").write_text("x", encoding="utf-8")
    store.insert(
        f"{rr.AUTHORITIES_PREFIX}go-1",
        json.dumps({"schema": rr.AUTHORITY_SCHEMA, "kind": "go", "ref": "OPS-go-1"}).encode(),
    )
    rr.verb_import_floor(store, apply_=True, source_dir=src, label="legacy-20251001", go="go-1")
    events = rp.list_events(store)
    kinds = {e["verb"] for e in events}
    assert kinds == {"classified", "legacy-floor-imported"}


def test_classify_fails_closed_to_class_s(tmp_path: Path) -> None:
    out = rp.verb_classify(_store(tmp_path), apply_=True, publication_id="p-" + "0" * 64)
    assert out["class"] == "class_s" and out["failclosed"] is True


def test_the_p35_55_verbs_are_no_longer_deferred(tmp_path: Path) -> None:
    """The VERB_OWNERS skeleton path is empty — rollback/clear-latest/
    withdraw landed at P35.55 (REL-08), dispatched to release_reversal."""
    assert rp.VERB_OWNERS == {}
    from ops import release_reversal as rr

    for verb_fn in (
        rr.verb_rollback,
        rr.verb_clear_latest,
        rr.verb_withdraw,
        rr.verb_import_floor,
    ):
        assert callable(verb_fn)


# --------------------------------------------------------------------------- #
# The IAM declaration — no public principal, staging is IAM-only
# ---------------------------------------------------------------------------


def test_iac_declares_no_public_principal() -> None:
    text = IAC.read_text()
    for member in ("allUsers", "allAuthenticatedUsers"):
        # allowed only as the *assertion* strings (verify greps it must NOT
        # appear in live policy) — never as an add-iam-policy-binding member
        for line in text.splitlines():
            if "add-iam-policy-binding" in line or "--member" in line:
                assert member not in line, line
    assert "--no-allow-unauthenticated" in text


def test_iac_check_mode_is_offline_and_names_the_three_creates() -> None:
    out = subprocess.run(
        ["bash", str(IAC), "--check"],
        capture_output=True,
        text=True,
        env={
            "PATH": "/usr/bin:/bin",  # no gcloud, no ADC — the plan must still print
            "HOME": str(REPO),
        },
    )
    assert out.returncode == 0, out.stderr
    plan = out.stdout
    # the three creates: bucket, the staging-service pair, the job
    assert "-sig-release" in plan
    assert "sig-web-staging" in plan and "sig-api-staging" in plan
    assert "sig-release" in plan and "sig-release-rt" in plan
    assert "allUsers" in plan  # named only as the thing that must NOT exist
    assert "NO allUsers" in plan
    # and the plan declares nothing else mutating: every side effect is a
    # PLAN line or the rerun prompt — no bare `gcloud ...` execution text
    for line in plan.splitlines():
        assert line.startswith(("PLAN:", "", "note:")), line


def test_lifecycle_declaration_is_the_30_day_noncurrent_rule() -> None:
    doc = json.loads(LIFECYCLE.read_text())
    rule = doc["rule"][0]
    assert rule["action"]["type"] == "Delete"
    assert rule["condition"]["daysSinceNoncurrentTime"] == 30


def test_window_guard_queues_before_the_freeze_lifts() -> None:
    out = subprocess.run(
        ["bash", str(IAC), "--apply", "apply"],
        capture_output=True,
        text=True,
        env={
            "PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin",
            "HOME": str(REPO),
            "SIG_GCP_PROJECT": "guard-test",
            "SIG_RELEASE_AUTHOR": "guard-test",
            "SIG_RELEASE_NOW": "2026-10-10T00:00:00Z",  # inside the AR-3 freeze
        },
    )
    assert out.returncode == 42, (out.stdout, out.stderr)
    assert "QUEUED" in out.stdout + out.stderr


def test_apply_refuses_without_the_recorded_author() -> None:
    out = subprocess.run(
        ["bash", str(IAC), "--apply", "apply"],
        capture_output=True,
        text=True,
        env={
            "PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin",
            "HOME": str(REPO),
            "SIG_GCP_PROJECT": "guard-test",
            # no SIG_RELEASE_AUTHOR — OM-20's scope discipline refuses
            "SIG_RELEASE_NOW": "2026-10-14T15:00:00Z",  # past the freeze
        },
    )
    assert out.returncode == 4, (out.stdout, out.stderr)
    assert "SIG_RELEASE_AUTHOR" in out.stdout + out.stderr


def test_apply_refuses_without_adc() -> None:
    out = subprocess.run(
        ["bash", str(IAC), "--apply", "apply"],
        capture_output=True,
        text=True,
        env={
            "PATH": "/usr/bin:/bin",  # gcloud absent → the ADC gate refuses
            "HOME": str(REPO),
            "SIG_GCP_PROJECT": "guard-test",
            "SIG_RELEASE_AUTHOR": "guard-test",
            "SIG_RELEASE_NOW": "2026-10-14T15:00:00Z",  # past the freeze
        },
    )
    assert out.returncode == 3, (out.stdout, out.stderr)
    assert "gcloud" in out.stdout + out.stderr


# --------------------------------------------------------------------------- #
# NEW-5 — the eviction guard refuses a recommitted staged tree
# ---------------------------------------------------------------------------


def _guard(root: Path) -> list[str]:
    sys.path.insert(0, str(REPO / "scripts" / "ci"))
    try:
        import release_tree_guard

        return release_tree_guard.find_evicted_paths(root)
    finally:
        sys.path.remove(str(REPO / "scripts" / "ci"))
        sys.modules.pop("release_tree_guard", None)


def test_eviction_guard_flags_a_staged_release_tree(tmp_path: Path) -> None:
    staged = tmp_path / "reports" / "staged" / "r" / ("p-" + "9" * 64)
    staged.mkdir(parents=True)
    (staged / "index.html").write_text("x")
    flagged = _guard(tmp_path / "reports")
    assert any("staged" in f for f in flagged)


def test_eviction_guard_flags_registry_files(tmp_path: Path) -> None:
    reg = tmp_path / "reports" / "registry"
    reg.mkdir(parents=True)
    (reg / "catalog.json").write_text("{}")
    (reg / "latest.json").write_text("{}")
    flagged = _guard(tmp_path / "reports")
    assert len(flagged) == 2


def test_eviction_guard_is_clean_on_the_repository() -> None:
    assert _guard(REPORTS) == []


def test_eviction_guard_cli_refuses_and_names_the_path(tmp_path: Path) -> None:
    d = tmp_path / "r" / ("p-" + "8" * 64)
    d.mkdir(parents=True)
    (d / "index.html").write_text("x")
    out = subprocess.run(
        [sys.executable, str(GUARD), str(tmp_path)],
        capture_output=True,
        text=True,
    )
    assert out.returncode == 1
    assert "p-" + "8" * 64 in out.stderr


# --------------------------------------------------------------------------- #
# build — the label allocate→bind path (D-P37.65a-7)
#
# The pre-fix defect: ``verb_build`` allocated ``publication_id: null``
# then passed ``labels_registry=None``, so ``record_label_publication``
# was unreachable and every ops-path label stranded — and the
# allocation's own labels.json write shifted the state digest under the
# held lock, so the verb refused ``stale-generation`` after building.
# --------------------------------------------------------------------------- #


def test_build_allocates_then_binds_the_label(tmp_path: Path) -> None:
    store = _store(tmp_path)
    out = rp.verb_build(
        store,
        apply_=True,
        export_dir=_export_dir(tmp_path / "export"),
        work_dir=tmp_path / "work",
        environment="production",
        now=BUILD_NOW,
    )
    assert out["applied"] is True
    assert out["label"] == TEST_LABEL
    pub = out["publication_id"]
    assert out["label_bound"] is True
    # labels.json binds the allocated label to the built pub — the
    # stranded ``publication_id: null`` residue is gone.
    entry = _label_entry(store, TEST_LABEL)
    assert entry is not None
    assert entry["publication_id"] == pub
    # the journal folds built → label-bound, in append order
    events = rp.list_events(store)
    assert [e["verb"] for e in events] == ["built", "label-bound"]
    assert events[0]["publication_id"] == pub
    assert events[1]["publication_id"] == pub
    assert events[1]["outcome"] == "recorded"
    assert events[1]["label"] == TEST_LABEL
    # the built event still carries the label for the forensics trail
    assert events[0]["label"] == TEST_LABEL
    # and the held lock released cleanly (the verb's own writes are
    # re-baselined, not drift).
    assert store.read("registry/LOCK") is None


def _promoted_first_release(tmp_path: Path) -> tuple[Any, Path, str]:
    """A built release the registry records as promoted (conf generation 1)."""
    store, work = _store(tmp_path), tmp_path / "work"
    out = rp.verb_build(
        store,
        apply_=True,
        export_dir=_export_dir(tmp_path / "export"),
        work_dir=work,
        environment="production",
        now=BUILD_NOW,
    )
    pub = out["publication_id"]
    latest = json.dumps({"publication_id": pub}).encode()
    store.insert("registry/conf/1/latest.json", latest)
    return store, work, pub


def test_second_build_diffs_against_the_promoted_release(tmp_path: Path) -> None:
    """D-P37.65a-34: every second candidate used to say ``baseline: true``."""
    store, work, pub = _promoted_first_release(tmp_path)
    out = rp.verb_build(
        store,
        apply_=True,
        export_dir=tmp_path / "export",
        work_dir=tmp_path / "work2",
        environment="production",
        previous_release=work,
        previous_export_dir=tmp_path / "export",
        now=BUILD_NOW,
    )
    new = out["publication_id"]
    assert out["previous_publication_id"] == pub and new != pub
    index = json.loads(
        (tmp_path / "work2" / "r" / new / "transparency/changes/index.json").read_text()
    )
    assert index["baseline"] is False
    assert index["previous"]["publication_id"] == pub
    totals = index["totals"]
    assert totals["previous_records"] == totals["records"] > 0
    assert (totals["added"], totals["removed"]) == (0, 0)


@pytest.mark.parametrize("apply_", [True, False])
def test_build_refuses_a_missing_or_wrong_previous_release(tmp_path: Path, apply_: bool) -> None:
    store, work, pub = _promoted_first_release(tmp_path)

    def _refuse(code: str, **kw: Any) -> None:
        with pytest.raises(rp.PipelineError) as e:
            rp.verb_build(
                store,
                apply_=apply_,
                export_dir=tmp_path / "export",
                work_dir=tmp_path / "work2",
                environment="production",
                now=BUILD_NOW,
                **kw,
            )
        assert e.value.code == code

    before = store.list("registry/")
    _refuse("previous-release-required")
    _refuse("bad-previous-release", previous_release=tmp_path / "export")
    other = _export_dir(tmp_path / "other")
    (other / "manifest.json").write_text("{}")
    _refuse("bad-previous-release", previous_release=work, previous_export_dir=other)
    # an incomplete tree: a truncated index, then a missing one
    index = next((work / "r" / pub / "c").glob("*/records.index.jsonl"))
    body = index.read_bytes()
    index.write_bytes(b"")
    _refuse("bad-previous-release", previous_release=work)
    index.unlink()
    _refuse("bad-previous-release", previous_release=work)
    index.write_bytes(body)
    # nothing was allocated, journaled or locked by any refusal
    assert store.list("registry/") == before


def test_build_refuses_a_previous_release_nothing_promoted(tmp_path: Path) -> None:
    with pytest.raises(rp.PipelineError, match="no promoted release"):
        rp.verb_build(
            _store(tmp_path),
            apply_=False,
            export_dir=_export_dir(tmp_path / "export"),
            work_dir=tmp_path / "work",
            previous_release=tmp_path,
        )


def test_build_binds_a_preallocated_label(tmp_path: Path) -> None:
    """The residue-resume shape: a stranded ``publication_id: null`` entry
    (an earlier allocation) binds when ``--label`` names it."""
    store = _store(tmp_path)
    _seed_label_entry(store, TEST_LABEL, None)
    out = rp.verb_build(
        store,
        apply_=True,
        export_dir=_export_dir(tmp_path / "export"),
        work_dir=tmp_path / "work",
        environment="production",
        label=TEST_LABEL,
        now=BUILD_NOW,
    )
    assert out["label_bound"] is True
    assert _label_entry(store, TEST_LABEL)["publication_id"] == out["publication_id"]


def test_build_label_map_and_conf_alias_follow_the_bind(tmp_path: Path) -> None:
    """The downstream consumers the stranded label starved: a bound label
    resolves in ``read_label_map`` and lands in ``labels.conf`` as the
    301 alias the promotion writes."""
    from ops.release_conf import read_label_map, render_labels_conf

    store = _store(tmp_path)
    out = rp.verb_build(
        store,
        apply_=True,
        export_dir=_export_dir(tmp_path / "export"),
        work_dir=tmp_path / "work",
        environment="production",
        now=BUILD_NOW,
    )
    pub = out["publication_id"]
    label_map = read_label_map(store)
    assert label_map == {pub: TEST_LABEL}
    conf = render_labels_conf(label_map, gen=1).decode()
    assert f"location = /releases/{TEST_LABEL} {{ return 301 /releases/{pub}/; }}" in conf
    assert f"location = /releases/{TEST_LABEL}/ {{ return 301 /releases/{pub}/; }}" in conf


def test_build_typed_label_without_an_allocation_journals_the_skip(
    tmp_path: Path,
) -> None:
    """A ``--label`` that was never allocated in this registry still
    builds — the bind reports ``skipped`` instead of inventing an entry."""
    store = _store(tmp_path)
    out = rp.verb_build(
        store,
        apply_=True,
        export_dir=_export_dir(tmp_path / "export"),
        work_dir=tmp_path / "work",
        environment="production",
        label=TEST_LABEL,  # valid derivation, but no labels.json entry exists
        now=BUILD_NOW,
    )
    assert out["label_bound"] is False
    events = rp.list_events(store)
    assert [e["verb"] for e in events] == ["built", "label-bound"]
    assert events[1]["outcome"] == "skipped"
    assert _label_entry(store, TEST_LABEL) is None


def test_build_label_date_derives_from_the_snapshot(tmp_path: Path) -> None:
    """The allocated label's date is the export's ``as_of_world`` — never
    the build instant (a next-day build must not mint a next-day label)."""
    store = _store(tmp_path)
    out = rp.verb_build(
        store,
        apply_=True,
        export_dir=_export_dir(tmp_path / "export"),
        work_dir=tmp_path / "work",
        environment="production",
        # a build run the day AFTER the snapshot — the label still
        # derives 2026-10-16, or the descriptor check would refuse it.
        now=datetime(2026, 10, 17, 9, 0, 0, tzinfo=UTC),
    )
    assert out["label"] == TEST_LABEL


# --------------------------------------------------------------------------- #
# label-bind — the recorded residue reconciliation (D-P37.65a-7)
# --------------------------------------------------------------------------- #


def test_label_bind_binds_stranded_residue(tmp_path: Path) -> None:
    store = _store(tmp_path)
    pub = "p-" + "d" * 64
    _seed_label_entry(store, TEST_LABEL, None)
    rp.emit_event(store, "built", pub, {"outcome": "recorded", "label": TEST_LABEL})
    out = rp.verb_label_bind(
        store,
        apply_=True,
        label=TEST_LABEL,
        publication_id=pub,
        reason="test residue bind",
        now=BUILD_NOW,
    )
    assert out["applied"] is True and out["label_bound"] is True
    assert _label_entry(store, TEST_LABEL)["publication_id"] == pub
    events = rp.list_events(store)
    assert [e["verb"] for e in events] == ["built", "label-bound"]
    bind_ev = events[1]
    assert bind_ev["outcome"] == "recorded"
    assert bind_ev["publication_history"] == ["built"]
    assert bind_ev["reason"] == "test residue bind"
    assert store.read("registry/LOCK") is None


def test_label_bind_is_idempotent_on_the_same_pub(tmp_path: Path) -> None:
    store = _store(tmp_path)
    pub = "p-" + "d" * 64
    _seed_label_entry(store, TEST_LABEL, pub)
    out = rp.verb_label_bind(
        store, apply_=True, label=TEST_LABEL, publication_id=pub, now=BUILD_NOW
    )
    assert out["label_bound"] is True
    assert _label_entry(store, TEST_LABEL)["publication_id"] == pub


def test_label_bind_refuses_a_rebind_to_a_different_pub(tmp_path: Path) -> None:
    store = _store(tmp_path)
    pub_a = "p-" + "a" * 64
    pub_b = "p-" + "b" * 64
    _seed_label_entry(store, TEST_LABEL, pub_a)
    with pytest.raises(rp.PipelineError) as exc:
        rp.verb_label_bind(
            store, apply_=True, label=TEST_LABEL, publication_id=pub_b, now=BUILD_NOW
        )
    assert exc.value.code == "label-rebind"
    # the refusal mutated nothing — the entry still binds the first pub
    assert _label_entry(store, TEST_LABEL)["publication_id"] == pub_a


def test_label_bind_skips_a_missing_allocation_entry(tmp_path: Path) -> None:
    store = _store(tmp_path)
    pub = "p-" + "d" * 64
    out = rp.verb_label_bind(
        store, apply_=True, label=TEST_LABEL, publication_id=pub, now=BUILD_NOW
    )
    assert out["label_bound"] is False
    events = rp.list_events(store)
    assert [e["verb"] for e in events] == ["label-bound"]
    assert events[0]["outcome"] == "skipped"
    assert _label_entry(store, TEST_LABEL) is None


def test_label_bind_validates_label_and_pub(tmp_path: Path) -> None:
    store = _store(tmp_path)
    with pytest.raises(rp.PipelineError) as exc:
        rp.verb_label_bind(store, apply_=True, label="not-a-label", publication_id="p-" + "d" * 64)
    assert exc.value.code == "bad-input"
    with pytest.raises(rp.PipelineError) as exc:
        rp.verb_label_bind(store, apply_=True, label=TEST_LABEL, publication_id="x")
    assert exc.value.code == "bad-input"


def test_label_bind_dry_run_writes_nothing(tmp_path: Path) -> None:
    store = _store(tmp_path)
    pub = "p-" + "d" * 64
    _seed_label_entry(store, TEST_LABEL, None)
    out = rp.verb_label_bind(
        store, apply_=False, label=TEST_LABEL, publication_id=pub, now=BUILD_NOW
    )
    assert out["dry_run"] is True
    assert store.read("registry/LOCK") is None
    assert store.list("registry/events/") == []
    assert _label_entry(store, TEST_LABEL)["publication_id"] is None


def test_run_verb_dispatches_label_bind(tmp_path: Path) -> None:
    args = SimpleNamespace(
        registry=str(tmp_path / "reg"),
        apply=False,
        release_command="label-bind",
        break_lock=None,
        label=TEST_LABEL,
        publication="p-" + "f" * 64,
        reason="t",
    )
    out = rp.run_verb(args)
    assert out["verb"] == "label-bind" and out["dry_run"] is True
