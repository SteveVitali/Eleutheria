# SPDX-License-Identifier: Apache-2.0
"""D-P37.65b-1 — P-mode page sampling for V4 and V13.

After a promote, the P-mode suite re-checks every public origin. V1 and V5
already took a deterministic 200-item sample there; V4 (the stamp/header
crawl, two requests per page) and V13 (the local page and eval-wording scans)
walked every page. Against a national release that is ~1.06 M pages per
origin (measured ~5 req/s live: days), re-proving what the S-mode suite
already proved over the identical bytes. These tests pin the P-mode sample:
bounded, deterministic, recorded in the evidence, and S mode unchanged.
"""

from __future__ import annotations

import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "ops" / "src"))
sys.path.insert(0, str(REPO / "tests" / "ops"))

from test_release_verify import _build_candidate, _ctx  # noqa: E402

from ops import release_verify as rv  # noqa: E402


def test_p_page_sample_is_bounded_deterministic_and_order_free(tmp_path: Path) -> None:
    pages = [tmp_path / f"d{i % 7}" / f"p{i}.html" for i in range(500)]
    a = rv._p_page_sample(iter(pages), 25)
    b = rv._p_page_sample(reversed(pages), 25)
    assert len(a) == 25
    assert a == b, "the sample depends on the paths, never on walk order"
    assert rv._p_page_sample(iter(pages[:3]), 25) == rv._p_page_sample(iter(pages[:3]), 25)
    assert len(rv._p_page_sample(iter(pages[:3]), 25)) == 3


def test_v4_p_mode_crawls_only_the_sample(tmp_path: Path) -> None:
    work_dir, pub, store = _build_candidate(tmp_path, promoted=True)
    total = sum(1 for _ in rv._html_files(*rv._namespace_dirs(work_dir, pub).values()))
    assert total > 3, "the fixture must carry more pages than the sample"

    row = rv.check_v4(_ctx(work_dir, pub, store, mode="P", v4_sample=3))
    assert row["status"] == "pass", row["detail"]
    ev = row["evidence"]
    assert ev["pages_crawled"] == 3 and ev["pages_fetched"] == 3
    assert ev["sample_rule"] == "P-mode: 3 pages by sha256(path) order"


def test_v4_s_mode_still_crawls_every_page(tmp_path: Path) -> None:
    work_dir, pub, store = _build_candidate(tmp_path)
    total = sum(1 for _ in rv._html_files(*rv._namespace_dirs(work_dir, pub).values()))
    row = rv.check_v4(_ctx(work_dir, pub, store, v4_sample=3))
    assert row["evidence"]["pages_crawled"] == total
    assert "sample_rule" not in row["evidence"]


def test_v13_p_mode_scans_only_the_sample(tmp_path: Path) -> None:
    s_dir, s_pub, s_store = _build_candidate(tmp_path / "s")
    full = rv.check_v13(_ctx(s_dir, s_pub, s_store))
    work_dir, pub, store = _build_candidate(tmp_path / "p", promoted=True)
    row = rv.check_v13(_ctx(work_dir, pub, store, mode="P", v4_sample=2))
    assert row["status"] == "pass", row["detail"]
    assert row["evidence"]["sample_rule"] == "P-mode: 2 pages by sha256(path) order"
    assert row["evidence"]["stamped_pages"] <= 2 < full["evidence"]["stamped_pages"]
