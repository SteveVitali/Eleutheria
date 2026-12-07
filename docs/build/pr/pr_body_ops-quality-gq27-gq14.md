# Quality GQ-27 / GQ-14: fix the release-tree scans, carry the inflation figure's context

Base: `main`. Nothing here differs from `r11/P37.65a-cut9` in the touched files (cut9's extra commits touch release
identity / classification only).

## Why

The local placement-R rehearsal over the ninth re-cut's built release tree (`~/sig-work/rehearsal9/work`, GCE-9 export
at cut9 code) put two file-scan checks on V15's blocking list. Neither had ever been evaluated against a real release
tree before: P34.44a/P37.67 measured them over tmp-dir fixtures and the fixture quality-page corpus
(`scripts/eval/run_quality_page.py`, which plants an export-shaped `sig_graph/sites.jsonl`), and the eighth cut's V15 was
a skip with no report.

- **GQ-27** (SIG-CONF-001; ADR-152 decision 7; registry `exports/src/exports/data/quality_checks.toml` `GQ-27`,
  placement `[R, P]`, `enforce`, `<= 0`): `fail`, 918,226 hits over 1,319,480 files.
- **GQ-14** (INV-11; registry `GQ-14`, placement `[R]`, `enforce`, `<= 0`, flipped by P37.67): `not_evaluable` — "no
  sites/nodes artifacts". `run_release_gate` fails a not-evaluable enforce check closed (`exports/src/exports/quality.py`
  `run_release_gate`), so it blocks V15 exactly like a failure.

## What the 918,226 GQ-27 hits were

| hits | what the check matched | verdict |
|---:|---|---|
| 902,829 | "Not yet independently reviewed" — J3 §5.2's verbatim unreviewed wording (`exports.provenance_panel.NOT_YET_REVIEWED`) on every record page's provenance panel, the org pages and `/explore/` | **check defect**: a negated phrase is the honest absence disclosure, not a claim. The DR-C3-03 claim-marker scan already declares this exact string `safe` (`ops/sentinels.toml`), and GQ-27's own test already treats "unverified" as a disclosure |
| ~15,000 | `{"value": N}` objects: a dossier's "Publishable subjects" count, `figures[]` record counts and their `by_source[]` per-source counts | **check defect**: `value` is every record's generic number slot; these are data counts, not quality/evaluation statements |
| ~460 | `totals.dossier_inflation_vs_lineage_roots` (`measured`: GQ-10's dossier inflation ratio) with no basis class, n, population, source-mix digest, ruleset or window | **real content gap** — a published quality figure; fixed in the exporter (below) |
| 4 | mech_eval M-9 `run_summary` rows (`measure` + `value`) with no n; the report's ruleset/source mix sit in its `scope` block | context: **check defect** (the scope block was not inherited); missing n: **real**, fixed in the exporter |
| ~300 | bare "verified" in public copy (see "Needs an operator decision") | **real copy defects** under SIG-CONF-001's literal list — not reworded here |

`v/` and `s/` are both published namespaces, so their identical counts are two real copies, not a double count.

## What

### `ops/src/ops/quality.py`

- **GQ-27 negation.** `_claim_phrases` drops a claim-phrase match that is directly negated (`not`/`never`/`no`/`without`/
  `n't`, optionally followed only by `yet`/`been`/`being`/`independently`/`externally`/`human`/`formally`). "not only
  verified" and "no doubt … verified" stay claims. Used by both the prose scan and the JSON claim-phrase check (now per
  string value, so a negator in one field cannot exempt another).
- **GQ-27 case.** The claim regex is case-insensitive: SIG-CONF-001 quotes "Human-verified", and the old regex missed it
  (a tightening).
- **GQ-27 figure scope.** `measured`/`precision`/`recall`/`f1` stay unconditional figure keys; a numeric `value` is a
  figure only when its object names a `metric`/`measure`/`estimand`/basis key, its `name`/`id` is a metric name, or it
  sits in a document tagged as quality/evaluation (`schema`/`version`/`report`).
