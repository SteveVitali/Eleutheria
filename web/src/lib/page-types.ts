// SPDX-License-Identifier: Apache-2.0
// Copyright (C) 2026 The SIG project. Code is Apache-2.0; data and documentation
// carry per-artifact licences — see LICENSE and docs/2_canonical_design_spec.md §42.

/**
 * P35.50 (UXK0-1, K0 §4.2, ADR-155, SIG-UI-036/041) — the page-type registry.
 *
 * Every public HTML route carries a declared page type (D-K0-1 [A-12] = a —
 * HTML-first page types replace the zero-JS rule; this machinery implements
 * the ADR, it never re-decides it):
 *
 *   T0 record & print — no `<script>` element at all; the page IS the no-JS page.
 *   T1 content        — complete server-rendered HTML; only allow-listed
 *                       `type="module"` enhancement entries plus the hashed
 *                       Astro bootstrap; JS-off `main` text equals JS-on text
 *                       minus `[data-enhancement]` subtrees.
 *   T2 explore        — app-like surfaces that keep URL state
 *                       (`sig.workspace-state/2`; the v1 contract still parses), a server-rendered
 *                       first view and a named no-JS equivalent.
 *   T3 tools          — `/curate/**` (ADR-068; loopback-only, never published).
 *
 * The initial registry is K0 §4.2's table verbatim, extended only where the
 * built surface today has routes the table does not name (`/terms/`,
 * `/data-collection/`, the flat `*.html` error copies) or where K0 itself
 * records today's interim (`/network/` is classified as the T2 surface it
 * currently is — its redirect/T1 migration is the GX-09a row's, out of scope
 * here). Raising a budget, adding a T2 surface or adding a browser runtime
 * dependency is an ADR-155 change path — never an edit here.
 *
 * Pattern syntax (root-relative, `/`-prefixed):
 *   literal segment  — matches itself exactly;
 *   `*`              — matches exactly one segment;
 *   `**`             — matches zero or more segments (at most once per pattern).
 *
 * Classification is MOST-SPECIFIC-WINS, never first-match: candidate patterns
 * are compared by the segment kind that covered each route position,
 * right-to-left from the leaf (literal > `*` > `**`), then by fewest wildcard
 * segments. Two distinct entries that tie on the same route are a BUILD ERROR
 * ("doubly-classified"), as is a route that matches nothing — classification
 * fails closed (K0 NEW-4).
 *
 * Entry fields (draft UXR-02's registry fields):
 *   patterns          — the route patterns the entry claims;
 *   type              — T0 | T1 | T2 | T3;
 *   owner             — the ticket accountable for the route family (K0's lane
 *                       annotations resolved to plan rows where they exist;
 *                       P35.50 where no later row claims the family yet);
 *   contract          — the named `sig.*` data contract the route renders, or
 *                       "none" for copy-only/chrome surfaces (absence is
 *                       recorded, never a fabricated id);
 *   noJsEquivalent    — what carries the facts when JS never runs (K0 §4.4);
 *   internal          — emitted only under SIG_BUILD_INTERNAL=1 (the injected
 *                       `src/internal/` surface — never publishable);
 *   examples          — concrete routes each pattern must classify (tested).
 */

import { existsSync, readdirSync, readFileSync, writeFileSync } from "node:fs";
import { join, relative, sep } from "node:path";

export type PageType = "T0" | "T1" | "T2" | "T3";

export const PAGE_TYPES: readonly PageType[] = ["T0", "T1", "T2", "T3"];

export interface NoJsEquivalent {
  /**
   * "self" — the page IS the no-JS page (T0, T1 content today);
   * "sections" — named sections of the page carry the equivalent (T2);
   * "none" — internal tooling with no public no-JS contract (T3).
   */
  kind: "self" | "sections" | "none";
  /** The K0 §4.4 name for the equivalent — what the reader follows. */
  description: string;
  /**
   * `data-testid` hooks the parity spec resolves to prove the equivalent is
   * present and populated (kind "sections" only).
   */
  testIds?: readonly string[];
}

export interface PageTypeEntry {
  readonly patterns: readonly string[];
  readonly type: PageType;
  readonly owner: string;
  readonly contract: string;
  readonly noJsEquivalent: NoJsEquivalent;
  readonly internal?: boolean;
  readonly examples: readonly string[];
  readonly notes?: string;
}

const SELF: NoJsEquivalent = {
  kind: "self",
  description: "the page itself is complete without JavaScript",
};
const NO_EQUIVALENT: NoJsEquivalent = {
  kind: "none",
  description: "internal tooling — no public no-JS contract",
};

