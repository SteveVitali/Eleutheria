// SPDX-License-Identifier: Apache-2.0
// Copyright (C) 2026 The SIG project. Code is Apache-2.0; data and documentation
// carry per-artifact licences — see LICENSE and docs/2_canonical_design_spec.md §42.

/**
 * D-P37.68d-3 (W6, operator decision "Tree + paginate", 2026-12-23) — the
 * path pagination the dossier listing routes share (`/dossier/sort/<k>/`,
 * `/dossier/a-z/<letter>/`, `/dossier/by/<dim>/<value>/`).
 *
 * Page 1 stays at the listing's own URL; page n ≥ 2 lives at
 * `<listing>/page/<n>/` — the same scheme `SourcePager` links and
 * `entity/[type]/page/[n]` emits. An empty list is ONE empty page and mints
 * no continuation route. Pure: no data seams, no `withBase` (callers join
 * the returned site-relative path under the configured base).
 */

/** Rows per listing page — the K9 §6.1 / SIG-UI-070 static-list size. */
export const LISTING_PAGE_SIZE = 100;

export interface ListingPage<T> {
  /** The rows this page renders, in the listing's own order. */
  items: T[];
  /** 1-based page number. */
  page: number;
  /** Total pages (≥ 1 — an empty listing is one empty page). */
  pages: number;
  /** Total rows across every page. */
  total: number;
  /** 1-based index of this page's first row (0 when the page is empty). */
  first: number;
  /** 1-based index of this page's last row (0 when the page is empty). */
  last: number;
}

function assertSize(size: number): void {
  if (!Number.isInteger(size) || size < 1) {
    throw new Error(`listing-pages: page size must be a positive integer, got ${size}`);
  }
}

/** How many pages `total` rows take (≥ 1). */
export function listingPageCount(total: number, size: number = LISTING_PAGE_SIZE): number {
  assertSize(size);
  return Math.max(1, Math.ceil(Math.max(0, total) / size));
}

/** One page of `rows`. Throws on a page outside `1…pages` — a route never
 *  renders a page the listing does not have. */
export function listingPage<T>(
  rows: readonly T[],
  page: number,
  size: number = LISTING_PAGE_SIZE,
): ListingPage<T> {
  const pages = listingPageCount(rows.length, size);
  if (!Number.isInteger(page) || page < 1 || page > pages) {
    throw new Error(`listing-pages: page ${page} is outside 1…${pages}`);
  }
  const start = (page - 1) * size;
  const items = rows.slice(start, start + size);
  return {
    items,
    page,
    pages,
    total: rows.length,
    first: items.length > 0 ? start + 1 : 0,
    last: start + items.length,
  };
}

/** The continuation page numbers a listing of `total` rows emits (2…pages;
 *  empty when everything fits on page 1). */
export function continuationPages(total: number, size: number = LISTING_PAGE_SIZE): number[] {
  const pages = listingPageCount(total, size);
  return Array.from({ length: pages - 1 }, (_, i) => i + 2);
}

/**
 * The site-relative path of page `n` of the listing at `base` (no leading or
 * trailing slash, e.g. `dossier/sort/name`): page 1 is the listing's own
 * canonical URL, page n ≥ 2 is `<base>/page/<n>/`.
 */
export function listingPageHref(base: string, n: number): string {
  const b = base.replace(/^\/+|\/+$/g, "");
  return n <= 1 ? `${b}/` : `${b}/page/${n}/`;
}
