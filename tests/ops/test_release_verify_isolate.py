# SPDX-License-Identifier: Apache-2.0
"""ADR-258 (D-P37.65a-33) — ``release verify --isolate-checks``: per-check
subprocess isolation inside the verb.

Over the same real-built fixture release ``test_release_verify`` uses:

* an isolated run equals the in-process run — same rows (modulo timing),
  same counts/verdict/waivers, same results-dir files, and the same
  ``verified`` event under a recorded Class-S waiver;
* a child killed mid-check (``os._exit(137)`` / a real SIGKILL) yields the
  honest ``check could not complete: subprocess exited rc=…`` fail row and
  the verb journals ``failed`` — a dead check is never a pass;
* a child that exits 0 but writes no row is a fail row too;
* flag off is the in-process path unchanged (no child is ever spawned);
* an injected, non-rebuildable seam refuses before anything runs;
* the CLI parses ``--isolate-checks`` through to the verb.

Every row here is a tree-origin fixture answer, never a staging/public run.
"""

from __future__ import annotations

import json
import sys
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
    _quality_report,
    fixture_covers,
)

from ops import release_pipeline as rp  # noqa: E402
from ops import release_verify as rv  # noqa: E402

#: V7 (no API surface named), V9 (the fixture's one point, but no boundary
#: oracle: the isolated path cannot hand an injected ``covers`` to a fresh
#: interpreter, ADR-258, so the boundary legs are unevaluable, SIG-ENG-042)
#: and V11 (no axe runner) are the honest skips of a seam-free fixture run;
#: under class_s they waive, so the suite verdict is ``waived`` and the verb
#: journals ``verified``.
_WAIVERS = ("V7=readout/fixture-v7", "V9=readout/fixture-v9", "V11=readout/fixture-v11")

_TIMING = ("duration", "elapsed_s")


def _verify_kwargs(tmp_path: Path, results: str, **over: Any) -> dict[str, Any]:
    kw: dict[str, Any] = {
        "mode": "S",
        "tree_origin": True,
        "pushed": True,
        "tree_clean": True,
        "results_dir": tmp_path / results,
        "axe_runner": None,
        "quality_report": _quality_report(),
        "release_class": "class_s",
        "waivers": _WAIVERS,
        "now": T0,
    }
    kw.update(over)
    return kw


def _norm_row(row: dict[str, Any]) -> dict[str, Any]:
    """A row as write_results persists it, timing fields dropped."""
    doc = json.loads(json.dumps(row, sort_keys=True))
    for k in _TIMING:
        doc.pop(k, None)
    return doc


def _norm_suite(suite: dict[str, Any]) -> dict[str, Any]:
    doc = {k: v for k, v in suite.items() if k not in ("results", "isolation")}
    doc["results"] = [_norm_row(r) for r in suite["results"]]
    return json.loads(json.dumps(doc, sort_keys=True))


def _kill_wrapper(tmp_path: Path, victim: str, how: str) -> Path:
    """A child entrypoint that dies on ``victim`` like an OS kill would and
    otherwise runs the real child module."""
    script = tmp_path / f"child_{how}.py"
    script.write_text(
        "import os, runpy, signal, sys\n"
        f"if sys.argv[sys.argv.index('--check') + 1] == {victim!r}:\n"
        f"    how = {how!r}\n"
        "    if how == 'exit137':\n"
        "        os._exit(137)\n"
        "    if how == 'sigkill':\n"
        "        os.kill(os.getpid(), signal.SIGKILL)\n"
        "    if how == 'norow':\n"
        "        sys.exit(0)\n"
        "sys.argv[0] = 'ops.release_verify_child'\n"
        "runpy.run_module('ops.release_verify_child', run_name='__main__')\n",
        encoding="utf-8",
    )
    return script


