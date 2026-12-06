# SPDX-License-Identifier: Apache-2.0
# Copyright (C) 2026 The SIG project. Code is Apache-2.0; data and documentation
# carry per-artifact licences — see LICENSE and docs/2_canonical_design_spec.md §42.
"""Per-check failure isolation in the quality runner (D-P37.65a-25).

An evaluator that raises — a missing grant (``InsufficientPrivilege``), the
60 s statement timeout (``QueryCanceled``), a lost connection, an unreadable
file — yields that check's ``not_evaluable`` row naming the exception class
and a sanitized message; the run goes on to the remaining checks and writes
its report. The release gate still blocks on an ``enforce`` row that could
not evaluate (ADR-204), a caller-owned transaction the error aborted is
rolled back before the next check, interrupts are never contained, and the
records are written atomically. Offline — stub connections, no socket."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import psycopg
import pytest
from exports.quality import run_release_gate
from ops.quality import EvalContext, evaluator_errors, main, run_quality_probe, write_records
from psycopg.pq import TransactionStatus

from ops import quality as q


class _Cursor:
    def __init__(self, cols: list[str], rows: list[tuple]) -> None:
        self.description = [type("D", (), {"name": c})() for c in cols]
        self._rows = rows

    def fetchall(self) -> list[tuple]:
        return self._rows


#: GQ-24 answers with an evaluable, clean population (4 decisions, none an
#: inferential auto-write) — so a healthy GQ-24 row is a measured pass.
GQ24_CLEAN: dict[str, tuple[list[str], list[tuple]]] = {
    "FROM camera_site_execution": (["run_key"], [("rk1",)]),
    "count(*) AS n FROM camera_site_match": (["n"], [(4,)]),
}


class FakeConn:
    """A stub psycopg connection: canned (cols, rows) per SQL substring."""

    def __init__(self, responses: dict[str, tuple[list[str], list[tuple]]] | None = None) -> None:
        self.responses = dict(responses or {})
        self.seen: list[str] = []
        self.closed = False

    def execute(self, sql: str, params: tuple = ()) -> _Cursor:
        self.seen.append(sql)
        for needle, (cols, rows) in self.responses.items():
            if needle in sql:
                return _Cursor(cols, rows)
        return _Cursor([], [])

    def close(self) -> None:
        self.closed = True


def _raising(exc: BaseException) -> Any:
    def _eval(ctx: EvalContext) -> Any:
        raise exc

    return _eval


def _rows(report: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {c["id"]: c for c in report["checks"]}


# --- one check raises; the rest of the run is measured -------------------------------


@pytest.mark.parametrize(
    ("exc", "cls", "sqlstate", "text"),
    [
        (
            psycopg.errors.InsufficientPrivilege("permission denied for table relationship"),
            "psycopg.errors.InsufficientPrivilege",
            "42501",
            "permission denied for table relationship",
        ),
        (
            psycopg.errors.QueryCanceled("canceling statement due to statement timeout"),
            "psycopg.errors.QueryCanceled",
            "57014",
            "canceling statement due to statement timeout",
        ),
    ],
)
def test_raising_check_is_not_evaluable_and_the_run_continues(
    exc: Exception,
    cls: str,
    sqlstate: str,
    text: str,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    # The same run with every evaluator healthy — the reference.
    reference = _rows(run_quality_probe(EvalContext(conn=FakeConn(GQ24_CLEAN)), placement="M"))
    monkeypatch.setitem(q.SPINE_EVALUATORS, "GQ-15", _raising(exc))
    conn = FakeConn(GQ24_CLEAN)
    report = run_quality_probe(EvalContext(conn=conn), placement="M", target="t")
    rows = _rows(report)

    gq15 = rows["GQ-15"]
    assert gq15["outcome"] == "not_evaluable"
    assert cls in gq15["reason"] and f"SQLSTATE {sqlstate}" in gq15["reason"]
    assert text in gq15["reason"]
    assert gq15["detail"]["evaluator_error"] == {
        "class": cls,
        "sqlstate": sqlstate,
        "message": text,
    }
    assert gq15["offered"] == 0 and gq15["evaluated"] == 0 and gq15["measured"] is None
    assert "GQ-15" in report["summary"]["not_evaluable"]

    # Every other check — those after the failed one included — ran exactly
    # as it does when nothing raises.
    assert set(rows) == set(reference)
    for check_id in rows:
        if check_id != "GQ-15":
            assert rows[check_id] == reference[check_id], check_id
    gq24 = rows["GQ-24"]
    assert gq24["outcome"] == "pass" and gq24["evaluated"] == 4
    assert any("camera_site_match" in sql for sql in conn.seen)
    assert evaluator_errors(report)["GQ-15"] == gq15["reason"]

    # The report is written.
    paths = write_records(report, tmp_path)
    written = json.loads(Path(paths["report"]).read_text())
    assert _rows(written)["GQ-15"]["outcome"] == "not_evaluable"
    probe = json.loads(Path(paths["probe_run"]).read_text())
    assert {c["name"]: c["outcome"] for c in probe["checks"]}["GQ-15"] == "not_evaluable"


def test_release_gate_still_blocks_on_the_failed_enforce_row(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """ADR-204 unchanged: a not_evaluable enforce check fails the gate closed —
    an evaluator error never turns into a waved-through release."""
    monkeypatch.setitem(
        q.SPINE_EVALUATORS,
        "GQ-15",
        _raising(psycopg.errors.QueryCanceled("canceling statement due to statement timeout")),
    )
    report = run_quality_probe(EvalContext(conn=FakeConn(GQ24_CLEAN)), placement="M")
    verdict = run_release_gate(report)
    assert verdict["verdict"] == "fail"
    assert "GQ-15" in verdict["not_evaluable_enforce"]


def test_a_failing_ratchet_check_is_not_evaluable_never_a_pass(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(
        q.SPINE_EVALUATORS,
        "GQ-18",
        _raising(psycopg.errors.InsufficientPrivilege("permission denied for table claim")),
    )
    report = run_quality_probe(EvalContext(conn=FakeConn(GQ24_CLEAN)), placement="M")
    assert _rows(report)["GQ-18"]["outcome"] == "not_evaluable"
    assert report["summary"]["overall"] != "pass"


def test_every_check_raising_still_yields_a_complete_report(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A connection lost mid-run: every later spine check raises — each row is
    not_evaluable with the reason, the file checks still report, and the
    report covers every M-placed check."""
    lost = psycopg.OperationalError("consuming input failed: server closed the connection")
    for check_id in list(q.SPINE_EVALUATORS):
        monkeypatch.setitem(q.SPINE_EVALUATORS, check_id, _raising(lost))
    report = run_quality_probe(EvalContext(conn=FakeConn()), placement="M")
    rows = _rows(report)
    for check_id in q.SPINE_EVALUATORS:
        if check_id in rows:
            assert rows[check_id]["outcome"] == "not_evaluable"
            assert "psycopg.OperationalError" in rows[check_id]["reason"]
            assert "server closed the connection" in rows[check_id]["reason"]
    assert report["registry"]["checks_evaluated"] == len(rows)


