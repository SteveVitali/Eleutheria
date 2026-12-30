// SPDX-License-Identifier: Apache-2.0
// Copyright (C) 2026 The SIG project. Code is Apache-2.0; data and documentation
// carry per-artifact licences — see LICENSE and docs/2_canonical_design_spec.md §42.
// D-P37.68d-3 (W6, operator decision "Tree + paginate", 2026-12-23): the
// listing pagination helper, and the national-scale bound — with a synthetic
// 5,599-row index (the 2026-12-23 export's level mix) no listing page renders
// more than LISTING_PAGE_SIZE rows, the grouped index renders countries + first-level
// subdivisions only, and every row stays reachable.
import { describe, expect, it } from "vitest";
import {
  LISTING_PAGE_SIZE,
  continuationPages,
  listingPage,
  listingPageCount,
  listingPageHref,
} from "../../src/lib/listing-pages";
import {
  CHILDREN_INLINE_MAX,
  INDEX_TREE_MAX_DEPTH,
  SORT_KEYS,
  FACET_DIMS,
  azGroups,
  azListingRows,
  facetListingRows,
  facetValues,
  groupIndex,
  groupedListingRows,
  indexFigureSpecs,
  inlineChildren,
  isKeyedIndexRow,
  placeListings,
  sortListingRows,
} from "../../src/lib/dossier-index";
import type { ListingRow } from "../../src/lib/dossier-index";
import type { DossierIndexRow } from "../../src/lib/data";
import { getDossierIndex } from "../../src/lib/data";

describe("listing-pages helper", () => {
  it("counts pages at 20 rows a page; an empty listing is one page", () => {
    expect(LISTING_PAGE_SIZE).toBe(20);
    expect(listingPageCount(0)).toBe(1);
    expect(listingPageCount(1)).toBe(1);
    expect(listingPageCount(20)).toBe(1);
    expect(listingPageCount(21)).toBe(2);
    expect(listingPageCount(2871)).toBe(144);
    expect(listingPageCount(7, 3)).toBe(3);
    expect(() => listingPageCount(5, 0)).toThrow();
  });

  it("emits continuation routes only for n ≥ 2", () => {
    expect(continuationPages(0)).toEqual([]);
    expect(continuationPages(20)).toEqual([]);
    expect(continuationPages(21)).toEqual([2]);
    expect(continuationPages(50)).toEqual([2, 3]);
  });

  it("slices pages with 1-based row ranges, order kept", () => {
    const rows = Array.from({ length: 250 }, (_, i) => i);
    const p1 = listingPage(rows, 1, 100);
    expect(p1).toMatchObject({ page: 1, pages: 3, total: 250, first: 1, last: 100 });
    expect(p1.items[0]).toBe(0);
    const p3 = listingPage(rows, 3, 100);
    expect(p3).toMatchObject({ page: 3, pages: 3, first: 201, last: 250 });
    expect(p3.items).toEqual(rows.slice(200));
    const all = [1, 2, 3].flatMap((n) => listingPage(rows, n, 100).items);
    expect(all).toEqual(rows);
  });

  it("an empty listing is one empty page; out-of-range pages throw", () => {
    expect(listingPage([], 1)).toEqual({ items: [], page: 1, pages: 1, total: 0, first: 0, last: 0 });
    expect(() => listingPage([1, 2], 2)).toThrow();
    expect(() => listingPage([1, 2], 0)).toThrow();
  });

  it("page 1 is the listing's own URL; n ≥ 2 is <base>/page/<n>/", () => {
    expect(listingPageHref("dossier/sort/name", 1)).toBe("dossier/sort/name/");
    expect(listingPageHref("dossier/sort/name", 2)).toBe("dossier/sort/name/page/2/");
    expect(listingPageHref("/dossier/a-z/o/", 12)).toBe("dossier/a-z/o/page/12/");
  });
});

// --- The synthetic national index (the 2026-12-23 export's level mix) -------

