# SPDX-License-Identifier: Apache-2.0
# Copyright (C) 2026 The SIG project. Code is Apache-2.0; data and documentation
# carry per-artifact licences — see LICENSE and docs/2_canonical_design_spec.md §42.
"""ADR-260 — GQ-20's first-release "baseline established" outcome.

GQ-20 passes (``basis = "baseline-established"``) only when BOTH signals
hold: the candidate's TX-14 changes index says ``baseline: true`` /
``previous: null`` AND the release registry records zero promoted
publications. Every other case is ``not_evaluable`` and the enforce gate
(and V15) fails closed."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from exports.quality import (
    BASELINE_ESTABLISHED_BASIS,
    RegistryError,
    baseline_established_outcome,
    build_quality_report,
    load_registry,
    run_release_gate,
)
from ops.quality import (
    EvalContext,
    evaluate_gq20,
    main,
    run_quality_probe,
)

from ops import release_pipeline as rp
from ops import release_verify as rv

PUB = "p-" + "a" * 64
OLD = "p-" + "b" * 64
T0 = datetime(2026, 12, 6, 19, 0, tzinfo=UTC)


def _gq20() -> Any:
    return next(c for c in load_registry().checks if c.check_id == "GQ-20")


def _index(root: Path, *, pub: str = PUB, baseline: bool = True, previous: Any = None) -> Path:
    path = root / "r" / pub / "transparency" / "changes" / "index.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "schema": "sig.release-changes/1",
                "release": {"publication_id": pub, "label": "2026-12-06.1"},
                "previous": previous,
                "baseline": baseline,
                "totals": {
                    "added": 12,
                    "removed": 0,
                    "changed": 0,
                    "records": 12,
                    "previous_records": 0,
                },
            }
        ),
        encoding="utf-8",
    )
    return path


def _registry(root: Path, *, built: str | None = PUB) -> rp.LocalDirStore:
    store = rp.LocalDirStore(root)
    (root / "registry").mkdir(parents=True, exist_ok=True)
    if built:
        rp.emit_event(store, "built", built, {"outcome": "recorded"}, now=T0)
    return store


def _row(report: dict[str, Any]) -> dict[str, Any]:
    return next(c for c in report["checks"] if c["id"] == "GQ-20")


def _run(ctx: EvalContext) -> tuple[dict[str, Any], dict[str, Any]]:
    report = build_quality_report(
        load_registry(), [evaluate_gq20(_gq20(), ctx)], placement="R", target="fixture"
    )
    return _row(report), run_release_gate(report)


# --- the one passing case ---------------------------------------------------


def test_first_release_with_both_signals_is_baseline_established_pass(tmp_path: Path) -> None:
    _index(tmp_path / "tree")
    store = _registry(tmp_path / "reg")
    row, gate = _run(EvalContext(scan_dir=tmp_path / "tree", registry_store=store))
    assert row["outcome"] == "pass"
    assert row["detail"]["basis"] == BASELINE_ESTABLISHED_BASIS
    # no retention figure is asserted — the population is structurally empty
    assert (row["offered"], row["evaluated"], row["measured"]) == (0, 0, None)
    signals = row["detail"]["signals"]
    assert signals["changes_index"]["baseline"] is True
    assert signals["changes_index"]["previous"] is None
    assert signals["changes_index"]["publication_id"] == PUB
    assert signals["registry"]["promoted_publications"] == 0
    assert signals["registry"]["promoted"] == []
    assert signals["registry"]["candidate_journal_events"] == 1
    assert gate["verdict"] == "pass"
    assert gate["baseline_established"] == ["GQ-20"]
    assert gate["invalid_baseline_established"] == []


def test_the_candidate_itself_promoted_is_still_the_baseline(tmp_path: Path) -> None:
    """P posture: the candidate already promoted is excluded, as V14 does."""
    _index(tmp_path / "tree")
    store = _registry(tmp_path / "reg")
    rp.emit_event(store, "promoted", PUB, {"outcome": "promoted"}, now=T0)
    row, gate = _run(EvalContext(scan_dir=tmp_path / "tree", registry_store=store))
    assert row["outcome"] == "pass" and gate["verdict"] == "pass"


# --- every other case fails closed -------------------------------------------


def _promote_via_catalog(store: rp.LocalDirStore, root: Path) -> None:
    (root / "registry" / "catalog.json").write_text(
        json.dumps({"publications": [{"publication_id": OLD, "state": "promoted"}]})
    )


def _promote_via_journal(store: rp.LocalDirStore, root: Path) -> None:
    rp.emit_event(store, "promoted", OLD, {"outcome": "promoted"}, now=T0)


def _promote_via_latest(store: rp.LocalDirStore, root: Path) -> None:
    (root / "registry" / "latest.json").write_text(json.dumps({"publication_id": OLD}))


def _promote_via_conf(store: rp.LocalDirStore, root: Path) -> None:
    gen = root / "registry" / "conf" / "1"
    gen.mkdir(parents=True)
    (gen / "latest.json").write_text(json.dumps({"publication_id": OLD, "conf_gen": 1}))


def _promote_via_legacy_catalog(store: rp.LocalDirStore, root: Path) -> None:
    """The older exports-layout catalog lists only activated pubs, no state."""
    (root / "registry" / "catalog.json").write_text(
        json.dumps({"publications": [{"publication_id": OLD}]})
    )


@pytest.mark.parametrize(
    "promote",
    [
        _promote_via_catalog,
        _promote_via_journal,
        _promote_via_latest,
        _promote_via_conf,
        _promote_via_legacy_catalog,
    ],
)
def test_index_baseline_but_registry_has_a_promoted_publication_fails_closed(
    tmp_path: Path, promote: Any
) -> None:
    _index(tmp_path / "tree")
    store = _registry(tmp_path / "reg")
    promote(store, tmp_path / "reg")
    row, gate = _run(EvalContext(scan_dir=tmp_path / "tree", registry_store=store))
    assert row["outcome"] == "not_evaluable"
    assert "signals disagree" in row["reason"]
    assert gate["verdict"] == "fail"
    assert gate["not_evaluable_enforce"] == ["GQ-20"]


def test_a_never_promoted_catalog_entry_does_not_count(tmp_path: Path) -> None:
    _index(tmp_path / "tree")
    store = _registry(tmp_path / "reg")
    (tmp_path / "reg" / "registry" / "catalog.json").write_text(
        json.dumps({"entries": [{"publication_id": OLD, "state": "never-promoted"}]})
    )
    row, _ = _run(EvalContext(scan_dir=tmp_path / "tree", registry_store=store))
    assert row["outcome"] == "pass"


def test_missing_changes_index_fails_closed(tmp_path: Path) -> None:
    (tmp_path / "tree").mkdir()
    store = _registry(tmp_path / "reg")
    row, gate = _run(EvalContext(scan_dir=tmp_path / "tree", registry_store=store))
    assert row["outcome"] == "not_evaluable"
    assert "transparency/changes/index.json" in row["reason"]
    assert gate["verdict"] == "fail"


def test_named_changes_index_absent_fails_closed(tmp_path: Path) -> None:
    store = _registry(tmp_path / "reg")
    row, gate = _run(EvalContext(changes_index=tmp_path / "nope.json", registry_store=store))
    assert row["outcome"] == "not_evaluable" and gate["verdict"] == "fail"


def _second(
    tmp_path: Path,
    *,
    removed: int = 0,
    unexplained: int = 0,
    served: str = OLD,
    report_on: str | None = OLD,
    **index_over: Any,
) -> EvalContext:
    """A second release's inputs: 1,000 previous records, OLD promoted."""
    path = _index(tmp_path / "tree", baseline=False, previous={"publication_id": OLD})
    doc = json.loads(path.read_text())
    doc["totals"] = {
        "previous_records": 1000,
        "removed": removed,
        "added": 5,
        "changed": 0,
        "records": 1005 - removed,
    }
    doc["dossiers"] = {"unexplained": unexplained, "beyond_limit": unexplained, "top": []}
    doc.update(index_over)
    path.write_text(json.dumps(doc))
    store = _registry(tmp_path / "reg")
    store.insert("registry/conf/1/latest.json", json.dumps({"publication_id": served}).encode())
    report = tmp_path / "previous-report.json"
    if report_on:
        checks = [{"id": "GQ-10", "measured": 1.01, "outcome": "pass"}]
        target = f"hosted-spine+release:{report_on}"
        report.write_text(json.dumps({"target": target, "checks": checks}))
    return EvalContext(
        scan_dir=tmp_path / "tree",
        registry_store=store,
        previous_report=report if report_on else None,
    )


