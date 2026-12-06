# SPDX-License-Identifier: Apache-2.0
# Copyright (C) 2026 The SIG project. Code is Apache-2.0; data and documentation
# carry per-artifact licences — see LICENSE and docs/2_canonical_design_spec.md §42.
"""D-P37.65a-25 / ADR-261: the read-only ``sig_audit`` login can evaluate the
release-gate spine checks GQ-15 and GQ-24 — over real PG18+PostGIS with the
whole sqitch plan deployed (the ``audit_quality_read_surface`` change).

Before this change ``sig_audit`` reached only the public read role's §37
surface (plus the NEW-16 tables), and ``public_read_allowlist`` keeps
``relationship`` and ``camera_site_*`` off that role, so both checks raised
``permission denied`` and the uncaught error aborted the whole quality run.
The seeded quality-probe test connects as the superuser, so it never saw it.

Proven here:

* as a **real** ``sig_audit`` login (the hosted shape — role defaults, the
  client-side read-only posture of ``connect_readonly``) the two evaluators,
  the whole placement-R run and the ``sig-ops quality run`` CLI (DSN from
  ``SIG_DB_DSN``, password from the libpq environment — the ADR-262
  workstation shape) complete without a privilege error;
* over a seeded spine, under ``SET LOCAL ROLE sig_audit``, both checks
  measure the seeded rows (never a vacuous zero), while the public read role
  is still refused the same evaluators;
* the grant is exact: ``sig_audit``'s direct table ACL is the NEW-16 pair plus
  these three, SELECT only; the public read role still cannot read them;
  ``sig_audit`` holds no INSERT/UPDATE/DELETE/TRUNCATE on any relation and a
  write to each granted table is refused;
* none of the three tables has RLS (ADR-261's premise for adding no policy);
* the change reverts and redeploys cleanly on its own container.
"""

from __future__ import annotations

import psycopg
import pytest
from conftest import PG_PASSWORD, PG_USER, create_plan_database, pg_container, run_sqitch
from ops.quality import (
    EvalContext,
    connect_readonly,
    eval_gq15,
    eval_gq24,
    run_quality_probe,
)
from ops.quality import main as quality_main
from test_quality_probe import _seed_spine

pytestmark = pytest.mark.usefixtures("sig_database")

AUDIT = "sig_audit"
PUBLIC_ROLE = "sig_read_public"

#: Exactly the relations GQ-15 (relationship) and GQ-24 (camera_site_execution,
#: camera_site_match) read — the ADR-261 grant. tests/ops/
#: test_audit_quality_grant_matches_checks.py ties this set to the SQL text.
QUALITY_TABLES = ("relationship", "camera_site_execution", "camera_site_match")
#: audit_login's NEW-16 grants (P34.43) — the only other direct table grants.
NEW16_TABLES = ("ingest_run_capture", "entity_identity_key")

REFUSAL_ERRORS = (
    psycopg.errors.InsufficientPrivilege,
    psycopg.errors.ReadOnlySqlTransaction,
)
TEST_PW = "test-only-pw-not-a-secret"


def _set_audit_password(sig_database: dict) -> None:
    """The password must COMMIT (the ``conn`` fixture rolls back); the value
    never leaves this test module."""
    with psycopg.connect(
        host=sig_database["host"],
        port=sig_database["port"],
        user=sig_database["user"],
        password=sig_database["password"],
        dbname=sig_database["dbname"],
        autocommit=True,
    ) as admin:
        admin.execute(f"ALTER ROLE {AUDIT} PASSWORD '{TEST_PW}'")


def _audit_conninfo(sig_database: dict) -> str:
    """A password-free conninfo — libpq takes the password from PGPASSWORD."""
    return (
        f"host={sig_database['host']} port={sig_database['port']} "
        f"dbname={sig_database['dbname']} user={AUDIT}"
    )


