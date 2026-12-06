# SPDX-License-Identifier: Apache-2.0
# Copyright (C) 2026 The SIG project. Code is Apache-2.0; data and documentation
# carry per-artifact licences — see LICENSE and docs/2_canonical_design_spec.md §42.
"""ADR-261: the ``audit_quality_read_surface`` grant is EXACTLY the relation
set the quality checks ``sig_audit`` runs read, minus the public read role's
§37 surface (read through ``sig_read_public`` on purpose — the tier-0 RLS
ceiling binds there).

``sig_audit`` runs every implemented spine evaluator in placement **M** (the
nightly probe ``quality nightly`` and the baseline leg, both through
``nightly_dsn``) and placement **R** (the release gate — ``quality run
--placement R``, ADR-262; the baseline leg also runs R). The set is derived
from the evaluators' own SQL string literals (``ast``: every ``FROM``/``JOIN``
relation, CTE names removed, the ``_claim_block`` f-string hole resolved to
``claim``), so a check that starts reading a new relation fails here — never
a silent permission error on hosted. No database needed."""

from __future__ import annotations

import ast
import inspect
import re
import textwrap
from pathlib import Path

from exports.quality import load_registry

from ops import quality

REPO = Path(__file__).resolve().parents[2]
DEPLOY = REPO / "db" / "deploy" / "audit_quality_read_surface.sql"
REVERT = REPO / "db" / "revert" / "audit_quality_read_surface.sql"
PLAN = REPO / "db" / "sqitch.plan"
ALLOWLIST = REPO / "db" / "deploy" / "public_read_allowlist.sql"

#: The placements whose spine checks connect as ``sig_audit``.
AUDIT_PLACEMENTS = ("M", "R")

#: Read through ``sig_read_public`` ON PURPOSE (tier-0 RLS on claim /
#: evidence_*): never re-granted to sig_audit.
PUBLIC_SURFACE_READS = frozenset(
    {"claim", "claim_evidence", "evidence_capture", "evidence_artifact", "entity"}
)

#: The ADR-261 grant, with per-check provenance.
EXPECTED_GRANT = {
    "ingest_run": {"GQ-05"},
    "resolution": {"GQ-13"},
    "relationship": {"GQ-15"},
    "camera_site_execution": {"GQ-24"},
    "camera_site_match": {"GQ-24"},
}

_REL_RE = re.compile(r"\b(?:FROM|JOIN)\s+([a-z_][a-z0-9_.]*)", re.IGNORECASE)
_CTE_RE = re.compile(r"(?:\bWITH|,)\s*([a-z_][a-z0-9_]*)\s+AS\s*\(", re.IGNORECASE)
_HOLE = "__claim_block__"


def _sql_text(fn) -> str:
    """Every string literal in ``fn`` except its docstring; an f-string hole
    calling ``_claim_block`` becomes the relation it renders (``claim``)."""
    tree = ast.parse(textwrap.dedent(inspect.getsource(fn)))
    func = tree.body[0]
    assert isinstance(func, ast.FunctionDef)
    doc = ast.get_docstring(func, clean=False)
    parts: list[str] = []
    # An f-string's literal pieces are also Constant nodes in the walk — read
    # them once, in place, through their JoinedStr.
    inner = {id(v) for n in ast.walk(func) if isinstance(n, ast.JoinedStr) for v in n.values}
    for node in ast.walk(func):
        if id(node) in inner:
            continue
        if isinstance(node, ast.JoinedStr):
            joined: list[str] = []
            for v in node.values:
                if isinstance(v, ast.Constant) and isinstance(v.value, str):
                    joined.append(v.value)
                elif isinstance(v, ast.FormattedValue):
                    call = v.value
                    name = (
                        call.func.id
                        if isinstance(call, ast.Call) and isinstance(call.func, ast.Name)
                        else ""
                    )
                    assert name == "_claim_block", f"{fn.__name__}: unknown SQL hole {name!r}"
                    joined.append(_HOLE)
            parts.append("".join(joined))
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            if node.value != doc:
                parts.append(node.value)
    return "\n".join(parts).replace(_HOLE, "claim")


def relations_read(fn) -> set[str]:
    sql = _sql_text(fn)
    ctes = {m.lower() for m in _CTE_RE.findall(sql)}
    return {m.lower() for m in _REL_RE.findall(sql)} - ctes