@pytest.mark.parametrize(
    ("removed", "unexplained", "outcome"),
    [(0, 0, "pass"), (1, 0, "pass"), (2, 0, "fail"), (0, 1, "fail")],
)
def test_second_release_is_measured_against_the_promoted_one(
    tmp_path: Path, removed: int, unexplained: int, outcome: str
) -> None:
    ctx = _second(tmp_path, removed=removed, unexplained=unexplained)
    row, gate = _run(ctx)
    assert row["outcome"] == outcome
    assert (row["offered"], row["evaluated"]) == (1000, 1000)
    assert row["measured"] == pytest.approx((1000 - removed) / 1000)
    assert ("GQ-20" in gate["enforce_failures"]) is (outcome == "fail")


@pytest.mark.parametrize(
    ("over", "why"),
    [
        ({"served": "p-" + "c" * 64}, "the registry serves"),
        ({"report_on": None}, "--previous-report"),
        ({"report_on": PUB}, "is not a report on"),
        ({"dossiers": None}, "no per-dossier deltas"),
        ({"totals": {}}, "no usable totals"),
        (
            {"totals": {"previous_records": 9, "removed": 0, "added": 0, "records": 5}},
            "do not reconcile",
        ),
        ({"previous": None}, "contradicts itself"),
    ],
)
def test_second_release_fails_closed_on_a_missing_or_wrong_side(
    tmp_path: Path, over: dict[str, Any], why: str
) -> None:
    row, gate = _run(_second(tmp_path, **over))
    assert row["outcome"] == "not_evaluable" and why in row["reason"]
    assert gate["verdict"] == "fail" and gate["not_evaluable_enforce"] == ["GQ-20"]