@pytest.fixture
def audit_conn(sig_database, monkeypatch):
    """A real ``sig_audit`` login opened exactly as the quality run opens it."""
    _set_audit_password(sig_database)
    monkeypatch.setenv("PGPASSWORD", TEST_PW)
    connection = connect_readonly(_audit_conninfo(sig_database))
    try:
        yield connection
    finally:
        connection.close()


# --------------------------------------------------------------------------- #
# The grant itself                                                             #
# --------------------------------------------------------------------------- #


def test_sig_audit_selects_exactly_the_quality_tables(conn) -> None:
    for table in QUALITY_TABLES:
        assert conn.execute(
            "SELECT has_table_privilege(%s, %s, 'SELECT')", (AUDIT, table)
        ).fetchone()[0], f"sig_audit must SELECT {table} (ADR-261)"
    # sig_audit's DIRECT table ACL entries: the NEW-16 pair + the three, all
    # SELECT-only. Anything else is a widening without an ADR.
    rows = conn.execute(
        """
        SELECT c.relname, a.privilege_type
          FROM pg_class c
          JOIN pg_namespace n ON n.oid = c.relnamespace,
               LATERAL aclexplode(c.relacl) a
         WHERE a.grantee = %s::regrole
        """,
        (AUDIT,),
    ).fetchall()
    assert {r[0] for r in rows} == set(QUALITY_TABLES) | set(NEW16_TABLES)
    assert {r[1] for r in rows} == {"SELECT"}
    # No column-level grant either (attacl), on any relation.
    cols = conn.execute(
        """
        SELECT count(*) FROM pg_attribute att, LATERAL aclexplode(att.attacl) a
         WHERE att.attacl IS NOT NULL AND a.grantee = %s::regrole
        """,
        (AUDIT,),
    ).fetchone()[0]
    assert cols == 0


def test_public_read_role_is_unchanged(conn) -> None:
    for table in QUALITY_TABLES:
        assert not conn.execute(
            "SELECT has_table_privilege(%s, %s, 'SELECT')", (PUBLIC_ROLE, table)
        ).fetchone()[0], f"{table} must stay off the public read surface"


@pytest.mark.parametrize("table", QUALITY_TABLES)
def test_public_read_role_select_is_refused(conn, table: str) -> None:
    conn.execute(f"SET LOCAL ROLE {PUBLIC_ROLE}")
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        conn.execute(f"SELECT 1 FROM {table} LIMIT 1")


def test_sig_audit_holds_no_write_on_any_relation(conn) -> None:
    rows = conn.execute(
        """
        SELECT n.nspname || '.' || c.relname
          FROM pg_class c
          JOIN pg_namespace n ON n.oid = c.relnamespace
         WHERE c.relkind IN ('r', 'p', 'v', 'm', 'f')
           AND n.nspname NOT IN ('pg_catalog', 'information_schema')
           AND n.nspname NOT LIKE 'pg\\_toast%%'
           AND (   has_table_privilege(%s, c.oid, 'INSERT, UPDATE, DELETE, TRUNCATE')
                OR has_any_column_privilege(%s, c.oid, 'INSERT, UPDATE'))
        """,
        (AUDIT, AUDIT),
    ).fetchall()
    assert rows == [], f"sig_audit holds a write on {[r[0] for r in rows]}"


@pytest.mark.parametrize(
    "sql",
    (
        "INSERT INTO relationship DEFAULT VALUES",
        "UPDATE relationship SET edge_type = edge_type WHERE false",
        "DELETE FROM relationship WHERE false",
        "INSERT INTO camera_site_execution DEFAULT VALUES",
        "UPDATE camera_site_execution SET summary = summary WHERE false",
        "DELETE FROM camera_site_execution WHERE false",
        "INSERT INTO camera_site_match DEFAULT VALUES",
        "UPDATE camera_site_match SET tier_label = tier_label WHERE false",
        "DELETE FROM camera_site_match WHERE false",
        "TRUNCATE relationship",
    ),
)
def test_sig_audit_write_is_refused_by_privilege(conn, sql: str) -> None:
    """Under SET ROLE on a read-WRITE superuser session, so the refusal is the
    privilege wall itself, not the read-only session default."""
    conn.execute(f"SET LOCAL ROLE {AUDIT}")
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        conn.execute(sql)