def audit_checks() -> dict[str, object]:
    """check_id → evaluator for every spine check sig_audit actually runs."""
    out: dict[str, object] = {}
    for check in load_registry().checks:
        if check.check_id in quality.SEAM_DEFERRALS:
            continue
        for placement in AUDIT_PLACEMENTS:
            ev = quality.select_evaluators(check, placement)
            if ev is not None and check.check_id in quality.SPINE_EVALUATORS:
                out[check.check_id] = ev
    return out


def _provenance() -> dict[str, set[str]]:
    prov: dict[str, set[str]] = {}
    for cid, ev in audit_checks().items():
        for rel in relations_read(ev):
            prov.setdefault(rel, set()).add(cid)
    return prov


def _granted(path: Path, verb: str) -> set[str]:
    stmts = [
        ln
        for ln in path.read_text(encoding="utf-8").splitlines()
        if ln.strip() and not ln.lstrip().startswith("--")
    ]
    body = " ".join(stmts)
    m = re.search(rf"{verb}\s+SELECT\s+ON\s+(.*?)\s+(?:TO|FROM)\s+(\w+)\s*;", body, re.I)
    assert m, f"no {verb} SELECT statement in {path.name}"
    assert m.group(2) == "sig_audit", f"{path.name} must name sig_audit only, got {m.group(2)}"
    return {t.strip().lower() for t in m.group(1).split(",")}


def test_the_audited_checks_are_the_m_and_r_spine_evaluators() -> None:
    assert set(audit_checks()) == {
        "GQ-03",
        "GQ-05",
        "GQ-07",
        "GQ-11",
        "GQ-13",
        "GQ-15",
        "GQ-18",
        "GQ-21",
        "GQ-24",
    }


def test_every_relation_read_is_granted_or_on_the_public_surface() -> None:
    prov = _provenance()
    granted = _granted(DEPLOY, "GRANT")
    assert set(prov) == PUBLIC_SURFACE_READS | granted, (
        f"read {sorted(prov)} vs public {sorted(PUBLIC_SURFACE_READS)} + granted {sorted(granted)}"
    )
    assert granted.isdisjoint(PUBLIC_SURFACE_READS)
    assert {rel: prov[rel] for rel in granted} == EXPECTED_GRANT


def test_the_public_surface_reads_really_are_on_the_allowlist() -> None:
    """The five reads left to sig_read_public are on public_read_allowlist's
    re-grant; the five granted relations are not."""
    text = ALLOWLIST.read_text(encoding="utf-8")
    m = re.search(r"GRANT SELECT ON\s+(.*?)\s+TO sig_read_public;", text, re.S)
    assert m
    allow = {t.strip() for t in m.group(1).replace("\n", " ").split(",")}
    assert PUBLIC_SURFACE_READS <= allow
    assert allow.isdisjoint(EXPECTED_GRANT)


def test_the_derivation_sees_ctes_holes_and_single_line_sql() -> None:
    # GQ-03: the sampled-claim f-string hole + CTEs (cur, dup) never leak in.
    assert relations_read(quality.eval_gq03) == {
        "claim",
        "claim_evidence",
        "evidence_capture",
        "evidence_artifact",
    }
    # GQ-05's run-order query is a single-quoted one-liner.
    assert "ingest_run" in relations_read(quality.eval_gq05)
    assert relations_read(quality.eval_gq13) == {"resolution", "claim"}


def test_revert_takes_back_exactly_the_grant() -> None:
    assert _granted(REVERT, "REVOKE") == _granted(DEPLOY, "GRANT")


def test_deploy_grants_no_write_and_nothing_to_the_public_role() -> None:
    text = DEPLOY.read_text(encoding="utf-8")
    code = "\n".join(ln for ln in text.splitlines() if not ln.lstrip().startswith("--"))
    assert re.search(r"\b(INSERT|UPDATE|DELETE|TRUNCATE|ALL)\b", code, re.I) is None
    assert "sig_read_public" not in code
    assert code.count("GRANT") == 1


def test_change_is_appended_to_the_plan_after_audit_login() -> None:
    names = [ln.split()[0] for ln in PLAN.read_text(encoding="utf-8").splitlines() if ln.strip()]
    names = [n for n in names if not n.startswith(("%", "@", "#"))]
    assert "audit_quality_read_surface" in names
    assert names.index("audit_login") < names.index("audit_quality_read_surface")