export const PAGE_TYPE_REGISTRY: readonly PageTypeEntry[] = [
  // ------------------------------------------------------------------ T0 ---
  {
    patterns: ["/r/**"],
    type: "T0",
    owner: "P32.13",
    contract: "sig.published-record/1",
    noJsEquivalent: SELF,
    examples: ["/r/p-abc123/c/graph/entity/site/cam-1/", "/r/p-abc123/"],
    notes:
      "P32.13 release record pages, rendered by release_pages.py — not Astro-emitted today; registered so the namespace is classified before it ships.",
  },
  {
    patterns: ["/**/print/"],
    type: "T0",
    owner: "P35.50",
    contract: "sig.dossier/2",
    noJsEquivalent: SELF,
    examples: ["/dossier/oklahoma-city/print/", "/s/p-abc123/dossier/x/print/"],
    notes:
      "Every `…/print/` page, including the `/s/<pub>/**/print/` form K0 names — the wildcard covers snapshot-prefixed print views. Leaf-first ordering beats content-type patterns such as `/dossier/**` and `/s/*/**`.",
  },
  {
    patterns: ["/dispute/"],
    type: "T0",
    owner: "P34.17",
    contract: "none",
    noJsEquivalent: SELF,
    examples: ["/dispute/"],
  },
  {
    patterns: ["/intake/**"],
    type: "T0",
    owner: "P32.16",
    contract: "sig.intake-receipt/1",
    noJsEquivalent: SELF,
    examples: ["/intake/", "/intake/receipt/r-1/"],
    notes:
      "The correction-intake receiver's HTML pages (P32.16 — no-JS by construction); not Astro-emitted today.",
  },
  {
    patterns: ["/v1/**"],
    type: "T0",
    owner: "P32.14",
    contract: "none",
    noJsEquivalent: SELF,
    examples: ["/v1/releases/p-abc123/compartments/graph/search"],
    notes:
      "K0's 'API format=html pages' — the read API's own T0 surface (P32.14/P34.46). Never inside `dist`; registered so the full contract surface is classified in one table.",
  },
  {
    patterns: ["/releases/*/data/**"],
    type: "T0",
    owner: "P36.50",
    contract: "sig.download-listing/1",
    noJsEquivalent: SELF,
    examples: ["/releases/p-abc123/data/", "/releases/p-abc123/data/catalog/"],
    notes:
      "K0's `/releases/<pub>/data/**` listings — the immutable downloads listing (P36.50, SIG-TRANSP-014/018) rendered by release_pages.py from the bound sig.download-listing/1; machine-readable release data listings are record-class pages.",
  },
  {
    patterns: [
      "/403/",
      "/403.html",
      "/404.html",
      "/404/",
      "/410/",
      "/410.html",
      "/500/",
      "/500.html",
    ],
    type: "T0",
    owner: "P34.13",
    contract: "sig.error-page/1",
    noJsEquivalent: SELF,
    examples: ["/404.html", "/403/", "/410.html", "/500.html"],
    notes:
      "404/410 tombstones, the 403 refused page and P36.22's 500 — K0's '404/410 tombstones'; the flat `*.html` copies are the error_page files sigChrome emits. P36.22 (SIG-UI-151): every error page renders the five-part `sig.error-page/1` contract with the search·home·status recovery trio.",
  },

  // ------------------------------------------------------------------ T1 ---
  {
    patterns: ["/"],
    type: "T1",
    owner: "P34.11",
    contract: "sig.dossier-index/2",
    noJsEquivalent: SELF,
    examples: ["/"],
  },
  {
    patterns: ["/dossier/**/sites/", "/dossier/**/sites/page/*/"],
    type: "T1",
    owner: "P36.36",
    contract: "sig.dossier-sites/1",
    noJsEquivalent: SELF,
    examples: ["/dossier/usa/ok/sites/", "/dossier/usa/tx/harris-county-48201/sites/page/2/"],
    notes:
      "P36.36 (MAP-05, UXR-18 / SIG-UI-068/105): the per-dossier sites lists — the interim site-record link target (`…#<key>`), ≤ 100 rows per page, paginated by path. Leaf-first literal `sites`/`page` beats the `/dossier/**` umbrella.",
  },
  {
    patterns: [
      "/dossier/**/sources/",
      "/dossier/**/sources/page/*/",
      "/dossier/**/sources/sort/*/",
      "/dossier/**/sources/sort/*/page/*/",
    ],
    type: "T1",
    owner: "P36.52",
    contract: "sig.dossier-sources/1",
    noJsEquivalent: SELF,
    examples: [
      "/dossier/usa/sources/",
      "/dossier/usa/ok/sources/",
      "/dossier/usa/sources/sort/first-seen/",
      "/dossier/usa/sources/sort/name/page/2/",
    ],
    notes:
      "P36.52 (DSRC-02, SIG-DSRC-001…006/008/009): the per-dossier sources explorer — the contribution table, <details> per source, the static SVG over-time chart + table twin, sort routes above 25 sources, ≤50-row pagination (K5-P6). T1 zero-JS complete; leaf literals `sources`/`sort`/`page` outrank the `/dossier/**` umbrella.",
  },
  {
    patterns: ["/dossier/**/downloads/"],
    type: "T1",
    owner: "P36.53",
    contract: "sig.dossier-sources/1",
    noJsEquivalent: SELF,
    examples: ["/dossier/usa/downloads/", "/dossier/usa/ok/downloads/", "/dossier/usa/tx/harris-county-48201/downloads/"],
    notes:
      "P36.53 (DSRC-03, SIG-DSRC-007): per-dossier downloads — per-compartment slices materialised at country/admin-1 + the unplaced report (D-K5-1 as recommended), ATTRIBUTION/LICENCE per bundle, sha256/rows/bytes + R2-host content-hash links; county/place dossiers render the DuckDB/API recipe block instead. T1 zero-JS complete; leaf literal `downloads` outranks the `/dossier/**` umbrella.",
  },
  {
    patterns: ["/dossier/**"],
    type: "T1",
    owner: "P36.34",
    contract: "sig.dossier/2",
    noJsEquivalent: SELF,
    examples: [
      "/dossier/",
      "/dossier/oklahoma-city/",
      "/dossier/unplaced/",
      "/dossier/a-z/o/",
      "/dossier/sort/records/",
      "/dossier/by/level/county/",
      "/dossier/a-z/o/page/2/",
      "/dossier/sort/records/page/2/",
      "/dossier/by/level/county/page/2/",
      "/dossier/usa/tx/places/",
      "/dossier/usa/tx/places/page/2/",
    ],
    notes:
      "K4's dossier tree: the grouped index (P36.34 / sig.dossier-index/2), dossiers at every level, the A–Z directory, sort/facet GET routes, the unplaced report and JUR-05's slug stubs. D-P37.68d-3 (W6, operator decision \"Tree + paginate\", 2026-12-23): the sort, A–Z letter and facet listings paginate (20 rows, the T1 document ceiling), as does a long child list at `/dossier/<slug>/places/` — page 1 at the listing's URL, `…/page/<n>/` (n ≥ 2) for the rest — classified T1 here exactly like their page-1 parent; the grouped index renders countries + first-level subdivisions only.",
  },
  {
    patterns: ["/graphs/**"],
    type: "T1",
    owner: "P37.24",
    contract: "sig.graph-overview/1",
    noJsEquivalent: SELF,
    examples: ["/graphs/", "/graphs/supply/", "/graphs/supply/page/2/", "/graphs/supply/usa/tx/"],
    notes:
      "K2 GX-08a's static overview graphs — the precomputed SVG + paginated adjacency table + per-compartment downloads; the per-place drill-downs ride the same rest route. T1 zero-JS complete (the interactive /explore/ is GX-09a's separate T2 surface).",
  },
  {
    patterns: ["/entity/**"],
    type: "T1",
    owner: "P36.42a",
    contract: "none",
    noJsEquivalent: SELF,
    examples: ["/entity/site/cam-1/"],
    notes:
      "K2's latest-view entity pages — registered ahead of the GX-06a row that ships them (K0 classifies them now).",
  },
  {
    patterns: ["/id/**"],
    type: "T1",
    owner: "P36.35",
    contract: "sig.slug-history/1",
    noJsEquivalent: SELF,
    examples: ["/id/agency/agency:okcpd/"],
    notes:
      "JUR-05's `/id/<type>/<uuid>` static fallback — the canonical-id alias resolves through the one redirect generator; the stub is the no-include answer.",
  },
  {
    patterns: [
      "/sources/",
      "/sources/identifier-changed/",
      "/sources/page/**",
      "/sources/sort/**",
      "/sources/runs/**",
      "/sources/rights/**",
      "/sources/by/**",
    ],
    type: "T1",
    owner: "P36.48",
    contract: "sig.source-row/1",
    noJsEquivalent: SELF,
    examples: [
      "/sources/",
      "/sources/identifier-changed/",
      "/sources/runs/",
      "/sources/rights/",
      "/sources/sort/status/asc/",
      "/sources/by/status/published/",
      "/sources/page/2/",
    ],
    notes:
      "P36.48 (UX9-3, SIG-TRANSP-001/028/033): the K9 sources table — three pre-rendered views (`/sources/` Overview, `/sources/runs/`, `/sources/rights/`), asc/desc sort routes and single-dimension facet routes over the canonical sig.source-row/1 rows, plus P34.17's licence disclosure and the id-change note. `…/page/<n>/` is the K9 §6.1 pagination fallback the T1 document budget triggers at scale. Literal `page`/`runs`/`rights`/`sort`/`by` segments outrank `/sources/*/` so a view never classifies as a source page.",
  },
  {
    patterns: ["/sources/*/"],
    type: "T1",
    owner: "P36.47",
    contract: "sig.source-page/2",
    noJsEquivalent: SELF,
    examples: ["/sources/okc_camera_registry/"],
    notes:
      "P36.47 (UX10-3a): the per-source page A — a T1 zero-JS content page (K0 §4.2: never a fourth T2 surface). `/sources/<id>/<sub>/` (runs/captures/versions…) classifies through the `/sources/**` umbrella until page B (P36.69) claims it.",
  },
  {
    patterns: ["/sources/**"],
    type: "T1",
    owner: "P36.69",
    contract: "sig.source-page/2",
    noJsEquivalent: SELF,
    examples: ["/sources/okc_camera_registry/runs/"],
    notes:
      "The source-page sub-routes — page B (P36.69 / UX10-3b) claims runs/captures/versions/targets/entities/dossiers/changelog; registered ahead so no route ships unclassified.",
  },
  {
    patterns: ["/status/sources/"],
    type: "T1",
    owner: "P36.43",
    contract: "sig.status-lane/1",
    noJsEquivalent: SELF,
    examples: ["/status/sources/"],
    notes:
      "The status lane's per-source table (TX-07): the shared sources row component's Runs & freshness columns + Next run (day) at the status clock (K9 C-12, P36.48).",
  },
  {
    patterns: ["/status/issues/", "/status/issues/page/**"],
    type: "T1",
    owner: "P36.49",
    contract: "sig.source-issue/1",
    noJsEquivalent: SELF,
    examples: ["/status/issues/", "/status/issues/page/2/"],
    notes:
      "P36.49 (TX-06, SIG-TRANSP-010): the issues log — auto-detected classes + curated known_issues.toml entries per source, opened/closed dates, append-only, status-clock labelled.",
  },
  {
    patterns: ["/research-queue/**"],
    type: "T1",
    owner: "P36.61",
    contract: "sig.queue-card/2",
    noJsEquivalent: SELF,
    examples: [
      "/research-queue/",
      "/research-queue/page/2/",
      "/research-queue/sort/newest/",
      "/research-queue/place/usa/ok/",
      "/research-queue/place/usa/ok/oklahoma-city-4064000/",
      "/research-queue/place/usa/tx/type/share/",
      "/research-queue/type/missing_contract/",
      "/research-queue/role/records_requester/",
      "/research-queue/campaigns/",
      "/research-queue/campaign/M-usa-ok-oklahoma-city-operator-osm-5f0a/",
    ],
    notes:
      "P36.61 (K11 RQ-03a, SIG-RQ-004): the queue hub — ≤50 cards per page (K9 §6.1), no-JS facet routes by place/type/role, sort routes (priority/newest/oldest), the campaign list over `sig.queue-campaign/1`. P36.62 (RQ-03b) adds the campaign detail pages (`/research-queue/campaign/<handle>/`); task pages live at `/task/**`.",
  },
  {
    patterns: ["/task/**"],
    type: "T1",
    owner: "P36.62",
    contract: "sig.task-page/1",
    noJsEquivalent: SELF,
    examples: ["/task/T-usa-ok-oklahoma-city-retention-pd-q1c4/", "/task/fx-okc-conflicting-retention/"],
    notes:
      "P36.62 (K11 RQ-03b / SIG-RQ-002/009): the §5.3 task detail pages (every block a value or a named absence) + the `/task/<task_id>/` id-alias stubs that redirect to the current handle; the retired `/task/new/` fixtures stay un-emitted (410 via the include).",
  },
  {
    patterns: ["/disagreements/**"],
    type: "T1",
    owner: "P37.38",
    contract: "sig.statement/1 + sig.dossier-sources/1",
    noJsEquivalent: SELF,
    examples: [
      "/disagreements/",
      "/disagreements/place/usa/ok/",
      "/disagreements/place/usa/ok/oklahoma-city-4064000/",
    ],
    notes:
      "P37.38 (R11-K13-CX-01, SIG-UI-071): the disagreements browser — the hub + one /disagreements/place/<slug>/ page per emitted sig.dossier-sources/1 doc. Three typed kinds kept apart: recorded contradictions (both sides, sources, dates — derived from the sig.statement/1 contradiction ids), within-source coordinate conflicts (identity defects until CONF-03b re-keys them), and declared-vs-located disagreements (visible on both dossier sides). T1 zero-JS complete; counts cite the release's own artifacts, never a parallel count.",
  },
  {
    patterns: ["/changes/**"],
    type: "T1",
    owner: "P37.40",
    contract: "sig.release-changes/1",
    noJsEquivalent: SELF,
    examples: ["/changes/", "/changes/feeds/", "/changes/feeds/place/page/2/"],
    notes:
      "P37.40 (R11-K13-CHG-01, SIG-UI-072): the changes page + feed directory over the release's own diff — 'SIG's records changed' kept apart from 'the source reports a change in the world', dated by release activation and world dates. The feed files themselves (`*.atom`, `changes/feeds.opml`) are the T0 data surface.",
  },
  {
    patterns: ["/watch/**"],
    type: "T1",
    owner: "P36.59",
    contract: "sig.watch-item/1",
    noJsEquivalent: SELF,
    examples: [
      "/watch/",
      "/watch/page/2/",
      "/watch/place/usa/tx/",
      "/watch/kind/solicitation_deadline/",
      "/watch/vendor/flock_safety/",
      "/watch/technology/alpr/",
      "/watch/item/W-usa-tx-agenda-cb-1-7k2q/",
      "/watch/history/usa/ok/",
      "/watch/feeds/",
    ],
    notes:
      "K7's decision-calendar watch (P36.59 / WX-04a): the index + page/<n>, per-place pages on K4 display paths (state → children) with the coverage statement, the kind/vendor/technology facets, item pages, the per-place history archive and the feeds directory — all over `sig/watch/2`. The feed files themselves (*.ics/.xml/.json/opml) are WX-04b's T0 data surface.",
  },
  {
    patterns: ["/evidence/**"],
    type: "T1",
    owner: "P36.60",
    contract: "sig.evidence-artifact/1",
    noJsEquivalent: SELF,
    examples: [
      "/evidence/",
      "/evidence/page/2/",
      "/evidence/source/public-records-request-city-procurement/",
      "/evidence/type/contract/",
      "/evidence/lane/raw-ok/",
      "/evidence/state/legacy_synthetic/",
      "/evidence/place/usa/ok/oklahoma-city-4064000/",
      "/evidence/artifact/E-usa-ok-oklahoma-city-contract-executed-okcpd-flock-7k2q/",
      "/evidence/claim/active-device-count/",
      "/evidence/active-device-count/",
    ],
    notes:
      "K8's evidence hub (P36.60 / EV-02): the index + page/<n>, source/type/lane/state/place facet lists, artifact pages and their .json twins, the §4.4 capture diff, the claim viewer at /evidence/claim/<id>/ (+ moved stubs + the JUR-05 301 at the retired /evidence/<id>/) — all T1 zero-JS.",
  },
  {
    patterns: ["/research-dossier/**"],
    type: "T1",
    owner: "P32.17",
    contract: "sig.research-dossier/1",
    noJsEquivalent: SELF,
    internal: true,
    examples: ["/research-dossier/", "/research-dossier/okc-alpr/"],
    notes: "The reviewed research-dossier portfolio — internal/injected today (SIG_BUILD_INTERNAL), T1 when it ships.",
  },
  {
    patterns: ["/releases/"],
    type: "T1",
    owner: "P32.13",
    contract: "sig.publication-catalog/1",
    noJsEquivalent: SELF,
    internal: true,
    examples: ["/releases/"],
    notes:
      "The release index — internal/injected today. Only `/releases/` itself is T1; `/releases/<pub>/data/**` is T0 and anything deeper fails closed until a row claims it.",
  },
  {
    patterns: ["/data/", "/data/api/"],
    type: "T1",
    owner: "P36.50",
    contract: "sig.download-listing/1",
    noJsEquivalent: SELF,
    examples: ["/data/", "/data/api/"],
    notes:
      "P36.50 (TX-10b, SIG-TRANSP-014): the downloads center — `/data/` renders the latest activated release's `sig.download-listing/1` (mutable convenience view; the immutable listing lives at `/releases/<pub>/data/`, T0); `/data/api/` documents the JSON twins + rate limits (J3 §6.10).",
  },
  {
    patterns: ["/data/**"],
    type: "T1",
    owner: "P35.39",
    contract: "sig.data-dictionary/1",
    noJsEquivalent: SELF,
    examples: ["/data/dictionary/"],
    notes: "J3's data surfaces (the generated dictionary today).",
  },
  {
    patterns: ["/status/**"],
    type: "T1",
    owner: "P34.17",
    contract: "sig.publication/1",
    noJsEquivalent: SELF,
    examples: ["/status/"],
    notes: "J3's status lane page (TX-07).",
  },
  {
    patterns: ["/methodology/", "/coverage-metrics/", "/corrections/", "/quality/"],
    type: "T1",
    owner: "P35.50",
    contract: "none",
    noJsEquivalent: SELF,
    examples: ["/methodology/", "/coverage-metrics/", "/corrections/", "/quality/"],
    notes:
      "K14's method/coverage/corrections content pages. P37.45 (SIG-CONF-011, CONF-12): /quality/ joins the trust-and-method hub — the release-bound sig.quality-page/1 check table, the who-checked-what basis table and the probe-lane panel; T1 zero-JS complete.",
  },
  {
    patterns: ["/contribution-back/"],
    type: "T1",
    owner: "P21.7",
    contract: "none",
    noJsEquivalent: SELF,
    internal: true,
    examples: ["/contribution-back/"],
    notes: "The withdrawn contribution-back explainer (C-12) — injected internal route today.",
  },
  {
    patterns: ["/editorial-standards/", "/style-guide/"],
    type: "T1",
    owner: "P34.13",
    contract: "none",
    noJsEquivalent: SELF,
    examples: ["/editorial-standards/", "/style-guide/"],
    notes: "K14's editorial/style content pages.",
  },
  {
    patterns: ["/glossary/"],
    type: "T1",
    owner: "P36.17",
    contract: "sig.lexicon/1",
    noJsEquivalent: SELF,
    examples: ["/glossary/"],
    notes:
      "K14 §2.5's generated glossary — Appendix E verbatim + the shared lexicon + site terms. Popovers are native-HTML, no JS.",
  },
  {
    patterns: ["/visual-language/"],
    type: "T1",
    owner: "P15.2",
    contract: "none",
    noJsEquivalent: SELF,
    internal: true,
    examples: ["/visual-language/"],
    notes: "The epistemic-language reference page — withdrawn from public nav (A-0.3 = b), injected internal route.",
  },
  {
    patterns: ["/enhancement-kit/**"],
    type: "T1",
    owner: "P36.20",
    contract: "none",
    noJsEquivalent: SELF,
    internal: true,
    examples: ["/enhancement-kit/"],
    notes:
      "The internal UXK0-4 harness — fixture markup exercising every element plus the sig.typeahead-shard/1 fixture endpoint (P36.40 owns the export-mode shards).",
  },
  {
    patterns: ["/component-kit/"],
    type: "T1",
    owner: "P36.22",
    contract: "none",
    noJsEquivalent: SELF,
    internal: true,
    examples: ["/component-kit/"],
    notes:
      "The internal UXK14-3a/3b harness — fixture data exercising every component-kit visual component (kit A's structure plus P36.23's epistemic kit B); never published.",
  },
  {
    patterns: ["/about/editorial-decisions/"],
    type: "T1",
    owner: "P37.7",
    contract: "sig.editorial-decision/1",
    noJsEquivalent: SELF,
    examples: ["/about/editorial-decisions/"],
    notes:
      "P37.7 (R11-GOV-02, ADR-164 / WV-02, spec §46.2): the public editorial decision log — the interim single-maintainer authority's append-only record under About. The leaf literal outranks the `/about/**` umbrella.",
  },
  {
    patterns: ["/about/legal-demands/"],
    type: "T1",
    owner: "P37.8",
    contract: "sig.legal-demand-counts/1",
    noJsEquivalent: SELF,
    examples: ["/about/legal-demands/"],
    notes:
      "P37.8 (R11-GOV-03, ADR-166 / A-4 = Q-E2-09 c, spec §44.3 SIG-SEC-003): the written legal-demand posture + the published counts (received / complied with / refused, counts only, as-of) under About; the warrant canary is declined, never operated. The leaf literal outranks the `/about/**` umbrella.",
  },
  {
    patterns: ["/about/**"],
    type: "T1",
    owner: "P35.50",
    contract: "none",
    noJsEquivalent: SELF,
    examples: ["/about/", "/about/maintainer/"],
    notes: "K14's about namespace — registered ahead of its pages.",
  },
  {
    patterns: ["/data-collection/"],
    type: "T1",
    owner: "P35.38a",
    contract: "none",
    noJsEquivalent: SELF,
    examples: ["/data-collection/"],
    notes: "The crawler contact/explanation page (SIG-INGEST-036) — a public route the K0 table does not name; T1 content.",
  },
  {
    patterns: ["/terms/"],
    type: "T1",
    owner: "P34.13",
    contract: "none",
    noJsEquivalent: SELF,
    examples: ["/terms/"],
    notes: "The `/terms` forwarder (P34.13) — a plain link + N-7 notice, minimal chrome, noindex; T1 content.",
  },
  {
    patterns: ["/s/*/**"],
    type: "T1",
    owner: "P36.66b",
    contract: "none",
    noJsEquivalent: SELF,
    examples: ["/s/p-abc123/", "/s/p-abc123/dossier/oklahoma-city/"],
    notes:
      "The same T1 routes under `/s/<pub>/` (K0's snapshot-prefixed equivalents; D-J3-6 = yes). Print (`/**/print/`) stays T0 and the T2 rows keep their types inside a snapshot by leaf-first ordering — only a route no T0/T2/T3 row claims falls to this umbrella.",
  },
  {
    patterns: ["/v/*/**"],
    type: "T1",
    owner: "P35.50",
    contract: "none",
    noJsEquivalent: SELF,
    examples: ["/v/p-abc123/dossier/oklahoma-city/"],
    notes: "K0's `/v/<pub>/` latest-view equivalents of the T1 routes.",
  },

  // ------------------------------------------------------------------ T2 ---
  {
    patterns: ["/map/"],
    type: "T2",
    owner: "P37.17",
    contract: "sig.workspace-state/2",
    noJsEquivalent: {
      kind: "sections",
      description:
        "the static overview figure, the place form, the places table, the coverage-bins table and the per-dossier sites lists (K0 §4.4 + K1 §5: the no-JS baseline — P36.36)",
      testIds: ["map-places-row", "map-attribution"],
    },
    examples: ["/map/"],
    notes: "The T2 map surface — the K1 §5 no-JS baseline landed at P36.36; the Preact app shell over it landed at P36.37 (K1 MAP-03a).",
  },
  {
    patterns: ["/explore/"],
    type: "T2",
    owner: "P37.26",
    contract: "sig.workspace-state/2",
    noJsEquivalent: {
      kind: "sections",
      description:
        "the overview index + the default overview's static figure and adjacency preview, the access-edge lists and the precomputed access-path hop lists (K0 §4.4 — `/graphs/**` carries the full tables)",
      testIds: ["graph-overview-row", "access-edge", "path-hop"],
    },
    examples: ["/explore/"],
    notes:
      "K0's graph-explorer surface — shipped at P37.26 (GX-09a): the Preact + sigma island in a reserved SSR box over `sig.graph-overview/1` docs; `/network/` 301s here (`?v=2&overview=access`) and is deliberately UNREGISTERED — a stray emission fails the build, never silently classifies.",
  },
  {
    patterns: ["/search/"],
    type: "T2",
    owner: "P36.40",
    contract: "sig.workspace-state/2",
    noJsEquivalent: {
      kind: "sections",
      description:
        "the release-pinned GET search forms (format=html to the read API) and the static browse index (K0 §4.4)",
      testIds: ["release-search", "search-browse"],
    },
    examples: ["/search/"],
    notes: "The T2 search surface — released-corpus GET forms plus the opt-in quick-filter island.",
  },
  {
    patterns: ["/s/*/map/", "/s/*/explore/", "/s/*/network/", "/s/*/search/"],
    type: "T2",
    owner: "P36.66b",
    contract: "sig.workspace-state/2",
    noJsEquivalent: {
      kind: "sections",
      description: "the same named equivalents as the unprefixed T2 surfaces, under `/s/<pub>/`",
      testIds: [],
    },
    examples: ["/s/p-abc123/map/", "/s/p-abc123/search/"],
    notes: "K0's T2 routes under `/s/<pub>/` — the snapshot keeps its explore surfaces at their own type.",
  },

  // ------------------------------------------------------------------ T3 ---
  {
    patterns: ["/curate/**"],
    type: "T3",
    owner: "P21.6",
    contract: "none",
    noJsEquivalent: NO_EQUIVALENT,
    internal: true,
    examples: ["/curate/", "/curate/submit/", "/curate/er_match:agency:a~agency:b/"],
    notes:
      "The authenticated curation surface (ADR-068; loopback-only, never published — the publish strip stays).",
  },
];

