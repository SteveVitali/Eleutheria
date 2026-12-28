# SPDX-License-Identifier: Apache-2.0
# Copyright (C) 2026 The SIG project. Code is Apache-2.0; data and documentation
# carry per-artifact licences — see LICENSE and docs/2_canonical_design_spec.md §42.
"""D-P37.68d-3 — the export diagnostic mode (``--diagnostic-collect-errors``).

* the :class:`ErrorCollector` guard/stage contract — disabled it is fully
  transparent; enabled it records an ``Exception`` and continues, but
  ``MemoryError`` and ``BaseException`` always propagate;
* a pure placement-bound fixture export with one top-level stage and one
  per-dossier slice injected to fail: diagnostic ON completes, records both,
  writes the ``DIAGNOSTIC`` marker + ``diagnostic-report/errors.json`` and stamps
  the manifest; diagnostic OFF the same injection still raises (fail-fast);
* diagnostic OFF the build is byte-identical to a build with no collector;
* the CLI exit codes (4 with errors, 0 without) and the flag's scope;
* the release builder refuses a diagnostic export.
"""

from __future__ import annotations

import importlib.util as _ilu
import json
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from exports.diagnostic import ErrorCollector
from exports.manifest import BuildSpec
from exports.shaping import build_shaped_dataset, parse_shaping_claims
from exports.spine_export import build_spine_export
from placement_fixtures import build_placement_env
from test_keyed_dossiers import _extra_claims
from test_spine_export import _fixture_claims, _rows24

from exports import diagnostic as D

_needs_duckdb = pytest.mark.skipif(
    _ilu.find_spec("duckdb") is None,
    reason="duckdb is required for the placement engine",
)


# --------------------------------------------------------------------------- #
# the collector contract
# --------------------------------------------------------------------------- #


def test_disabled_guard_is_transparent() -> None:
    dx = ErrorCollector()
    assert dx.enabled is False
    with pytest.raises(ValueError, match="boom"), dx.guard("s"):
        raise ValueError("boom")
    with dx.stage("s"):
        pass
    assert dx.errors == [] and dx.stages == []
    dx.count("n", 3)
    assert dx.counts == {}


def test_enabled_guard_records_and_continues() -> None:
    dx = ErrorCollector(enabled=True)
    ran_after = False
    with dx.stage("one"), dx.guard("one", key="usa/ca"):
        raise KeyError("x" * 1000)
    ran_after = True
    assert ran_after
    (err,) = dx.errors
    assert err["stage"] == "one"
    assert err["key"] == "usa/ca"
    assert err["type"] == "KeyError"
    assert len(err["message"]) == D.MESSAGE_LIMIT
    assert err["where"].startswith("test_export_diagnostic.py:")
    (st,) = dx.stages
    assert st["stage"] == "one" and st["seconds"] >= 0 and st["max_rss_mib"] > 0


def test_qualified_type_name_for_non_builtin_errors() -> None:
    from exports.placement import PlacementError

    dx = ErrorCollector(enabled=True)
    with dx.guard("p"):
        raise PlacementError("bad pack")
    assert dx.errors[0]["type"] == "exports.placement.PlacementError"


def test_memory_error_and_base_exceptions_always_propagate() -> None:
    dx = ErrorCollector(enabled=True)
    with pytest.raises(MemoryError), dx.guard("m"):
        raise MemoryError
    with pytest.raises(KeyboardInterrupt), dx.guard("k"):
        raise KeyboardInterrupt
    with pytest.raises(SystemExit), dx.guard("x"):
        raise SystemExit(1)
    assert dx.errors == []