@pytest.mark.parametrize(
    "sql",
    (
        "INSERT INTO relationship DEFAULT VALUES",
        "DELETE FROM camera_site_match WHERE false",
        "UPDATE camera_site_execution SET summary = summary WHERE false",
    ),
)
def test_sig_audit_write_is_refused_on_a_real_login(audit_conn, sql: str) -> None:
    with pytest.raises(REFUSAL_ERRORS):
        audit_conn.execute(sql)


def test_quality_tables_carry_no_rls(conn) -> None:
    """ADR-261 adds no policy because none of the three has RLS. If one gains
    it, a FORCE RLS without a sig_audit policy would turn GQ-15/GQ-24 into a
    silent zero — the ADR's revisit trigger, made loud here."""
    rows = conn.execute(
        "SELECT relname, relrowsecurity, relforcerowsecurity FROM pg_class "
        "WHERE relname = ANY(%s) AND relkind IN ('r', 'p')",
        (list(QUALITY_TABLES),),
    ).fetchall()
    assert {r[0] for r in rows} == set(QUALITY_TABLES)
    assert all(not r[1] and not r[2] for r in rows), rows


def test_db_login_verify_reads_the_quality_tables_back(sig_database) -> None:
    """``sig-ops db-login --role sig_audit verify`` (the hosted read-back leg)
    asserts the three grants once the change is deployed — and its refused-write
    probes now cover the granted tables too."""
    from ops.db_logins import SIG_AUDIT, verify_role

    with psycopg.connect(
        host=sig_database["host"],
        port=sig_database["port"],
        user=sig_database["user"],
        password=sig_database["password"],
        dbname=sig_database["dbname"],
        autocommit=True,
    ) as admin:
        report = verify_role(admin, SIG_AUDIT)
    quality = report["checks"]["quality_read_tables"]
    assert quality["verdict"] == "pass", quality
    assert set(quality["tables"]) == set(QUALITY_TABLES)
    assert report["checks"]["write_refusals"]["verdict"] == "pass"
    assert report["overall"] == "pass", report


# --------------------------------------------------------------------------- #
# The checks evaluate as sig_audit                                             #
# --------------------------------------------------------------------------- #


def test_gq15_gq24_evaluate_on_a_real_sig_audit_login(audit_conn) -> None:
    """The hosted shape: a real login, role defaults + connect_readonly. No
    privilege error; each returns its own measurement."""
    m15 = eval_gq15(EvalContext(conn=audit_conn))
    m24 = eval_gq24(EvalContext(conn=audit_conn))
    assert m15.check_id == "GQ-15"
    assert m24.check_id == "GQ-24"
    assert audit_conn.execute("SHOW transaction_read_only").fetchone()[0] == "on"


def test_placement_r_run_completes_as_sig_audit(audit_conn) -> None:
    """The whole release-gate spine half (GQ-15, GQ-18, GQ-24) runs to a
    report — before ADR-261 the first permission error aborted it."""
    report = run_quality_probe(EvalContext(conn=audit_conn), placement="R", target="test")
    rows = {c["id"]: c for c in report["checks"]}
    for cid in ("GQ-15", "GQ-18", "GQ-24"):
        assert cid in rows
        assert rows[cid].get("reason") != "no spine connection"


