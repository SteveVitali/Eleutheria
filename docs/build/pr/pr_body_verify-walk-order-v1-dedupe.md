# Release verify — V1 fetches each artifact once; `_walk_sorted` docstring matches its real order

## Why

Two small correctness issues in `ops/src/ops/release_verify.py`:

1. **V1 duplicate fetches.** On the eighth national re-cut, V1 reported `artifacts_fetched` 474,189, which is more
   than `artifacts_total` 464,973. The live-5 run ledger (`P37.65a-live-5.md`, "V1 count quirk") traced the cause.
   The S-mode selection was `small + sample(rest)`, and `rest` also admits every `r/<pub>/` path. So 9,216 small
   record files were in both halves and were fetched and hashed twice. The verdict was unaffected (0 mismatched,
   0 unfetchable), but the count was wrong and the work was wasted.
2. **`_walk_sorted` order vs its docstring.** PR #610 found by mutation test that the `name + "/"` per-directory key
   does not reproduce `sorted(rglob)` order when a sibling name contains `-`, `+` or `,`. The docstring claimed that
   it did.

## What

### V1 (`check_v1`, S mode)

- The rule (G3 §5.5 V1) checks every artifact under 1 MB, plus a stratified 2 % sample of larger or record files.
  This is now implemented as a **union**: `selected = small + [sampled picks that are not small]`.
  - The stratified pool (`rest`) and its picks are unchanged, so **the set of checked artifacts is identical** and
    each manifest entry is fetched at most once.
  - Selection order is the old order with the duplicates removed.
- Deduplication works per manifest entry, not per path. A manifest that lists one path twice still has both entries
  checked.
- `artifacts_fetched <= artifacts_total` now always holds.
- New additive evidence: `sample_picks` and `sample_picks_already_small` (the overlap the old code fetched twice),
  recorded rather than silently dropped. `sample_rule` now notes the union.
- P mode was already duplicate-free (one sorted slice) and is unchanged.

### `_walk_sorted` — I chose option (a) for behaviour and corrected the docstring; the walk code is unchanged

Testing showed that the walk **already yields exactly `sorted()` order over full relative POSIX path strings**:

- 300 randomised trees over the tricky alphabet matched in all 300.
- A short argument proves it. A child name holds no `/`, so the first character where two sibling keys (`<dir>/` or
  `<file>`) differ is also the first character where all paths beneath them differ. A key that is a proper prefix of
  its sibling's key is also a prefix of the sibling's paths.

What PR #610's mutation test caught is a different difference. `sorted(rglob)` orders `Path` objects by their **parts
lists**, so `a/x.html` < `a-b.html` there, while string order gives `a-b.html` < `a/x.html`. The pre-finding-5 crawl
(`sorted(root.rglob("*"))`) used parts order. `ba89427b` switched to string order but the docstring still claimed
`sorted(rglob)`. Its parenthetical ("`/` sorts after `.` and every other name character") was also false: `-`, `+`,
`,`, space and `!` all sort below `/`.

Outputs that depend on walk order (none is a digest, and none is compared against another ordering):

- V4: `evidence.failures[:30]`.
- V5: the order of "unreadable html" failures. The `_witness_add` witnesses are order-independent, and escapes and
  dead links are sorted.
- V6: failures capped at `_V6_FAILURE_CAP`.
- V8: the order of map-attribution failures.
- V11: the order of zero-JS and budget violations, `measured_gap_reports` (the first 20), and **which `index.html` the
  axe leg scans** (the first under `s/<pub>/`).
- V13: `live_line_missing[:10]`.

Because these outputs depend on order, I kept the target the brief named for option (a): `sorted()` over full POSIX
path strings. The walk already produces that order, so the only fix needed was the docstring, now corrected with the
proof and the note on parts order. Keeping string order also means no recorded output changes against any run since
`ba89427b`, including the eighth re-cut. Switching to parts order would change V11's axe page pick and the capped
example lists for no correctness gain. The existing `test_html_files_streams_in_sorted_order` docstring had the same
"`sorted(rglob)`" wording, and it is corrected too.

## Evidence

- New tests in `tests/ops/test_release_verify.py`:
  - `test_walk_sorted_yields_sorted_full_posix_path_order`: a fixture with `a-b`, `a+b`, `a,b`, `a b`, `a!`, `a.b`
    (files and dirs), `a/b`, `a/b-c/`, `a/b.html.d/`, dotfiles (`.hid.html`, `.hid/`), `_z`, `~t/` and non-HTML
    files. It asserts the walk equals `sorted()` of the full paths, with literal pair checks, and asserts it is *not*
    `sorted(rglob)` order. All names are lower-case so the fixture works on case-insensitive filesystems.
  - `test_walk_sorted_matches_sorted_on_random_trees`: 40 seeded random trees, up to depth 3.
  - `test_v1_s_mode_fetches_each_artifact_at_most_once`: in the fixture a small `r/<pub>/` record file is also a
    sample pick. It is fetched once, every manifest artifact is fetched exactly once, `artifacts_fetched ==
    artifacts_total`, and `sample_picks_already_small >= 1`.
  - `test_v1_s_mode_dedupe_still_detects_a_served_mismatch`: that same file is served with tampered bytes, the local
    tree stays intact, and the result is `fail` with `mismatched == [victim]` (named once, fetched once).
  - `test_v1_s_mode_large_artifacts_keep_the_stratified_sample`: with the threshold set to 0, the fetched set equals
    `_stratified_sample` over the whole manifest.
- Mutation check (by hand, not committed): with the old `small + sampled` concatenation and a bare-name walk key,
  5 of the 9 walk/V1 tests fail. The restored code passes all 9.
- Gates (real exit codes):
  - `ruff check` on the touched files: 0
  - `ruff format --check` on the touched files: 0
  - `uv run mypy -p ops`: 0
  - `uv run pytest -q tests/ops/`: 0 (2,669 passed, 2 skipped: the two web-build tests, which need npm and `web/node_modules`)
  - `make docs-check`: 0

## Effect on the eighth re-cut's verdicts

None. The walk's order is unchanged. V1 checks the identical artifact set, now with no double fetch: V1's
`artifacts_fetched` would read 464,973 instead of 474,189. No other check reads V1's selection. V1 passed on the
eighth re-cut, and it still fails if and only if a checked artifact mismatches or is unfetchable.

Scope: edits are confined to `_walk_sorted`'s docstring and `check_v1`'s S-mode selection, so this does not collide
with PR #609's `run_suite` → `run_check`/`assemble_suite` refactor.

Requirement ids: SIG-REL-007 (V1), G3 §5.5 V1 (sampling rule unchanged).

🤖 Generated with [Claude Code](https://claude.com/claude-code)
