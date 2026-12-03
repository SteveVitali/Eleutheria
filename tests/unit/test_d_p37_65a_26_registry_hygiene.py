# SPDX-License-Identifier: Apache-2.0
# Copyright (C) 2026 The SIG project. Code is Apache-2.0; data and documentation
# carry per-artifact licences — see LICENSE and docs/2_canonical_design_spec.md §42.
"""D-P37.65a-26 / ADR-256 — retired handles never reach published registry text.

Covers: the append-only ``released_redactions`` section (ADR-256), the
``public_registry_rows`` projection every exports registry reader now loads
through, the ``RetiredTextScanner`` release-verify V12 uses (it must flag
exactly what ``resolve_text`` would rewrite), and the committed registry's
projected rows scanning clean. Tests never embed a real handle: fixtures use
synthetic tokens, and the committed-data tests read digests or counts only.
"""

from __future__ import annotations

import json
import random
from pathlib import Path

import pytest
from policy.source_aliases import (
    RetiredTextScanner,
    SourceAliases,
    digest_token,
    public_registry_rows,
)

from policy import source_aliases as sa

REPO_ROOT = Path(__file__).resolve().parents[2]
ALIAS_JSON = REPO_ROOT / "policy/src/policy/data/source_aliases.json"

# Synthetic retired tokens — never a real handle.
OLD_ID = "camreg_testhandle"
OWNER = "owner_testacct"
OWNER_HOST = "portal.example.gov"
PHRASE = "Chief Testperson"


def _aliases() -> SourceAliases:
    return SourceAliases(
        source={digest_token(OLD_ID): "camreg_und_999"},
        target={},
        token={digest_token(OLD_ID): "camreg_und_999"},
        phrase={digest_token(PHRASE): "the chief"},
        redaction={
            digest_token(OWNER): "[account withheld]",
            digest_token(OWNER_HOST): "[account withheld]",
        },
        suppressed_value_digests=frozenset({digest_token(OWNER)}),
        restricted_map_digest=None,
    )


def _doc(**extra: object) -> dict[str, object]:
    return {
        "schema": sa.ALIAS_SCHEMA,
        "redaction_aliases": {
            digest_token(OWNER): "[account withheld]",
            digest_token(OWNER_HOST): "[account withheld]",
        },
        "suppressed_value_digests": [digest_token(OWNER), digest_token(OWNER_HOST)],
        **extra,
    }


# ------------------------------------------------------- released redactions


def test_a_released_redaction_stops_redacting_but_keeps_suppression() -> None:
    doc = _doc(released_redactions=[{"digest": digest_token(OWNER_HOST), "adr": "ADR-256"}])
    a = sa._validate(doc, "fixture")
    assert digest_token(OWNER_HOST) not in a.redaction
    assert digest_token(OWNER) in a.redaction
    assert (
        a.resolve_text(f"see {OWNER_HOST} and {OWNER}")
        == "see portal.example.gov and [account withheld]"
    )
    # suppression of the value as a camera_operator claim is a separate list
    assert a.is_suppressed_value(OWNER_HOST)


@pytest.mark.parametrize(
    "entry",
    [
        {"digest": "sha256:" + "0" * 64},  # no ADR
        {"digest": "not-a-digest", "adr": "ADR-256"},
        {"digest": digest_token(OWNER_HOST), "adr": "256"},
        "a bare string",
    ],
)
def test_a_malformed_release_is_refused(entry: object) -> None:
    with pytest.raises(ValueError):
        sa._validate(_doc(released_redactions=[entry]), "fixture")


def test_a_release_of_a_digest_the_table_never_held_is_refused() -> None:
    doc = _doc(released_redactions=[{"digest": digest_token("never-listed"), "adr": "ADR-256"}])
    with pytest.raises(ValueError, match="never held"):
        sa._validate(doc, "fixture")


def test_the_committed_table_releases_only_under_adr_256() -> None:
    raw = json.loads(ALIAS_JSON.read_text(encoding="utf-8"))
    released = raw["released_redactions"]
    assert len(released) == 3 and {e["adr"] for e in released} == {"ADR-256"}
    sa.load_source_aliases.cache_clear()
    a = sa.load_source_aliases()
    for entry in released:
        digest = entry["digest"]
        # append-only: the raw entry is still recorded; the loader stops applying it
        assert digest in raw["redaction_aliases"]
        assert digest in raw["suppressed_value_digests"]
        assert digest not in a.redaction
        assert digest in a.suppressed_value_digests
    assert len(a.redaction) == len(raw["redaction_aliases"]) - 3


# ------------------------------------------------------ registry projection


