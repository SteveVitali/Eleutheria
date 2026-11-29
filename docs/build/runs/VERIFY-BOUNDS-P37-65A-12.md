# VERIFY-BOUNDS — D-P37.65a-12: bounded-resident V6 + bounded V10 staged-mirror

- **Scope:** the two per-check verify machinery bounds the `D-P37.65a-1`
  live-4 leg-5+6 per-check mode-S re-runs surfaced on the 1,037,098-page
  tree — (a) `check_v6` OS-killed mid-check (rc=-9 ~1705 s, rc=-15 ~28 min
  on the leg-6 re-run), (b) `check_v10`'s `derive_withdrawal_barrier`
  serially mirroring all of `staged/` (~50 k of 1.3 M objects in 2.6 h ≈
  5.5 obj/s → ~65 h projected; killed at 9,380 s). Deferral row:
  `docs/tickets/DEFERRALS.md` `D-P37.65a-12` (created 2026-11-28 on
  `r11/P37.65a-live-4` — the row is on that branch; it flips `OPEN →
  PARTIAL` on merge, live verify = V6+V10 completion on the next mode-S
  run).
- **Harness:** devin (CLI subagent)
- **Branch / base:** `r11/ops-verify-bounds` (worktree
  `/private/tmp/sig-verify-bounds`) off
  `origin/r11/P38.3c-round11-integration-plan-2` (`4704715b`); PR #577.
- **Mutations:** none — code + tests + this ledger; no hosted write, gate
  record, source flip, or operator contact.
- **Commit:** `2cbb5203`

## Fix A — `check_v6` bounded-resident (`ops/src/ops/release_verify.py`)

Root cause: the check accumulated every `data-artifact` figure across the
`v/` + `s/` page walks into a `figures` list (O(figures) resident), then
called `_load_json(fpath)` per figure — the whole artifact re-parsed on
every reference, no dedupe, no bound.

Fix shape (mirrors `ba89427b`'s -8 pattern — its lazy-`_html_files` +
`_witness_add` are ported verbatim since this base predates PR #573; V4's
crawl counter and V5's ≤2-witness referrer bags ride along because the
lazy iterator forces both):

- figures evaluate **as the walk finds them** — no accumulation list;
- parsed artifacts sit in an `OrderedDict` LRU of `_FIGURE_DOC_CACHE_CAP =
  32` docs — the same artifact answering hundreds of figure refs parses
  once;
- retained failure strings cap at `_V6_FAILURE_CAP = 30`; the honest count
  is `evidence["failures_total"]`.

Emit-contract gaps the real tree exposed, handled honestly (all verified
against `web/dist` figure attrs + `web/src/lib/figures.ts`):

- `.jsonl` figure artifacts (`transparency/freshness.jsonl`,
  `transparency/sources/<id>/{executions,captures}.jsonl`,
  `labels/<comp>.jsonl`) resolve to their **served `.json` rows-array
  twin** — `web/src/pages/artifact/[...path].json.ts` emits a `.jsonl`
  stream at the `.json` route, so `_artifact_file` gains the
  `*.jsonl → *.json` candidate;
