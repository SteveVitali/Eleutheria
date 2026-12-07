# SPDX-License-Identifier: Apache-2.0
"""ADR-263 — the scoped, recorded AR-3 window exception (``--window-exception``).

Offline. The exception:

* lifts ONLY the AR-3 monthly batch window (day 6 00:00Z → day 13 12:00Z);
* NEVER lifts the daily 03:00–06:30Z band — including when the daily band
  falls inside the monthly window, where ``freeze_window`` names the monthly
  window first;
* takes a REF that must match ``^ADR-\\d{3} @ \\d{4}-\\d{2}-\\d{2}T\\d{2}:\\d{2}Z$``
  (the governing ADR + the signed GATE DECISIONS row) — anything else is
  refused, wherever T0 falls;
* is recorded, never hidden — the export note's ``[window-exception: REF]``
  prefix and the cut event's ``window_exception`` field (next to
  ``emergency``) — and makes the candidate Class S (``window-exception-cut``);
* leaves ``--emergency`` exactly as it was.
"""

from __future__ import annotations

import datetime as _dt
import json
import os
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from exports import release_identity as RI

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tests" / "ops"))

from test_release_verify import (  # noqa: E402
    AS_OF_WORLD,
    T0,
    _build_candidate,
    _ctx,
)

from ops import release_classify as rcls  # noqa: E402
from ops import release_pipeline as rp  # noqa: E402
from ops import release_verify as rv  # noqa: E402

REF = "ADR-263 @ 2026-12-06T23:17Z"

# Instants (all UTC, all in the past at authoring).
MONTHLY_MIDDAY = datetime(2026, 11, 8, 14, 0, tzinfo=UTC)  # monthly window only
MONTHLY_START = datetime(2026, 11, 6, 0, 0, tzinfo=UTC)  # monthly window opens
MONTHLY_LAST = datetime(2026, 11, 13, 11, 59, tzinfo=UTC)  # monthly window's last minute
MONTHLY_AND_DAILY = datetime(2026, 11, 8, 4, 0, tzinfo=UTC)  # monthly AND the daily band
DAILY_ONLY = datetime(2026, 11, 20, 4, 0, tzinfo=UTC)  # the daily band only
OPEN = datetime(2026, 11, 20, 14, 0, tzinfo=UTC)  # no AR-3 window


# --------------------------------------------------------------------------- #
# assert_not_frozen                                                           #
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("t0", [MONTHLY_MIDDAY, MONTHLY_START, MONTHLY_LAST])
def test_monthly_window_with_valid_ref_is_allowed(t0: datetime) -> None:
    assert RI.freeze_window(t0) is not None and RI.freeze_window(t0).startswith("monthly")
    RI.assert_not_frozen(t0, window_exception=REF)


@pytest.mark.parametrize("t0", [DAILY_ONLY, MONTHLY_AND_DAILY])
def test_daily_band_with_valid_ref_is_refused(t0: datetime) -> None:
    """The daily 03:00–06:30Z band is never lifted — even inside the monthly
    window, where ``freeze_window`` reports the monthly window first."""
    with pytest.raises(RI.ClockGuardError, match="daily restricted window") as exc:
        RI.assert_not_frozen(t0, window_exception=REF)
    assert "never the daily" in str(exc.value)


def test_daily_band_edges_still_refuse_with_ref() -> None:
    for t0 in (
        datetime(2026, 11, 9, 3, 0, tzinfo=UTC),
        datetime(2026, 11, 9, 6, 29, tzinfo=UTC),
    ):
        with pytest.raises(RI.ClockGuardError, match="daily"):
            RI.assert_not_frozen(t0, window_exception=REF)
    # 06:30Z on a monthly-window day is the first lifted minute
    RI.assert_not_frozen(datetime(2026, 11, 9, 6, 30, tzinfo=UTC), window_exception=REF)


@pytest.mark.parametrize(
    "bad",
    [
        "ADR-263",
        "ADR-263@2026-12-06T23:17Z",
        "ADR-263 @ 2026-12-06T23:17:00Z",
        "ADR-263 @ 2026-12-06 23:17Z",
        "ADR-263 @ 2026-12-06T23:17",
        "ADR-26 @ 2026-12-06T23:17Z",
        "ADR-2630 @ 2026-12-06T23:17Z",
        "adr-263 @ 2026-12-06T23:17Z",
        " ADR-263 @ 2026-12-06T23:17Z",
        "ADR-263 @ 2026-12-06T23:17Z\n",
        "ADR-263 @ 2026-12-06T23:17Z extra",
        "ADR-２６３ @ 2026-12-06T23:17Z",  # non-ASCII digits
        "takedown X",
        " ",
    ],
)
@pytest.mark.parametrize("t0", [MONTHLY_MIDDAY, OPEN])
def test_bad_ref_format_is_refused(bad: str, t0: datetime) -> None:
    with pytest.raises(RI.ClockGuardError, match="malformed"):
        RI.assert_not_frozen(t0, window_exception=bad)


