# SPDX-License-Identifier: Apache-2.0
"""D-P37.68d-3: the export image carries every repo file the export reads at runtime.

GCE-11 attempt 6 ran the national export for four hours and then failed in
dossier visuals: ``exports.figures.load_lexicon`` reads
``web/src/lib/lexicon.json`` from the repo tree, and ``ops/Dockerfile`` copied
no part of ``web/``. This pins that the image COPYs it.
"""

from __future__ import annotations

import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]

#: Repo-relative files outside the COPY'd workspace packages that the export
#: path loads at runtime.
RUNTIME_REPO_FILES = ("web/src/lib/lexicon.json",)


def _copied_sources() -> list[str]:
    df = (REPO / "ops" / "Dockerfile").read_text(encoding="utf-8")
    out: list[str] = []
    for m in re.finditer(r"^COPY\s+(?!--from)(.+)$", df, re.M):
        parts = m.group(1).split()
        out.extend(p.rstrip("/") for p in parts[:-1])
    return out


def test_runtime_repo_files_are_copied_into_the_image() -> None:
    copied = _copied_sources()
    for rel in RUNTIME_REPO_FILES:
        assert (REPO / rel).is_file(), rel
        assert any(rel == c or rel.startswith(c + "/") for c in copied), (
            f"ops/Dockerfile does not COPY {rel}"
        )


def test_lexicon_path_is_the_one_the_figure_kit_loads() -> None:
    src = (REPO / "exports/src/exports/figures/lexicon.py").read_text(encoding="utf-8")
    assert '"web/src/lib/lexicon.json"' in src