- `_manifest_listed` now mirrors **all four** pattern-admitted families
  `isManifestArtifact` allows (`LABEL_STREAM_RE`, `ENTITY_TWIN_RE`,
  `TRANSPARENCY_SOURCE_RE`, `DOSSIER_SOURCES_RE` — byte-for-byte ports of
  the emit's regexes); previously every real-tree figure in those families
  read "not manifest-listed";
- a pointer resolving to a **whole document/array** names the derivation
  root — the emit's contract uses `/` and `/<row>` for whole-artifact
  derivations (`figures.ts`: "`/` … the count derives from the whole
  artifact"); resolution is the audited leg (`figures_derivation`
  evidence), equality is defined on scalars only — a legitimate emit never
  reads as a fabricated failure. A pointer that **misses** still fails
  (the declared derivation locus does not exist in the served artifact —
  the `.jsonl` facet-pointer family `/robots`/`/rejected`/
  `/rate_limit_events`/`/staleness/*`/`/volatility/*` the real tree emits
  is exactly that, and the next mode-S run will record it as an emit-side
  finding for a follow-on row alongside `D-P37.65a-14`).

## Fix B — `check_v10` / `derive_withdrawal_barrier` without the byte
mirror (`ops/src/ops/release_reversal.py`)

Root cause: `registry_view(store, work, link_staged=False)` serially
copied **every** `staged/` object (`store.list` + `store.read` +
`write_bytes`) into a throwaway dir — ~65 h projected at 1.3 M objects.
The only callers of `link_staged=False` are `derive_withdrawal_barrier`
(V10's expected-conf leg at `release_verify.py:2412` and `verb_promote`'s
D-P35.54-1 `derive_barrier` hook at `release_pipeline.py:1654` /
`release_conf.py:1255`) — both get the bound lifted by this one change.

Fix shape: `link_staged=False` now builds a **names-and-metadata view**
(`_staged_metadata_mirror`): every `staged/` object lands as an empty
marker file; real bytes only for the three metadata kinds
`apply_withdrawals` actually reads — `records.index.jsonl`
(`_claim_route_index`), `page_index.json` (deny annotation),
`releases/*/catalog_entry.json` (pub labels). Every other staged access in
`apply_withdrawals` (`exports/release.py:3076-3413`) is a glob /
existence / name lookup — route targets, entity types, release-namespace
file sets; denied payloads are tombstoned or removed, never read. The
`link_staged=True` paths are untouched (LocalDirStore symlink — mutations
land in place; the non-local byte mirror serving the rollback-family
verbs, which mutate the view and `sync_registry_back`).

### Does the V10 contract require a full mirror? — **No.**

The check's contract (G3 §5.5 V10, per the check docstring): the CURRENT
disposition set re-derives to the served `withdrawn.conf`, and every
declared alias answers 410 with that route's own `sig.tombstone/1` body.
Both artifacts are **generated** from dispositions + staged names + the
metadata objects — no staged payload byte is an input. That is precisely
SIG-REL-006's **metadata-only promote** contract (the reason
`link_staged=False` exists — `registry_view` docstring), made literal;
P34.41 is the deny-map design it verifies (`apply_withdrawals` docstring /
C4 NEW-14) and D-P35.54-1 the re-derivation hook. V10's expected-tombstone
leg still reads `view/staged/conf/tombstone/*` — produced by the apply,
real bytes in the view either way.

## Test evidence — `tests/ops/test_release_verify_b.py` (+4 tests)

- `test_v10_barrier_derivation_carries_names_and_metadata_only` — every
  store-listed name lands in the view; `v/<pub>/index.html` is a 0-byte
  marker; `records.index.jsonl`, every `page_index.json` and every
  `releases/*/catalog_entry.json` carry real bytes; the derived conf AND
  every `conf/tombstone/*` body are **byte-identical** to an
  `apply_withdrawals` over a full-byte `staged/` copy.
- `test_v6_artifact_loads_are_bounded_and_deduped` — `_load_json`
  instrumentation: `coverage.json` parses once per namespace across dozens
  of figure refs; the `.jsonl` figure resolves its `.json` twin once;
  `/`-into-array and `/totals`-into-object figures count as
  `figures_derivation` with zero failures.
- `test_v6_stream_figure_pointer_miss_still_fails` — `/robots` on the rows
  array is the same honest pointer miss as on a `.json` doc.
- `test_v6_failure_evidence_is_capped_with_an_honest_total` — 35 planted
  misses → 30 retained strings + `failures_total ≥ 35`.

Gates: `uv run pytest tests/ops/test_release_verify_b.py` — **59 passed**;
`tests/ops/test_release_verify.py` + `tests/ops/test_release_reversal.py`
— **45 passed**; `ruff check` + `ruff format --check` + `mypy` clean on
all touched files.

## Follow-ons the next mode-S run may surface (recorded, not smoothed)

- The `.jsonl` facet-pointer family (`/robots`, `/rejected`,
  `/rate_limit_events`, `/staleness/*`, `/volatility/*`) — the emit emits
  derivation labels as `data-pointer`; they resolve nowhere in the served
  rows array → honest V6 pointer-miss findings (emit-side contract gap →
  follow-on row, sibling to `D-P37.65a-14`'s parity family).
- `labels/*.jsonl` figure artifacts carry no emitted `/artifact/` route
  (the route's `getStaticPaths` never enumerates them) → honest
  "not in artifact/" findings.
- `D-P37.65a-12` flips `OPEN → PARTIAL` when the row merges (fix landed
  `2cbb5203` + PR #577); full closure = V6 + V10 completing on the next
  mode-S run.

- **Harness:** devin-desktop/swe-2-high/subagent — correction appended 2026-11-29: the header line above reads `devin (CLI subagent)`; the operator confirmed this run's harness/model/tier (AskUserQuestion, GCP cost-audit session). The header line is kept unchanged because run ledgers are append-only (BM-HIST-01).