def test_public_registry_rows_projects_every_string_and_keeps_the_ids() -> None:
    rows = {
        "camreg_x": {
            "name": f"Registry ({OWNER} ArcGIS layer)",
            "rights": {"attribution": f"City ({OWNER} org)", "redistributable": True},
            "tags": [f"by {OWNER}", 3],
            "homepage_url": f"https://{OWNER_HOST}/d/abc",
        },
        OLD_ID: {"name": "kept key"},
    }
    out = public_registry_rows(rows, _aliases())
    assert set(out) == {"camreg_x", OLD_ID}  # keys are recorded ids, never rewritten
    row = out["camreg_x"]
    assert row["name"] == "Registry ([account withheld] ArcGIS layer)"
    assert row["rights"] == {
        "attribution": "City ([account withheld] org)",
        "redistributable": True,
    }
    assert row["tags"] == ["by [account withheld]", 3]
    assert row["homepage_url"] == "https://[account withheld]/d/abc"
    assert RetiredTextScanner(_aliases()).count(json.dumps(list(out.values()))) == 0


def test_the_committed_registry_projects_clean() -> None:
    """Every exports reader of ``sources.toml`` that reaches a published
    artifact loads through the projection, so its rows carry no retired
    identifier (counts only — the test never prints a value)."""
    from exports.map_dict import load_source_registry_sources
    from exports.transparency import load_source_registry

    sa.load_source_aliases.cache_clear()
    scanner = RetiredTextScanner()
    for rows in (load_source_registry(), load_source_registry_sources()):
        assert rows
        text = json.dumps(rows, ensure_ascii=False, default=str)
        assert scanner.count(text) == 0


# --------------------------------------------------------------- the scanner


_CASES = [
    "nothing retired here",
    f"source {OLD_ID} row",
    f"<a href='/sources/{OLD_ID}/'>x</a>",
    f"by {OWNER.upper()}",  # owner tokens match case-insensitively
    f"compound traffic_camera-{OWNER}-17",  # '-' segment pass
    f"{OWNER_HOST}/d/abc",
    f"https://{OWNER_HOST}/d/abc",
    f"said {PHRASE} today",
    f"said {PHRASE}",
    "said Chief  Testperson",  # double space: not the phrase
    f"x{OWNER}",  # a longer run is a different token
    f"{OWNER}.",
    "camreg_testhandle_extra",
]


@pytest.mark.parametrize("text", _CASES)
def test_the_scanner_flags_exactly_what_resolve_text_rewrites(text: str) -> None:
    a = _aliases()
    assert (RetiredTextScanner(a).count(text) > 0) == (a.resolve_text(text) != text)


def test_the_scanner_agrees_with_resolve_text_on_random_text() -> None:
    a = _aliases()
    scanner = RetiredTextScanner(a)
    rng = random.Random(26)
    words = [
        OLD_ID,
        OWNER,
        OWNER_HOST,
        "Chief",
        "Testperson",
        "the",
        "a-b",
        "x.y",
        "-",
        " ",
        "  ",
        "/",
        "<p>",
        "-Chief",
        "._",
        "@",
        "Testperson.",
    ]
    for _ in range(20000):
        text = "".join(
            rng.choice(words) + rng.choice(["", " ", "-", ".", "/", "_", "@", "  "])
            for _ in range(6)
        )
        assert (scanner.count(text) > 0) == (a.resolve_text(text) != text), text


def test_the_scanner_counts_distinct_hits_and_is_empty_safe() -> None:
    a = _aliases()
    assert RetiredTextScanner(a).count(f"{OWNER} {OWNER} {OLD_ID}") == 2
    assert RetiredTextScanner(a).count("") == 0
    empty = SourceAliases({}, {}, {}, {}, {}, frozenset(), None)
    assert RetiredTextScanner(empty).count(f"{OWNER} {OLD_ID}") == 0


# ------------------------------------------------- shaping: source aggregates


def test_shaping_resolves_and_merges_retired_source_aggregates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The spine keeps a re-keyed source's recorded id, so per-source stats
    arrive under both ids; freshness emits only the public id, with the rows
    merged (counts add, the latest instants win)."""
    from datetime import datetime

    from exports import shaping

    monkeypatch.setattr(shaping, "load_source_aliases", _aliases)
    t1 = datetime(2026, 10, 1)
    t2 = datetime(2026, 11, 1)
    raw = {
        "shaping_claims": [],
        "subject_entities": [],
        "source_stats": [(OLD_ID, 5, t1, 5), ("camreg_und_999", 2, t2, 2)],
        "source_runs": [(OLD_ID, t1, "succeeded"), ("camreg_und_999", t2, "failed")],
        "freshness_observations": [(OLD_ID, "S1", "camera_name", t1)],
        "freshness_predicates": [
            (OLD_ID, "camera_name", 5, 5),
            ("camreg_und_999", "camera_name", 2, 2),
        ],
        "sharing_edges": [],
        "spine_watermark": "claims=0",
    }
    ds = shaping.build_shaped_dataset(
        raw, as_of="2026-11-15", generated_at="2026-11-15T00:00:00Z", spine_label="unit"
    )
    rows = [s.freshness_row() for s in ds.sources]
    ids = [r.get("source") for r in rows]
    assert ids == ["camreg_und_999"], ids
    text = json.dumps(rows, default=str)
    assert OLD_ID not in text
    (row,) = rows
    assert row["last_successful_run"].startswith("2026-11-01")  # the latest run wins
    assert row["last_content_change"].startswith("2026-11-01")
    assert sum(row["volatility_distribution"].values()) == 7  # 5 + 2, merged
