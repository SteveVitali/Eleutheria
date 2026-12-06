# D-P37.65a-23 (part) — V9's 0-dossier leg records a skip, not a vacuous pass

## Why

On the eighth re-cut, `check_v9` (`ops/src/ops/release_verify.py`) found 0 keyed dossiers. The export was not
placement-bound, so `artifact/web/dossiers/` held only `index.json`, and the per-dossier recompute leg checked nothing.
It recorded no skip, so that leg counted as a pass. Under SIG-ENG-042 ("no vacuous pass") that is wrong. On that cut
V9 already reported `skip`, but only because no `covers` oracle was supplied. With an oracle supplied and 0 dossiers,
V9 would have reported `pass` without checking a single dossier rollup.

Operator decision, 2026-12-06T18:34Z, signed in `2fb1934a` (GATE DECISIONS row D-P37.65a-1, dispositions of
-22..-25): "Waive + fix the vacuous leg (Recommended)". V9 is waived under Class S for this first release and disclosed
in the HG-11 readout. A PR makes the 0-dossier leg record a skip, not a pass. -23 stays OPEN.

## What

`check_v9`, the per-dossier leg only:
- When `dossiers_checked == 0`, the leg adds a skip: "0 keyed dossiers to check — no
  `artifact/web/dossiers/<slug-path>.json` (export not placement-bound); the per-dossier rollup/geolocated recompute
  leg is unevaluable".
- The existing `_aggregate` folds V9's status from its legs: any fail gives `fail`, otherwise any skip gives `skip`.
  This matches SIG-REL-007's "any failure or skip blocks promotion". A 0-dossier V9 now blocks unless it is waived.
- No change when dossiers are present, and no change to the null-island, range, axis-swap, out-of-boundary or
  disclosed-conflict legs.
- The change stays inside `check_v9`, so it does not touch PR #609's `run_suite` refactor.

No ADR is needed: the change brings V9 in line with SIG-REL-007 and SIG-ENG-042, and no documented contract (G3 §5.5
V9 row, P35.58 deliverable 4) describes a pass on an empty dossier set. `docs/tickets/DEFERRALS.md` is unchanged and
-23 stays OPEN. The boundary oracle, the HG-03 flips and the placement-bound export are still owed.

## Evidence

New tests in `tests/ops/test_release_verify_b.py`:
- `test_v9_green_with_keyed_dossiers_records_no_dossier_skip`: with dossiers present the result is unchanged
  (`pass`, `dossiers_checked > 0`, no skipped legs).
- `test_v9_skips_when_there_are_no_keyed_dossiers`: the eighth-cut shape (only `dossiers/index.json`) gives V9 `skip`,
  with exactly one skip leg carrying the reason, and no failures.
- `test_v9_skips_on_zero_dossiers_even_with_a_covers_oracle`: with an oracle injected and the point inside its
  boundary, the empty dossier set alone makes V9 `skip`. Before this change it was `pass`.
- `test_v9_still_fails_on_zero_dossiers_when_another_leg_fails`: a null-island point with 0 dossiers still gives
  `fail`.

No existing test changed. Every fixture that runs V9 or the whole suite builds through `_build_candidate`, which ships
the keyed `web/dossiers/unplaced.json`. That covers `tests/ops/test_release_verify*.py`, `test_release_classify.py`'s
green suite and `tests/e2e/test_release_verify_composed.py`, so none of them depended on the vacuous pass.

Against the pre-fix `check_v9`, the three zero-dossier tests fail (the third because no skip leg is recorded; its
status was already `fail`). The other V9 tests pass both before and after.

Gates, with real exit codes:
- `uv run ruff check` and `uv run ruff format --check` on the touched files: 0.
- `uv run mypy -p ops`: 0 (no issues in 104 source files).
- `uv run pytest -q tests/ops/`: 0. 2668 passed and 2 skipped. Both skips are the web-build tests in
  `test_publish.py`, which need npm.
- `make docs-check`: 0.

🤖 Generated with [Claude Code](https://claude.com/claude-code)
