# D-P37.65a-25 (part) — the GQ-10 / GQ-14 / GQ-27 release-tree scans stream

## Why

On 2026-12-06T18:34Z the operator chose "Bind a real report" for V15 (signed in `2fb1934a`). Under that decision, a PR
must fix the GQ-10 and GQ-27 whole-tree sorts before the ninth cut. After the cut, `sig-ops quality run --placement R`
produces the `sig.quality-report/1` that is bound to `release verify`.

Three `ops/quality.py` scans each built `sorted(scan_dir.rglob(...))` over the whole scan dir before reading a byte:
- GQ-27 over `*`;
- GQ-10 over `*.json`;
- GQ-14 and GQ-10's sites half over `*.jsonl`, through `_iter_site_rows`.

The release tree has ~1.3M files. That is a sorted list of ~1.3M `Path` objects per scan, the same full-list pattern
P37.65a finding 5 removed from the verify suite. GQ-27 also kept every violation string, though the report carries
only 50.

## What

`ops/src/ops/quality.py`:
- **`_walk_sorted(root, keep)`** is a lazy, iterative depth-first walk. It holds only the open directories' listings,
  one `os.scandir` listing at a time, sorted by bare name.
  - `sorted()` over `Path` objects compares their parts lists, so this walk yields exactly the order
    `sorted(rglob)` gave: a directory's subtree ranks at its own name, so `a/…` comes before `a-x` and `a.json`.
  - Note: the `name + "/"` sort key in `release_verify._walk_sorted` does *not* reproduce that order when a sibling
    name contains a character below `/` (such as `-`, `+` or `,`). A mutation test here shows the difference. This PR
    does not touch V4/V5/V11/V13.
  - Membership matches Python 3.12 `rglob`: hidden files are included, a symlinked directory is yielded but never
    descended, and symlinks (including broken ones) are yielded as files.
- **`_iter_site_rows`** reads JSONL one physical line at a time, then re-splits each line with `str.splitlines`. Row
  boundaries are therefore identical to the old `read_text().splitlines()`, including a raw U+2028 inside a row.
- **GQ-27** keeps the first `_GQ27_VIOLATION_SAMPLE` (50) violation strings, in the same order, plus an exact
  `violation_count`/`measured`. `_gq27_candidate` applies `PurePath.suffix`'s rule to the bare name before a `Path` is
  built, so `.json` and `x.` are excluded as before.
- **GQ-10** walks `*.json` lazily. Its `"dossier" in str(path)` filter sees the same `str(path)` as before.

**Intended difference:** a real *directory* whose name ends in `.json`/`.jsonl` (or `.md`/`.txt`/`.html` for GQ-27)
is now walked. Before, the scan passed it to `read_text` and crashed with an uncaught `IsADirectoryError`.

No registry, threshold, mode or outcome change. D-P37.65a-25 stays OPEN, because the GQ-20 first-release ADR and the
bound R report are still owed.

## Evidence

- `tests/ops/test_quality_scan_streaming.py` (new, 12 tests):
  - `_walk_sorted` equals `sorted(rglob(p))` in order, membership and `str()` for `*`, `*.json` and `*.jsonl`, on a
    fixture with sibling names that sort differently as strings than as path parts (`a`, `a-x`, `a b`, `a.d`, `A`,
    `_z`, `~t`, `.hid`), plus symlinked files and directories, non-UTF-8 files, malformed JSON, CRLF and U+2028.
  - GQ-27 equals a verbatim copy of the pre-change `eval_gq27`, with more than 50 violations so the sample cap is
    exercised.
  - GQ-10 and GQ-14 equal their pre-change code path, with the two seams swapped back to `sorted(rglob)` and
    `read_text().splitlines()`.
  - GQ-10's order-dependent `skipped_not_evaluable` list and worst-ratio tie-break are pinned literally.
  - Memory shape: after the first yielded file only three listings exist (root plus depth), not 61. `Path.rglob` is
    patched to raise, and no scan calls it.
  - Mutation check (run by hand, not committed): with the `release_verify`-style `name + "/"` key, 4 of the 12 tests
    fail.
- Gates (real exit codes):
  - `ruff check` and `ruff format --check` on the touched files: 0 and 0.
  - `mypy -p ops -p exports`: 0 (199 files).
  - `pytest tests/ops` plus the `tests/exports/test_quality_*` and `tests/db/test_quality_probe.py` files:
    exit 1, with 2,750 passed, 2 skipped and 3 errors. The 3 errors are `tests/db/test_quality_probe.py`'s Docker-backed spine tests: they failed at testcontainers network creation with "all predefined address pools have been fully subnetted", a host Docker limit, before any test body ran. They exercise the spine evaluators, not the file scans changed here. Of these, `tests/ops/test_quality_*` (including the 12 new tests) all passed.
  - `make docs-check`: exit 0.
- Benchmark on a synthetic 50,000-file release-shaped tree, in the gitignored `docs/build/logs/` (since deleted):
  - 20k record-page dirs, 25k sharded JSON, 3k dossier docs, 10 `sites.jsonl`, plus assets and prose.
  - Each evaluator ran in its own process, old and new interleaved, 3 rounds; the first round was cold.
  - Result digests (sha256 of the `Measurement`) are identical old vs new for all three checks.

| check | wall, old (median) | wall, new (median) | peak RSS, old | peak RSS, new |
|---|---|---|---|---|
| GQ-10 | 1.81 s | 1.18 s | 69 MB | 31–33 MB |
| GQ-14 | 0.76 s | 0.48 s | 37–38 MB | 28 MB |
| GQ-27 | 2.30 s | 1.72 s | 135 MB | 30–31 MB |

Importing `ops.quality` alone costs ~23 MB RSS. Above that baseline, GQ-27 fell from ~112 MB to ~8 MB, and the old
figure grows with the file count. Extrapolating linearly to ~1.3M files, the old GQ-27 would hold roughly 2.9 GB of
`Path` objects (an estimate, not measured). The new walk's resident set is bounded by the largest directory's
fan-out. No quality run touched the real release tree.

Requirement ids: SIG-CONF-007 (V15's gate input), SIG-REL-007 (V15), ADR-154 decision 4, ADR-204 (unchanged outcome
vocabulary), SIG-ENG-042 (offered/evaluated counts unchanged).

🤖 Generated with [Claude Code](https://claude.com/claude-code)