def test_an_r_run_carries_every_other_checks_delta(tmp_path: Path) -> None:
    row = _row(run_quality_probe(_second(tmp_path), placement="R", target="fixture"))
    deltas = row["detail"]["check_deltas"]
    assert deltas["GQ-10"]["previous"] == 1.01 and deltas["GQ-10"]["previous_outcome"] == "pass"
    assert "GQ-20" not in deltas and deltas["GQ-24"]["previous"] is None


def test_no_registry_fails_closed(tmp_path: Path) -> None:
    _index(tmp_path / "tree")
    row, gate = _run(EvalContext(scan_dir=tmp_path / "tree"))
    assert row["outcome"] == "not_evaluable" and gate["verdict"] == "fail"


def test_a_registry_without_the_candidates_journal_fails_closed(tmp_path: Path) -> None:
    """An empty (or wrong) registry path must not read as "zero promoted"."""
    _index(tmp_path / "tree")
    store = _registry(tmp_path / "reg", built=None)
    row, gate = _run(EvalContext(scan_dir=tmp_path / "tree", registry_store=store))
    assert row["outcome"] == "not_evaluable"
    assert "no event for the candidate" in row["reason"]
    assert gate["verdict"] == "fail"


def test_ambiguous_changes_indexes_fail_closed(tmp_path: Path) -> None:
    _index(tmp_path / "tree")
    _index(tmp_path / "tree", pub=OLD)
    store = _registry(tmp_path / "reg")
    row, _ = _run(EvalContext(scan_dir=tmp_path / "tree", registry_store=store))
    assert row["outcome"] == "not_evaluable" and "ambiguous" in row["reason"]


# --- the gate refuses a loose claim -----------------------------------------


