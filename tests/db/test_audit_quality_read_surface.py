# SPDX-License-Identifier: Apache-2.0
# Copyright (C) 2026 The SIG project. Code is Apache-2.0; data and documentation
# carry per-artifact licences — see LICENSE and docs/2_canonical_design_spec.md §42.
"""D-P37.65a-25 / ADR-261: the read-only ``sig_audit`` login can evaluate
every quality check it runs — the placement-M spine checks (the nightly probe
and the baseline leg) and the placement-R release-gate checks — over real
PG18+PostGIS with the whole sqitch plan deployed (the
``audit_quality_read_surface`` change).

Before this change ``sig_audit`` reached only the public read role's §37
surface (plus the NEW-16 tables), and ``public_read_allowlist`` keeps
``ingest_run``, ``resolution``, ``relationship`` and ``camera_site_*`` off
that role, so GQ-05, GQ-13, GQ-15 and GQ-24 raised ``permission denied`` and
the uncaught error aborted ``quality run`` (the nightly probe records a failed
run instead). The seeded quality-probe test connects as the superuser, so it
never saw it.

Proven here:

* as a **real** ``sig_audit`` login (the hosted shape — role defaults, the
  client-side read-only posture of ``connect_readonly``) the whole M and R
  runs, the ``sig-ops quality run`` CLI and the ``quality nightly`` verb (DSN
  from the environment, password from libpq's ``PGPASSWORD`` — the ADR-262
  shape) complete without a privilege error;
* over a seeded spine, under ``SET LOCAL ROLE sig_audit``, every M and R spine
  check measures exactly what the superuser measures (the seed is tier 0, so
  the claim RLS ceiling hides nothing), while the public read role is still
  refused GQ-05, GQ-13, GQ-15 and GQ-24;
* the grant is exact: ``sig_audit``'s direct table ACL is the NEW-16 pair plus
  these five, SELECT only; the public read role still cannot read them;
  ``sig_audit`` holds no INSERT/UPDATE/DELETE/TRUNCATE on any relation and a
  write to each granted table is refused;
* none of the five tables has RLS (ADR-261's premise for adding no policy),
  and the public-surface reads are tier-0-bounded for ``sig_audit``;
* the change reverts and redeploys cleanly on its own container.
"""

from __future__ import annotations

import psycopg
import pytest
from conftest import PG_PASSWORD, PG_USER, create_plan_database, pg_container, run_sqitch
from ops.quality import (
    SPINE_EVALUATORS,
    EvalContext,
    connect_readonly,
    eval_gq05,
    eval_gq13,
    eval_gq15,
    eval_gq24,
    run_quality_probe,
)
from ops.quality import main as quality_main
from test_quality_probe import _seed_spine

pytestmark = pytest.mark.usefixtures("sig_database")

AUDIT = "sig_audit"
PUBLIC_ROLE = "sig_read_public"

#: The ADR-261 grant: the relations the M/R checks read that the public read
#: role does not cover — ingest_run (GQ-05), resolution (GQ-13), relationship
#: (GQ-15), camera_site_execution + camera_site_match (GQ-24). tests/ops/
#: test_audit_quality_grant_matches_checks.py ties this set to the SQL text.
QUALITY_TABLES = (
    "ingest_run",
    "resolution",
    "relationship",
    "camera_site_execution",
    "camera_site_match",
)
#: The checks the grant unblocks (each reads one of QUALITY_TABLES).
UNBLOCKED = ("GQ-05", "GQ-13", "GQ-15", "GQ-24")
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
    # sig_audit's DIRECT table ACL entries: the NEW-16 pair + the five, all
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
        "INSERT INTO ingest_run DEFAULT VALUES",
        "UPDATE ingest_run SET run_id = run_id WHERE false",
        "DELETE FROM ingest_run WHERE false",
        "INSERT INTO resolution DEFAULT VALUES",
        "UPDATE resolution SET resolution_id = resolution_id WHERE false",
        "DELETE FROM resolution WHERE false",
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
        "INSERT INTO resolution DEFAULT VALUES",
        "DELETE FROM ingest_run WHERE false",
    ),
)
def test_sig_audit_write_is_refused_on_a_real_login(audit_conn, sql: str) -> None:
    with pytest.raises(REFUSAL_ERRORS):
        audit_conn.execute(sql)


def test_quality_tables_carry_no_rls(conn) -> None:
    """ADR-261 adds no policy because none of the five has RLS. If one gains
    it, a FORCE RLS without a sig_audit policy would turn GQ-05/13/15/24 into
    a silent zero — the ADR's revisit trigger, made loud here."""
    rows = conn.execute(
        "SELECT relname, relrowsecurity, relforcerowsecurity FROM pg_class "
        "WHERE relname = ANY(%s) AND relkind IN ('r', 'p')",
        (list(QUALITY_TABLES),),
    ).fetchall()
    assert {r[0] for r in rows} == set(QUALITY_TABLES)
    assert all(not r[1] and not r[2] for r in rows), rows


def test_public_surface_reads_are_tier0_bounded_for_sig_audit(conn) -> None:
    """The reads left to sig_read_public (claim, evidence_capture,
    evidence_artifact carry the tier RLS; claim_evidence and entity have
    none) are bounded at tier 0 for sig_audit — the intended public-tier
    measurement ADR-261 records, never a silent widening."""
    rls = dict(
        conn.execute(
            "SELECT relname, relrowsecurity FROM pg_class WHERE relname = ANY(%s) "
            "AND relkind = 'r'",
            (["claim", "claim_evidence", "evidence_capture", "evidence_artifact", "entity"],),
        ).fetchall()
    )
    assert rls == {
        "claim": True,
        "evidence_capture": True,
        "evidence_artifact": True,
        "claim_evidence": False,
        "entity": False,
    }
    conn.execute(f"SET LOCAL ROLE {AUDIT}")
    assert conn.execute("SELECT sig_visible_max_tier()").fetchone()[0] == 0