def test_isolated_run_equals_the_in_process_run(tmp_path: Path) -> None:
    work_dir, pub, store = _build_candidate(tmp_path)
    inproc = rp.verb_verify(
        store, apply_=False, work_dir=work_dir, **_verify_kwargs(tmp_path, "inproc")
    )
    iso = rp.verb_verify(
        store,
        apply_=False,
        work_dir=work_dir,
        isolate_checks=True,
        **_verify_kwargs(tmp_path, "iso"),
    )
    assert inproc["verdict"] == iso["verdict"] == "verified"
    assert len(inproc["suites"]) == len(iso["suites"]) == 1
    (s_in,) = inproc["suites"]
    (s_iso,) = iso["suites"]
    assert "isolation" not in s_in
    assert s_iso["isolation"] == rp.VERIFY_ISOLATION
    assert s_iso["verdict"] == "waived" and s_iso["counts"] == s_in["counts"]
    assert [r["check"] for r in s_iso["results"]] == list(rv.CHECKS_S)
    assert _norm_suite(s_iso) == _norm_suite(s_in)
    for r in s_iso["results"]:
        assert r["origin"] == f"tree:{work_dir}" and r["origin_kind"] == "tree"
        assert isinstance(r["elapsed_s"], float)
    # the results dir holds the same files, the same rows
    assert iso["results_written"] == inproc["results_written"] == len(rv.CHECKS_S) + 1
    names_in = sorted(p.name for p in (tmp_path / "inproc").iterdir())
    names_iso = sorted(p.name for p in (tmp_path / "iso").iterdir())
    assert names_in == names_iso
    for name in names_in:
        if name.startswith("suite-"):
            continue
        a = json.loads((tmp_path / "inproc" / name).read_text())
        b = json.loads((tmp_path / "iso" / name).read_text())
        assert _norm_row(a) == _norm_row(b), name
    # the event-relevant result fields are identical
    for key in ("verdict", "scope", "validation_state", "artifacts_checked", "missing"):
        assert inproc[key] == iso[key], key


def test_isolated_apply_journals_verified_with_the_same_event_detail(tmp_path: Path) -> None:
    work_dir, pub, store = _build_candidate(tmp_path)
    out = rp.verb_verify(
        store,
        apply_=True,
        work_dir=work_dir,
        isolate_checks=True,
        **_verify_kwargs(tmp_path, "iso"),
    )
    assert out["verdict"] == "verified" and out["applied"]
    events = [e for e in rp.list_events(store) if e.get("verb") == "verified"]
    assert len(events) == 1
    detail = json.loads(store.read(out["event"]))
    (suite,) = detail["suite"]
    assert set(suite) == {
        "mode",
        "origin",
        "origin_kind",
        "verdict",
        "counts",
        "waivers",
        "uncovered",
    }
    assert suite["verdict"] == "waived" and suite["uncovered"] == []
    assert {w["check"] for w in suite["waivers"]} == {"V7", "V9", "V11"}


@pytest.mark.parametrize(("how", "rc"), [("exit137", 137), ("sigkill", -9)])
def test_a_killed_child_is_an_honest_fail_row_and_a_failed_event(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, how: str, rc: int
) -> None:
    work_dir, pub, store = _build_candidate(tmp_path)
    wrapper = _kill_wrapper(tmp_path, "V5", how)
    monkeypatch.setattr(rp, "_verify_child_argv", lambda: [sys.executable, str(wrapper)])
    with pytest.raises(rp.PipelineError) as err:
        rp.verb_verify(
            store,
            apply_=True,
            work_dir=work_dir,
            isolate_checks=True,
            **_verify_kwargs(tmp_path, "iso"),
        )
    assert err.value.code == "verify-failed"
    result = err.value.detail
    assert result["verdict"] == "failed"
    (suite,) = result["suites"]
    rows = {r["check"]: r for r in suite["results"]}
    assert list(rows) == list(rv.CHECKS_S), "the kill took one check, not the suite"
    dead = rows["V5"]
    assert dead["status"] == "fail"
    assert dead["detail"].startswith(f"check could not complete: subprocess exited rc={rc}")
    assert dead["origin"] == f"tree:{work_dir}" and dead["origin_kind"] == "tree"
    assert "elapsed_s" in dead
    # every sibling check still ran to its own verdict
    assert all(r["status"] == "pass" for c, r in rows.items() if c not in ("V5", "V7", "V9", "V11"))
    assert suite["verdict"] == "blocked" and "V5" in suite["uncovered"]
    # the dead row is persisted, and the registry journals `failed`
    persisted = json.loads(next((tmp_path / "iso").glob("S-V5-*.json")).read_text())
    assert persisted["status"] == "fail" and f"rc={rc}" in persisted["detail"]
    assert [e for e in rp.list_events(store) if e.get("verb") == "failed"]
    assert not [e for e in rp.list_events(store) if e.get("verb") == "verified"]


