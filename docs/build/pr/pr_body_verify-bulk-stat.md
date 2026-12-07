# D-P37.65a-1 — release verify: staged==built from one prefix listing (not ~465k serial stats)

## Why

`sig-ops release verify` checks that every staged object equals the built bytes. It did this with one
`store.stat("staged/<path>")` per artifact in `integrity_manifest.json`, one after another. On `GcsStore` each stat
is one HTTP metadata GET, measured at about 220 ms. A national release has about 465k artifacts:

    220 ms × ~465,000 ≈ 102,000 s ≈ 28 h

That leg alone was blocking the D-P37.65a-1 release.

## What

- `ops/src/ops/release_pipeline.py`: new `_staged_listing(store, artifacts)`. When the store has the bulk
  `details(prefix)` listing (already on the `Store` protocol, `LocalDirStore` and `GcsStore` since D-P37.65a-3),
  it lists each narrowest `staged/<ns>/<pub>/` prefix the manifest names once, and returns name → metadata.
  Prefixes nested under a shorter one are skipped. The verify loop reads `md5Hash` from that map.
  - A store without a callable `details` (test fakes with only `stat`) returns `None`, and the loop uses today's
    per-object `stat`.
  - Semantics are unchanged. An artifact absent from the listing counts as missing, exactly like a `None` stat; a
    different md5 counts as mismatched. `missing`, `mismatched` and `artifacts_checked`, the result and the event
    detail fields are the same lists and counts. The work-tree read and `_md5_b64` are untouched. Nothing else in
    verify changed.
- `ops/src/ops/gcs.py`: `list_object_details` pins `maxResults=1000` (the API maximum and default) next to its
  existing `fields=items(name,md5Hash,size),nextPageToken`. Auth, retry and timeout go through the same `_request`
  path as before.

Cost on GCS: about 465 paged list calls (465k ÷ 1000) instead of about 465k metadata GETs.

## Tests (`tests/ops/test_release_verify.py`, no network)

- `test_verify_listing_path_equals_per_object_stats`: a real fixture candidate with one staged object deleted
  and one rewritten. The bulk path and the stat-only fallback return identical results (equal, missing, mismatched).
  The bulk path makes zero stats; the fallback stats every artifact in manifest order.
- `test_verify_listing_green_on_an_honest_candidate`: an untampered candidate verifies on the bulk path.
- `test_staged_listing_lists_the_narrowest_prefixes_once`: prefix selection, coverage collapse, and `None` for an
  empty manifest or a store without `details`.
- `test_gcs_store_details_paginates_with_the_pinned_fields`: `GcsStore` over a fake opener. Two pages, the
  `fields`, `maxResults` and `pageToken` params, the store prefix stripped, and no metadata GETs.
- `test_verify_over_gcs_lists_instead_of_a_get_per_artifact`: verify over `GcsStore` with a paged fake API makes
  0 metadata GETs and fewer list calls than artifacts, and reaches the same verdict as the per-object path, which
  makes one GET per artifact.