// ---------------------------------------------------------------- matching ---

type SegmentKind = "literal" | "single" | "rest";

interface ParsedSegment {
  kind: SegmentKind;
  text: string;
}

const SEGMENT_KIND_RANK: Record<SegmentKind, number> = {
  literal: 3,
  single: 2,
  rest: 1,
};

/** Split a route path into segments (`/` → []; `/a/b/` → ["a","b"]). */
function routeSegments(path: string): string[] {
  return path.split("/").filter((s) => s !== "");
}

/** Parse a registry pattern; throws on a malformed pattern (registry bug, build-fails). */
export function parsePattern(pattern: string): ParsedSegment[] {
  if (!pattern.startsWith("/")) {
    throw new Error(`page-type pattern must be root-relative: ${pattern}`);
  }
  const raw = pattern.split("/").filter((s) => s !== "");
  let sawRest = false;
  return raw.map((seg) => {
    if (seg === "**") {
      if (sawRest) throw new Error(`page-type pattern has two ** segments: ${pattern}`);
      sawRest = true;
      return { kind: "rest" as const, text: seg };
    }
    if (seg === "*") return { kind: "single" as const, text: seg };
    if (seg.includes("*")) {
      throw new Error(`page-type pattern has a partial wildcard segment: ${pattern}`);
    }
    return { kind: "literal" as const, text: seg };
  });
}