function syntheticNationalIndex(): DossierIndexRow[] {
  const rows: DossierIndexRow[] = [];
  const row = (r: Partial<DossierIndexRow> & { jkey: string; slug_path: string; name: string }) =>
    ({
      slug: r.slug_path,
      subject_label: `Surveillance infrastructure — ${r.name}`,
      jurisdiction: r.jkey,
      asOf: { system_from: "2026-12-23T00:00:00Z", valid_from: "2026-12-23T00:00:00Z" },
      display_name: r.name,
      records: 10,
      sources: { count: 2, top: ["a", "b"] },
      ...r,
    }) as unknown as DossierIndexRow;
  // 71 countries (the US + 70 others).
  rows.push(row({ jkey: "iso3166-1:US", slug_path: "usa", name: "United States", level: "country" }));
  const others = Array.from({ length: 70 }, (_, i) => `C${String(i).padStart(2, "0")}`);
  for (const c of others) {
    rows.push(row({ jkey: `iso3166-1:${c}`, slug_path: c.toLowerCase(), name: `Country ${c}`, level: "country" }));
  }
  // 202 admin-1: 56 US states/territories + 146 non-US subdivisions.
  const states = Array.from({ length: 56 }, (_, i) => `S${String(i).padStart(2, "0")}`);
  for (const s of states) {
    rows.push(row({
      jkey: `iso3166-2:US-${s}`, slug_path: `usa/${s.toLowerCase()}`, name: `State ${s}`,
      level: "state_province", parent_jkey: "iso3166-1:US", parent_slug_path: "usa",
    }));
  }
  for (let i = 0; i < 146; i++) {
    const c = others[i % others.length];
    rows.push(row({
      jkey: `iso3166-2:${c}-${i}`, slug_path: `${c.toLowerCase()}/r${i}`, name: `Region ${i}`,
      level: "state_province", parent_jkey: `iso3166-1:${c}`, parent_slug_path: c.toLowerCase(),
    }));
  }
  // 2,455 counties + 2,871 places — the registry parent of both is the state.
  for (let i = 0; i < 2455; i++) {
    const s = states[i % states.length];
    rows.push(row({
      jkey: `us.census.geoid.county:${10000 + i}`, slug_path: `usa/${s.toLowerCase()}/county-${i}`,
      name: `${String.fromCharCode(65 + (i % 26))}county ${i}`, level: "county",
      parent_jkey: `iso3166-2:US-${s}`, parent_slug_path: `usa/${s.toLowerCase()}`,
    }));
  }
  for (let i = 0; i < 2871; i++) {
    const s = states[i % states.length];
    rows.push(row({
      jkey: `us.census.geoid.place:${1000000 + i}`, slug_path: `usa/${s.toLowerCase()}/place-${i}`,
      name: `${String.fromCharCode(65 + (i % 7))}place ${i}`, level: "municipality",
      parent_jkey: `iso3166-2:US-${s}`, parent_slug_path: `usa/${s.toLowerCase()}`,
      sources: { count: 1, top: ["a"] },
    }));
  }
  return rows;
}

/** Every page of a listing: within the page size each, together exactly the listing in order. */
function expectBoundedPages(listing: ListingRow[]): void {
  const pages = listingPageCount(listing.length);
  const seen: ListingRow[] = [];
  for (let n = 1; n <= pages; n++) {
    const p = listingPage(listing, n);
    expect(p.items.length).toBeLessThanOrEqual(LISTING_PAGE_SIZE);
    seen.push(...p.items);
  }
  expect(seen).toEqual(listing);
}

