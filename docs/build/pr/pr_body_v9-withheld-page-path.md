# Verify V9: judge an out-of-boundary point on the surfaces that serve it; V8 names inputs that do not parse

Stacked on #616 (`r11/ops-verify-empty-input-legs`). The edits stay inside `check_v8`, `check_v9` and their new helpers.
V8 leg 2 (PR #612) and `run_suite` (PR #609) are untouched.

## Why

PR #616's author found four gaps in `ops/src/ops/release_verify.py`. Each one is confirmed below.

1. **V9's "out-of-boundary point with no page counts as withheld" rule.** V9 looked for the disclosure at
   `{v,s}/<pub>/entity/<entity_type>/<entity_id>/index.html`.
2. **V8 leg 1** stepped over row-stream lines that did not parse, and recorded nothing.
3. **V8 leg 3** stepped over `map/style*.json` files that did not parse, and recorded nothing.
4. **V8 leg 4** called `_load_json` on the source tables with no guard. A table that did not parse raised out of the
   check, and the failure did not name the file.

### What V9 actually read (the issue's premise, corrected)

The issue assumed that the page lookup misses because the site emits entity pages at
`entity/<url_type>/<slug>--<hash>/`. That scheme exists, but only for entity-page kinds:
`exports/src/exports/entity_page.py` `PAGE_KINDS` (org, agency, portal, notice, …), and the code comment there says
"sites are T0 records". Every published record with a point is a **site record**. `exports.release` builds each one from
`<comp>/sites.jsonl` via `record_from_site_row`, so it never gets a slug/hash page.

The path V9 read does exist on a real build. It is the **convenience stub**, which `exports.release` emits for the
active release. I checked the eighth re-cut's tree `p-3ea09fc9…` read-only, by exact path:

- `v/<pub>/entity/` holds `deployment/` and `org/`. The `deployment/` directory has 227,013 `<uuid>/` stubs, and
  `org/` holds `<slug>--<hash>/` pages.
- The stub for `deployment/01a0b459-52e7-…` is a 4 KB pointer page: "This is a convenience alias for the current view …
  Cite the released record instead: /r/<pub>/c/osm_physical/entity/deployment/<id>/index.html". It does not render the
  point.
- The page that renders the point is the **released record page**,
  `r/<pub>/c/osm_physical/entity/deployment/<id>/index.html` (47 KB: "Point 43.17…, -77.59…").
- The record JSON names that page in its own `href`: `/r/<pub>/c/osm_physical/entity/deployment/<id>/`.

So the old leg had two failure modes:

- **False fail.** Where the stub exists, it never renders a disclosure. Every out-of-boundary point failed, even one
  whose record page disclosed the conflict.
- **False pass.** Where the stub is absent, the point counted as "withheld", yet the record JSON and the record page
  still served it.

The old text test (`"disclosed"` plus `"conflict"`/`"outside"`) also matched no sentence any renderer emits.

## What

### V9: the out-of-boundary disclosure leg

**URL scheme: reused, not re-implemented.** The new helper `_v9_record_page` resolves the record's own `href`, which
`exports.published_record.PublishedRecord.bind` sets. That `href` names the route `exports.release` emits the page at,
beside the JSON (`…/<type>/<id>.json` → `…/<type>/<id>/index.html`). It normalises through the existing `_resolve_href`.
A record with no `href` resolves to the page beside its JSON.

If an `href` does not normalise to a page under `/r/<pub>/`, or names a page other than the one beside its JSON, the
page cannot be mapped reliably. That is a **fail** with the reason. Nothing in the TypeScript slug/hash scheme is ported,
and `web/` is not touched.

**Rule.** A record that reaches this leg ships `location.kind == "point"`. The withheld answer is
`location.kind == "point_withheld"`, and those records never reach the boundary legs. So the point is served, and both
surfaces that serve it must disclose:

| surface | disclosed when | source |
|---|---|---|
| record JSON | `jurisdiction.check` ∈ {`outside_declared`, `outside_declared_country`, `outside_all_boundaries`} (`_V9_OUTSIDE_CHECKS`; a test pins it ⊆ `exports.placement.PLACEMENT_CHECKS`) | DR-C3-05 "The export SHALL flag or withhold points … outside the claimed jurisdiction's boundary"; **SIG-JUR-003** (MUST) "Each published record MUST carry its placement: key chain, basis, check and boundary vintage"; SIG-JUR-004; K4 §3.3 R4/R6 and §3.4 (the record-level `{id, jkey, chain[], basis, check, declared, boundary_vintage}` block) |
| record page (`href`) | the page text contains the sentence `exports.record_basis.location_check_text(check, …)` renders for that check (the page's quality-basis "Location check" row) | G3 V9 row: "points outside the claimed boundary are withheld or shown as a disclosed conflict (DR-C3-05)" |

- **Either surface undisclosed** gives one **fail**: "N out-of-boundary point record(s) served without a
  disclosed-conflict rendering (neither withheld nor flagged — DR-C3-05)", with up to 10 examples naming the missing
  surface or surfaces.
- **A record page absent from the tree** withholds nothing, because the JSON still serves the point. It is never counted
  as withheld. The page leg records a **skip** naming the record, which blocks under SIG-REL-007. A dead record link is
  V1/V5's to fail, and the JSON leg still decides. So a flagged record with no page gives `skip`, and an unflagged record
  with no page gives `fail`.
- New evidence: `out_of_boundary_disclosure {out_of_boundary, record_flagged, page_disclosed, page_absent, undisclosed}`.

**Record-file decision: decided by the spec, not invented.** DR-C3-05 requires the export to flag or withhold the point.
SIG-JUR-003 makes the carried `check` a MUST on every published record. The flag is therefore `jurisdiction.check`, and
the withheld form is `point_withheld`.

**For the operator to confirm** (both are choices within the spec, not new policy):

- (a) **`outside_all_boundaries` (R6) counts as a disclosure.** It is the placement verdict "point in no boundary". Its
  rendered sentence says the record is "shown, not counted at a point".
- (b) **A missing record page is a skip, not a fail**, so dead links keep one owner (V1/V5).

### V8 (legs 1, 3, 4)

- **Leg 1.**
  - A row-stream line under `r/<pub>/` that does not parse to a JSON object is counted. A `*.jsonl` that cannot be read
    counts once.
  - A nonzero count gives one fail with up to 10 `path:line` examples.
  - New evidence: `unparseable_row_stream_lines {count, examples}`.
- **Leg 3.** A `map/style*.json` that does not parse to an object, or whose `sources` is not an object, gives a fail
  naming the file. The other styles still feed the holder set.
- **Legs 3 and 4.**
  - Each source table is parsed once, through a shared `_source_table` closure.
  - A table that does not parse to an object gives a fail naming the file, reported once even when the leg 3
    `map_contributor` fallback and leg 4 both read it. It no longer raises out of the check.

## Tests

`tests/ops/test_release_verify_b.py` adds 17 tests (V9 and V8 sections ahead of V10).

**V9.**
- **Page resolution.** The page resolves to the record's `href`. A missing `href` falls back to the page beside the JSON.
  An escaping, stub, absolute or non-string `href`, or one naming another page, is unmappable.
- **Vocabulary.** `_V9_OUTSIDE_CHECKS` ⊆ `PLACEMENT_CHECKS`.
- **Disclosed on both surfaces gives pass.** Parametrised over R6 and R4. The record is rendered by the exporter's own
  `record_from_site_row` + `record_page`, which cross-checks the V9 expectation against the real renderer.
- **Flagged record, page shows no disclosure, gives fail** naming the page. A disclosure planted on the convenience stub
  does not count.
- **Unflagged record JSON gives fail**, even when the page shows the sentence.
- **Truly absent page.** Skip when the record is flagged; fail plus skip when it is not.
- **Unmappable `href`** gives fail.
- **Example cap** is 10, with "(+N more)".

**V8.**
- Unparseable row-stream lines are counted and named; the cap is 10.
- The honest fixture has 0 unparseable lines.
- A map style that does not parse (`{` / `[]`) gives a fail naming it.
- A source table that does not parse gives a fail naming it, with no crash.
- An unparseable fallback licence table is named once.

**Existing tests.** All pass unchanged. No fixture used the wrong path scheme in a way that needed updating.
`test_v9_fails_on_an_undisclosed_out_of_boundary_point` keeps its `disclosed-conflict` assertion. It now fails on the
record JSON plus the real record page instead of the stub. Against the base code (`9069d25a`), every new test fails:
16 fail on their assertions, and the vocabulary test fails because `_V9_OUTSIDE_CHECKS` does not exist there.

## Impact on the next national cut

These conclusions come from the code and the eighth re-cut's recorded rows (`P37.65a-live-5.md`: V8 `skip`, 227,013
records, 0 attribution failures, no LICENCES.json; V9 `skip`, 226,992 point records, 0 dossier artifacts, no covers
oracle).

**V9: no change, skip stays skip.**
- `release verify` never passes a `covers` oracle. `cli.py` has no `covers=`, and `release_pipeline` defaults it to
  `None`. With no oracle, the out-of-boundary list is empty, so the new leg evaluates nothing. V9 keeps its two skips
  (no covers oracle, 0 keyed dossiers) and its operator Class-S waiver posture.
- **If an oracle is wired later:** the eighth-cut records carry no `jurisdiction.check` (the export is not
  placement-bound; the sample record has `{basis, id}` only). Every point the oracle puts outside its claim would then
  fail the record-JSON leg.
- The old code would also have failed those points, because a stub exists for each of the 227,013 records and no stub
  renders a disclosure. So with an oracle the verdict is `fail` either way. The message is now accurate.

**V8: leg 3/4 changes cannot flip it on the same tree.** I read the four `map/style*.json` files (style, -context, -dark,
-light) and both source tables in `v/<pub>/` and `s/<pub>/` by exact path. All parse as JSON objects.

**V8 leg 1: not verified on the real tree.** The `r/<pub>/` row streams were not walked (1.3M-file tree), so I have not
confirmed they all parse. They are written by `json.dumps`, and a nonzero count would be a real published defect.

**V8's verdict on the eighth tree was `skip`** because there was no LICENCES.json (leg 2, PR #612).

**Other checks: no change.** Only `check_v8`, `check_v9` and new helpers changed (`_v8_json_object`,
`_v9_record_page`, `_V8_UNPARSEABLE_EXAMPLES`, `_V9_OUTSIDE_CHECKS`, `_V9_UNDISCLOSED_EXAMPLES`). The shared
helpers (`_load_json`, `_text_of`, `_resolve_href`, `_record_jsons`) are reused unchanged.

## Gates

- `uv run ruff check` + `uv run ruff format --check` on touched files: clean.
- `uv run mypy -p ops`: Success (104 files), exit 0.
- `uv run pytest -q tests/ops/`: 2701 passed, 2 skipped (web build env unavailable), exit 0.
- `make docs-check`: exit 0.
- `web/` untouched, so no web gates apply.

`live_verification=false`: fixture/tree evidence only.

## Operator confirmations

AskUserQuestion selections in the D-P37.65a-1 orchestration session, answered 2026-12-06T20:12:38Z:
- `outside_all_boundaries` counts as a valid disclosure: "Counts (Recommended)".
- A missing record page for an out-of-boundary point is a V9 skip naming the record (dead links stay with V1/V5): "Skip (Recommended)".

🤖 Generated with [Claude Code](https://claude.com/claude-code)