def test_ref_regex_is_the_documented_one() -> None:
    assert RI.WINDOW_EXCEPTION_RE.pattern == r"^ADR-\d{3} @ \d{4}-\d{2}-\d{2}T\d{2}:\d{2}Z$"
    assert RI.check_window_exception(REF) == REF
    assert RI.check_window_exception(None) is None
    assert RI.check_window_exception("") is None


def test_outside_windows_unaffected() -> None:
    RI.assert_not_frozen(OPEN)
    RI.assert_not_frozen(OPEN, window_exception=REF)
    RI.assert_not_frozen(OPEN, window_exception=None)


def test_monthly_window_without_ref_still_refuses() -> None:
    with pytest.raises(RI.ClockGuardError, match="pass --emergency <reason>"):
        RI.assert_not_frozen(MONTHLY_MIDDAY)
    with pytest.raises(RI.ClockGuardError, match="pass --emergency <reason>"):
        RI.assert_not_frozen(MONTHLY_MIDDAY, window_exception="")


def test_emergency_behaviour_unchanged() -> None:
    """--emergency still lifts both windows, byte-for-byte as before."""
    RI.assert_not_frozen(MONTHLY_MIDDAY, emergency="takedown X")
    RI.assert_not_frozen(DAILY_ONLY, emergency="takedown Y")
    RI.assert_not_frozen(MONTHLY_AND_DAILY, emergency="takedown Z")
    with pytest.raises(RI.ClockGuardError) as exc:
        RI.assert_not_frozen(DAILY_ONLY, emergency="  ")
    assert str(exc.value) == (
        "AR-3 frozen window (daily restricted window 03:00Z → 06:30Z) — refusing to "
        "start the export; re-run outside the window or pass --emergency <reason>"
    )


def test_freeze_window_labels_unchanged() -> None:
    monthly = "monthly batch window day 6 00:00Z → day 13 12:00Z"
    assert RI.freeze_window(MONTHLY_AND_DAILY) == monthly
    assert RI.freeze_window(DAILY_ONLY) == "daily restricted window 03:00Z → 06:30Z"
    assert RI.freeze_window(OPEN) is None


# --------------------------------------------------------------------------- #
# sig-exports build --from-spine                                              #
# --------------------------------------------------------------------------- #


def test_exports_cli_parses_window_exception() -> None:
    from exports.cli import build_parser

    ns = build_parser().parse_args(
        ["build", "--from-spine", "--dsn", "x", "--out", "/tmp/x", "--window-exception", REF]
    )
    assert ns.window_exception == REF
    ns = build_parser().parse_args(["build", "--from-spine", "--dsn", "x", "--out", "/tmp/x"])
    assert ns.window_exception is None


def test_exports_cli_bad_ref_refuses_before_any_db_read(
    capsys: pytest.CaptureFixture[str],
) -> None:
    from exports.cli import main

    code = main(
        [
            "build",
            "--from-spine",
            "--dsn",
            "postgresql://x",
            "--out",
            "/tmp/x",
            "--skip-host-clock-check",
            "--window-exception",
            "ADR-263 sometime",
        ]
    )
    assert code == 4
    out = capsys.readouterr().out
    assert "refused" in out and "malformed" in out


class _FrozenClock(datetime):
    """``datetime`` whose ``now`` is pinned to a chosen instant."""

    pinned: datetime = MONTHLY_MIDDAY

    @classmethod
    def now(cls, tz: Any = None) -> _FrozenClock:  # type: ignore[override]
        return cls.fromtimestamp(cls.pinned.timestamp(), tz)


class _StopAfterNote(Exception):
    pass


