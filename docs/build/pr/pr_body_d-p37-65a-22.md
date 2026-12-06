# D-P37.65a-22 — the release candidate carries its compartment licence index (V8 licence leg)

## Why

On the eighth re-cut (`p-3ea09fc9…`, `sig-2026-12-04.2`), verify V8's licence-index leg skipped. A skip blocks
(SIG-REL-007). The other three V8 legs ran clean.

The leg (`check_v8` leg 2, `ops/src/ops/release_verify.py`) first GETs `/LICENCES.json` from the origin. If that is not
a 200, it looks for `LICENCES.json` or `artifact/LICENCES.json` under `v/<pub>/` and `s/<pub>/`. Neither existed. The
only `LICENCES.json` writer was `ops.publish.write_licence_index`, which `publish-web` calls on the public export
partition (`exports/out/public`). It never runs on the release tree.

Operator decision (GATE DECISIONS row 2026-12-06T18:34Z, signed in `2fb1934a`): "Fix before 9th cut (Recommended)".
The row reads: "(-22) a PR makes the release carry `artifact/LICENCES.json` before the ninth cut".

## What

**One writer, two callers (`ops/src/ops/publish.py`).**
- `write_licence_index` is split into `licence_index_document(manifest)` and `licence_index_bytes(doc)`. The
  document is the same `sig/public-licence-index/1.0.0` schema, with the same fields and the same serialisation.
- `publish-web` still calls `write_licence_index(public_root)`. Its output is unchanged.
- New `public_manifest(manifest)` filters an export manifest to its public artifacts using `classify_compartment`. That is
  the rule `partition_export` applies, and the output has the shape `partition_export` writes, but no bytes are copied.
- New `write_export_licence_index(export_root, out)` produces exactly the bytes `publish-web` would write for that
  export.
- New guard: `licence_index_document` raises `CompartmentLeak` when one compartment's artifacts carry two licences. It
  never labels a merged compartment (ADR-106; ODbL kept separate, §42.3). On the `publish-web` path,
  `assert_public_clean` already rules this out, so behaviour there does not change.

**Seam: `release build` derives it, `release sites` places it.**
- `verb_build` (`ops/src/ops/release_pipeline.py`) already reads the export. After `build_release` it writes
  `work_dir/release/LICENCES.json` (`LICENCE_INDEX_SIDECAR`).
  - The file sits next to `release/build_report.json`, outside every staged namespace.
  - It is not in the release's integrity manifest, the descriptor or the publication id.
  - The build result names it, and the dry-run plan lists it.
- `assemble_site_trees` (`ops/src/ops/site_trees.py`) runs after `release.json`/`provenance.jsonld` are placed. It copies
  the side-car to `{v,s}/<pub>/artifact/LICENCES.json`, the path V8 reads, following the same convention as those two
  files.
  - It unlinks any existing target first, so a dist hardlink is never written through.
  - A tree built without the side-car gets no copy: V8 still records its skip and no index is invented.
  - `trees.{v,s}.licence_index` in the result and journal says which happened.
- `artifact` is already an allow-listed top-level entry in `ops/public_routes.toml`, so V3 is unaffected. No web change:
  the static file is served as-is.

Why this seam:
- It needs no export change and no CLI change. The operator's `cut → build → sites → stage → verify` sequence is
  unchanged.
- It derives from the export manifest the build already has.
- The candidate's index equals the public bucket's for the same export, byte for byte.

**V8 hardening (`check_v8` leg 2).**
- A tree index that is not JSON, or not a JSON object, is now a recorded failure naming the file. Before, it crashed
  the check, which the runner also folded to `fail`.
- No-index is still a skip.
- No-licence and no-attribution compartments still fail.

## Effect on the ninth cut

No fresh export is needed for this change. Any export's `manifest.json` already carries per-artifact `compartment` and
`license`. The index appears on the next `sig-ops release build` + `release sites`. The eighth candidate's tree predates
the side-car, so it would still skip. A fresh export happens before the ninth cut anyway, under ADR-259 / the re-key.

## Evidence

New `tests/ops/test_release_licence_index.py` (13 tests):
- **Same bytes as `publish-web`.** `write_export_licence_index` equals `partition_export` + `write_licence_index` over
  the mixed national fixture: CC-BY graph, separate ODbL `osm_physical` with the OSM attribution, CC-BY-SA `portal`. The
  mixed-licence `web/map.json` and the UNDETERMINED stray are absent. `public_manifest` equals the partition's manifest.
  A merged compartment refuses.
- **Build side-car.** A real `verb_build` writes `release/LICENCES.json` with the `sig_graph` and `metadata` entries.
  The bytes equal `publish-web`'s, and the stage plan does not carry the side-car itself.
- **Sites placement.** `assemble_site_trees` places byte-identical copies in both trees without touching the dist's
  hardlinked file, and both copies enter the stage plan. With no side-car, no copy and `licence_index: null`.
- **V8 on the suite candidate.** Planted index and origin override removed, real derived index placed: V8 `pass`, with
  `licence_index = v/<pub>/artifact/LICENCES.json`, 2 compartments and no skipped legs. Without an index: `skip`.
  Malformed (`{not json`, `[]`, no compartments, licence-less compartment): `fail`, with no skip.

Gates (real exit codes):
- `uv run pytest tests/ops tests/exports`: 4176 passed, 2 skipped (web-build env absent locally; covered by the CI `web`
  job). Exit 0.
- `ruff check` + `ruff format --check` on the touched files: exit 0.
- `uv run mypy -p ops`: no issues in 104 source files. Exit 0.
- `make docs-check`: exit 0.

D-P37.65a-22 stays OPEN until its done-when holds on a real candidate ("V8 reads a compartment licence index over the
candidate … and the leg passes"). The ninth cut's suite is that verification.

🤖 Generated with [Claude Code](https://claude.com/claude-code)