def test_report_counts_and_truncates_per_kind() -> None:
    dx = ErrorCollector(enabled=True)
    for n in range(D.ERRORS_PER_KIND + 5):
        with dx.guard("loop", key=f"k{n}"):
            raise ValueError("v")
    with dx.guard("other"):
        raise TypeError("t")
    dx.count("dossiers", 7)
    rep = dx.to_report(as_of="2026-09-22")
    assert rep["schema"] == D.SCHEMA
    assert rep["as_of"] == "2026-09-22"
    assert rep["error_count"] == D.ERRORS_PER_KIND + 6
    assert rep["error_counts"] == {
        "loop": {"ValueError": D.ERRORS_PER_KIND + 5},
        "other": {"TypeError": 1},
    }
    assert rep["counts"] == {"dossiers": 7}
    assert len(rep["errors"]) == D.ERRORS_PER_KIND + 1
    assert rep["truncated"] is True
    assert json.loads(json.dumps(rep)) == rep  # JSON-serialisable as-is


# --------------------------------------------------------------------------- #
# the placement-bound fixture export
# --------------------------------------------------------------------------- #


@pytest.fixture(scope="module")
def engine(tmp_path_factory: pytest.TempPathFactory):
    from exports.placement import PlacementEngine

    env = build_placement_env(tmp_path_factory.mktemp("diag_mode"))
    return PlacementEngine(env.pack_dir, env.registry_path, spec_path=env.spec_path)


def _build(engine: Any, collector: ErrorCollector | None):
    claims = _fixture_claims() + _extra_claims()
    rows = _rows24(claims)
    subjects = sorted({c.subject_id for c in claims})
    raw = {
        "shaping_claims": rows,
        "subject_entities": [(s, "deployment") for s in subjects],
        "source_stats": [],
        "source_runs": [],
        "sharing_edges": [],
        "spine_watermark": "claims=1",
    }
    dataset = build_shaped_dataset(
        raw, as_of="2026-09-22", generated_at="2026-09-22T00:00:00Z", spine_label="unit"
    )
    bs = BuildSpec(
        as_of_snapshot=date(2026, 9, 22),
        as_of_belief=date(2026, 9, 22),
        ruleset_version="ruleset/1",
        resolver_version="resolver/1",
    )
    return build_spine_export(
        dataset,
        {},
        build_spec=bs,
        generated_at="2026-09-22T00:00:00Z",
        claims=parse_shaping_claims(rows),
        entity_types={s: "deployment" for s in subjects},
        placement=engine,
        collector=collector,
    )


def _inject_failures(monkeypatch: pytest.MonkeyPatch) -> None:
    """One top-level stage (mech_eval) and ONE dossier's slice (``usa``)."""
    from exports import downloads, mech_eval

    def _boom(**_kw: Any) -> Any:
        raise RuntimeError("injected mech_eval failure")

    monkeypatch.setattr(mech_eval, "build_mech_eval", _boom)
    real = downloads.emit_dossier_slice

    def _slice(slug: str, *a: Any, **kw: Any) -> Any:
        if slug == "usa":
            raise ValueError("injected slice failure")
        return real(slug, *a, **kw)

    monkeypatch.setattr(downloads, "emit_dossier_slice", _slice)


@_needs_duckdb
def test_diagnostic_off_is_byte_identical_to_no_collector(engine: Any) -> None:
    # The unplaced path is byte-deterministic end to end: manifest included.
    plain = _build(None, None)
    off = _build(None, ErrorCollector(enabled=False))
    assert off.manifest.to_bytes() == plain.manifest.to_bytes()
    assert off.web_artifacts == plain.web_artifacts
    assert off.provenance == plain.provenance
    assert off.diagnostic is False
    assert "diagnostic" not in json.loads(off.manifest.to_bytes())
    # The placement-bound path: every artifact identical except the measured
    # wall/RSS block of web/dossiers/index.json (differs build to build).
    idx = "web/dossiers/index.json"
    plain_k = _build(engine, None)
    off_k = _build(engine, ErrorCollector(enabled=False))
    assert set(off_k.web_artifacts) == set(plain_k.web_artifacts)
    for path, data in plain_k.web_artifacts.items():
        if path != idx:
            assert off_k.web_artifacts[path] == data, path

    def _unmeasured(raw: bytes) -> dict[str, Any]:
        doc = json.loads(raw)
        doc.pop("measurement", None)
        return doc

    assert _unmeasured(off_k.web_artifacts[idx]) == _unmeasured(plain_k.web_artifacts[idx])
    assert "diagnostic" not in json.loads(off_k.manifest.to_bytes())