def _run_cli_at(
    monkeypatch: pytest.MonkeyPatch, t0: datetime, extra: list[str]
) -> tuple[int | None, dict[str, Any]]:
    """Run ``build --from-spine`` with T0 pinned; capture the kwargs that
    reach ``run_spine_export`` (no DB is opened)."""
    import exports.spine_export as se
    import psycopg
    from exports.cli import main

    seen: dict[str, Any] = {}

    class _Conn:
        def close(self) -> None:
            return None

    def _fake_export(conn: Any, **kw: Any) -> Any:
        seen.update(kw)
        raise _StopAfterNote

    _FrozenClock.pinned = t0
    monkeypatch.setattr(_dt, "datetime", _FrozenClock)
    monkeypatch.setattr(psycopg, "connect", lambda *a, **k: _Conn())
    monkeypatch.setattr(se, "run_spine_export", _fake_export)
    code: int | None = None
    try:
        code = main(
            [
                "build",
                "--from-spine",
                "--dsn",
                "postgresql://x",
                "--out",
                "/tmp/x",
                "--skip-host-clock-check",
                "--note",
                "ninth re-cut",
                *extra,
            ]
        )
    except _StopAfterNote:
        pass
    return code, seen


def test_exports_cli_window_exception_recorded_in_note(monkeypatch: pytest.MonkeyPatch) -> None:
    code, seen = _run_cli_at(monkeypatch, MONTHLY_MIDDAY, ["--window-exception", REF])
    assert code is None, "the monthly window must be lifted and the export reached"
    assert seen["note"] == f"[window-exception: {REF}] ninth re-cut"


