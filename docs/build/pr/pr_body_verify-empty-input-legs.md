# Verify V8/V9: no leg passes on empty input

## Why

SIG-REL-007 says any failure or skip blocks promotion. SIG-ENG-042 says an input a check cannot evaluate is a recorded
skip, never a pass. PR #611 (D-P37.65a-23, part) fixed one leg that broke this rule: V9's per-dossier recompute leg
passed when it found no keyed dossiers. While writing #611, its author found other legs in
`ops/src/ops/release_verify.py` that also pass on empty input, because each loop runs zero times and records nothing:

| leg | empty input that passed |
|---|---|
| V9 null-island, range, axis-swap, boundary | 0 point records, or no records at all. The oracle skip needs `points > 0`, so it never fired. |
| V9 record and dossier parsing | JSON files that did not parse were skipped silently and recorded nowhere. |
| V8 leg 1 (record attribution) | 0 records |
| V8 leg 3 (map attribution) | 0 map pages. Also 0 upstream holders: the "page names each holder" loop then checks nothing. |
| V8 leg 4 (bare id / handle renders) | neither `sources.json` table present |

Context: D-P37.65a-22 (V8's licence-index leg, fixed in PR #612) and D-P37.65a-23 (V9's vacuous dossier leg, PR #611)
are the eighth re-cut's two V8/V9 dispositions. This PR closes the same class of gap in the other V8 and V9 legs. It
does not change `docs/tickets/DEFERRALS.md`.

## What

Changes are confined to `check_v8` and `check_v9`, plus one new helper, `_v9_json_object`. When the input is present,
nothing changes. Each empty case adds one skip with a specific reason, and `_aggregate` folds the check's status as
before: any fail gives `fail`, otherwise any skip gives `skip`.

**V9**
- **0 point records.** Adds the skip "0 point records to check — none of the N parseable record JSON(s) carries a point
  location", or "… no parseable record JSON under r/<pub>/c/<comp>/entity/" when there are no records. This replaces
  the old `points > 0` guard: with 0 points the oracle has nothing to judge, so the 0-point skip is recorded and the "no
  covers oracle" skip is not.
- **Unparseable record or dossier JSON.** Records are parsed once, and the three record loops reuse the result. A record
  or keyed-dossier file that does not read, does not parse, or parses to something other than an object is counted. A
  nonzero count gives one **fail**, inserted first in `failures`: "N published record/dossier JSON file(s) do not parse
  as a JSON object: <up to 10 paths> (+M more)". The count and examples go to `evidence.unparseable_json`. These files
  are never legitimately non-JSON. `_record_jsons` selects `*.json` under `r/<pub>/c/<comp>/entity/`, which the release
  writes as published-record JSON. The dossier loop reads `artifact/web/dossiers/*.json`, which are keyed dossier
  artifacts, and it already skips `index.json`. V8 leg 1 already fails an unreadable record, so this brings V9 into line
  with V8.

**V8** (legs 1, 3 and 4 only; leg 2, which PR #612 edits, is untouched)
- **Leg 1.** With 0 records scanned, adds the skip "0 records to check …". The row-stream `_rights` lines are still
  checked and counted (`evidence.rights_rows_scanned`), but they do not stand in for the published records.
- **Leg 3, 0 map pages.** Adds the skip "0 map pages to check …".
- **Leg 3, 0 holders.** Map pages are present but no holder was found. Adds the skip "0 upstream holders found for N map
  page(s) — …". The reason says whether `map/style*.json` exists but names no attributed source, or there is no style and
  no `map_contributor` row. The check that each map page carries an attribution element still runs, so a page without
  one still fails.
- **Leg 4.** Adds the skip "no source table …" when neither `artifact/transparency/sources.json` nor
  `artifact/web/sources.json` exists, and "0 source rows to check in N source table(s)" when the tables are empty.
  `evidence.source_rows` is new.

**Why 0 holders is a skip, not a pass.** The G3 §5.5 V8 row
(`docs/build/planning/2026-09-30-next-phase/design/G3-release-model.md`) requires that "map/tile attribution names the
upstream holders (DR-C3-09)". DR-C3-09 says the map SHALL name each compartment's upstream rights holder. The leg takes
its holder list only from the map's own style: the `sources[*].attribution` strings that `map-tiles.ts` writes
(`buildPublicMapStyle`). An empty list therefore has two possible causes, and V8 cannot tell them apart from the style
alone:
- a map that draws no upstream tiles. This is the honest "nothing to credit" case, the background-only style used
  when no tiles are drawn.
- a style that lost its attribution.

A release that has records does have upstream holders: every record carries `source_refs`, and leg 1 requires their
attribution. So the leg records a skip and does not pass. If the empty map is the honest case, the operator can waive the
check under Class S.

**Fixture change.** The honest fixture relied on a vacuous pass: its two records were unlocated, so V9's point legs
checked nothing. `_site_row(1)` in `tests/ops/test_release_verify.py` now ships a resolved point at (35.5, −97.5).
`_ctx` defaults `covers` to the new `fixture_covers`, a box around Oklahoma. The point is inside the box and its axis
swap is not, so V9 on the green tree now checks a real point. Callers that run V9 through `verb_verify` without `_ctx`
pass `covers=fixture_covers`: `test_verb_verify_suite_mode_journals_verified_on_green` and the green S-mode test in
`tests/e2e/test_release_verify_composed.py`.

## Impact on the eighth re-cut (`p-3ea09fc9`, `sig-2026-12-04.2`)

None of these changes turns a check that passed on the eighth re-cut into a skip or a fail. The changes are confined to
`check_v8` and `check_v9`, and both checks skipped on that cut. The functions other checks share (`_record_jsons`,
`_load_json`, `_aggregate`, `run_suite`) are unchanged. V1–V6, V10, V11 and V13 therefore run identical code.

Status of V8 and V9 on that cut's recorded inputs (from the per-check rows in `docs/build/runs/P37.65a-live-5.md`):
- **V9** had 226,992 point records, so the 0-point skip does not fire. V8 leg 1 parsed the same record set (227,013
  records) with no unreadable-record failure, so V9's record-side unparseable count would be 0. There were 0 keyed
  dossiers, so no dossier files are parsed. V9 stays `skip`.
- **V8** had 227,013 records and 2 map pages, so neither the leg-1 skip nor the 0-map-pages skip fires. The committed
  row does not list `upstream_holders` or the source-table count. Earlier live runs found holder omissions on these map
  pages, and bare-source failures in these tables, so both inputs existed; the eighth cut's own values are inferred, not
  read. V8 stays `skip` either way, because of the licence index (D-P37.65a-22). The holder and source-table skips would
  matter only once #612 lands, and only if one of those inputs were really empty.

## Not changed (noted for review)

V9 counts an out-of-boundary point whose record page does not exist as withheld. This is deliberate, but the leg is
weak, for two reasons:
- V9 looks for the page at `entity/<entity_type>/<entity_id>/index.html`. The site actually emits entity pages at
  `entity/<url_type>/<slug>--<hash>/` (`web/src/pages/entity/[type]/[key]/index.astro`). On a real build the lookup
  will usually miss, so every out-of-boundary point would count as withheld, even when its page is served without a
  disclosure.
- The record JSON V9 is reading sits under `r/<pub>/`, which is served, and it still carries `location.kind == "point"`.
  A missing HTML page is therefore not a withholding. The docstring defines withheld as `point_withheld`.

This is left for a separate fix: it changes what the disclosed-conflict leg checks, not how an empty input is
handled.

## Evidence

New tests in `tests/ops/test_release_verify_b.py`:
- V9, present input unchanged: `test_v9_point_legs_evaluate_the_fixture_point`.
- V9, 0-point skips: `test_v9_skips_with_zero_point_records`, `test_v9_skips_zero_points_even_without_an_oracle`,
  `test_v9_skips_with_no_record_jsons`.
- V9, unparseable files fail: `test_v9_fails_on_an_unparseable_record_json`,
  `test_v9_fails_on_an_unparseable_or_non_object_dossier`, `test_v9_unparseable_failure_caps_its_examples`.
- V8, present input unchanged: `test_v8_honest_fixture_passes_with_no_skipped_legs`.
- V8, empty-input skips: `test_v8_skips_leg_1_with_zero_records`, `test_v8_skips_leg_3_with_zero_map_pages`,
  `test_v8_skips_leg_3_when_the_style_declares_no_holder`, `test_v8_skips_leg_3_with_no_holder_input_at_all`,
  `test_v8_skips_leg_4_with_no_source_table`, `test_v8_skips_leg_4_with_empty_source_tables`.
- V8, a skip never hides a failure: `test_v8_leg_3_still_fails_a_page_without_an_attribution_element`,
  `test_v8_empty_leg_skip_never_masks_a_failure`.

Run against the pre-fix `check_v8`/`check_v9`, all 16 new tests fail. Two of them,
`test_v9_point_legs_evaluate_the_fixture_point` and `test_v8_honest_fixture_passes_with_no_skipped_legs`, fail only
because they read the new evidence keys. With the fix all 16 pass, and PR #611's four V9 tests and every earlier V8/V9
test pass unchanged.

Gates, with real exit codes:
- `uv run ruff check` and `uv run ruff format --check` on the four touched Python files: 0.
- `uv run mypy -p ops`: 0 (no issues in 104 source files).
- `uv run pytest -q tests/ops/`: 0. 2684 passed and 2 skipped. Both skips are the web-build tests in `test_publish.py`,
  which need npm.
- `make docs-check`: 0.
- Not run locally: `tests/e2e/test_release_verify_composed.py`, which needs Docker and compose. Its only change is the
  `covers=fixture_covers` argument on the green S-mode call. Without it, the fixture's new point would make V9 skip with
  "no covers oracle".

🤖 Generated with [Claude Code](https://claude.com/claude-code)
