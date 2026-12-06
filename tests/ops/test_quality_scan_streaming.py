# SPDX-License-Identifier: Apache-2.0
# Copyright (C) 2026 The SIG project. Code is Apache-2.0; data and documentation
# carry per-artifact licences — see LICENSE and docs/2_canonical_design_spec.md §42.
"""D-P37.65a-25 — the GQ-10 / GQ-14 / GQ-27 file scans stream.

The R-placement scans used to build ``sorted(scan_dir.rglob(...))`` — a
whole-tree sorted list of ``Path`` objects (~1.3 M on the release tree) —
and GQ-27 kept every violation string. These tests pin that the lazy walk
gives the SAME results as the old implementation (membership, order, the
order-dependent outputs: GQ-27's violation sample, GQ-10's skipped list) on
fixtures built to hit the ordering edge cases, and that the walk never
materialises the tree.
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from exports.quality import Measurement
from ops.quality import (
    _CLAIM_RE,
    EvalContext,
    _scan_quality_figures,
    _walk_sorted,
    eval_gq10,
    eval_gq14,
    eval_gq27,
)

from ops import quality

# ---------------------------------------------------------------------------
# The pre-D-P37.65a-25 implementations, verbatim, as the equivalence oracle.


def _legacy_walk(root: Path, pattern: str) -> list[Path]:
    return sorted(root.rglob(pattern))


def _legacy_eval_gq27(ctx: EvalContext) -> Measurement:
    """``eval_gq27`` as it was before D-P37.65a-25 (verbatim body)."""
    assert ctx.scan_dir is not None
    hits: list[str] = []
    scanned = 0
    for path in sorted(ctx.scan_dir.rglob("*")):
        if path.suffix == ".json":
            try:
                doc = json.loads(path.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, UnicodeDecodeError):
                continue
            scanned += 1
            _scan_quality_figures(doc, path, hits)
        elif path.suffix in (".md", ".txt", ".html"):
            try:
                text = path.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                continue
            scanned += 1
            for m in _CLAIM_RE.finditer(text):
                if "B5" not in text:
                    hits.append(f"{path}: '{m.group(0)}' without a B5 marker")
    if scanned == 0:
        return quality._not_evaluable("GQ-27", f"nothing to scan under {ctx.scan_dir}")
    return Measurement(
        check_id="GQ-27",
        offered=scanned,
        evaluated=scanned,
        measured=len(hits),
        detail={"violations": hits[:50], "violation_count": len(hits)},
    )


def _use_legacy_scans(monkeypatch: pytest.MonkeyPatch) -> None:
    """Swap the two streaming seams back to the old ``sorted(rglob)`` walk and
    the whole-file ``read_text().splitlines()``: GQ-10/GQ-14 then run their
    pre-change code path exactly (their bodies are otherwise unchanged)."""

    def walk(root: Path, keep: Any) -> Iterator[Path]:
        return iter([p for p in sorted(root.rglob("*")) if keep(p.name)])

    monkeypatch.setattr(quality, "_walk_sorted", walk)
    monkeypatch.setattr(
        quality, "_iter_jsonl_lines", lambda p: iter(p.read_text(encoding="utf-8").splitlines())
    )


# ---------------------------------------------------------------------------
# Fixtures that hit the ordering and parsing edge cases.


def _w(path: Path, text: str | bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(text, bytes):
        path.write_bytes(text)
    else:
        path.write_text(text, encoding="utf-8", newline="")


def _figure(**kw: Any) -> str:
    return json.dumps({"stats": {"measured": 0.9, **kw}})


def _tricky_tree(root: Path) -> Path:
    """Sibling names that sort differently as strings vs as path parts
    (``a`` / ``a-x`` / ``a.json`` / ``a b``), hidden files, a symlinked
    directory (never descended) and a symlinked file (yielded), non-UTF-8
    and malformed JSON, CRLF and raw U+2028 inside JSONL rows."""
    for name in ("a", "a-x", "a b", "a.d", "A", "_z", "~t", ".hid"):
        _w(root / name / "dossier" / "jur.json", _dossier(1.01))
        _w(root / name / "x.json", _figure())  # no basis, no context -> hits
        _w(root / name / "note.md", "independently reviewed, verified")
        _w(root / name / "sites.jsonl", _sites(name))
    _w(root / "a.json", _figure(basis_class="B2"))
    _w(root / "a-x.json", "{not json")
    _w(root / "bin.json", b"\xff\xfe\x00bad")
    _w(root / "bin.md", b"\xff verified")
    _w(root / "ok.txt", "verified B5")
    _w(root / ".json", _figure())  # PurePath suffix is "" -> GQ-27 skips; rglob('*.json') keeps
    _w(root / "x.", "verified")  # trailing dot -> no suffix
    _w(root / "page.html", "<p>certified</p> <p>human-verified</p>")
    _w(root / "dossier" / "index.json", _dossier(9.0))  # index.json is never a dossier doc
    _w(root / "dossier" / "j-1.json", _dossier(1.02))
    _w(root / "dossier" / "j-2.json", _dossier(None))  # skipped (order-dependent list)
    _w(root / "dossier" / "j-10.json", _dossier("1.5"))  # non-numeric -> skipped
    _w(root / "dossier" / "j-3.json", json.dumps({"totals": _block(1.02)}))
    _w(root / "dossier" / "list.json", "[1, 2]")
    _w(root / "deep" / "b" / "c" / "d" / "nodes.jsonl", _sites("deep", label=""))
    _w(root / "deep" / "network-edges.jsonl", _sites("net"))
    _w(root / "deep" / "other.jsonl", _sites("ignored"))  # not a sites/node artifact
    _w(
        root / "crlf" / "sites.jsonl",
        '{"entity_id": "c1", "label": "x"}\r\n\r\n'
        '{"entity_id": "c2", "label": "a b"}\r\n'
        "not json\n"
        '{"entity_id": "c3", "label": "00000000-0000-4000-8000-000000000000"}',
    )
    _w(root.parent / "linked-target" / "dossier" / "far.json", _dossier(3.0))
    os.symlink(root.parent / "linked-target", root / "lnk", target_is_directory=True)
    os.symlink(root / "a.json", root / "flink.json")
    for i in range(70):  # > the 50-string violation sample, across many files
        _w(root / "many" / f"f{i:03d}.json", _figure())
    return root


def _block(measured: Any) -> dict[str, Any]:
    return {"dossier_inflation_vs_lineage_roots": {"measured": measured}}


def _dossier(measured: Any) -> str:
    return json.dumps({"rollup": _block(measured)})


def _sites(tag: str, label: str | None = None) -> str:
    rows = [
        {
            "entity_id": f"{tag}-{i}",
            "label": f"site {i}" if label is None else label,
            "site_id": i,
            "copies": [1] if i % 2 else [],
            "possible_duplicates": [],
            "multi_view": [2] if i % 3 == 0 else [],
        }
        for i in range(4)
    ]
    rows.append({"entity_id": f"{tag}-bare"})  # missing dedup fields
    return "\n".join(json.dumps(r) for r in rows) + "\n"


def _as_tuple(m: Measurement) -> tuple[Any, ...]:
    return (m.check_id, m.offered, m.evaluated, m.measured, m.not_evaluable_reason, m.detail)


# ---------------------------------------------------------------------------
# The walk


@pytest.mark.parametrize("pattern", ["*", "*.json", "*.jsonl"])
def test_walk_matches_sorted_rglob_order_and_membership(tmp_path: Path, pattern: str) -> None:
    root = _tricky_tree(tmp_path / "rel")
    suffix = pattern[1:]
    expected = [
        p
        for p in _legacy_walk(root, pattern)
        if not (p.is_dir() and not p.is_symlink())  # real dirs are walked, not yielded
    ]
    got = list(_walk_sorted(root, lambda name: name.endswith(suffix)))
    assert got == expected
    assert [str(p) for p in got] == [str(p) for p in expected]  # same str() too
    assert any(p.name == "flink.json" for p in got) or suffix == ".jsonl"
    assert not any("lnk" in p.relative_to(root).parts[:-1] for p in got)  # never descended


def test_walk_tolerates_missing_root(tmp_path: Path) -> None:
    assert list(_walk_sorted(tmp_path / "absent", lambda _n: True)) == []
    assert _legacy_walk(tmp_path / "absent", "*") == []


def test_walk_is_lazy_one_listing_per_open_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The memory shape: taking the first file lists only the directories on
    its path (root + depth), never the tree; and ``rglob`` is never called."""
    for i in range(30):
        _w(tmp_path / "t" / f"d{i:02d}" / "e" / "f.json", "{}")
    listed: list[Path] = []
    real = quality._sorted_listing

    def spy(directory: Path) -> list[tuple[str, bool]] | None:
        listed.append(directory)
        return real(directory)

    def no_rglob(self: Path, *a: Any, **k: Any) -> Any:
        raise AssertionError("a release-tree scan must not rglob")

    monkeypatch.setattr(quality, "_sorted_listing", spy)
    monkeypatch.setattr(Path, "rglob", no_rglob)
    walk = _walk_sorted(tmp_path / "t", lambda n: n.endswith(".json"))
    first = next(walk)
    assert first == tmp_path / "t" / "d00" / "e" / "f.json"
    assert len(listed) == 3  # t, t/d00, t/d00/e — not the 61 directories
    assert sum(1 for _ in walk) == 29
    assert len(listed) == 61


