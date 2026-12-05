# D-P37.65a-27 — V7 served leg: remove only sig-api's declared envelope

## Why

`check_v7` compared each served `r/<pub>/api/` document with its release file as raw canonical JSON. sig-api always adds a
`basis` block (`BasisLabelMiddleware`) and re-stamps `release` with the registry identity (`_serve_document`;
`as_of_world` at date grain). So V7 could never pass against a real API: on the D-P37.65a-1 #6 candidate
(`p-73cecd76…`) served from a local read-only staging mount, **0 of 731** slice documents compared equal. The p-9624930d
served-parity leg had recorded this as a check-side gap. The test fixture served raw file bytes, so CI never saw it.

Operator answer (2026-12-03): "Fix check, strict + tested (Recommended)".

## What

- `ops/src/ops/release_verify.py`: `_v7_unenvelope` removes exactly two transforms before the compare:
  - `basis`, from the served side only, and only when the file carries none;
  - `release`, after checking that the served block has only `publication_id`/`label`/`as_of_world`, names this
    publication, matches the file's label, and gives the same `as_of_world` (equal, or the date prefix of the file's
    instant). The file's block must itself be a registry identity block naming this publication.
  Everything else stays in the compare. A malformed envelope fails with its own reason. Rows add `failures_total`.
- `tests/ops/test_release_verify.py`: `_ApiFixture(envelope=True, release_over=…)` serves documents the way sig-api does.
- `tests/ops/test_release_verify_b.py`: the envelope passes; a changed value under the envelope fails; a disagreeing label,
  another day, a different instant, another publication and an undeclared key each fail; a `basis` the file carries is
  compared; no envelope is identity.

## Evidence

- `pytest tests/ops/test_release_verify{,_b}.py -k v7`: 16 passed.
- Real API, same #6 mount (sig-api from this branch on 127.0.0.1): **716 of 731** served-equal. The 15 that still fail
  are all `/v1/sources…` documents where the API's alias layer withholds retired-handle text the release files carry
  in plain text: D-P37.65a-26, a real defect V7 now isolates.

## Not in scope

The retired-handle text itself (D-P37.65a-26) is a separate PR.

🤖 Generated with [Claude Code](https://claude.com/claude-code)
