# SPDX-License-Identifier: Apache-2.0
"""D-P37.68d-3 — a ``--diagnostic-collect-errors`` export never feeds a release.

``sig-ops release cut`` itself reads no export (it fixes T0 and journals the
cut; the export legs are ``export.sh``); the first verb that consumes the
export directory is ``sig-ops release build``. It must refuse a diagnostic
export — marker file or ``"diagnostic": true`` manifest — non-zero, with a
clear message, before the lock, the label allocation or any journal write,
dry-run included. The public web build (``publish.assert_export_present``)
refuses it the same way.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from exports import diagnostic as D
from ops import publish
from ops import release_pipeline as rp

BUILD_NOW = datetime(2026, 10, 16, 13, 0, 0, tzinfo=UTC)


def _export_dir(root: Path) -> Path:
    from test_release_verify import _write_export

    return _write_export(root)


def _mark(export: Path, how: str) -> None:
    if how == "marker":
        D.write_marker(export)
    else:
        manifest = export / "manifest.json"
        doc = json.loads(manifest.read_bytes())
        doc["diagnostic"] = True
        manifest.write_text(json.dumps(doc), encoding="utf-8")


def _registry_files(store: rp.LocalDirStore) -> list[str]:
    root = store.root / "registry"
    return sorted(str(p.relative_to(root)) for p in root.rglob("*")) if root.exists() else []


@pytest.mark.parametrize("apply_", [True, False])
@pytest.mark.parametrize("how", ["marker", "manifest"])
def test_release_build_refuses_a_diagnostic_export(tmp_path: Path, how: str, apply_: bool) -> None:
    store = rp.LocalDirStore(tmp_path / "registry")
    export = _export_dir(tmp_path / "export")
    _mark(export, how)
    before = _registry_files(store)
    with pytest.raises(rp.PipelineError) as exc:
        rp.verb_build(
            store,
            apply_=apply_,
            export_dir=export,
            work_dir=tmp_path / "work",
            environment="production",
            now=BUILD_NOW,
        )
    assert exc.value.code == "diagnostic-export"
    assert "DIAGNOSTIC export" in str(exc.value)
    # nothing written: no lock, no labels.json, no journal event, no tree
    assert _registry_files(store) == before
    assert rp.list_events(store) == []
    assert not (tmp_path / "work").exists()


def test_release_build_still_builds_an_ordinary_export(tmp_path: Path) -> None:
    store = rp.LocalDirStore(tmp_path / "registry")
    out = rp.verb_build(
        store,
        apply_=True,
        export_dir=_export_dir(tmp_path / "export"),
        work_dir=tmp_path / "work",
        environment="production",
        now=BUILD_NOW,
    )
    assert out["applied"] is True


def test_cli_release_build_exits_non_zero_with_the_reason(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from ops.cli import _cmd_release

    export = _export_dir(tmp_path / "export")
    _mark(export, "marker")
    args = SimpleNamespace(
        release_command="build",
        registry=str(tmp_path / "registry"),
        apply=True,
        break_lock=None,
        export_dir=str(export),
        work_dir=str(tmp_path / "work"),
        environment="production",
        label=None,
        boundaries_root=None,
        schema_version=2,
        renderer_revision=None,
    )
    rc = _cmd_release(args)  # type: ignore[arg-type]
    assert rc == 2
    err = capsys.readouterr().err
    assert "REFUSED [diagnostic-export]" in err and "DIAGNOSTIC export" in err


@pytest.mark.parametrize("how", ["marker", "manifest"])
def test_public_web_build_refuses_a_diagnostic_export(tmp_path: Path, how: str) -> None:
    export = _export_dir(tmp_path / "export")
    (export / "web").mkdir(exist_ok=True)
    assert publish.assert_export_present(export) == export
    _mark(export, how)
    with pytest.raises(publish.PublishError, match="DIAGNOSTIC export"):
        publish.assert_export_present(export)