describe("national scale (5,599 rows): every page is bounded, every row reachable", () => {
  const rows = syntheticNationalIndex();
  const keyed = rows.filter(isKeyedIndexRow);

  it("builds the export's level mix", () => {
    expect(rows.length).toBe(5599);
    const by = (l: string) => rows.filter((r) => r.level === l).length;
    expect([by("country"), by("state_province"), by("county"), by("municipality")]).toEqual([71, 202, 2455, 2871]);
  });

  it("/dossier/ renders countries + first-level subdivisions only (273 rows)", () => {
    const shown = groupedListingRows(groupIndex(rows), INDEX_TREE_MAX_DEPTH);
    expect(shown.length).toBe(273);
    expect(shown.every((r) => r.row.level === "country" || r.row.level === "state_province")).toBe(true);
    // The page's figures[] registry covers the shown rows only.
    const specs = indexFigureSpecs(keyed, new Set(shown.map((r) => r.row)));
    const rowIds = new Set(specs.map((s) => s.id.split("-")[0]));
    expect(rowIds.size).toBe(273);
  });

  it("every row not on /dossier/ is a registry child of a row that is (its dossier lists it)", () => {
    const shown = new Set(groupedListingRows(groupIndex(rows), INDEX_TREE_MAX_DEPTH).map((r) => r.row.jkey));
    const hidden = keyed.filter((r) => !shown.has(r.jkey));
    expect(hidden.length).toBe(2455 + 2871);
    expect(hidden.filter((r) => !shown.has(r.parent_jkey ?? ""))).toEqual([]);
  });

  it("sort listings: every page within the page size, all 5,599 rows across the pages", () => {
    for (const key of SORT_KEYS) {
      const listing = sortListingRows(rows, key);
      expect(listing.length).toBe(5599);
      expectBoundedPages(listing);
    }
  });

  it("A–Z letters: every page within the page size, every row under exactly one letter", () => {
    let total = 0;
    for (const letter of azGroups(rows).keys()) {
      const listing = azListingRows(rows, letter);
      total += listing.length;
      expectBoundedPages(listing);
    }
    expect(total).toBe(5599);
  });

  it("facet values: every page within the page size", () => {
    for (const dim of FACET_DIMS) {
      for (const value of facetValues(rows, dim)) expectBoundedPages(facetListingRows(rows, dim, value));
    }
    expect(facetListingRows(rows, "level", "place").length).toBe(2871);
  });
});

describe("places under one dossier", () => {
  const rows = syntheticNationalIndex();

  it("lists every child of a parent with too many to name on its own page", () => {
    const listings = placeListings(rows);
    const texas = listings.get("usa/s01")!;
    const children = rows.filter((r) => r.parent_slug_path === "usa/s01");
    expect(children.length).toBeGreaterThan(CHILDREN_INLINE_MAX);
    expect(new Set(texas.map((r) => r.row))).toEqual(new Set(children));
    expectBoundedPages(texas);
    // A country with two regions keeps them on its own page.
    expect(listings.has("c00")).toBe(false);
  });

  it("names a short child list whole, and a long one by most records", () => {
    const short = [{ records: 0 }, { records: 5 }];
    expect(inlineChildren(short).map((x) => x.ci)).toEqual([0, 1]);
    const long = Array.from({ length: 40 }, (_, i) => ({ records: i % 20 }));
    const shown = inlineChildren(long);
    expect(shown.length).toBe(CHILDREN_INLINE_MAX);
    expect(shown.slice(0, 3).map((x) => x.ci)).toEqual([19, 39, 18]);
    expect(inlineChildren(long.map(() => ({ records: 0 })))).toEqual([]);
  });
});

describe("fixture corpus", () => {
  const rows = getDossierIndex();
  it("the sort listing is the grouped tree in render order (US, other countries, demos)", () => {
    const listing = sortListingRows(rows, "name");
    expect(listing.length).toBe(rows.length);
    const order = listing.map((r) => r.group);
    expect(order.indexOf("other")).toBeGreaterThan(order.lastIndexOf("us"));
    if (order.includes("demo")) expect(order.indexOf("demo")).toBeGreaterThan(order.lastIndexOf("other"));
  });

  it("names the fixture rows the shown rows' dossier pages do not list (no-page registry parent)", () => {
    // In the fixture, Norman's registry parent is a no-page county, so the
    // grouped tree climbs it under Oklahoma — but Oklahoma's dossier lists the
    // county (a named absence), not Norman. It stays reachable by the A–Z
    // directory, the level facet and search. The real export parents every
    // US place on its state, so this set is empty there.
    const shown = new Set(groupedListingRows(groupIndex(rows), INDEX_TREE_MAX_DEPTH).map((r) => r.row.jkey));
    const keyed = rows.filter(isKeyedIndexRow);
    const notListed = keyed.filter((r) => !shown.has(r.jkey) && !shown.has(r.parent_jkey ?? "")
      && !keyed.some((p) => p.jkey === r.parent_jkey));
    expect(notListed.map((r) => r.jkey)).toEqual(["us.census.geoid.place:4055000"]);
    const az = azListingRows(rows, "n").map((r) => r.row.jkey);
    expect(az).toContain("us.census.geoid.place:4055000");
  });
});