def test_scans_never_call_rglob(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _tricky_tree(tmp_path / "rel")

    def no_rglob(self: Path, *a: Any, **k: Any) -> Any:
        raise AssertionError("a release-tree scan must not rglob")

    monkeypatch.setattr(Path, "rglob", no_rglob)
    for ev in (eval_gq10, eval_gq14, eval_gq27):
        assert ev(EvalContext(scan_dir=root)).offered > 0


# ---------------------------------------------------------------------------
# Equal results to the old implementation


def test_gq27_equals_legacy(tmp_path: Path) -> None:
    root = _tricky_tree(tmp_path / "rel")
    new = eval_gq27(EvalContext(scan_dir=root))
    old = _legacy_eval_gq27(EvalContext(scan_dir=root))
    assert _as_tuple(new) == _as_tuple(old)
    assert new.measured is not None and new.measured > 50  # the sample cap is exercised
    assert len(new.detail["violations"]) == 50


@pytest.mark.parametrize("evaluator", [eval_gq10, eval_gq14])
def test_gq10_gq14_equal_legacy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, evaluator: Any
) -> None:
    root = _tricky_tree(tmp_path / "rel")
    new = evaluator(EvalContext(scan_dir=root))
    with monkeypatch.context() as mp:
        _use_legacy_scans(mp)
        old = evaluator(EvalContext(scan_dir=root))
    assert _as_tuple(new) == _as_tuple(old)
    assert new.offered > 0