def test_db_login_verify_reads_the_quality_tables_back(sig_database) -> None:
    """``sig-ops db-login --role sig_audit verify`` (the hosted read-back leg)
    asserts the five grants once the change is deployed — and its refused-write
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


def test_unblocked_checks_evaluate_on_a_real_sig_audit_login(audit_conn) -> None:
    """The hosted shape: a real login, role defaults + connect_readonly. No
    privilege error; each returns its own measurement."""
    for cid, ev in (
        ("GQ-05", eval_gq05),
        ("GQ-13", eval_gq13),
        ("GQ-15", eval_gq15),
        ("GQ-24", eval_gq24),
    ):
        assert ev(EvalContext(conn=audit_conn)).check_id == cid
    assert audit_conn.execute("SHOW transaction_read_only").fetchone()[0] == "on"


def test_placement_m_run_completes_as_sig_audit(audit_conn) -> None:
    """The nightly probe's whole spine half (GQ-03/05/07/11/13/15/18/21/24)
    runs to a report on a real sig_audit login — before the 20:07Z fix GQ-05
    and GQ-13 raised permission denied."""
    report = run_quality_probe(EvalContext(conn=audit_conn), placement="M", target="test")
    rows = {c["id"]: c for c in report["checks"]}
    for cid in ("GQ-03", "GQ-05", "GQ-07", "GQ-11", "GQ-13", "GQ-15", "GQ-18", "GQ-21", "GQ-24"):
        assert cid in rows
        assert rows[cid].get("reason") != "no spine connection"


def test_placement_r_run_completes_as_sig_audit(audit_conn) -> None:
    """The whole release-gate spine half (GQ-15, GQ-18, GQ-24) runs to a
    report — before ADR-261 the first permission error aborted it."""
    report = run_quality_probe(EvalContext(conn=audit_conn), placement="R", target="test")
    rows = {c["id"]: c for c in report["checks"]}
    for cid in ("GQ-15", "GQ-18", "GQ-24"):
        assert cid in rows
        assert rows[cid].get("reason") != "no spine connection"


def _measures(conn, placement: str) -> dict[str, tuple]:
    report = run_quality_probe(EvalContext(conn=conn), placement=placement, target="seeded")
    return {
        c["id"]: (c.get("offered"), c.get("evaluated"), c.get("measured"))
        for c in report["checks"]
        if c["id"] in SPINE_EVALUATORS
    }


def test_seeded_checks_measure_as_sig_audit_and_fail_as_public(conn) -> None:
    """Seed (superuser) then measure in the same transaction: every M and R
    spine check measures under SET LOCAL ROLE sig_audit exactly what the
    superuser measures (the seed is tier 0); the unblocked checks measure the
    seeded rows (non-vacuous); the public read role is still refused them —
    the gap this change closes."""
    cur = conn.cursor()
    _seed_spine(cur)
    conn.execute("SAVEPOINT seeded")
    as_owner = {p: _measures(conn, p) for p in ("M", "R")}

    conn.execute(f"SET LOCAL ROLE {AUDIT}")
    as_audit = {p: _measures(conn, p) for p in ("M", "R")}
    assert as_audit == as_owner
    assert set(as_audit["M"]) >= {"GQ-03", "GQ-05", "GQ-07", "GQ-11", "GQ-13", "GQ-21"}
    m = as_audit["M"]
    assert m["GQ-05"][1] == 1 and m["GQ-05"][2] == 1.0  # the one comparable subject moved
    assert m["GQ-13"][1] == 1 and m["GQ-13"][2] == 1  # one uncontested disagreement
    assert m["GQ-15"][1] == 2 and m["GQ-15"][2] == 3  # 2 undated + 1 duplicate
    assert m["GQ-24"][1] == 1 and m["GQ-24"][2] == 1  # the latest run's 3g auto-write

    conn.execute("ROLLBACK TO SAVEPOINT seeded")
    conn.execute(f"SET LOCAL ROLE {PUBLIC_ROLE}")
    for evaluator in (eval_gq05, eval_gq13, eval_gq15, eval_gq24):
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


def test_nightly_verb_runs_as_sig_audit(sig_database, monkeypatch, tmp_path, capsys) -> None:
    """The placement-M path that connects as sig_audit on hosted:
    ``quality nightly`` (outside the batch window; ``SIG_QUALITY_DSN`` wins in
    ``nightly_dsn``). A run that raised would write no report — it would
    record ``run failed`` instead."""
    _set_audit_password(sig_database)
    monkeypatch.delenv("SIG_DB_DSN", raising=False)
    monkeypatch.setenv("SIG_QUALITY_DSN", _audit_conninfo(sig_database))
    monkeypatch.setenv("PGPASSWORD", TEST_PW)
    out = tmp_path / "quality-m"
    rc = quality_main(["nightly", "--now", "2026-11-20T12:00:00Z", "--no-alert", "--out", str(out)])
    captured = capsys.readouterr()
    assert "run failed" not in captured.err, captured.err
    assert rc in (0, 3, 4)
    report = (out / "quality-report.json").read_text()
    assert "permission denied" not in report
    for text in (report, captured.out, captured.err):
        assert TEST_PW not in text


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
    """Deploy the plan → revert only this change → the five grants are gone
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
