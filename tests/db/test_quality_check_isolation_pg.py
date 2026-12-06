# SPDX-License-Identifier: Apache-2.0
# Copyright (C) 2026 The SIG project. Code is Apache-2.0; data and documentation
# carry per-artifact licences — see LICENSE and docs/2_canonical_design_spec.md §42.
"""Docker-gated per-check isolation of the quality runner (D-P37.65a-25) on
a real PG18+PostGIS spine.

Real server errors through the real driver: a login missing one table's
SELECT grant (the ``sig_audit`` shape) makes GQ-15 hit
``InsufficientPrivilege``; a ``statement_timeout`` cancels a slow evaluator
(``QueryCanceled``). Each yields its row's ``not_evaluable`` with the reason,
the remaining checks run on a healthy session, the report is written, and
the release gate blocks on the enforce row. A caller-owned non-autocommit
connection whose transaction the error aborted is rolled back so the next
check is not ``InFailedSqlTransaction``.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from exports.quality import run_release_gate
from ops.quality import EvalContext, connect_readonly, run_quality_probe, write_records

from ops import quality as q

#: A throwaway login holding SELECT on every table but GQ-15's ``relationship``.
PROBE_ROLE = "sig_qc_isolation_probe"
PROBE_PASSWORD = "qc-isolation-pw-not-a-secret"


def _admin(sig_database: dict[str, object]) -> Any:
    import psycopg

    return psycopg.connect(
        host=sig_database["host"],
        port=sig_database["port"],
        user=sig_database["user"],
        password=sig_database["password"],
        dbname=sig_database["dbname"],
        autocommit=True,
    )


@pytest.fixture
def ungranted_dsn(sig_database: dict[str, object]) -> Iterator[str]:
    with _admin(sig_database) as admin:
        if admin.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (PROBE_ROLE,)).fetchone():
            admin.execute(f"DROP OWNED BY {PROBE_ROLE}")
            admin.execute(f"DROP ROLE {PROBE_ROLE}")
        admin.execute(f"CREATE ROLE {PROBE_ROLE} LOGIN PASSWORD '{PROBE_PASSWORD}'")
        admin.execute(f"GRANT USAGE ON SCHEMA public TO {PROBE_ROLE}")
        admin.execute(f"GRANT SELECT ON ALL TABLES IN SCHEMA public TO {PROBE_ROLE}")
        admin.execute(f"REVOKE SELECT ON relationship FROM {PROBE_ROLE}")
    try:
        yield (
            f"host={sig_database['host']} port={sig_database['port']} "
            f"user={PROBE_ROLE} password={PROBE_PASSWORD} dbname={sig_database['dbname']}"
        )
    finally:
        with _admin(sig_database) as admin:
            admin.execute(
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE usename = %s",
                (PROBE_ROLE,),
            )
            admin.execute(f"DROP OWNED BY {PROBE_ROLE}")
            admin.execute(f"DROP ROLE {PROBE_ROLE}")


def _rows(report: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {c["id"]: c for c in report["checks"]}


def _slow(ctx: EvalContext) -> Any:
    q._rows(ctx.conn, "SELECT pg_sleep(30)")
    raise AssertionError("statement_timeout did not fire")


def test_permission_denied_and_timeout_are_contained(
    ungranted_dsn: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # GQ-18 stands in for a national-scale census that outlives the session's
    # statement_timeout (lowered here so the test is quick).
    monkeypatch.setitem(q.SPINE_EVALUATORS, "GQ-18", _slow)
    conn = connect_readonly(ungranted_dsn)
    try:
        conn.execute("SET statement_timeout = '1s'")
        report = run_quality_probe(EvalContext(conn=conn), placement="M", target="isolation")
        # The session is still healthy after both failures.
        assert conn.execute("SELECT 1").fetchone()[0] == 1
    finally:
        conn.close()
    rows = _rows(report)

    gq15 = rows["GQ-15"]
    assert gq15["outcome"] == "not_evaluable"
    assert gq15["detail"]["evaluator_error"]["class"] == "psycopg.errors.InsufficientPrivilege"
    assert gq15["detail"]["evaluator_error"]["sqlstate"] == "42501"
    assert "permission denied for table relationship" in gq15["reason"]

    gq18 = rows["GQ-18"]
    assert gq18["outcome"] == "not_evaluable"
    assert gq18["detail"]["evaluator_error"]["class"] == "psycopg.errors.QueryCanceled"
    assert gq18["detail"]["evaluator_error"]["sqlstate"] == "57014"
    assert "statement timeout" in gq18["reason"]

    # The checks after the failures ran real SQL on a healthy session: the
    # empty spine's GQ-24 / GQ-21 fail on the vacuous-pass guard, not on an error.
    for check_id in ("GQ-21", "GQ-24"):
        assert "evaluator_error" not in rows[check_id]["detail"], check_id
        assert "no vacuous pass" in rows[check_id]["reason"], check_id
    errored = {k for k, r in rows.items() if "evaluator_error" in r["detail"]}
    assert errored == {"GQ-15", "GQ-18"}

    blob = json.dumps(report)
    assert PROBE_PASSWORD not in blob

    paths = write_records(report, tmp_path)
    written = json.loads(Path(paths["report"]).read_text())
    verdict = run_release_gate(written)
    assert verdict["verdict"] == "fail"
    assert "GQ-15" in verdict["not_evaluable_enforce"]


def test_aborted_caller_transaction_is_rolled_back_for_the_next_check(
    conn: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The ``conn`` fixture is non-autocommit: GQ-15's server error aborts its
    transaction; without the runner's rollback every later check would read
    ``InFailedSqlTransaction``."""

    def _division(ctx: EvalContext) -> Any:
        q._rows(ctx.conn, "SELECT 1 / 0")
        raise AssertionError("unreachable")

    monkeypatch.setitem(q.SPINE_EVALUATORS, "GQ-15", _division)
    report = run_quality_probe(EvalContext(conn=conn), placement="M")
    rows = _rows(report)
    assert rows["GQ-15"]["detail"]["evaluator_error"]["class"] == "psycopg.errors.DivisionByZero"
    errored = {k for k, r in rows.items() if "evaluator_error" in r["detail"]}
    assert errored == {"GQ-15"}
    assert "no vacuous pass" in rows["GQ-24"]["reason"]
