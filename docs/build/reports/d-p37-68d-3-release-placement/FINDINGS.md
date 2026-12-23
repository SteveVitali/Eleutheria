# D-P37.68d-3 — release chain on a placement-on export: findings and status

The tenth release candidate is the first built from a placement-on national export
(40,191 registry keys: 239 country, 4,088 state/province, 3,235 county, 32,629
municipality). The ninth was placement-off (58 unkeyed dossiers), so none of the
paths below ran at scale. On 2026-12-23 the operator chose "Validate export, fix
chain (Recommended)": GCE-11 attempt 9 runs as an export check with no cut that
day; the release chain is fixed first, then one fresh export + same-day cut.

Sources: two read-only shadow audits (export stages after the per-dossier slices;
the release chain on placement-on data), each finding re-checked in code here
before it is marked confirmed.

| # | Finding | Status |
|---|---|---|
| R1 | Keyed release dossier pages linked ancestors/children as `/dossier/<slug>/` — not in the release tree, not on the link crawl's allow-list — so `validate_release` reports the release incomplete; registry children with no page were linked too | **Fixed** `d98c1935` (in-tree `/r/<pub>/dossier/<slug>/`, minted-only; keyed fixture with chain + children: `incomplete` before, `complete` after) |
| W1 | Web data layer re-read the national corpus per page: `getDossiers()` walked every `web/dossiers/*.json` per call (each dossier page calls it), `getDossierIndex()` / `getJurisdictionKeyMap()` re-parsed per call, `getMapSites()` re-filtered the national map layer per call | **Fixed** (memoised per build + data root; callers get fresh arrays) |
| W2 | Each dossier page and each map-embed doc rebuilt the whole sites model (all map sites × all dossiers); map-embed also filtered every site list and searched every dossier per doc | **Fixed** (`lib/sites-model.ts`: one model per build; sorted-range subtree lookup; slug map) |
| W3 | Every map-embed doc embeds `jurisdictionHrefs` for every registry key (~40k entries, ~2 MB/doc) — tens of GB per dist at ~40k drawn-map dossiers | **Open — design**: the island needs hrefs for records it shows; options are a subtree + chain map per doc, or one shared hrefs artifact the island fetches (an island change) |
| W4 | `/artifact/` route serves `web/dossier_sources/<slug>.json` but not `web/dossiers/<slug>.json`, which every placed dossier's figures cite (V5 dead links, V6) | **Fixed** (route enumerates the per-dossier files the export ships; payload = the policy-applied dossier) |
| W4b | 103 registry slug paths carry non-ASCII letters (`usa/nm/doña-ana-county-35013`, Puerto Rico municipios, …): the artifact route and the figure-admission patterns (`figures.ts` + its pinned twin in `scripts/check-figures.mjs`) accepted only `[a-z0-9-]` | **Fixed** (Unicode-aware `\p{L}\p{N}` patterns; route resolves by exact slug lookup). Not yet checked: Astro route params, link hrefs and the V5/V6 crawlers on non-ASCII paths |
| W5 | `web/unplaced.json`, `…/runs.jsonl.gz`, `/figures/dossier/<slug>.svg` linked but not published by the dist | **Confirmed + fixed**: the artifact payload switch had no `web/unplaced.json` case (listed, then filtered out of the route); the dist copied only tiles. Now the unplaced report is served, and manifest-listed `web/figures/dossier/**.svg` + `web/dossier_sources/**.runs.jsonl.gz` are copied to `/artifact/<export-path>` (`/figures/` is not on `ops/public_routes.toml`; the SVG links — exporter twin + web twin — move to `/artifact/web/figures/dossier/`) |
| W6 | Unpaginated dossier listings (`/dossier/`, `/dossier/sort/<key>/`, `/dossier/a-z/*`, `/dossier/by/*`) at ~40k rows exceed the 150 KiB page budget (V11) | Open — to verify |
| W7 | Route volume: ~12+ routes per dossier (page, print, json, downloads, sites, sites pages + csv, sources + pages + sort keys, map-embed, disagreements place) — page count and dist disk depend on how many keys get pages; measure from attempt 9's real `web/dossiers/index.json` | Open — measure |
| W8 | Astro heap (12 GB cap) holding ~40k dossiers + ~40k dossier-sources docs | Open — measure after W1–W3 |
| S1 | Stage: ~2.3M+ objects vs the ninth's 1.33M; each resume re-hashes every file | Open — estimate |
| V1 | Verify: V7 per-dossier API GETs + a quadratic list filter (`release_verify.py:2707`) | Open — minor |
| Q1 | GQ-10 worst-ratio across ~160k scanned docs could stop before verify | Open — needs data |
| E1 | Export: `dossier_sources.py` `weight_scoped` full scan per dossier (~30–45 min national) | **Fixed** (per-render claim_id index; parity test vs the full scan) |
| E2 | Export memory after the slice loop: dead national locals held (`_map_rows`, `stmt_rows_by_comp`, `page_sightings`, `_slice_index`); tiles parse `sites.geojson` 3×; manifest decodes every national `.jsonl` | **Partly fixed**: the four dead working sets are released after their last use; tiles' triple parse and the manifest decode remain (attempt 9 shows whether they bite) |
