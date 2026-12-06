# SPDX-License-Identifier: Apache-2.0
# Copyright (C) 2026 The SIG project. Code is Apache-2.0; data and documentation
# carry per-artifact licences — see LICENSE and docs/2_canonical_design_spec.md §42.
"""ADR-259 — the follow-up re-key of handle-bearing ids P34.18 missed (D-P37.65a-32).

Pins the four tool behaviours ADR-259 adds to ``connectors.personal_id_rekey``:
continued numbering after a prior map, known-handle-only name-paren matching,
handle-component removal from target descriptors, and carry-over of alias-table
fields the tool does not derive. Synthetic ids only — never a real handle.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from policy.source_aliases import digest_token

from connectors import personal_id_rekey as rk

REPO_ROOT = Path(__file__).resolve().parents[2]
ALIAS_JSON = REPO_ROOT / "policy/src/policy/data/source_aliases.json"

HANDLE = "zqxhandle"  # synthetic, already withheld in the fixture redaction set


@pytest.fixture
def known_handle(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make the synthetic handle a known redaction digest (as a prior pass would)."""
    fake = SimpleNamespace(redaction={digest_token(HANDLE): "[account withheld]"})
    monkeypatch.setattr("policy.source_aliases.load_source_aliases", lambda *a, **k: fake)


@pytest.fixture
def no_known_handle(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = SimpleNamespace(redaction={})
    monkeypatch.setattr("policy.source_aliases.load_source_aliases", lambda *a, **k: fake)


def test_new_ids_continue_after_prior_family_max() -> None:
    prior = {"camreg_old_a": "camreg_und_001", "camreg_old_b": "camreg_und_029"}
    out = rk._neutral_source_ids(["camreg_old_a", "camreg_new_y", "camreg_new_x"], prior)
    # A prior id keeps its assignment; new ids sort and number after 029.
    assert out == {
        "camreg_old_a": "camreg_und_001",
        "camreg_new_x": "camreg_und_030",
        "camreg_new_y": "camreg_und_031",
    }


def test_without_prior_numbering_is_unchanged() -> None:
    out = rk._neutral_source_ids(["camreg_b", "camreg_a"])
    assert out == {"camreg_a": "camreg_und_001", "camreg_b": "camreg_und_002"}


def test_name_token_known_handle_only(known_handle: None) -> None:
    old = f"camreg_{HANDLE}_gis_cams"
    assert rk._name_token_is_handle(HANDLE, old)
    assert rk._name_token_is_handle(f"{HANDLE}'s", old)
    # A generic word the id merely contains is neither scrubbed nor suppressed.
    assert not rk._name_token_is_handle("gis", old)
    assert not rk._name_token_is_handle("cams", old)
    assert rk._scrub_name_parens(f"County Cameras ({HANDLE} gis)", old) == "County Cameras (gis)"


def test_name_token_first_time_rule_unchanged(no_known_handle: None) -> None:
    old = f"camreg_{HANDLE}_gis_cams"
    # P34.18's original substring rule still applies when no handle is known yet.
    assert rk._name_token_is_handle("gis", old)
    assert rk._name_token_is_handle(HANDLE, old)


def test_target_descriptor_drops_a_later_handle_component(known_handle: None) -> None:
    old_source = f"camreg_{HANDLE}_cams"
    # The target does not lead with the source's handle run, yet carries it.
    new = rk._neutral_target_id(f"metro_{HANDLE}_feed", old_source, "camreg_und_030")
    assert new == "camreg_und_030_metro_feed"
    assert HANDLE not in new
    only = rk._neutral_target_id(f"x{HANDLE}", old_source, "camreg_und_030")
    assert only == "camreg_und_030_cameras"


def test_emit_carries_over_fields_it_does_not_derive(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    table = tmp_path / "source_aliases.json"
    table.write_text(json.dumps({"released_redactions": ["sha256:" + "0" * 64], "kind": "x"}))
    monkeypatch.setattr(rk, "ALIAS_TABLE_OUT", table)
    plan = rk.Plan()
    plan.source_map = {"camreg_old": "camreg_und_001"}
    rk.emit(plan, dry_run=False, map_out=tmp_path / "map.json")
    out = json.loads(table.read_text())
    assert out["released_redactions"] == ["sha256:" + "0" * 64]
    # Derived fields are the tool's own — never the stale committed value.
    assert out["kind"] == "sig/source-alias-records"
    assert (tmp_path / "map.json").stat().st_mode & 0o777 == 0o600


def test_committed_table_is_append_only_over_p34_18() -> None:
    """The committed table keeps every P34.18 row and ADR-256's released list."""
    data = json.loads(ALIAS_JSON.read_text())
    assert len(data["source_aliases"]) == len(data["target_aliases"]) == 40
    assert data["released_redactions"], "ADR-256's released digests were dropped"
    neutral = sorted(data["source_aliases"].values())
    assert [f"camreg_und_{n:03d}" for n in range(30, 38)] == [
        v for v in neutral if v.startswith("camreg_und_03")
    ]
    assert all(k.startswith("sha256:") for k in data["source_aliases"])