/**
 * The per-route-position coverage vector a pattern produces when it matches:
 * for each route segment index, the kind of pattern segment that covered it
 * (`rest` marks every position a `**` spans). `null` when the pattern does not
 * match. A pattern with `**` mid-list expands it over however many positions
 * are needed so the tail literals still line up.
 */
function coverageVector(
  pattern: ParsedSegment[],
  segments: readonly string[],
): SegmentKind[] | null {
  const restAt = pattern.findIndex((s) => s.kind === "rest");
  if (restAt === -1) {
    if (pattern.length !== segments.length) return null;
    for (let i = 0; i < pattern.length; i += 1) {
      const p = pattern[i]!;
      if (p.kind === "literal" && p.text !== segments[i]) return null;
    }
    return pattern.map((p) => p.kind);
  }
  // One `**` at pattern position `restAt`; it covers (segments - (others)) slots.
  const others = pattern.length - 1;
  const span = segments.length - others;
  if (span < 0) return null;
  const head = pattern.slice(0, restAt);
  const tail = pattern.slice(restAt + 1);
  const vector: SegmentKind[] = [];
  for (let i = 0; i < head.length; i += 1) {
    const p = head[i]!;
    if (p.kind === "literal" && p.text !== segments[i]) return null;
    vector.push(p.kind);
  }
  for (let i = 0; i < span; i += 1) vector.push("rest");
  for (let i = 0; i < tail.length; i += 1) {
    const p = tail[i]!;
    const seg = segments[head.length + span + i];
    if (p.kind === "literal" && p.text !== seg) return null;
    vector.push(p.kind);
  }
  return vector;
}

