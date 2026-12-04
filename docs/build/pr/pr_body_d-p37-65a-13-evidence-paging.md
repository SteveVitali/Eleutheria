# D-P37.65a-13 (part) — evidence artifact claims list paginates

## Why

The D-P37.65a-1 live-5 fifth re-cut's V11 found 34 pages over 1 MB, all one template: `/evidence/artifact/<handle>/` (17 routes in each of v/ and s/, up to 81,509,717 B). The largest lists 463,832 items, unpaginated. The operator chose on 2026-12-02 to fix the pages over 1 MB and to have an ADR drafted for the smaller overages (that ADR is not in this PR; no ceiling changes here).

## What

- The claims list shows 200 claims per page: page 1 on the artifact page, later pages at `/evidence/artifact/<handle>/claims/page/<n>/`. Every claim stays reachable with JavaScript off. The existing `/evidence/**` T1 registry row covers the new route.
- `claimsForArtifact` groups the statement index once instead of scanning every statement per page.

## Verification

- `vitest run`: 1,440 passed, with three new paging cases. `astro check`: 0 errors. `check:paths`, `check:figures`, `check:dsrc`, `check:copy`, `check:lexicon`, `check:dom`, `check:snapshot`, `check:tokens` pass on a fixture build.
- No fixture artifact has a second claims page, so a scratch build with the minimum page count forced to 2 was used to exercise the route: 8 continuation pages rendered, were classified in `page-types.json`, and linked back. That edit is not in this PR.

Not verified: page sizes over a real export, and the other 129 evidence pages over the ceiling (some may shrink with this change). e2e and `check:perf` were left to CI. The contradictions list on the same page is still unpaginated.

🤖 Generated with [Claude Code](https://claude.com/claude-code)
