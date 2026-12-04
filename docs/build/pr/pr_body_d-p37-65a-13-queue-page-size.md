# D-P37.65a-13 (part) — research-queue pages at 20 cards

## Why

SIG-RQ-004 (MUST) bounds queue pages at ≤ 50 cards **and** ≤ 150 KiB. On the D-P37.65a-1 live-5 fifth re-cut, 5,297 research-queue pages exceeded 153,600 B (max 295,384 B on the s/ queue index). Measured on #5's pages, a card is ~3.7–4.7 KB and the index's chrome and facets ~44 KB. Operator choice, 2026-12-02: smaller pages, 20 cards.

## What

`QUEUE_PAGE_SIZE` 50 → 20 (`web/src/lib/queue-hub.ts`); the unit test pins 20 and the ≤ 50 bound.

## Verification

`vitest run`: 1,437 passed. `astro check`: 0 errors. `check:figures`, `check:copy`, `check:paths`, `check:feeds` pass on a fixture build.

Not verified: the page sizes themselves. The ~138 KB worst case is an estimate from #5's pages (largest shape: 36,455 B before the cards, 7,362 B after, 4,729 B per card); the next suite measures it. Roughly 2.5× as many queue pages are built.

🤖 Generated with [Claude Code](https://claude.com/claude-code)