/**
 * Which of two matched patterns is more specific for this route: compare the
 * coverage vectors right-to-left from the leaf (a literal covering the leaf
 * is the more specific claim — the `…/print/` pattern beats `/dossier/**` on a
 * print page); on identical vectors the pattern with fewer wildcard segments
 * wins (`/x/` beats the `…/x/` rest form). Returns -1 (a wins), 1 (b wins), 0 (genuinely
 * ambiguous — a build error).
 */
function compareMatches(
  a: { parsed: ParsedSegment[]; vector: SegmentKind[] },
  b: { parsed: ParsedSegment[]; vector: SegmentKind[] },
): -1 | 0 | 1 {
  for (let i = a.vector.length - 1; i >= 0; i -= 1) {
    const ra = SEGMENT_KIND_RANK[a.vector[i]!];
    const rb = SEGMENT_KIND_RANK[b.vector[i]!];
    if (ra !== rb) return ra > rb ? -1 : 1;
  }
  const wild = (p: ParsedSegment[]) => p.filter((s) => s.kind !== "literal").length;
  const wa = wild(a.parsed);
  const wb = wild(b.parsed);
  if (wa !== wb) return wa < wb ? -1 : 1;
  return 0;
}

export type ClassifyResult =
  | { ok: true; entry: PageTypeEntry; pattern: string }
  | { ok: false; kind: "unclassified"; path: string }
  | { ok: false; kind: "ambiguous"; path: string; patterns: string[] };