def test_baseline_established_outcome_refuses_other_checks() -> None:
    other = next(c for c in load_registry().checks if c.check_id == "GQ-14")
    with pytest.raises(RegistryError):
        baseline_established_outcome(
            other,
            reason="x",
            detail={
                "signals": {
                    "changes_index": {"baseline": True, "previous": None},
                    "registry": {"promoted_publications": 0, "promoted": []},
                }
            },
        )


@pytest.mark.parametrize(
    "mutate",
    [
        lambda r: r.update(id="GQ-14"),
        lambda r: r["detail"].pop("signals"),
        lambda r: r["detail"]["signals"]["changes_index"].update(baseline=False),
        lambda r: r["detail"]["signals"]["registry"].update(promoted_publications=1),
        lambda r: r["detail"]["signals"]["registry"].update(promoted_publications=False),
    ],
)
def test_gate_blocks_a_baseline_established_row_without_both_signals(
    tmp_path: Path, mutate: Any
) -> None:
    _index(tmp_path / "tree")
    store = _registry(tmp_path / "reg")
    report = build_quality_report(
        load_registry(),
        [evaluate_gq20(_gq20(), EvalContext(scan_dir=tmp_path / "tree", registry_store=store))],
        placement="R",
        target="fixture",
    )
    mutate(report["checks"][0])
    gate = run_release_gate(report)
    assert gate["verdict"] == "fail"
    assert gate["invalid_baseline_established"] == [report["checks"][0]["id"]]


# --- the runner + CLI --------------------------------------------------------


def test_r_run_dispatches_gq20_to_the_evaluator(tmp_path: Path) -> None:
    _index(tmp_path / "tree")
    store = _registry(tmp_path / "reg")
    report = run_quality_probe(
        EvalContext(scan_dir=tmp_path / "tree", registry_store=store), placement="R"
    )
    assert _row(report)["outcome"] == "pass"
    assert _row(report)["detail"]["basis"] == BASELINE_ESTABLISHED_BASIS


def test_cli_run_reads_registry_and_changes_index(tmp_path: Path) -> None:
    index = _index(tmp_path / "tree")
    _registry(tmp_path / "reg")
    out = tmp_path / "out"
    main(
        [
            "run",
            "--placement",
            "R",
            "--changes-index",
            str(index),
            "--registry",
            str(tmp_path / "reg"),
            "--out",
            str(out),
        ]
    )
    report = json.loads((out / "quality-report.json").read_text())
    assert _row(report)["outcome"] == "pass"


# --- V15 -----------------------------------------------------------------------


def _v15(tmp_path: Path, report: dict[str, Any]) -> dict[str, Any]:
    ctx = rv.VerifyContext(
        mode="S",
        work_dir=tmp_path,
        pub=PUB,
        fetcher=None,  # type: ignore[arg-type] — V15 reads only the report
        origin=f"tree:{tmp_path}",
        origin_kind="tree",
        quality_report=report,
    )
    return rv.check_v15(ctx)


def test_v15_passes_a_report_carrying_baseline_established(tmp_path: Path) -> None:
    _index(tmp_path / "tree")
    store = _registry(tmp_path / "reg")
    report = build_quality_report(
        load_registry(),
        [evaluate_gq20(_gq20(), EvalContext(scan_dir=tmp_path / "tree", registry_store=store))],
        placement="R",
        target="fixture",
    )
    row = _v15(tmp_path, report)
    assert row["status"] == "pass", json.dumps(row["evidence"], indent=1)
    assert row["evidence"]["gate"]["baseline_established"] == ["GQ-20"]
    assert "baseline established" in row["detail"]


def test_v15_fails_a_baseline_established_row_missing_a_signal(tmp_path: Path) -> None:
    _index(tmp_path / "tree")
    store = _registry(tmp_path / "reg")
    report = build_quality_report(
        load_registry(),
        [evaluate_gq20(_gq20(), EvalContext(scan_dir=tmp_path / "tree", registry_store=store))],
        placement="R",
        target="fixture",
    )
    report["checks"][0]["detail"]["signals"]["registry"]["promoted_publications"] = 2
    row = _v15(tmp_path, report)
    assert row["status"] == "fail"
    assert row["evidence"]["gate"]["invalid_baseline_established"] == ["GQ-20"]