def test_file_evaluator_error_is_contained(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setitem(q.FILE_EVALUATORS, "GQ-14", _raising(PermissionError(13, "denied")))
    report = run_quality_probe(EvalContext(scan_dir=tmp_path), placement="R")
    row = _rows(report)["GQ-14"]
    assert row["outcome"] == "not_evaluable"
    assert row["reason"].startswith("evaluator raised PermissionError")
    assert row["detail"]["evaluator_error"]["sqlstate"] is None


def test_gq20_evaluator_error_is_contained(monkeypatch: pytest.MonkeyPatch) -> None:
    def _boom(check: Any, ctx: EvalContext) -> Any:
        raise RuntimeError("registry read failed")

    monkeypatch.setattr(q, "evaluate_gq20", _boom)
    report = run_quality_probe(EvalContext(), placement="R")
    row = _rows(report)["GQ-20"]
    assert row["outcome"] == "not_evaluable"
    assert "RuntimeError" in row["reason"] and "registry read failed" in row["reason"]


def test_an_interrupt_is_never_contained(monkeypatch: pytest.MonkeyPatch) -> None:
    """A killed run (KeyboardInterrupt / SystemExit) aborts — no report is
    produced, so no partial run is ever claimed as complete."""
    monkeypatch.setitem(q.SPINE_EVALUATORS, "GQ-15", _raising(KeyboardInterrupt()))
    with pytest.raises(KeyboardInterrupt):
        run_quality_probe(EvalContext(conn=FakeConn(GQ24_CLEAN)), placement="M")


# --- the reason is sanitized -------------------------------------------------------


def test_reason_never_carries_a_dsn_password_host_or_secret(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SIG_AUDIT_PASSWORD", "s3cr3t-audit-pw")
    message = (
        'connection to server at "10.20.30.40", port 5432 failed: '
        "FATAL: password authentication failed for user sig_audit; "
        "dsn host=/cloudsql/proj:us-central1:sig-pg dbname=sig user=sig_audit "
        "password=hunter2 uri postgresql://sig_audit:hunter2@db.internal:5432/sig "
        'on socket "/cloudsql/proj:us-central1:sig-pg/.s.PGSQL.5432" '
        "token s3cr3t-audit-pw at [fd00::1]\nsecond line host=leaked"
    )
    monkeypatch.setitem(q.SPINE_EVALUATORS, "GQ-15", _raising(psycopg.OperationalError(message)))
    report = run_quality_probe(EvalContext(conn=FakeConn(GQ24_CLEAN)), placement="M")
    row = _rows(report)["GQ-15"]
    blob = json.dumps(row)
    for leaked in (
        "10.20.30.40",
        "hunter2",
        "s3cr3t-audit-pw",
        "/cloudsql",
        "proj:us-central1",
        "db.internal",
        "postgresql://",
        "fd00::1",
        "leaked",
    ):
        assert leaked not in blob, leaked
    assert row["reason"].startswith("evaluator raised psycopg.OperationalError: ")
    assert "password authentication failed" in row["reason"]


def test_reason_prefers_the_server_primary_message() -> None:
    class _Diag:
        sqlstate = "42501"
        message_primary = "permission denied for table claim"

    class _ServerError(Exception):
        diag = _Diag()

    m = q._evaluator_error("GQ-24", _ServerError("ERROR: noisy client text host=x"), EvalContext())
    assert m.not_evaluable_reason is not None
    assert "permission denied for table claim" in m.not_evaluable_reason
    assert "host=x" not in m.not_evaluable_reason
    assert "SQLSTATE 42501" in m.not_evaluable_reason


def test_long_error_text_is_bounded() -> None:
    m = q._evaluator_error("GQ-24", RuntimeError("x" * 5000), EvalContext())
    assert m.detail["evaluator_error"]["message"].endswith("…")
    assert len(m.detail["evaluator_error"]["message"]) == q._ERROR_TEXT_MAX


# --- the session is healthy for the next check ----------------------------------------


class _Info:
    def __init__(self) -> None:
        self.transaction_status = TransactionStatus.IDLE


class TxConn(FakeConn):
    """A non-autocommit stub that models psycopg's aborted-transaction state:
    after a failed statement every statement raises InFailedSqlTransaction
    until ``rollback()``."""

    autocommit = False

    def __init__(self, responses: dict[str, tuple[list[str], list[tuple]]]) -> None:
        super().__init__(responses)
        self.info = _Info()
        self.rollbacks = 0

    def execute(self, sql: str, params: tuple = ()) -> _Cursor:
        if self.info.transaction_status == TransactionStatus.INERROR:
            raise psycopg.errors.InFailedSqlTransaction(
                "current transaction is aborted, commands ignored until end of transaction block"
            )
        if "relationship" in sql:  # GQ-15's relation — the missing grant
            self.info.transaction_status = TransactionStatus.INERROR
            raise psycopg.errors.InsufficientPrivilege("permission denied for table relationship")
        self.info.transaction_status = TransactionStatus.INTRANS
        return super().execute(sql, params)

    def rollback(self) -> None:
        self.rollbacks += 1
        self.info.transaction_status = TransactionStatus.IDLE


def test_an_aborted_transaction_is_rolled_back_before_the_next_check() -> None:
    conn = TxConn(GQ24_CLEAN)
    report = run_quality_probe(EvalContext(conn=conn), placement="M")
    rows = _rows(report)
    assert rows["GQ-15"]["outcome"] == "not_evaluable"
    assert "InsufficientPrivilege" in rows["GQ-15"]["reason"]
    assert conn.rollbacks == 1
    # Nothing after GQ-15 saw the aborted transaction.
    assert not any("InFailedSqlTransaction" in r["reason"] for r in rows.values())
    assert rows["GQ-24"]["outcome"] == "pass"


def test_autocommit_and_closed_sessions_are_left_alone() -> None:
    conn = TxConn({})
    conn.info.transaction_status = TransactionStatus.IDLE  # autocommit after a failure
    q._recover_session(conn)
    assert conn.rollbacks == 0
    conn.info.transaction_status = TransactionStatus.INERROR
    conn.closed = True
    q._recover_session(conn)  # a lost connection: nothing to roll back
    assert conn.rollbacks == 0
    q._recover_session(FakeConn())  # a stub without ``info``
    q._recover_session(None)


# --- the CLI surfaces -------------------------------------------------------------------


def test_run_verb_writes_the_report_when_a_check_raises(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    conn = FakeConn(GQ24_CLEAN)
    monkeypatch.setattr(q, "connect_readonly", lambda dsn: conn)
    monkeypatch.setitem(
        q.SPINE_EVALUATORS,
        "GQ-15",
        _raising(psycopg.errors.QueryCanceled("canceling statement due to statement timeout")),
    )
    rc = main(["run", "--dsn", "host=db password=hunter2", "--out", str(tmp_path)])
    assert rc in (3, 4)  # partial / fail — never a clean pass
    report = json.loads((tmp_path / "quality-report.json").read_text())
    assert _rows(report)["GQ-15"]["outcome"] == "not_evaluable"
    assert run_release_gate(report)["verdict"] == "fail"
    err = capsys.readouterr().err
    assert "GQ-15 not evaluated" in err and "QueryCanceled" in err
    assert "hunter2" not in err
    assert conn.closed


def test_nightly_writes_the_report_and_still_alerts_on_an_evaluator_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Before: a raising check aborted the nightly into an error probe-run +
    a critical alert. Now the report lands AND the alert still fires (exit 6)."""
    conn = FakeConn(GQ24_CLEAN)
    monkeypatch.setattr(q, "connect_readonly", lambda dsn: conn)
    # Only the ratchet GQ-18 is wired (and raises): the run is `partial`, not
    # `fail`, so the evaluator-error alert is what keeps the fault loud.
    monkeypatch.setattr(
        q,
        "SPINE_EVALUATORS",
        {
            "GQ-18": _raising(
                psycopg.errors.InsufficientPrivilege("permission denied for table claim")
            )
        },
    )
    monkeypatch.setenv("SIG_QUALITY_DSN", "host=db dbname=sig")
    monkeypatch.setenv("SIG_ALERT_LOG", str(tmp_path / "alerts.jsonl"))
    out = tmp_path / "out"
    rc = main(["nightly", "--now", "2026-09-20T01:00:00Z", "--out", str(out)])
    assert rc == 6
    report = json.loads((out / "quality-report.json").read_text())
    assert report["summary"]["overall"] == "partial"
    assert _rows(report)["GQ-18"]["outcome"] == "not_evaluable"
    alert = json.loads((tmp_path / "alerts.jsonl").read_text().splitlines()[-1])
    assert alert["severity"] == "critical"
    assert "evaluator error" in alert["message"] and "GQ-18" in alert["message"]
    assert "GQ-18" in alert["detail"]["evaluator_errors"]


# --- the records are written atomically -----------------------------------------------------


def test_write_records_leaves_no_temp_files(tmp_path: Path) -> None:
    report = run_quality_probe(EvalContext(), placement="M")
    write_records(report, tmp_path)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["probe-run.json", "quality-report.json"]


def test_a_write_killed_mid_way_never_leaves_a_partial_record(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Previous records stay byte-identical when the new write dies before its
    rename (the process killed mid-write); no truncated JSON ever appears at
    the record paths, and the staged temp files are cleaned up."""
    old = run_quality_probe(EvalContext(), placement="M", target="old")
    write_records(old, tmp_path)
    before = {p.name: p.read_bytes() for p in tmp_path.iterdir()}

    real_dumps = json.dumps

    def _dies_on_probe_run(obj: Any, *a: Any, **k: Any) -> str:
        if isinstance(obj, dict) and obj.get("probe") == "sig-quality":
            raise KeyboardInterrupt  # killed while staging the second record
        return real_dumps(obj, *a, **k)

    monkeypatch.setattr(q.json, "dumps", _dies_on_probe_run)
    new = run_quality_probe(EvalContext(), placement="M", target="new")
    with pytest.raises(KeyboardInterrupt):
        write_records(new, tmp_path)
    monkeypatch.undo()
    assert {p.name: p.read_bytes() for p in tmp_path.iterdir()} == before

    def _replace_dies(src: Any, dst: Any) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(q.os, "replace", _replace_dies)
    with pytest.raises(KeyboardInterrupt):
        q._atomic_write_text(tmp_path / "quality-report.json", '{"partial": ')
    monkeypatch.undo()
    # The record path still holds the complete previous report; no temp is left.
    assert {p.name: p.read_bytes() for p in tmp_path.iterdir()} == before
    json.loads((tmp_path / "quality-report.json").read_text())


def test_atomic_write_cleans_its_temp_when_the_write_fails(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    target = tmp_path / "quality-report.json"
    target.write_text('{"previous": true}\n')

    def _fsync_fails(fd: int) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(q.os, "fsync", _fsync_fails)
    with pytest.raises(OSError):
        q._atomic_write_text(target, '{"new": true}\n')
    monkeypatch.undo()
    assert target.read_text() == '{"previous": true}\n'
    assert [p.name for p in tmp_path.iterdir()] == ["quality-report.json"]