interface RegistryMatch {
  entry: PageTypeEntry;
  patternText: string;
  parsed: ParsedSegment[];
  vector: SegmentKind[];
}

/**
 * Classify one route path (`/x/` or `/404.html`) against the registry.
 * Most-specific-wins; an unmatched route is `unclassified` and two distinct
 * entries that tie are `ambiguous` — both are build errors.
 */
export function classifyRoute(
  path: string,
  registry: readonly PageTypeEntry[] = PAGE_TYPE_REGISTRY,
): ClassifyResult {
  const segments = routeSegments(path);
  const matches: RegistryMatch[] = [];
  for (const entry of registry) {
    for (const patternText of entry.patterns) {
      const parsed = parsePattern(patternText);
      const vector = coverageVector(parsed, segments);
      if (vector !== null) matches.push({ entry, patternText, parsed, vector });
    }
  }
  if (matches.length === 0) return { ok: false, kind: "unclassified", path };
  let best = matches[0]!;
  const tied: RegistryMatch[] = [best];
  for (const m of matches.slice(1)) {
    const cmp = compareMatches(best, m);
    if (cmp === 1) {
      best = m;
      tied.length = 0;
      tied.push(m);
    } else if (cmp === 0) {
      if (!tied.some((t) => t.entry === m.entry && t.patternText === m.patternText)) {
        tied.push(m);
      }
    }
  }
  // A route matched by two DIFFERENT registry entries with identical claim
  // strength is a registry error — never a coin flip. Tied patterns inside the
  // SAME entry resolve deterministically (the entry's own first-declared
  // pattern is recorded).
  const winnerEntries = new Set(tied.map((t) => t.entry));
  if (winnerEntries.size > 1) {
    return { ok: false, kind: "ambiguous", path, patterns: tied.map((t) => t.patternText) };
  }
  const bestEntry = best.entry;
  const bestPattern = tied.find((t) => t.entry === bestEntry)?.patternText ?? best.patternText;
  return { ok: true, entry: bestEntry, pattern: bestPattern };
}