def test_exports_cli_window_exception_daily_band_refuses(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    code, seen = _run_cli_at(monkeypatch, MONTHLY_AND_DAILY, ["--window-exception", REF])
    assert code == 4 and not seen
    assert "daily restricted window" in capsys.readouterr().out


def test_exports_cli_monthly_window_without_flag_refuses(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    code, seen = _run_cli_at(monkeypatch, MONTHLY_MIDDAY, [])
    assert code == 4 and not seen
    assert "monthly batch window" in capsys.readouterr().out


def test_exports_cli_emergency_note_unchanged(monkeypatch: pytest.MonkeyPatch) -> None:
    code, seen = _run_cli_at(monkeypatch, MONTHLY_MIDDAY, ["--emergency", "takedown X"])
    assert code is None
    assert seen["note"] == "[emergency: takedown X] ninth re-cut"


# --------------------------------------------------------------------------- #
# sig-ops release cut                                                         #
# --------------------------------------------------------------------------- #


def _cut_events(store: rp.Store) -> list[dict[str, Any]]:
    return [e for e in rp.list_events(store) if e.get("verb") == "cut"]


def test_ops_cli_parses_window_exception() -> None:
    from ops.cli import build_parser

    ns = build_parser().parse_args(["release", "cut", "--window-exception", REF])
    assert ns.window_exception == REF


def test_cut_event_carries_window_exception(tmp_path: Path) -> None:
    store = rp.LocalDirStore(tmp_path / "relroot")
    out = rp.verb_cut(
        store, apply_=True, window_exception=REF, skip_host_clock=True, now=MONTHLY_MIDDAY
    )
    assert out["applied"] is True
    (ev,) = _cut_events(store)
    assert ev["window_exception"] == REF
    assert ev["emergency"] is None
    assert "emergency" in ev and "window_exception" in ev


def test_cut_event_window_exception_is_null_when_unset(tmp_path: Path) -> None:
    store = rp.LocalDirStore(tmp_path / "relroot")
    rp.verb_cut(store, apply_=True, skip_host_clock=True, now=OPEN)
    (ev,) = _cut_events(store)
    assert ev["window_exception"] is None


def test_cut_refuses_daily_band_with_ref(tmp_path: Path) -> None:
    store = rp.LocalDirStore(tmp_path / "relroot")
    with pytest.raises(RI.ClockGuardError, match="daily"):
        rp.verb_cut(
            store, apply_=True, window_exception=REF, skip_host_clock=True, now=MONTHLY_AND_DAILY
        )
    assert _cut_events(store) == []


def test_cut_refuses_bad_ref(tmp_path: Path) -> None:
    store = rp.LocalDirStore(tmp_path / "relroot")
    with pytest.raises(RI.ClockGuardError, match="malformed"):
        rp.verb_cut(store, apply_=True, window_exception="ADR-263", skip_host_clock=True, now=OPEN)
    assert _cut_events(store) == []


def test_run_verb_forwards_window_exception(tmp_path: Path) -> None:
    from types import SimpleNamespace

    args = SimpleNamespace(
        registry=str(tmp_path / "relroot"),
        apply=False,
        release_command="cut",
        break_lock=None,
        as_of=None,
        replay=None,
        emergency=None,
        window_exception="not-a-ref",
        skip_host_clock_check=True,
    )
    with pytest.raises(RI.ClockGuardError, match="malformed"):
        rp.run_verb(args)


# --------------------------------------------------------------------------- #
# release_classify — a window-exception cut is Class S                        #
# --------------------------------------------------------------------------- #


def _candidate_after_cut(
    tmp_path: Path, cut: dict[str, Any]
) -> tuple[str, rp.LocalDirStore, dict[str, Any]]:
    root = tmp_path / "relroot"
    rp.emit_event(
        rp.LocalDirStore(root),
        "cut",
        None,
        {"outcome": "recorded", "t0": T0.isoformat(), "as_of": AS_OF_WORLD, **cut},
        now=T0,
    )
    work_dir, pub, store = _build_candidate(tmp_path)
    gen_doc = json.loads(store.read("registry/conf/1/latest.json"))
    gen_doc["class"] = "S"
    gen_doc["approval_ref"] = {
        "object": "registry/approvals/prior-readout.json",
        "kind": "signed_readout",
    }
    (root / "registry" / "conf" / "1" / "latest.json").write_bytes(json.dumps(gen_doc).encode())
    (root / "registry" / "approvals").mkdir(parents=True, exist_ok=True)
    (root / "registry" / "approvals" / "prior-readout.json").write_bytes(
        json.dumps(
            {
                "schema": "sig.promotion-approval/1",
                "kind": "signed_readout",
                "publication_id": str(gen_doc["publication_id"]),
                "signature": "sig:x",
            }
        ).encode()
    )
    suite = rv.run_suite(_ctx(work_dir, pub, store))
    return pub, store, suite


def test_window_exception_cut_is_class_s(tmp_path: Path) -> None:
    pub, store, suite = _candidate_after_cut(
        tmp_path, {"replay": None, "emergency": None, "window_exception": REF}
    )
    record = rcls.classify(store, pub, suites=[suite], now=T0)
    assert record["class"] == "class_s"
    assert "window-exception-cut" in record["triggers"]
    assert "replay-or-emergency-cut" not in record["triggers"]
    (row,) = [r for r in record["checks"] if r.get("trigger") == "window-exception-cut"]
    assert row["check"] == "cut-provenance" and REF in row["detail"]


def test_emergency_cut_classification_unchanged(tmp_path: Path) -> None:
    pub, store, suite = _candidate_after_cut(
        tmp_path, {"replay": None, "emergency": "takedown X", "window_exception": None}
    )
    record = rcls.classify(store, pub, suites=[suite], now=T0)
    assert record["class"] == "class_s"
    assert "replay-or-emergency-cut" in record["triggers"]
    assert "window-exception-cut" not in record["triggers"]


# --------------------------------------------------------------------------- #
# ops/gcp/export.sh — SIG_EXPORT_WINDOW_EXCEPTION → --window-exception        #
# --------------------------------------------------------------------------- #

SCRIPT = REPO / "ops" / "gcp" / "export.sh"


def _env(**overrides: str) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k != "SIG_GCP_PROJECT"}
    env.pop("GOOGLE_APPLICATION_CREDENTIALS", None)
    for k in ("SIG_EXPORT_EMERGENCY", "SIG_EXPORT_WINDOW_EXCEPTION", "SIG_EXPORT_REPLAY"):
        env.pop(k, None)
    env["CLOUDSDK_CONFIG"] = "/nonexistent-sig-adc"
    env.update(overrides)
    return env


def _plan(env: dict[str, str]) -> str:
    proc = subprocess.run(
        ["bash", str(SCRIPT), "--check", "run"],
        capture_output=True,
        text=True,
        check=False,
        env=env,
        cwd=str(REPO),
    )
    assert proc.returncode == 0, proc.stderr
    return proc.stdout


def test_export_sh_renders_window_exception() -> None:
    out = _plan(
        _env(
            SIG_GCP_PROJECT="example-proj",
            SIG_EXPORT_AS_OF="2026-11-08T14:00:00Z",
            SIG_EXPORT_WINDOW_EXCEPTION=REF,
        )
    )
    assert f'--window-exception "{REF}"' in out
    assert "--emergency" not in out


def test_export_sh_no_window_exception_when_unset() -> None:
    out = _plan(_env(SIG_GCP_PROJECT="example-proj", SIG_EXPORT_AS_OF="2026-11-08T14:00:00Z"))
    assert "--window-exception" not in out