def test_a_child_that_writes_no_row_is_a_fail_row(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    work_dir, pub, store = _build_candidate(tmp_path)
    wrapper = _kill_wrapper(tmp_path, "V12", "norow")
    monkeypatch.setattr(rp, "_verify_child_argv", lambda: [sys.executable, str(wrapper)])
    out = rp.verb_verify(
        store,
        apply_=False,
        work_dir=work_dir,
        isolate_checks=True,
        # V12 is never waivable — a dead V12 can never be waived past
        **_verify_kwargs(tmp_path, "iso", waivers=(*_WAIVERS, "V12=readout/x")),
    )
    assert out["verdict"] == "failed"
    (suite,) = out["suites"]
    v12 = next(r for r in suite["results"] if r["check"] == "V12")
    assert v12["status"] == "fail"
    assert "rc=0 (the child wrote no row)" in v12["detail"]
    assert suite["verdict"] == "blocked"


def test_flag_off_never_spawns_a_child(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The default path is the in-process suite, unchanged: no child, no
    ``isolation`` label, the injected seams the isolated path refuses
    still work."""
    work_dir, pub, store = _build_candidate(tmp_path)

    def _boom(*_a: Any, **_k: Any) -> Any:
        raise AssertionError("flag off must never spawn a check child")

    monkeypatch.setattr(rp, "_run_suite_isolated", _boom)
    monkeypatch.setattr(rp, "_verify_child_argv", _boom)
    out = rp.verb_verify(
        store,
        apply_=False,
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
    assert out["verdict"] == "verified"
    (suite,) = out["suites"]
    assert suite["verdict"] == "pass" and "isolation" not in suite
    assert all("elapsed_s" not in r for r in suite["results"])


def test_flag_without_mode_is_the_bounded_scope(tmp_path: Path) -> None:
    work_dir, pub, store = _build_candidate(tmp_path)
    plain = rp.verb_verify(store, apply_=False, work_dir=work_dir)
    iso = rp.verb_verify(store, apply_=False, work_dir=work_dir, isolate_checks=True)
    assert plain == iso


@pytest.mark.parametrize(
    "seam",
    [
        {"axe_runner": lambda _url, _paths: {}},
        {"api_fetcher": object()},
        {"covers": lambda *_a: True},
        {"site_kwargs": {"page_types": object()}},
    ],
)
def test_an_unrebuildable_seam_refuses_before_anything_runs(
    tmp_path: Path, seam: dict[str, Any]
) -> None:
    work_dir, pub, store = _build_candidate(tmp_path)
    with pytest.raises(rp.PipelineError) as err:
        rp.verb_verify(
            store,
            apply_=True,
            work_dir=work_dir,
            isolate_checks=True,
            **_verify_kwargs(tmp_path, "iso", **seam),
        )
    assert err.value.code == "isolate-unsupported"
    assert not (tmp_path / "iso").exists()
    assert not [e for e in rp.list_events(store) if e.get("verb") in ("verified", "failed")]


def test_spec_round_trips_paths_and_carries_headers_off_argv(tmp_path: Path) -> None:
    work_dir, pub, store = _build_candidate(tmp_path)
    spec = rp._verify_isolation_spec(
        store,
        work_dir,
        pub,
        mode="S",
        origins=("https://staging.example",),
        origin_headers=("Authorization: Bearer not-a-real-token",),
        tree_origin=True,
        release_class=None,
        waivers=(),
        repo_root=None,
        pushed=True,
        tree_clean=True,
        axe_runner=...,
        site_kwargs={"previous_dir": tmp_path / "relroot" / "staged", "v1_sample": 5},
        now=T0,
        api_origin=None,
        api_headers=(),
        api_fetcher=None,
        covers=None,
        quality_report=None,
        cadence_path=None,
    )
    assert json.loads(json.dumps(spec)) == spec
    ctxs = rp.verify_contexts_from_spec(spec)
    assert [c.origin for c in ctxs] == ["https://staging.example", f"tree:{work_dir}"]
    assert all(c.previous_dir == tmp_path / "relroot" / "staged" for c in ctxs)
    assert all(c.v1_sample == 5 and c.now == T0 and c.axe_runner is ... for c in ctxs)


def test_cli_parses_isolate_checks(monkeypatch: pytest.MonkeyPatch) -> None:
    from ops import cli

    seen: dict[str, Any] = {}

    def _fake(store: Any, **kw: Any) -> dict[str, Any]:
        seen.update(kw)
        return {"verb": "verify", "verdict": "verified"}

    monkeypatch.setattr(rp, "verb_verify", _fake)
    parser = cli.build_parser()
    base = ["release", "verify", "--registry", "/nonexistent-reg", "--work-dir", "/w"]
    rp.run_verb(parser.parse_args([*base, "--isolate-checks"]))
    assert seen["isolate_checks"] is True
    seen.clear()
    rp.run_verb(parser.parse_args(base))
    assert seen["isolate_checks"] is False