// -------------------------------------------------------------- discovery ---

/** Convert a dist-relative html file into its route path (`x/index.html` → `/x/`; `404.html` → `/404.html`). */
export function htmlFileToRoute(rel: string): string {
  const norm = rel.split(sep).join("/");
  if (norm === "index.html") return "/";
  if (norm.endsWith("/index.html")) return `/${norm.slice(0, -"index.html".length)}`;
  return `/${norm}`;
}

/** Every built HTML route under a dist dir, sorted — the discovered set (K0 NEW-4). */
export function discoverBuiltRoutes(distDir: string): string[] {
  const routes: string[] = [];
  const walk = (dir: string): void => {
    for (const item of readdirSync(dir, { withFileTypes: true })) {
      const full = join(dir, item.name);
      if (item.isDirectory()) {
        walk(full);
      } else if (item.name.endsWith(".html")) {
        routes.push(htmlFileToRoute(relative(distDir, full)));
      }
    }
  };
  if (existsSync(distDir)) walk(distDir);
  return routes.sort();
}

export interface ManifestRoute {
  path: string;
  file: string;
  type: PageType;
  pattern: string;
  owner: string;
  contract: string;
  chrome: string;
  internal: boolean;
  /**
   * P37.60 (UXK14-10, SIG-UI-152): the source page module that rendered the
   * route, normalised to a `src/`-relative path (`pages/dossier/[...path].astro`,
   * `internal/curate/[id].astro`). The visual-regression grid keys on this — a
   * template IS the page module, so a new `.astro` template lands in the sweep
   * by resolution, never by a hand-maintained list. `"unresolved"` marks a
   * manifest produced without the resolved-route table (unit-test fixtures) or
   * a route no resolved route claimed — a build error when the resolver ran.
   */
  component: string;
}