- **GQ-27 report scope.** A report-level `scope` object's fields count as inherited context (the mechanical evaluation
  report declares its `ruleset` and `source_mix` there). `n` is still never inherited.
- **GQ-14 release-tree shape.** The built release tree carries no `sites.jsonl` (that is the export bundle — the build's
  input). The check now also reads each compartment's published record index `r/<pub>/c/<comp>/records.index.jsonl`
  (one row per published record: `entity_id` + the `label` its record page, search index and map popup show) and the
  network graph's node tables `graph/<view>/nodes.<comp>.csv` (`node_id`, `label` — the L2 M28 population). Export-dir
  scans keep working.

### Exporter content fixes

- `exports/src/exports/dedup.py` `dossier_inflation`: the published GQ-10 figure now carries `basis_class: "B1"`, `n`
  (the lineage-root denominator), `population`, a deterministic `source_mix_digest` (sha256 over the member subset's
  `{source_id: count}`), `ruleset` (the camera-site ER run key) and `window` (the export's as-of, passed by
  `dossier_sources`; absent when unknown, never invented). Existing keys are unchanged.
- `exports/src/exports/mech_eval.py` M-9: each `run_summary` row names its `n` (the run's multi-record sites, which the
  three classes partition).

These change the bytes the next build emits; the rehearsal tree was built before them, so its residual counts below
still include them.

## Rehearsal re-check (before → after, same tree)

`uv run python -m ops quality run --placement R --scan-dir ~/sig-work/rehearsal9/work --out ~/sig-work/gq27-recheck`
(no DSN, no `--registry`; full tree, not sampled; 1,637 s wall on a shared workstation):

| check | before (`rehearsal9/quality`) | after (`gq27-recheck`) |
|---|---|---|
| GQ-27 | `fail` — 918,226 over 1,319,480 files | `fail` — **759** over 1,319,480 files |
| GQ-14 | `not_evaluable` — no sites/nodes artifacts | `pass` — 227,055 rows (227,013 published records + 42 graph nodes), 0 UUID labels, 0 unlabeled |
| GQ-10 | `pass` 1.0 | `pass` 1.0 (unchanged) |

The 759: 456 are the dossier-inflation figure and 4 the M-9 `run_summary` rows — both fixed in the exporter here, so
they clear on the next build; 299 are the copy defects below. GQ-15/GQ-24 are `not_evaluable` without a DSN, and GQ-20
without `--registry` (the before-run passed GQ-20 with the registry); neither is touched here.

## Needs an operator decision

