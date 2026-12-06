# D-P37.65a-26 / ADR-256 — no retired identifier reaches an export artifact; V12 enforces it

## Why

The D-P37.65a-1 #6 candidate's V7 preview showed sig-api withholding text that the release files carry in plain form.
A scan of the candidate's inputs (the GCE-8 national export, `web/src`, the copy batches) for every alias-table digest
found **47 distinct retired entries**:
- **33 retired source ids** (re-keyed under P34.18; most derived from personal names or account handles). They reached
  `freshness.*`, `dictionary.json`, `datapackage.json` and `provenance.*` through the per-source aggregates that shaping
  builds straight from spine rows. Claims were resolved; these aggregates were not.
- **Owner handles in registry prose**: source names, rights attribution and ground-truth URLs. Four exports readers turned
  `sources.toml` prose into artifacts unprojected.
- **Three redaction digests that are not handles**: two open-data portal hosts and a common English word that is also a
  requirement-id segment. Withholding them broke attribution URLs and rewrote the word everywhere the API answered.

No verify check looked for retired identifiers. Plaintext values appear nowhere in this PR; tests use synthetic tokens.

Operator answers (2026-12-03): "Blocker: fix + 7th cut (Recommended)"; "Not a handle: keep public (Recommended)"; "Code fix
+ fresh GCE export (Recommended)"; "Fix every seam, aim pre-12-06 (Recommended)"; "Release 'metric' (Recommended), Release
the PG County host (Recommended)".

## What

- `policy/source_aliases.py`:
  - `public_registry_rows`: registry rows with every string value projected; ids kept.
  - an append-only `released_redactions` section (digest + ADR, refused otherwise) that the loader subtracts from the
    redaction map only (suppression unchanged).
  - `RetiredTextScanner`: flags exactly what `resolve_text` rewrites. It decides each distinct token and n-gram once, which
    measured ~20 MB/s against 0.4 MB/s for `resolve_text`.
- `policy/data/source_aliases.json`: three `released_redactions` entries under ADR-256.
- `exports`:
  - `transparency.load_source_registry`, `map_dict.load_source_registry_sources` and the release search-index source names
    load through `public_registry_rows`.
  - `shaping.build_shaped_dataset` resolves per-source aggregate ids and merges rows that share a public id: counts add,
    the latest instants win, and the status follows the latest run.
- `ops/release_verify.py` V12 (never waivable) adds a retired-identifier leg:
  - it scans text, `.gz` members (decompressed) and `.sqlite` text values;
  - other binary containers are counted, not decoded (ADR-256 explains why);
  - evidence gives files and counts, never the token.
- ADR-256, CHANGELOG, ADR index.

## Evidence

- Projected committed registry: 0 scanner hits (raw `sources.toml`: 29 distinct).
- Tests:
  - `tests/unit/test_d_p37_65a_26_registry_hygiene.py` (25): release semantics; projection; scanner agrees with
    `resolve_text` on 13 edge cases + 20,000 random strings; shaping merge.
  - V12 tests: planted token fails without naming it; `.gz`; `.sqlite` + binary count; released digest passes.
  - `tests/exports`: 1,499 passed; P34.18 alias tests pass; `make lint format-check` clean.
- The real proof is the next national export: its publish set must pass V12 with 0 retired files (the 7th cut).

🤖 Generated with [Claude Code](https://claude.com/claude-code)