export interface PageTypesManifest {
  schema: "sig.page-types-manifest/1";
  /**
   * P37.60: the `SIG_DATA_SOURCE` the build ran under (`fixtures` | `export` |
   * `national`). The visual-regression suite is only lawful on the synthetic
   * national fixture (no real names, K0 §4.12.6) — the spec asserts this field
   * rather than trusting the environment it was launched with.
   */
  dataSource: string;
  routes: ManifestRoute[];
}

export interface ClassifiedDist {
  routes: ManifestRoute[];
  errors: string[];
}

/** The `data-sig-chrome` kind a layout stamps on <html>, or "unmarked". */
export function chromeOf(html: string): string {
  const m = html.match(/data-sig-chrome="([^"]+)"/)?.[1];
  // A regex capture is a V8 sliced string that keeps the whole document
  // alive; `classifyDist` keeps one per route, so at national scale
  // (~500k pages) the undetached slices held the dist's HTML in the heap
  // (D-P37.68d-3 R5). split/join returns a flat copy.
  return m === undefined ? "unmarked" : m.split("").join("");
}

/**
 * One resolved route as `astro:routes:resolved` reports it — the route's match
 * expression plus the page module it renders (P37.60). Captured once per build
 * by the integration hook and handed to `classifyDist` so every emitted route
 * is traced back to the template that produced it.
 */
export interface ResolvedRouteComponent {
  patternRegex: RegExp;
  entrypoint: string;
}

/** Normalise an `entrypoint` to the `src/`-relative component id (`pages/…`/`internal/…`). */
export function componentId(entrypoint: string): string {
  const norm = entrypoint.split(sep).join("/");
  const at = norm.lastIndexOf("/src/");
  const rel = at === -1 ? norm : norm.slice(at + "/src/".length);
  return rel.startsWith("src/") ? rel.slice("src/".length) : rel;
}

/**
 * The pathname candidates a built route may match a resolved route under.
 * Astro's match expressions anchor on the trailing-slash form
 * (`/^\/about\/$/` for `/about`), so candidates keep it: `/x/` → `/x/` and
 * `/x`; the flat copies share their directory twin's module (`/403.html` →
 * `/403.html`, `/403/`, `/403`).
 */
function componentCandidates(path: string): string[] {
  const out = [path];
  const bare = path.replace(/\/+$/, "") || "/";
  if (bare !== path) out.push(bare);
  if (bare.endsWith(".html")) {
    const stem = bare.slice(0, -".html".length);
    out.push(`${stem}/`, stem);
  }
  return out;
}

/**
 * Walk `dist` for `*.html` files and classify every built route. Returns the manifest
 * rows plus every failure (unclassified or doubly-classified) — the hook turns
 * a non-empty `errors` into a build failure.
 *
 * P37.60 (SIG-UI-152): when `resolved` (the `astro:routes:resolved` table) is
 * given, each row also records its `component` — the page module behind the
 * route. An emitted `.html` no resolved route claims is a build error, exactly
 * like an unclassified route (fail-closed, K0 NEW-4).
 */
export function classifyDist(
  distDir: string,
  resolved?: readonly ResolvedRouteComponent[],
): ClassifiedDist {
  const routes: ManifestRoute[] = [];
  const errors: string[] = [];
  for (const path of discoverBuiltRoutes(distDir)) {
    const result = classifyRoute(path);
    if (!result.ok) {
      if (result.kind === "unclassified") {
        errors.push(`unclassified route ${path} — add it to web/src/lib/page-types.ts before it ships`);
      } else {
        errors.push(
          `doubly-classified route ${path} — patterns ${result.patterns.join(", ")} tie; make one strictly more specific`,
        );
      }
      continue;
    }
    let component = "unresolved";
    if (resolved !== undefined) {
      const match = componentCandidates(path)
        .map((candidate) => resolved.find((r) => r.patternRegex.test(candidate)))
        .find((r) => r !== undefined);
      if (match === undefined) {
        errors.push(
          `unresolved component ${path} — no resolved route claims it; the visual-regression grid cannot name its template`,
        );
        continue;
      }
      component = componentId(match.entrypoint);
    }
    const rel = path.endsWith(".html")
      ? path.replace(/^\//, "")
      : `${path.replace(/^\//, "")}index.html`;
    const file = join(distDir, rel);
    const html = existsSync(file) ? readFileSync(file, "utf-8") : "";
    routes.push({
      path,
      file: rel.split(sep).join("/"),
      type: result.entry.type,
      pattern: result.pattern,
      owner: result.entry.owner,
      contract: result.entry.contract,
      chrome: chromeOf(html),
      internal: result.entry.internal === true,
      component,
    });
  }
  routes.sort((a, b) => a.path.localeCompare(b.path));
  return { routes, errors };
}

/** The manifest the sweeps read — deterministic (no clock, no absolute paths). */
export function buildManifest(
  routes: readonly ManifestRoute[],
  dataSource = "fixtures",
): PageTypesManifest {
  return {
    schema: "sig.page-types-manifest/1",
    dataSource,
    routes: [...routes].sort((a, b) => a.path.localeCompare(b.path)),
  };
}

/** Write `dist/page-types.json` — the discovered-route manifest every sweep consumes. */
export function writeManifest(distDir: string, manifest: PageTypesManifest): string {
  const file = join(distDir, "page-types.json");
  writeFileSync(file, `${JSON.stringify(manifest, null, 2)}\n`);
  return file;
}