1. **The 299 remaining GQ-27 hits are real copy defects, and their rewording needs your verbatim confirmation.**
   SIG-CONF-001 lists bare "verified" (P34.45 added it on purpose), and ADR-152 decision 7 says replacement text for a
   claim phrase ships only after the operator confirms it verbatim (B-2). So none of it is reworded here. Draft
   replacements, by source (counts are on the rehearsal tree, `v/` + `s/` + `r/`):

   | hits | where | current | proposed |
   |---:|---|---|---|
   | 116 | `web/src/components/dossier/DossierMapFigure.astro:93` (MF-05), every dossier page | "The figure appears with a release that emits its verified inputs." | "The figure appears with a release that emits its boundary and location inputs." |
   | — (0 here; every no-outline dossier) | same file `:87` (MF-10) + `web/tests/e2e/dossier-template.spec.ts:115` + `web/src/lib/dossier-visuals-fixture.ts:334` | "No verified outline for this jurisdiction" | "No boundary outline for this jurisdiction" |
   | 167 | `connectors/src/connectors/data/sources.toml:3066` — one registry source's display name, on its source page, every `/sources/` sort/facet page, the changes feed, the search shards, `transparency/sources.json` and its `versions.json` | "State ALPR statute inventory — 2026 origin-verified refresh" | "State ALPR statute inventory — 2026 origin-checked refresh" |
   | 4 + 8 | `exports/src/exports/mech_eval.py:65,103,255,281,672` → `/methodology/` and `artifact/web/mech_eval.json` | "re-verified by the GQ-23 census"; "N of M re-verified"; "the verified share"; "verified same by a human reference"; "mechanically verified copies" | "re-checked by …"; "N of M re-checked"; "the matching share"; "judged the same by a human reference"; "mechanically checked copies" (then regenerate `mech_eval.json`, the P37.44 report and `quality_page.json` with their scripts) |
   | 2 | `exports/src/exports/spine_export.py:1362` → `/data/dictionary/` | "the placement columns carry the verified chain" | "the placement columns carry the checked placement chain" |
   | 2 | `web/src/pages/research-queue/index.astro:71` | "tied to verified contributions" | "tied to accepted contributions" |

   **Recommendation:** confirm (or amend) the table and a follow-up PR lands it with the regenerated artifacts; the
   ninth cut then needs a rebuild to clear GQ-27. If the cut must ship on the current tree, ADR-260's decided fallback
   applies (a Class S waiver with the measured report attached). No threshold, mode or registry row changes here.
2. **M-9 publishes a corroboration headline its own run contradicts (found while reading GQ-27 hits; not fixed here).**
   On the rehearsal tree, `artifact/web/mech_eval.json` M-9 says "6511 of 6511 multi-record sites" independently
   corroborated, while the same estimand's `run_summary` rows (the resolver's own count) say 274 corroborated and 6237
   one-lineage-only. `exports/src/exports/dedup.py` (`build_dedup_view`, the `undeclared:<member>` branch) counts each
   member with no declared lineage as its own independence class, while `resolution/src/resolution/camera_sites.py`
   `corroboration()` treats undeclared voices as not independent (P35.25), and M-9's own method text says "only when two
   or more DECLARED lineage roots contribute". **Recommendation:** register a deferral and fix M-9 (and the `n_lineages`
   display that shares the branch) before the release publishes `/methodology/` — it is a published figure the evidence
   does not support.
3. **GQ-27's "B5" pass is loose (not changed here).** A text file containing the substring "B5" anywhere passes all its
   claim phrases (`eval_gq27`'s `if "B5" not in text`). `/quality/` contains "B5 — independent human … none", so a claim
   phrase added there would pass unseen. Nothing exploits it on this tree. **Recommendation:** a follow-up that defines
   the rendered B5 completion marker (cf. the DR-C3-03 `marker:<path>` citation in `ops/truth_scan.py`) and requires it.

## Verification

- `make lint format-check typecheck`: clean (mypy: 508 source files, no issues).
- `uv run pytest tests/exports tests/ops`: 4,327 passed, 2 skipped (web build env absent). No DB code touched.
- New tests (in existing modules, no new basenames): `tests/ops/test_quality_runner.py` — GQ-14 over the built
  release-tree shape (record index + graph node CSV, UUID/empty labels counted) and its all-labelled pass; GQ-27
  negation (J3 §5.2 wording, "not human-verified", "has not been verified", "hasn't been verified"), negation kept
  narrow ("not only verified", "no doubt … verified", a capitalised claim after a negated one), JSON negation, record
  counts not figures, `measure`/quality-document `value` still figures, report `scope` context with `n` still per-figure.
  `tests/exports/test_dedup_publish.py` — the inflation figure's basis/context, digest determinism, no invented window.
  `tests/exports/test_mech_eval.py` — M-9 `run_summary` rows name their n.
- `scripts/eval/run_quality_page.py` regenerates `quality_page.json` byte-identical (the fixture corpus's GQ-27 result
  is unchanged at 6).
- `make docs-check`: pass.

🤖 Generated with [Claude Code](https://claude.com/claude-code)
