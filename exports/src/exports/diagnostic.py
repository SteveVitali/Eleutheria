# SPDX-License-Identifier: Apache-2.0
# Copyright (C) 2026 The SIG project. Code is Apache-2.0; data and documentation
# carry per-artifact licences — see LICENSE and docs/2_canonical_design_spec.md §42.
"""The export diagnostic mode (D-P37.68d-3): collect errors, never fail fast.

``sig-exports build --from-spine --diagnostic-collect-errors`` threads one
:class:`ErrorCollector` through the national build. Each top-level stage of
``spine_export.build_spine_export`` (and the big per-item loops) runs under
:meth:`ErrorCollector.guard`; with the collector **disabled** (the default)
the guard is fully transparent and the build is byte-identical to a build
without it. **Enabled**, a guarded block's ``Exception`` is recorded and
execution continues past the block — so one national-scale run surfaces
every failing stage instead of the first. ``MemoryError`` is always
re-raised, and ``BaseException`` (``KeyboardInterrupt``, ``SystemExit``) is
never caught.

A diagnostic export can never upload, publish or feed a cut: its root
carries the :data:`MARKER_NAME` file, its manifest carries
``"diagnostic": true``, and :func:`assert_not_diagnostic` is the refusal
the release builder, ``sig-ops release build`` and the public web build
call before reading it. Only the ``sig.export-diagnostic/1`` report
(:meth:`ErrorCollector.to_report`) comes back: the error list (stage, key,
exception type, a truncated message, the innermost frame), per-stage timings
and aggregate integer counts — never row data.
"""

from __future__ import annotations

import json
import os
import resource
import sys
import time
import traceback
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from types import TracebackType
from typing import Any

SCHEMA = "sig.export-diagnostic/1"

#: The marker file at a diagnostic export's root.
MARKER_NAME = "DIAGNOSTIC"
#: The report path, relative to the export root. Not ``diagnostic/…``: on a
#: case-insensitive filesystem (macOS APFS default) a ``diagnostic/`` directory
#: collides with the ``DIAGNOSTIC`` marker file.
REPORT_PATH = "diagnostic-report/errors.json"

MARKER_TEXT = (
    "DIAGNOSTIC EXPORT — NOT A RELEASE INPUT.\n"
    "\n"
    "This directory was written by `sig-exports build --from-spine "
    "--diagnostic-collect-errors`.\n"
    "Failing stages were recorded and skipped (their outputs are empty or partial),\n"
    "so these bytes are incomplete and must never be uploaded, published, staged\n"
    "or used to cut / build a release. The release builder, `sig-ops release build`\n"
    "and the public web build refuse any export carrying this file or a manifest\n"
    'with "diagnostic": true.\n'
    "\n"
    f"The error list + stage timings are in {REPORT_PATH} (counts only, no row data).\n"
)

#: ``str(exc)`` is truncated to this many characters in the report.
MESSAGE_LIMIT = 300
#: At most this many error entries per (stage, type) pair are listed.
ERRORS_PER_KIND = 50


class DiagnosticExportError(ValueError):
    """A diagnostic export was offered to a release/publish path — refused."""


def _qualname(exc: BaseException) -> str:
    cls = type(exc)
    mod = cls.__module__
    return cls.__qualname__ if mod in ("builtins", "__main__") else f"{mod}.{cls.__qualname__}"


def _where(tb: TracebackType | None) -> str | None:
    frames = traceback.extract_tb(tb) if tb is not None else []
    if not frames:
        return None
    last = frames[-1]
    return f"{os.path.basename(last.filename)}:{last.lineno}"


def _max_rss_mib() -> float:
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    # ru_maxrss is bytes on macOS, KiB on Linux.
    rss_bytes = rss if sys.platform == "darwin" else rss * 1024
    return round(rss_bytes / (1024 * 1024), 1)


class _Guard:
    """The context manager :meth:`ErrorCollector.guard` returns."""

    __slots__ = ("_collector", "_stage", "_key")

    def __init__(self, collector: ErrorCollector, stage: str, key: str | None) -> None:
        self._collector = collector
        self._stage = stage
        self._key = key

    def __enter__(self) -> None:
        return None

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> bool:
        if exc is None or not self._collector.enabled:
            return False
        # Only ordinary errors are collected: MemoryError always propagates
        # (a starved process is not a stage defect to skip past), and
        # BaseException (KeyboardInterrupt / SystemExit) is never caught.
        if not isinstance(exc, Exception) or isinstance(exc, MemoryError):
            return False
        self._collector.record(self._stage, exc, key=self._key, tb=tb)
        return True


