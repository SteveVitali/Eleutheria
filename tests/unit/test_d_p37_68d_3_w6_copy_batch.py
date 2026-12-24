# SPDX-License-Identifier: Apache-2.0
# Copyright (C) 2026 The SIG project. Code is Apache-2.0; data and documentation
# carry per-artifact licences — see LICENSE and docs/2_canonical_design_spec.md §42.
"""D-P37.68d-3 (W6, operator decision "Tree + paginate", 2026-12-23): the two
re-drafted ``/dossier/`` sentences are (a) batch-29 rows whose hashes verify,
(b) ``pending`` — agent-drafted copy is never self-confirmed — and (c) bound
by ``data-copy`` on the index page, with DI-07 (superseded) bound nowhere.
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BATCH = ROOT / "docs/build/reports/copy-batches/batch-29.md"
PAGE = ROOT / "web/src/pages/dossier/index.astro"
NEW_IDS = {"DI-08", "DI-09"}


def _rows() -> dict[str, tuple[str, str, str, str]]:
    out: dict[str, tuple[str, str, str, str]] = {}
    for line in BATCH.read_text(encoding="utf-8").splitlines():
        m = re.match(r"^\| ([A-Z0-9]+-\d+) \| (.+?) \| (.+?) \| ([0-9a-f]{64}) \| (\w+) \|$", line)
        if m:
            rid, page, text, sha, status = m.groups()
            out[rid] = (page, text, sha, status)
    return out


def _norm(text: str) -> str:
    text = re.sub(r'\{"\s*"\}', " ", text)
    return " ".join(text.split())


def test_batch_rows_exist_hash_and_confirmed_only_with_a_log_row() -> None:
    """A row is ``pending`` until the operator's verbatim confirmation is
    logged; ``confirmed`` is valid only with its confirmation-log row
    (2026-12-24: DI-08 + DI-09, "Confirm both verbatim (Recommended)")."""
    rows = _rows()
    assert set(rows) == NEW_IDS, f"batch-29 rows {sorted(rows)} != {sorted(NEW_IDS)}"
    log = BATCH.read_text(encoding="utf-8").split("## Confirmation log", 1)[1]
    for rid, (page, text, sha, status) in rows.items():
        assert page == "/dossier/", f"{rid}: page {page!r}"
        assert hashlib.sha256(text.encode("utf-8")).hexdigest() == sha, f"{rid}: sha256 drifted"
        assert status in ("pending", "confirmed"), f"{rid}: {status!r}"
        if status == "confirmed":
            assert re.search(rf"^\| {rid} \| confirmed \| 20\d\d-", log, re.M), (
                f"{rid}: confirmed without a confirmation-log row"
            )


def test_rows_are_bound_on_the_index_page() -> None:
    src = PAGE.read_text(encoding="utf-8")
    rows = _rows()
    for rid in NEW_IDS:
        m = re.search(rf'data-copy="([^"]*\b{rid}\b[^"]*)">(.*?)</p>', src, re.S)
        assert m, f"{rid} is not data-copy bound on /dossier/"
        assert rows[rid][1] in _norm(re.sub(r"<[^>]+>", "", m.group(2))), (
            f"{rid}: the bound element does not carry the batch text verbatim"
        )


def test_superseded_di07_is_bound_nowhere() -> None:
    src = PAGE.read_text(encoding="utf-8")
    assert not re.search(r'data-copy="[^"]*\bDI-07\b', src), "DI-07 is superseded by DI-08"
    # The retired untracked US group note is gone too.
    assert "nest\n        under their state" not in src and "nest under their state" not in src