def test_gq10_skipped_order_and_values_pinned(tmp_path: Path) -> None:
    """The order-dependent GQ-10 output, pinned literally: path-parts order
    puts ``j-10`` before ``j-2``; the worst-ratio tie breaks on the key."""
    root = _tricky_tree(tmp_path / "rel")
    m = eval_gq10(EvalContext(scan_dir=root))
    assert m.detail["skipped_not_evaluable"] == ["dossier/j-10.json", "dossier/j-2.json"]
    assert m.measured == 1.02
    assert m.detail["worst_dossier"] == "dossier/j-3.json"
    # the symlinked directory is not descended (rglob's 3.12 behaviour)
    assert not any(k.startswith("lnk/") for k in m.detail["per_dossier_ratios"])
    names = list(m.detail["per_dossier_ratios"])
    assert names == sorted(names)


def test_gq14_counts_crlf_and_u2028_rows_as_before(tmp_path: Path) -> None:
    _w(
        tmp_path / "c" / "sites.jsonl",
        '{"entity_id": "c1", "label": "x"}\r\n'
        '{"entity_id": "c2", "label": "a b"}\r\n'  # splitlines breaks this row
        '{"entity_id": "c3", "label": ""}',
    )
    m = eval_gq14(EvalContext(scan_dir=tmp_path))
    assert (m.offered, m.measured, m.detail["unlabeled"]) == (2, 1, 1)


def test_gq27_keeps_bounded_sample_with_exact_count(tmp_path: Path) -> None:
    for i in range(500):
        _w(tmp_path / f"p{i:04d}.md", "verified verified")
    m = eval_gq27(EvalContext(scan_dir=tmp_path))
    assert m.measured == 1000 and m.detail["violation_count"] == 1000
    assert len(m.detail["violations"]) == 50
    assert m.detail["violations"][0].startswith(str(tmp_path / "p0000.md"))
    assert m.detail["violations"][49].startswith(str(tmp_path / "p0024.md"))