class ErrorCollector:
    """Collects per-stage errors + timings when ``enabled``; transparent otherwise."""

    def __init__(self, enabled: bool = False) -> None:
        self.enabled = bool(enabled)
        self.errors: list[dict[str, Any]] = []
        self.stages: list[dict[str, Any]] = []
        self.counts: dict[str, int] = {}

    # -- recording --------------------------------------------------------

    def guard(self, stage: str, key: str | None = None) -> _Guard:
        """Run a block; enabled, an ``Exception`` is recorded and swallowed."""
        return _Guard(self, stage, key)

    @contextmanager
    def stage(self, stage: str) -> Iterator[None]:
        """Time a stage (wall seconds + process max RSS at its end) when enabled."""
        if not self.enabled:
            yield
            return
        t0 = time.monotonic()
        try:
            yield
        finally:
            self.stages.append(
                {
                    "stage": stage,
                    "seconds": round(time.monotonic() - t0, 3),
                    "max_rss_mib": _max_rss_mib(),
                }
            )

    def record(
        self,
        stage: str,
        exc: BaseException,
        *,
        key: str | None = None,
        tb: TracebackType | None = None,
    ) -> None:
        """Record one error (identifiers + a truncated message only)."""
        self.errors.append(
            {
                "stage": stage,
                "key": key,
                "type": _qualname(exc),
                "message": str(exc)[:MESSAGE_LIMIT],
                "where": _where(tb if tb is not None else exc.__traceback__),
            }
        )

    def count(self, name: str, value: int) -> None:
        """Record one aggregate integer (enabled only)."""
        if self.enabled:
            self.counts[name] = int(value)

    # -- the report ---------------------------------------------------------

    def to_report(self, *, as_of: str | None = None) -> dict[str, Any]:
        """The ``sig.export-diagnostic/1`` report."""
        by_kind: dict[str, Counter[str]] = {}
        listed: Counter[tuple[str, str]] = Counter()
        errors: list[dict[str, Any]] = []
        truncated = False
        for err in self.errors:
            by_kind.setdefault(err["stage"], Counter())[err["type"]] += 1
            kind = (err["stage"], err["type"])
            if listed[kind] < ERRORS_PER_KIND:
                listed[kind] += 1
                errors.append(dict(err))
            else:
                truncated = True
        return {
            "schema": SCHEMA,
            "as_of": as_of,
            "error_count": len(self.errors),
            "error_counts": {s: dict(sorted(c.items())) for s, c in sorted(by_kind.items())},
            "counts": dict(sorted(self.counts.items())),
            "errors": errors,
            "stages": [dict(s) for s in self.stages],
            "truncated": truncated,
        }


def write_marker(root: Path | str) -> None:
    """Write the ``DIAGNOSTIC`` marker at ``root`` (first, before any export byte)."""
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    (root / MARKER_NAME).write_text(MARKER_TEXT, encoding="utf-8")


def write_report(root: Path | str, report: dict[str, Any]) -> Path:
    """Write the marker + ``diagnostic-report/errors.json`` under ``root``."""
    root = Path(root)
    write_marker(root)
    path = root / REPORT_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return path


def is_diagnostic_export(export_dir: Path | str) -> bool:
    """True when ``export_dir`` carries the marker or a ``diagnostic: true`` manifest."""
    root = Path(export_dir)
    if (root / MARKER_NAME).exists():
        return True
    manifest = root / "manifest.json"
    if manifest.is_file():
        try:
            doc = json.loads(manifest.read_bytes())
        except (OSError, ValueError):
            return False
        return isinstance(doc, dict) and doc.get("diagnostic") is True
    return False


def assert_not_diagnostic(export_dir: Path | str, *, consumer: str = "this path") -> None:
    """Refuse a diagnostic export — it never feeds a release, a cut or a publish."""
    if is_diagnostic_export(export_dir):
        raise DiagnosticExportError(
            f"{export_dir} is a DIAGNOSTIC export (a {MARKER_NAME} marker or a "
            f'manifest with "diagnostic": true) — written by --diagnostic-collect-errors '
            f"with failing stages skipped; {consumer} refuses it. A diagnostic export "
            "is never uploaded, published, staged or cut."
        )


__all__ = [
    "ERRORS_PER_KIND",
    "MARKER_NAME",
    "MARKER_TEXT",
    "MESSAGE_LIMIT",
    "REPORT_PATH",
    "SCHEMA",
    "DiagnosticExportError",
    "ErrorCollector",
    "assert_not_diagnostic",
    "is_diagnostic_export",
    "write_marker",
    "write_report",
]
