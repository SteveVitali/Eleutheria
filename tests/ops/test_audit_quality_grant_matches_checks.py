# SPDX-License-Identifier: Apache-2.0
# Copyright (C) 2026 The SIG project. Code is Apache-2.0; data and documentation
# carry per-artifact licences — see LICENSE and docs/2_canonical_design_spec.md §42.
"""ADR-261: the ``audit_quality_read_surface`` grant is EXACTLY the relation
set GQ-15 and GQ-24 read — derived from the evaluators' own SQL, so a check
that starts reading a new relation (or stops reading one) fails here and
needs a new sqitch change + ADR, never a silent permission error on hosted.
No database needed: this reads ``ops/src/ops/quality.py`` and the deploy
script."""

from __future__ import annotations

import inspect
import re
from pathlib import Path

from ops import quality

REPO = Path(__file__).resolve().parents[2]
DEPLOY = REPO / "db" / "deploy" / "audit_quality_read_surface.sql"
REVERT = REPO / "db" / "revert" / "audit_quality_read_surface.sql"
PLAN = REPO / "db" / "sqitch.plan"

#: A relation named after FROM/JOIN in an evaluator's SQL (a subquery's
#: opening parenthesis is not a name, so it never matches).
_REL_RE = re.compile(r"\b(?:FROM|JOIN)\s+([a-z_][a-z0-9_.]*)", re.IGNORECASE)


def _relations(fn) -> set[str]:
    src = inspect.getsource(fn)
    # Only the SQL string literals — Python's own `for x in ...` never says FROM.
    sql = "\n".join(re.findall(r'"""(.*?)"""', src, flags=re.S)[1:])  # [0] is the docstring
    return {m.lower() for m in _REL_RE.findall(sql)}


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


def test_gq15_and_gq24_read_exactly_the_granted_relations() -> None:
    read = _relations(quality.eval_gq15) | _relations(quality.eval_gq24)
    assert read == {"relationship", "camera_site_execution", "camera_site_match"}
    assert _granted(DEPLOY, "GRANT") == read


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