@_needs_duckdb
def test_diagnostic_off_injected_failure_still_raises(
    engine: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    _inject_failures(monkeypatch)
    with pytest.raises(RuntimeError, match="injected mech_eval failure"):
        _build(engine, ErrorCollector(enabled=False))


@_needs_duckdb
def test_diagnostic_on_collects_and_completes(
    engine: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    baseline = _build(engine, None)
    _inject_failures(monkeypatch)
    dx = ErrorCollector(enabled=True)
    export = _build(engine, dx)

    rep = dx.to_report(as_of="2026-09-22")
    assert rep["error_count"] == 2
    assert rep["error_counts"] == {
        "dossier_slices": {"ValueError": 1},
        "mech_eval": {"RuntimeError": 1},
    }
    by_stage = {e["stage"]: e for e in rep["errors"]}
    assert by_stage["dossier_slices"]["key"] == "iso3166-1:US"  # the jurisdiction key
    assert by_stage["mech_eval"]["key"] is None
    # every stage was timed, including the ones after the failures
    stages = [s["stage"] for s in rep["stages"]]
    for name in ("mech_eval", "dossier_slices", "tiles", "provenance", "manifest"):
        assert name in stages
    # aggregate integer counts only
    counts = rep["counts"]
    assert all(isinstance(v, int) for v in counts.values())
    assert counts["dossiers"] >= 1
    assert counts["dossiers_by_level.country"] >= 1
    assert "dossier_slice_entries" in counts and "weight_rows" in counts

    # the failing stage's output is absent; later stages and the other
    # dossiers still emitted.
    assert "web/mech_eval.json" in baseline.web_artifacts
    assert "web/mech_eval.json" not in export.web_artifacts
    usa_own = {
        p
        for p in baseline.web_artifacts
        if p.startswith("by-dossier/usa/")
        and not p.startswith(("by-dossier/usa/ca/", "by-dossier/usa/fl/"))
    }
    assert usa_own and not usa_own & set(export.web_artifacts)
    # the other dossiers' slices still emitted
    for slug in ("usa/ca", "usa/fl", "gbr", "idn", "unplaced"):
        assert any(p.startswith(f"by-dossier/{slug}/") for p in export.web_artifacts)
    assert "web/tiles/index.json" in export.web_artifacts
    assert any(p.startswith("web/dossier_sources/") for p in export.web_artifacts)

    # marking: manifest flag + marker + report
    assert export.diagnostic is True
    assert json.loads(export.manifest.to_bytes())["diagnostic"] is True
    export.write_to(tmp_path)
    D.write_report(tmp_path, rep)
    assert (tmp_path / D.MARKER_NAME).read_text(encoding="utf-8") == D.MARKER_TEXT
    assert json.loads((tmp_path / D.REPORT_PATH).read_text(encoding="utf-8")) == rep
    assert json.loads((tmp_path / "manifest.json").read_bytes())["diagnostic"] is True
    assert D.is_diagnostic_export(tmp_path)


@_needs_duckdb
def test_render_guards_each_dossier(engine: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from exports import dossier_sources

    baseline = _build(engine, None)
    real = dossier_sources.DossierContributionPlan._dossier_doc

    def _doc(self: Any, acc: Any, slug: str, *a: Any, **kw: Any) -> Any:
        if slug == "usa":
            raise ZeroDivisionError("injected render failure")
        return real(self, acc, slug, *a, **kw)

    monkeypatch.setattr(dossier_sources.DossierContributionPlan, "_dossier_doc", _doc)
    dx = ErrorCollector(enabled=True)
    export = _build(engine, dx)
    assert [(e["stage"], e["type"]) for e in dx.errors] == [
        ("dossier_sources.render", "ZeroDivisionError")
    ]
    assert "web/dossier_sources/usa.json" in baseline.web_artifacts
    assert "web/dossier_sources/usa.json" not in export.web_artifacts
    others = {p for p in baseline.web_artifacts if p.startswith("web/dossier_sources/")}
    others -= {"web/dossier_sources/usa.json", "web/dossier_sources/usa.runs.jsonl.gz"}
    assert others and others <= set(export.web_artifacts)


# --------------------------------------------------------------------------- #
# the CLI
# --------------------------------------------------------------------------- #


def _cli_seams(monkeypatch: pytest.MonkeyPatch, run: Any) -> None:
    import psycopg

    from exports import release_identity, spine_export

    class _Conn:
        def close(self) -> None:
            pass

    monkeypatch.setattr(psycopg, "connect", lambda *a, **k: _Conn())
    monkeypatch.setattr(release_identity, "assert_not_frozen", lambda *a, **k: None)
    monkeypatch.setattr(spine_export, "run_spine_export", run)


def _argv(out: Path, *extra: str) -> list[str]:
    return [
        "build",
        "--from-spine",
        "--dsn",
        "postgresql://unit@localhost/sig",
        "--skip-host-clock-check",
        "--as-of",
        "2026-01-01",
        "--replay",
        "unit",
        "--out",
        str(out),
        *extra,
    ]


def test_cli_diagnostic_fatal_error_writes_report_and_exits_4(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from exports.cli import main

    seen: dict[str, Any] = {}

    def _run(conn: Any, **kw: Any) -> Any:
        seen.update(kw)
        raise RuntimeError("national-scale defect")

    _cli_seams(monkeypatch, _run)
    rc = main(_argv(tmp_path / "out", "--diagnostic-collect-errors"))
    assert rc == 4
    assert seen["collector"].enabled is True
    assert seen["download_signing"] is False
    rep = json.loads((tmp_path / "out" / D.REPORT_PATH).read_text(encoding="utf-8"))
    assert rep["error_counts"] == {"run_spine_export": {"RuntimeError": 1}}
    assert (tmp_path / "out" / D.MARKER_NAME).is_file()
    summary = json.loads(capsys.readouterr().out)
    assert summary["diagnostic"] is True and summary["error_count"] == 1


def test_cli_without_the_flag_fails_fast(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from exports.cli import main

    def _run(conn: Any, **kw: Any) -> Any:
        assert kw["collector"].enabled is False
        raise RuntimeError("national-scale defect")

    _cli_seams(monkeypatch, _run)
    with pytest.raises(RuntimeError, match="national-scale defect"):
        main(_argv(tmp_path / "out"))
    assert not (tmp_path / "out" / D.MARKER_NAME).exists()


@_needs_duckdb
def test_cli_diagnostic_clean_build_exits_0(
    engine: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from exports.cli import main

    _cli_seams(monkeypatch, lambda conn, **kw: _build(engine, kw["collector"]))
    rc = main(_argv(tmp_path / "out", "--diagnostic-collect-errors"))
    assert rc == 0
    out = tmp_path / "out"
    rep = json.loads((out / D.REPORT_PATH).read_text(encoding="utf-8"))
    assert rep["error_count"] == 0 and rep["errors"] == []
    assert any(s["stage"] == "write_to" for s in rep["stages"])
    assert (out / D.MARKER_NAME).is_file()
    assert json.loads((out / "manifest.json").read_bytes())["diagnostic"] is True


def test_cli_flag_is_only_valid_with_from_spine(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from exports.cli import main

    rc = main(["build", "--jurisdiction", "okc", "--diagnostic-collect-errors", "--out", "x"])
    assert rc == 2
    assert "only valid with --from-spine" in capsys.readouterr().out


# --------------------------------------------------------------------------- #
# the release builder refuses a diagnostic export
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("how", ["marker", "manifest"])
def test_build_release_refuses_a_diagnostic_export(tmp_path: Path, how: str) -> None:
    from exports.release import build_release

    export = tmp_path / "export"
    export.mkdir()
    if how == "marker":
        D.write_marker(export)
        (export / "manifest.json").write_text("{}", encoding="utf-8")
    else:
        (export / "manifest.json").write_text('{"diagnostic": true}', encoding="utf-8")
    with pytest.raises(D.DiagnosticExportError, match="DIAGNOSTIC export"):
        build_release(export, tmp_path / "release")
    assert not (tmp_path / "release").exists()