def test_seeded_checks_measure_as_sig_audit_and_fail_as_public(conn) -> None:
    """Seed (superuser) then measure in the same transaction under
    SET LOCAL ROLE: sig_audit measures the seeded rows (non-vacuous); the
    public read role is still refused — the gap this change closes."""
    cur = conn.cursor()
    _seed_spine(cur)
    conn.execute("SAVEPOINT seeded")

    conn.execute(f"SET LOCAL ROLE {AUDIT}")
    m15 = eval_gq15(EvalContext(conn=conn))
    m24 = eval_gq24(EvalContext(conn=conn))
    assert m15.evaluated == 2 and m15.measured == 3  # 2 undated + 1 duplicate
    assert m24.evaluated == 1 and m24.measured == 1  # the latest run's 3g auto-write
    assert m24.detail["latest_run_key"] == "rk"

    conn.execute("ROLLBACK TO SAVEPOINT seeded")
    conn.execute(f"SET LOCAL ROLE {PUBLIC_ROLE}")
    for evaluator in (eval_gq15, eval_gq24):
        conn.execute("SAVEPOINT probe")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            evaluator(EvalContext(conn=conn))
        conn.execute("ROLLBACK TO SAVEPOINT probe")


def test_cli_run_takes_the_dsn_and_password_from_the_environment(
    sig_database, monkeypatch, tmp_path, capsys
) -> None:
    """ADR-262's workstation shape: ``SIG_DB_DSN`` names a password-free
    conninfo, libpq reads the password from the process environment, and
    ``sig-ops quality run --placement R`` writes its two records. The run
    reaches a verdict (3 partial / 4 fail on this unseeded spine) instead of
    aborting, and the password appears in no record or output."""
    _set_audit_password(sig_database)
    monkeypatch.setenv("SIG_DB_DSN", _audit_conninfo(sig_database))
    monkeypatch.setenv("PGPASSWORD", TEST_PW)
    out = tmp_path / "quality-r"
    rc = quality_main(["run", "--placement", "R", "--target", "test-spine", "--out", str(out)])
    assert rc in (0, 3, 4)
    report = (out / "quality-report.json").read_text()
    probe = (out / "probe-run.json").read_text()
    captured = capsys.readouterr()
    for text in (report, probe, captured.out, captured.err):
        assert TEST_PW not in text
    assert "no spine connection" not in report


# --------------------------------------------------------------------------- #
# Reversibility                                                                #
# --------------------------------------------------------------------------- #

REVERT_DB = "sig_audit_quality_revert"


def _has_select(dsn: dict, role: str, table: str) -> bool:
    with psycopg.connect(**dsn) as c:
        return bool(
            c.execute("SELECT has_table_privilege(%s, %s, 'SELECT')", (role, table)).fetchone()[0]
        )


def test_change_reverts_and_redeploys_cleanly() -> None:
    """Deploy the plan → revert only this change → the three grants are gone
    while audit_login's posture stays → redeploy with --verify → back. Its own
    container and database: the shared session spine is never reverted."""
    with pg_container() as (network, host, port):
        create_plan_database(host, port, REVERT_DB)
        run_sqitch(network, "deploy", "--verify", dbname=REVERT_DB)
        dsn = {
            "host": host,
            "port": port,
            "user": PG_USER,
            "password": PG_PASSWORD,
            "dbname": REVERT_DB,
        }
        for table in QUALITY_TABLES:
            assert _has_select(dsn, AUDIT, table)

        run_sqitch(network, "revert", "-y", "--to", "@HEAD^", dbname=REVERT_DB)
        for table in QUALITY_TABLES:
            assert not _has_select(dsn, AUDIT, table), f"revert left SELECT on {table}"
        for table in NEW16_TABLES:
            assert _has_select(dsn, AUDIT, table), "revert must not touch audit_login"
        with psycopg.connect(**dsn) as c:
            assert c.execute(
                "SELECT pg_has_role(%s, %s, 'USAGE')", (AUDIT, PUBLIC_ROLE)
            ).fetchone()[0]

        run_sqitch(network, "deploy", "--verify", dbname=REVERT_DB)
        for table in QUALITY_TABLES:
            assert _has_select(dsn, AUDIT, table)
