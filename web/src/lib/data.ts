// SPDX-License-Identifier: Apache-2.0
// Copyright (C) 2026 The SIG project. Code is Apache-2.0; data and documentation
// carry per-artifact licences — see LICENSE and docs/2_canonical_design_spec.md §42.

/**
 * The web data layer (P21.4, deliverable 2; ADR-066).
 *
 * The shell is static-first (SIG-UI-036): it reads its data at BUILD time, never
 * from a live API in the browser, so nothing here ships to the client — the
 * zero-JS budget is unchanged. This module is the single seam through which the
 * pages get their data, so the source can be swapped without touching a page:
 *
 *   - `SIG_DATA_SOURCE=fixtures` (the DEFAULT, so CI is unchanged) — the committed
 *     typed fixtures (`web/src/lib/*-fixture.ts`), exactly as before.
 *   - `SIG_DATA_SOURCE=export` — the output of `sig-exports build --jurisdiction
 *     <j>` (JSON/Parquet-derived JSON + a PMTiles path), read from the export
 *     directory at build time. This is how the composed stack builds the static
 *     site *from the exports* (§38.1: "a hand-built export is a different dataset
 *     wearing the same name" — the site and the export agree by construction).
 *
 * `export` mode fails LOUD if the export directory / a required artifact is absent
 * (never a silent fall-back to fixtures — that would fabricate green). The export
 * carries the same `/v1` dossier contract the fixtures do, so the page code is
 * identical in both modes.
 */

import { existsSync, readFileSync, readdirSync, statSync } from "node:fs";
import { hasNonBlankLine, readJsonlRows, readLinesSync } from "./jsonl";
import { rootPath, withBase } from "./paths";
import { gunzipSync } from "node:zlib";
import { fileURLToPath } from "node:url";
import { DOSSIERS } from "./dossier-fixture";
import { JURISDICTION_DOSSIERS } from "./dossier-jurisdiction-fixture";
import { GROUPED_INDEX_FIXTURE, INDEX_SPRITE_FIXTURE } from "./dossier-grouped-fixture";
import type { IndexSpriteDoc } from "./dossier-grouped-fixture";
import { applyPublicationPolicy, unplacedPath } from "./dossier";
import type { Dossier, TerminationInput } from "./dossier";
import { RESEARCH_PORTFOLIO_FIXTURE } from "./research-dossier-fixture";
import {
  assertNoFutureDisplayDates,
  emptyPortfolio,
  type ResearchDossierPortfolio,
} from "./research-dossier";
import { LEVERAGE_METRIC_FIXTURE, type LeverageMetric } from "./leverage-fixture";

// The per-surface contract types (P27.1) the getters below are typed against.
import type { MapAsset, DensityBin } from "./map";
import { recordBasis } from "./record-basis";
import type { DedupFields, RecordBasis } from "./record-basis";
import type { NetworkNode, NetworkEdge, AccessPath } from "./network";
import type { FreshnessRow, CoverageMetric } from "./metrics";
import type { ContractWatchItem } from "./watch";
import type { EvidenceArtifact, DecisionPoint } from "./recommender";
import { CURRENCY_CODES, DIRECTNESS_CODES } from "./recommender";
import type { ClaimView, Capture } from "./evidence-viewer";
import type { CorrectionEntry } from "./corrections";
import type { ResearchTaskCard, JurisdictionClaim } from "./research-queue";
import {
  assertDraftsNeverSent,
  parseDraftsEnvelope,
  type RecordsRequestDraft,
} from "./records-drafts";
import type { QueueCampaign, QueueMeta } from "./queue-hub";
import type { ProvenanceSummary } from "./provenance";
import { DEFAULT_PROVENANCE } from "./provenance";
import type { HostileReaderReview } from "./editorial";
import type { CompartmentTileSource } from "./map-tiles";
import { MAP_CITIES_FIXTURE, MAP_PLACE_FRAMES_FIXTURE } from "./map-places-fixture";
import type { PlaceCitiesDoc, PlaceFrame } from "./map-places-fixture";
import { RELEASE_CATALOG_FIXTURE } from "./releases-fixture";
import type { ReleaseCatalog } from "./releases";
import { getIssues } from "./issues";
import { getSourceChangelog } from "./source-changelog";
import { CHANGES_FIXTURE } from "./changes-fixture";
import {
  validateChangesFeed,
  validateChangesIndex,
  validateSourceChanges,
  type ReleaseChangesDoc,
} from "./changes";
import { getReleaseStamp, releaseRoot } from "./release-stamp";
import type { MapSite, GraphNode, GraphEdge, EntityFixture, AsOfEcho } from "./fixtures";
import { AS_OF, RULESET_VERSION } from "./fixtures";
// P34.19 (F-337/F-403): the committed publication-withdrawal list + the
// express-terms disclosure contract — every export-mode payload keyed on a
// suppressed claim/entity/upstream id is filtered by ONE shared list.
import { dropWithdrawn, isWithdrawn } from "./withdrawals";
import {
  isTermsDisclosure,
  TERMS_DISCLOSURE_FIXTURE,
  type TermsDisclosure,
} from "./terms-disclosure";
import { SOURCES_FIXTURE, sourceLicenceTable, type SourceLicenceRow } from "./sources";
import {
  SOURCE_COUNTS_FIXTURE,
  SOURCE_ROWS_DOC_FIXTURE,
  isSourceCountsDoc,
  isSourceRowsDoc,
  type SourceCountsDoc,
  type SourceRowsDoc,
} from "./source-counts";
import {
  SOURCE_EXECUTIONS_FIXTURE,
  SOURCE_FRESHNESS_FIXTURE,
} from "./source-page";
import { getSourceCaptures, getSourceEntities, getSourceVersions } from "./source-page-b";
import { getStatusLane } from "./status-lane";
import { isResolutionEval, type ResolutionEval } from "./resolution-eval";
import { isMechEval, type MechEval } from "./mech-eval";
import {
  isQualityPage,
  isQualityProbeRun,
  type QualityPage,
  type QualityProbeRun,
} from "./quality";
import { STATEMENT_FIXTURES } from "./statements-fixture";
import type { StatementRow } from "./provenance-panel";
import { isDataDictionary, type DataDictionary } from "./dictionary";
import { DICTIONARY_FIXTURE } from "./dictionary-fixture";
import { isDownloadListing, type DownloadListing } from "./downloads";
import { DOWNLOAD_LISTING_FIXTURE } from "./downloads-fixture";
import {
  ENTITY_SLUG_HISTORY_FIXTURE,
  type EntitySlugHistoryRow,
} from "./entity-history";
import {
  isEntityPageTwin,
  type EntityLabelRow,
  type EntityPageTwin,
} from "./entity-page";
import {
  ENTITY_LABEL_FIXTURES,
  ENTITY_PAGE_FIXTURES,
} from "./entity-page-fixtures";
import {
  relationshipsCsv,
  relationshipsDoc,
  statementsJsonl,
} from "./entity-downloads";
import {
  PROCUREMENT_RELEVANCE_FIXTURE,
  isProcurementRelevanceDoc,
  type ProcurementRelevanceRow,
} from "./procurement-relevance";
import { DOSSIER_SOURCES_FIXTURE } from "./dossier-sources-fixture";
import { isDossierSourcesDoc, type DossierSourcesDoc } from "./dossier-sources";
import { fixtureFigureTwin } from "./dossier-visuals-fixture";
import {
  decodeComponentsIndex,
  decodeGraphIndex,
  decodeOverview,
  mergeOverviews,
  type ComponentsIndexEntry,
  type GraphIndexEntry,
  type GraphOverview,
} from "./graph-overview";
import {
  COMPONENTS_INDEX_FIXTURE,
  GRAPH_INDEX_FIXTURE,
  GRAPH_OVERVIEW_FIXTURES,
  GRAPH_PLACE_FIXTURES,
} from "./graph-overview-fixture";
import {
  isWatchKind,
  watchDecisionPoint,
  type WatchEnvelopeV2,
  type WatchItemV2,
} from "./watch-v2";
import { WATCH_V2_FIXTURE } from "./watch-v2-fixture";

// The committed fixtures the data layer serves in `fixtures` mode (and that the P27.5
// fixture-export harness serialises into the export layout). The PAGES import none of
// these directly — the data layer is the single seam (ADR-066, SIG-UI-036).
import {
  MAP_ASSETS,
  DENSITY_BINS,
  NETWORK_NODES,
  NETWORK_EDGES,
  ACCESS_PATHS,
  FOCUS_ENTITY_ID,
} from "./map-network-fixture";
import {
  FRESHNESS_ROWS,
  COVERAGE_METRICS,
  CORRECTIONS,
  CORRECTIONS_PROVENANCE,
  RESEARCH_QUEUE,
  RESEARCH_QUEUE_PROVENANCE,
  RECORDS_REQUEST_DRAFTS,
  JURISDICTION_CLAIMS,
  QUEUE_AS_OF,
  QUEUE_CAMPAIGNS,
  GENERATED_RATIONALE_TEMPLATES,
} from "./corrections-methodology-fixture";
import {
  WATCH_ITEMS,
  DECISION_POINT,
  EVIDENCE_ARTIFACTS,
  EVIDENCE_SUBJECT_NEIGHBOURS,
  CLAIM_VIEWS,
  CLAIM_VIEW_STATS,
  DIFF_CAPTURES,
} from "./watch-evidence-fixture";
import {
  REFERENCE_MAP_SITES,
  REFERENCE_GRAPH_NODES,
  REFERENCE_GRAPH_EDGES,
  OKCPD,
} from "./fixtures";

export type DataSource = "fixtures" | "export" | "national";

/**
 * The active data source (build-time env; defaults to `fixtures` so CI is
 * unchanged). `national` (P35.51, SIG-FIND-005, K0 §4.12.6) is a DECLARED
 * overlay: the generated deterministic national fixture supplies the heavy
 * artifacts it names (`web/map.json`, `web/network.json`,
 * `web/tiles/*-sites.pmtiles`, `manifest.json`, `<comp>/ATTRIBUTION.json`,
 * `web/jurisdiction_key_map.json`), and every surface the overlay does not
 * cover serves the committed fixture corpus — `dataSource() !== "export"`
 * reads the committed fixture, never a silent export read. The national
 * manifest lists exactly the artifacts the overlay owns; a missing or
 * malformed one fails LOUD like an export read.
 */
export function dataSource(): DataSource {
  const v = process.env.SIG_DATA_SOURCE;
  if (v === "export") return "export";
  if (v === "national") return "national";
  return "fixtures";
}

/**
 * The repository root. `import.meta.url` is not stable across bundling: in the
 * prerender worker this module is a chunk under `web/dist/.prerender/chunks/`,
 * so a fixed `../../../` lands at `web/`, not the workspace root. Walk up until
 * the `uv.lock` workspace marker is found; that file exists only at the root.
 */
function repoRoot(): string {
  let dir = fileURLToPath(new URL(".", import.meta.url));
  for (;;) {
    if (existsSync(`${dir}uv.lock`)) return dir.endsWith("/") ? dir : `${dir}/`;
    const parent = dir.replace(/[^/]+\/?$/, "");
    if (parent === dir || parent === "") {
      throw new Error(`repoRoot: walked above ${dir} without finding uv.lock`);
    }
    dir = parent;
  }
}

/**
 * The export directory `sig-exports build --jurisdiction <j> --out <dir>` wrote.
 * `SIG_EXPORT_DIR` overrides; the default is the OKC output path the composed run
 * (`docs/build/tools/run_okc.sh`) uses.
 */
export function exportDir(): string {
  const override = process.env.SIG_EXPORT_DIR;
  if (override !== undefined && override !== "") {
    // `npm --prefix web` runs scripts with cwd=web/, so a repo-relative
    // `SIG_EXPORT_DIR` must be anchored at the repo root, not the cwd.
    return override.startsWith("/") ? override : `${repoRoot()}${override}`;
  }
  return `${repoRoot()}exports/out/okc`;
}

/**
 * The directory `scripts/ci/build_national_fixture.py` wrote — the
 * deterministic synthetic national fixture (≥ 232k sites / ≥ 5k agencies /
 * ≥ 400k sharing edges, invented names only, F-173). `SIG_NATIONAL_DIR`
 * overrides; the default is the gitignored `web/national/` the
 * `fixture:national` npm script regenerates.
 */
export function nationalDir(): string {
  const override = process.env.SIG_NATIONAL_DIR;
  if (override !== undefined && override !== "") {
    return override.startsWith("/") ? override : `${repoRoot()}${override}`;
  }
  return `${repoRoot()}web/national`;
}

/** Read + parse `<nationalDir>/web/<name>` — the national overlay's artifacts
 * fail LOUD exactly like an export read (SIG-UI-036: never a silent fixture
 * fall-back inside an overlay read). */
function readNationalArtifact<T>(
  name: string,
  validate: (parsed: unknown, path: string) => T,
): T {
  const path = `${nationalDir()}/web/${name}`;
  let parsed: unknown;
  try {
    parsed = readJsonArtifact(path);
  } catch (cause) {
    if (isJsonParseFailure(cause)) throw cause;
    throw new Error(
      `SIG_DATA_SOURCE=national but the national fixture artifact is missing: ${path}. ` +
        "Regenerate the fixture (`npm run fixture:national`, " +
        "scripts/ci/build_national_fixture.py) — the overlay names this artifact.",
      { cause },
    );
  }
  return validate(parsed, path);
}

/**
 * The layout root a heavy-artifact read uses: the national fixture dir under
 * `national`, the export dir under `export` (never reached under `fixtures`).
 */
function layoutDir(): string {
  return dataSource() === "national" ? nationalDir() : exportDir();
}

/**
 * Per-build memoisation for the corpus-scale indexes (D-P37.65a-2 (b)):
 * every entity/claim route resolves against these maps, so without the memo
 * each of the ~258k entity pages re-parsed the full multi-GB statements /
 * sites corpus — O(corpus) per route, quadratic over the build. The key
 * folds in the resolved data root, so a flipped `SIG_DATA_SOURCE` /
 * `SIG_EXPORT_DIR` / `SIG_NATIONAL_DIR` (unit tests, a second dist build in
 * one process) re-reads honestly, while one build over one layout parses
 * exactly once — O(corpus) total.
 */
const _corpusCaches = new Map<string, unknown>();

function cachedCorpus<T>(key: string, build: () => T): T {
  if (_corpusCaches.has(key)) return _corpusCaches.get(key) as T;
  const value = build();
  _corpusCaches.set(key, value);
  return value;
}

/**
 * D-P37.68d-3: the same per-build memo for derived corpus models built in
 * other modules (e.g. the dossier sites model) — keyed by the resolved data
 * source + root, so a flipped data source re-derives honestly. The value is
 * shared: callers must treat it as read-only.
 */
export function memoCorpus<T>(key: string, build: () => T): T {
  const mode = dataSource();
  const root = mode === "fixtures" ? "" : layoutDir();
  return cachedCorpus(`${key}|${mode}|${root}`, build);
}

/**
 * The dossiers the site renders. In `fixtures` mode this is the committed fixture
 * set; in `export` mode it is `<exportDir>/web/dossiers.json` — the web-shaped
 * dossier bundle the jurisdiction export emits (the same `Dossier` contract).
 *
 * Every dossier passes through `applyPublicationPolicy` HERE — the single data
 * funnel — so the officer-naming + jurisdiction gates (SIG-PUB-007/008/017,
 * P35.28) bind on ALL dossier surfaces: the page still applies the gate at
 * render (`[slug].astro`, idempotent — it only ever withholds), and the print
 * export, the static JSON endpoint, and the map/list readers inherit it through
 * this funnel (the E1/NEW-12 defect class: a gated row must never reach a
 * built surface ungated).
 */
export function getDossiers(): Dossier[] {
  if (dataSource() !== "export") {
    // P36.55 (VIZ-02): the committed visuals fixture mints each dossier's
    // `figures[]` twin (the export emits it on `sig.dossier/2`; the fixture
    // corpus attaches the same shape so every render path reads one wire).
    return DOSSIERS.map((d) => {
      const twin = d.figures ? undefined : fixtureFigureTwin(
        d.slug,
        d.level === "country" || d.level === "state_province",
      );
      return applyPublicationPolicy(twin ? { ...d, figures: twin } : d);
    });
  }
  // P35.45: the per-dossier artifact set — `web/dossiers/<slug-path>.json`
  // (nested paths mirroring the canonical jurisdiction chain) — supersedes
  // the `web/dossiers.json` monolith, which a pre-P35.45 export still emits.
  // Both are read; the directory wins when it exists.
  // D-P37.68d-3: one read + policy pass per build and data root. A
  // placement-bound export carries ~40k per-dossier files, and every dossier
  // page reaches this funnel, so an unmemoised walk is quadratic over the
  // build. Callers get a fresh array over the shared (read-only) rows.
  return [
    ...cachedCorpus(`dossiers|export|${exportDir()}`, () => readExportDossiers()),
  ];
}

function readExportDossiers(): Dossier[] {
  const dir = `${exportDir()}/web/dossiers`;
  let exportDossiers: Dossier[];
  if (existsSync(dir)) {
    const files: string[] = [];
    const walk = (sub: string): void => {
      for (const entry of readdirSync(`${dir}${sub}`, { withFileTypes: true })) {
        if (entry.isDirectory()) walk(`${sub}/${entry.name}`);
        else if (entry.name.endsWith(".json") && entry.name !== "index.json") {
          files.push(`${sub}/${entry.name}`);
        }
      }
    };
    walk("");
    exportDossiers = dropWithdrawn(
      files
        .sort()
        .map((f) => JSON.parse(readFileSync(`${dir}${f}`, "utf-8")) as Dossier),
    );
  } else {
    const path = `${exportDir()}/web/dossiers.json`;
    let raw: string;
    try {
      raw = readFileSync(path, "utf-8");
    } catch (cause) {
      throw new Error(
        `SIG_DATA_SOURCE=export but the export dossier bundle is missing: ${path}. ` +
          `Run \`sig-exports build --jurisdiction <j> --out <dir>\` first ` +
          `(see docs/build/tools/run_okc.sh).`,
        { cause },
      );
    }
    const parsed: unknown = JSON.parse(raw);
    if (!Array.isArray(parsed)) {
      throw new Error(`${path}: expected a JSON array of dossiers, got ${typeof parsed}`);
    }
    exportDossiers = dropWithdrawn(parsed as Dossier[]);
  }
  // The export carries the real jurisdiction (OKC). The FR/BE dossiers are the
  // SIG-PUB-017 publication-adapter *demonstrations* the shell ships regardless of
  // data source (they show the jurisdiction-conditional withholding, not export
  // data), so they render in both modes and the e2e/a11y surface is identical.
  // P30.3: the SIG-PUB-017 jurisdiction DEMONSTRATIONS (Paris / Brussels fixture dossiers)
  // carry demo facts; a real-data build never lists them as dossiers (§3.1). The P27.5
  // fixture-export harness ships them as an optional presentation artifact instead.
  return [...exportDossiers, ...jurisdictionDemos()].map((d) => applyPublicationPolicy(d));
}

/** The SIG-PUB-017 demo dossiers in export mode: only when the bundle ships them (P30.3). */
function jurisdictionDemos(): Dossier[] {
  return readPresentation<Dossier[]>("jurisdiction_dossiers", []);
}

// ---------------------------------------------------------------------------
// P36.52 (DSRC-02): the `sig.dossier-sources/1` contribution artifacts —
// `web/dossier_sources/<slug-path>.json` (nested paths mirroring the
// canonical jurisdiction chain). Fixtures mode serves the committed corpus;
// export mode walks the emitted directory. A missing artifact is an honest
// absence (the explorer route is never emitted for a dossier without one —
// the "Where this comes from" block says so rather than linking a 404).
// ---------------------------------------------------------------------------

let _dossierSourcesCache: Map<string, DossierSourcesDoc> | null = null;

/** Every emitted `sig.dossier-sources/1` document, keyed by dossier slug path. */
export function getDossierSourcesMap(): Map<string, DossierSourcesDoc> {
  if (_dossierSourcesCache !== null) return _dossierSourcesCache;
  const map = new Map<string, DossierSourcesDoc>();
  if (dataSource() !== "export") {
    for (const [slug, doc] of Object.entries(DOSSIER_SOURCES_FIXTURE)) map.set(slug, doc);
  } else {
    const dir = `${exportDir()}/web/dossier_sources`;
    if (existsSync(dir)) {
      const files: string[] = [];
      const walk = (sub: string): void => {
        for (const entry of readdirSync(`${dir}${sub}`, { withFileTypes: true })) {
          if (entry.isDirectory()) walk(`${sub}/${entry.name}`);
          else if (entry.name.endsWith(".json")) files.push(`${sub}/${entry.name}`);
        }
      };
      walk("");
      for (const f of files.sort()) {
        const parsed: unknown = JSON.parse(readFileSync(`${dir}${f}`, "utf-8"));
        if (!isDossierSourcesDoc(parsed, `${dir}${f}`)) {
          throw new Error(`${dir}${f}: not a valid sig.dossier-sources/1 artifact`);
        }
        map.set((parsed as DossierSourcesDoc).jurisdiction.slug_path, parsed as DossierSourcesDoc);
      }
    }
  }
  _dossierSourcesCache = map;
  return map;
}

/** One dossier's contribution artifact — `null` when the release emitted none. */
export function getDossierSources(slug: string): DossierSourcesDoc | null {
  return getDossierSourcesMap().get(slug) ?? null;
}

/**
 * The reviewed research-dossier portfolio (P32.17, SIG-DOS-001/002) —
 * `sig.dossier-portfolio/1`, a SEPARATE artifact class from the §39.2 inventory
 * dossiers above: an evidence-complete twelve-question portfolio where every
 * answer carries a state, an evidence or search basis, and a fact-to-capture
 * citation.
 *
 *   - `fixtures` mode — the committed fixture portfolio (exercises all six
 *     answer states).
 *   - `export` mode — `<exportDir>/web/research_dossiers.json`, emitted by
 *     `sig-exports` only when reviewed `sig.dossier-packet/1` inputs were
 *     supplied. A MISSING artifact is honest absence (no reviewed dossier is
 *     authored yet) and reads as the empty portfolio — unlike the inventory
 *     bundle, it is never a build error: packets are authored per dossier
 *     ticket, not minted mechanically.
 */
export function getResearchDossierPortfolio(): ResearchDossierPortfolio {
  let portfolio: ResearchDossierPortfolio;
  if (dataSource() !== "export") {
    portfolio = RESEARCH_PORTFOLIO_FIXTURE;
  } else {
    const path = `${exportDir()}/web/research_dossiers.json`;
    try {
      const parsed = JSON.parse(readFileSync(path, "utf-8")) as ResearchDossierPortfolio;
      if (!Array.isArray(parsed.dossiers)) {
        throw new Error(`${path}: .dossiers is not an array`);
      }
      portfolio = parsed;
    } catch (cause) {
      if ((cause as NodeJS.ErrnoException).code === "ENOENT") return emptyPortfolio();
      throw cause;
    }
  }
  // P34.35 (DR-C4-15): the build-time date guard — a displayed date later
  // than the build clock fails the build here, on every render path.
  for (const d of portfolio.dossiers) assertNoFutureDisplayDates(d);
  return portfolio;
}

/**
 * The §7 contribution-back leverage metric (P21.7, SIG-CONTRIB-016e): the count of
 * SIG-originated operator-attribution suggestions accepted upstream, read from the
 * public OSM changeset feed via the declared hashtag.
 *
 *   - `fixtures` mode — the committed sample (`leverage-fixture.ts`).
 *   - `export` mode — `<exportDir>/web/leverage.json`, a first-class web
 *     artifact of every spine export since P34.34a (`build_spine_export`
 *     writes the recorded metric, or the honest zeroed ledger when no
 *     changeset feed was bound; the standalone
 *     `sig-tasks osm-feed pull --out <dir>` emits the same shape).
 *
 * `export` mode fails LOUD if the artifact is missing — never a silent
 * fall-back to fixtures (that would fabricate the metric). A missing file on a
 * P34.34a-era export means the export is stale or malformed, so the error names
 * the export build. The record carries only the hashtag, the accepted count,
 * and the attributed changeset ids — no OSM user data (Part VIII §0.7).
 */
export function getLeverageMetric(): LeverageMetric {
  if (dataSource() !== "export") return LEVERAGE_METRIC_FIXTURE;
  const path = `${exportDir()}/web/leverage.json`;
  let raw: string;
  try {
    raw = readFileSync(path, "utf-8");
  } catch (cause) {
    throw new Error(
      `SIG_DATA_SOURCE=export but the leverage metric artifact is missing: ${path}. ` +
        `Rebuild the export (\`sig-exports build\` emits it since P34.34a) or ` +
        `run \`sig-tasks osm-feed pull --out <dir>\` (P21.7).`,
      { cause },
    );
  }
  const parsed = JSON.parse(raw) as Partial<LeverageMetric>;
  if (
    typeof parsed.hashtag !== "string" ||
    typeof parsed.accepted_operator_attributions !== "number" ||
    !Array.isArray(parsed.attributed_changeset_ids)
  ) {
    throw new Error(`${path}: not a valid leverage metric record`);
  }
  return parsed as LeverageMetric;
}

// --------------------------------------------------------------------------- //
// The per-surface getters (P27.5, LAUNCH.5) — the frozen P27.1 contracts.
//
// Every public surface reads its data through ONE of these. In `fixtures` mode
// (the CI default) each returns the committed fixture; in `export` mode each reads
// `<exportDir>/web/<artifact>.json` — the web-shaped bundle the P27.4 spine export
// emits — and FAILS LOUD if the artifact is missing or malformed. There is NEVER a
// silent fall-back to fixtures in export mode: a missing artifact is a build error,
// because a green build off missing data would fabricate the surface (SIG-UI-036,
// the §3.1 defining standard).
// --------------------------------------------------------------------------- //

/**
 * Parsed-artifact cache for the document readers (D-P37.65a-2 (b)): the
 * per-page getters re-read + re-parsed multi-MB artifacts on every route
 * (`map.json` ~110 MB, `research_queue.json` ~17 MB at national scale —
 * O(artifact) per page, quadratic over the build). Keyed on path and
 * validated on `mtimeMs` + `size`, so a rewritten artifact re-reads honestly
 * while an unchanged one parses exactly once per build.
 */
const _artifactDocCache = new Map<string, { mtimeMs: number; size: number; doc: unknown }>();

/** `readFileSync` + `JSON.parse`, once per file revision. Throws the same
 *  `not valid JSON` error the inline parses did; fs failures propagate. */
function readJsonArtifact(path: string): unknown {
  const st = statSync(path);
  const hit = _artifactDocCache.get(path);
  if (hit !== undefined && hit.mtimeMs === st.mtimeMs && hit.size === st.size) {
    return hit.doc;
  }
  let doc: unknown;
  try {
    doc = JSON.parse(readFileSync(path, "utf-8"));
  } catch (cause) {
    throw new Error(`${path}: not valid JSON`, { cause });
  }
  _artifactDocCache.set(path, { mtimeMs: st.mtimeMs, size: st.size, doc });
  return doc;
}

/** True for the "not valid JSON" error `readJsonArtifact` raises — lets the
 *  caller keep its distinct missing-vs-malformed messages. */
function isJsonParseFailure(cause: unknown): boolean {
  return cause instanceof Error && cause.message.endsWith(": not valid JSON");
}

/** Read + parse `<exportDir>/web/<name>`, failing LOUD (never a silent fixtures fall-back). */
function readExportArtifact<T>(name: string, validate: (parsed: unknown, path: string) => T): T {
  const path = `${exportDir()}/web/${name}`;
  let parsed: unknown;
  try {
    parsed = readJsonArtifact(path);
  } catch (cause) {
    if (isJsonParseFailure(cause)) throw cause;
    throw new Error(
      `SIG_DATA_SOURCE=export but the export artifact is missing: ${path}. ` +
        "Run `sig-exports build --from-spine --dsn <dsn> --out <dir>` (or, for a local " +
        "fixture-equivalent bundle, `node web/scripts/build-fixture-export.<dir>`) first.",
      { cause },
    );
  }
  return validate(parsed, path);
}

function requireArray(parsed: unknown, path: string): unknown[] {
  if (!Array.isArray(parsed)) {
    throw new Error(`${path}: expected a JSON array, got ${typeof parsed}`);
  }
  return parsed;
}

/**
 * The bundle's own build stamp — `<dir>/datapackage.json#created`
 * (P37.34, SIG-WATCH-006). A bare-array `watch.json` (a pre-P35.43 export,
 * or the national overlay's empty watch feed) reads to a stripped
 * `sig/watch/2` envelope carrying no `generated_at`/`as_of`; the feeds'
 * `DTSTAMP`/`lastBuildDate` then take the bundle's recorded build time — a
 * real artifact stamp, never a wall clock or a fixture constant. `null` in
 * `fixtures` mode (the committed envelope always carries its own stamp) and
 * `null` when the bundle records no `created` (the caller fails loud —
 * a feed timestamp is never fabricated).
 */
export function exportBundleStamp(): string | null {
  const src = dataSource();
  if (src === "fixtures") return null;
  const dir = src === "national" ? nationalDir() : exportDir();
  const path = `${dir}/datapackage.json`;
  let raw: string;
  try {
    raw = readFileSync(path, "utf-8");
  } catch {
    return null;
  }
  try {
    const created = (JSON.parse(raw) as { created?: unknown }).created;
    return typeof created === "string" && created !== "" ? created : null;
  } catch {
    return null;
  }
}

/** Surface 3 — the map layer's assets (§39.3, `map.ts#MapAsset`). Export: `web/map.json` `.assets`. */
export function getMapSites(): MapAsset[] {
  if (dataSource() === "national") {
    // The national overlay's declared map layer — ≥ 232k synthetic sites.
    return readNationalArtifact("map.json", (parsed, path) => {
      const assets = (parsed as { assets?: unknown })?.assets;
      if (!Array.isArray(assets)) {
        throw new Error(`${path}: expected an object with an "assets" array (map layer)`);
      }
      return assets as MapAsset[];
    });
  }
  if (dataSource() !== "export") return MAP_ASSETS;
  // D-P37.68d-3: the withdrawn filter over the national map layer runs once
  // per build and data root, not once per dossier page.
  return [
    ...cachedCorpus(`mapSites|export|${exportDir()}`, () =>
      readExportArtifact("map.json", (parsed, path) => {
        const assets = (parsed as { assets?: unknown })?.assets;
        if (!Array.isArray(assets)) {
          throw new Error(`${path}: expected an object with an "assets" array (map layer)`);
        }
        return dropWithdrawn(assets as MapAsset[]);
      }),
    ),
  ];
}

/** Surface 4 — the sharing network (§39.4). Export: `web/network.json`. */
export interface NetworkData {
  nodes: NetworkNode[];
  edges: NetworkEdge[];
  accessPaths: AccessPath[];
}

export function getNetwork(): NetworkData {
  if (dataSource() === "national") {
    // The national overlay's declared graph — ≥ 5k agency nodes + ≥ 400k
    // sharing edges (the prop-window the page serves stays bounded).
    return readNationalArtifact("network.json", (parsed, path) => {
      const o = parsed as { nodes?: unknown; edges?: unknown; access_paths?: unknown };
      if (!Array.isArray(o?.nodes) || !Array.isArray(o?.edges)) {
        throw new Error(`${path}: expected an object with "nodes" and "edges" arrays`);
      }
      return {
        nodes: o.nodes as NetworkNode[],
        edges: o.edges as NetworkEdge[],
        accessPaths: (Array.isArray(o.access_paths) ? o.access_paths : []) as AccessPath[],
      };
    });
  }
  if (dataSource() !== "export") {
    return { nodes: NETWORK_NODES, edges: NETWORK_EDGES, accessPaths: ACCESS_PATHS };
  }
  return readExportArtifact("network.json", (parsed, path) => {
    const o = parsed as { nodes?: unknown; edges?: unknown; access_paths?: unknown };
    if (!Array.isArray(o?.nodes) || !Array.isArray(o?.edges)) {
      throw new Error(`${path}: expected an object with "nodes" and "edges" arrays`);
    }
    return {
      nodes: o.nodes as NetworkNode[],
      edges: o.edges as NetworkEdge[],
      accessPaths: (Array.isArray(o.access_paths) ? o.access_paths : []) as AccessPath[],
    };
  });
}

/** Surface 5 — per-source data freshness (§32.4). Export: `web/freshness.json`. */
export function getFreshness(): FreshnessRow[] {
  if (dataSource() !== "export") return FRESHNESS_ROWS;
  return readExportArtifact("freshness.json", (p, path) => requireArray(p, path) as FreshnessRow[]);
}

/** Surface 6 — coverage metrics (§32.5). Export: `web/coverage.json`. */
export function getCoverage(): CoverageMetric[] {
  if (dataSource() !== "export") return COVERAGE_METRICS;
  return readExportArtifact("coverage.json", (p, path) => requireArray(p, path) as CoverageMetric[]);
}

/**
 * The `sig.watch-item/1` subset this surface consumes (P35.43, `sig/watch/2`).
 * Only the contract kinds (`renewal_deadline`/`contract_expiry`) carry a
 * `termination` block and so map back onto the legacy `ContractWatchItem`
 * contract — the other §5.2 kinds have no renewal watch representation and are
 * the v2 surface's own concern (the §39.5 render rows land in a later ticket).
 */
interface LegacyWatchItemRow {
  handle?: string;
  kind?: string;
  title?: string;
  date?: string;
  subjects?: string[];
  body?: string | null;
  place?: { key?: string | null } | null;
  termination?: TerminationInput | null;
  contested?: boolean;
}

/** The `sig/watch/2` envelope — `items` is the versioned item list. */
interface LegacyWatchEnvelope {
  schema?: string;
  items?: unknown;
}

/**
 * Project one `sig.watch-item/1` onto the legacy `ContractWatchItem` wire —
 * the bridge that keeps the §39.5 page + subscriptions working on a v2
 * artifact until the surface rows render v2 natively (P35.43 back-compat).
 * Non-contract kinds return `null` (no termination semantics to carry).
 */
function watchItemToContractRow(item: LegacyWatchItemRow): ContractWatchItem | null {
  const termination = item.termination;
  if (termination == null) return null;
  const place = item.place ?? null;
  return {
    contract_id: item.subjects?.[0] ?? item.handle ?? "",
    subject_label: item.body ?? item.title ?? "",
    jurisdiction: place?.key ?? "unplaced",
    termination,
    renewal_window_days: termination.notice_window_days ?? null,
    approving_body: item.body ?? null,
    next_scheduled_meeting: null,
    replacement_procurement: null,
    contested: item.contested === true,
  };
}

/**
 * Surface 7 — the renewal/contract watch (§39.5). Export: `web/watch.json`.
 * P35.43 emits the versioned `sig/watch/2` envelope; a pre-P35.43 export emits
 * the bare `ContractWatchItem[]` — both shapes read to the same row list, and
 * a kind without a `termination` block simply has no renewal-watch row (the
 * v1 surface's honest-empty state stays truthful).
 */
export function getWatch(): ContractWatchItem[] {
  if (dataSource() !== "export") return WATCH_ITEMS;
  return readExportArtifact("watch.json", (p, path) => {
    if (Array.isArray(p)) {
      return dropWithdrawn(p as ContractWatchItem[]);
    }
    const env = p as LegacyWatchEnvelope;
    const items = requireArray(env?.items, `${path}#items`) as LegacyWatchItemRow[];
    return dropWithdrawn(
      items
        .map(watchItemToContractRow)
        .filter((row): row is ContractWatchItem => row !== null),
    );
  });
}

/**
 * The `sig/watch/2` envelope — the K7 decision calendar's wire artifact
 * (P36.59, WX-04a). Export: `web/watch.json`.
 *
 *   - `fixtures` mode — the committed `WATCH_V2_FIXTURE` envelope.
 *   - `export` mode — the emitted envelope; `items` is a required array
 *     (fail loud when absent). A bare `ContractWatchItem[]` array is a
 *     pre-P35.43 artifact: the v2 surface renders `items: []` with no
 *     coverage block — the `not_connected` typed state, never fabricated
 *     coverage (the v1 rows still drive the legacy subscription feeds
 *     through `getWatch()`).
 */
export function getWatchV2(): WatchEnvelopeV2 {
  if (dataSource() !== "export") return WATCH_V2_FIXTURE;
  return readExportArtifact("watch.json", (p, path) => {
    if (Array.isArray(p)) return { schema: "sig/watch/2", items: [] };
    const env = p as WatchEnvelopeV2;
    const items = requireArray(env?.items, `${path}#items`) as WatchItemV2[];
    for (const item of items) {
      if (typeof item.handle !== "string" || item.handle === "") {
        throw new Error(`${path}#items: a sig.watch-item/1 row lacks its handle (SIG-ENG-042)`);
      }
      if (!isWatchKind(String(item.kind))) {
        throw new Error(
          `${path}#items: unknown watch kind "${String(item.kind)}" on ${item.handle} — ` +
            "a producer/schema drift, never rendered (SIG-ENG-042)",
        );
      }
    }
    return env;
  });
}

/** Surface 8 — the evidence recommender + viewer (§39.5a/§39.6). Export: `web/evidence.json`. */
export interface EvidenceData {
  artifacts: EvidenceArtifact[];
  claimViews: ClaimView[];
  /**
   * P37.37 (EV-03 / SIG-EVUI-009): the emitted `build.claim_views` disclosure
   * — the published generation cap, the eligible count and the overflow the
   * `/evidence/` hub states verbatim. `null` on a pre-P37.37 export (a
   * typed absence, never a guessed cap).
   */
  claimViewsStats: { cap: number; eligible: number; emitted: number; overflow: number } | null;
  /**
   * P37.30 (K7 §5.7): the one-hop contract/agency neighbourhood map the
   * export emits — canonical subject key/id → the subjects one bound-claim
   * hop links it to. Empty on fixtures and pre-repair exports.
   */
  subjectNeighbours: Record<string, string[]>;
}

/**
 * P37.30 (K7 §5.7): validate the emitted `subject_scores` vocabulary — a
 * score pair carrying a class outside `D1..D6`/`C1..C4` fails typed (the
 * same guard the finite-score check applies), never silently zeroed.
 */
function assertScoreVocab(artifacts: readonly EvidenceArtifact[], path: string): void {
  for (const a of artifacts) {
    for (const s of a.subject_scores ?? []) {
      if (!(DIRECTNESS_CODES as readonly string[]).includes(s.directness)) {
        throw new Error(
          `${path}: subject_scores on ${a.artifact_id} carries directness "${String(s.directness)}" — outside D1..D6`,
        );
      }
      if (!(CURRENCY_CODES as readonly string[]).includes(s.currency)) {
        throw new Error(
          `${path}: subject_scores on ${a.artifact_id} carries currency "${String(s.currency)}" — outside C1..C4`,
        );
      }
    }
  }
}

export function getEvidence(): EvidenceData {
  if (dataSource() !== "export") {
    return {
      artifacts: EVIDENCE_ARTIFACTS,
      claimViews: CLAIM_VIEWS,
      subjectNeighbours: EVIDENCE_SUBJECT_NEIGHBOURS,
      claimViewsStats: CLAIM_VIEW_STATS,
    };
  }
  return readExportArtifact("evidence.json", (parsed, path) => {
    const o = parsed as {
      artifacts?: unknown;
      claim_views?: unknown;
      subject_neighbours?: unknown;
      build?: { claim_views?: unknown };
    };
    if (!Array.isArray(o?.artifacts)) {
      throw new Error(`${path}: expected an object with an "artifacts" array`);
    }
    const artifacts = dropWithdrawn(o.artifacts as EvidenceArtifact[]);
    assertScoreVocab(artifacts, path);
    const neighbours: Record<string, string[]> = {};
    if (o.subject_neighbours != null && typeof o.subject_neighbours === "object") {
      for (const [k, v] of Object.entries(o.subject_neighbours as Record<string, unknown>)) {
        neighbours[k] = Array.isArray(v) ? v.map(String) : [];
      }
    }
    // P37.37 (SIG-EVUI-009): the cap disclosure — read only when the export
    // recorded it; absent = typed absence (the hub says "cap not recorded"),
    // malformed = loud, never a guessed number.
    const cv = o.build?.claim_views;
    let claimViewsStats: EvidenceData["claimViewsStats"] = null;
    if (cv !== undefined) {
      const s = cv as Record<string, unknown>;
      const nums = ["cap", "eligible", "emitted", "overflow"].map((k) => s[k]);
      if (!nums.every((n) => typeof n === "number" && Number.isFinite(n) && n >= 0)) {
        throw new Error(`${path}#build.claim_views: cap/eligible/emitted/overflow must be non-negative numbers`);
      }
      claimViewsStats = {
        cap: s.cap as number,
        eligible: s.eligible as number,
        emitted: s.emitted as number,
        overflow: s.overflow as number,
      };
    }
    return {
      artifacts,
      claimViews: dropWithdrawn(
        (Array.isArray(o.claim_views) ? o.claim_views : []) as ClaimView[],
      ),
      subjectNeighbours: neighbours,
      claimViewsStats,
    };
  });
}

/** Surface 9 — the public corrections log (§39.8). Export: `web/corrections.json`. */
export function getCorrections(): CorrectionEntry[] {
  if (dataSource() !== "export") return CORRECTIONS;
  return readExportArtifact("corrections.json", (p, path) =>
    dropWithdrawn(requireArray(p, path) as CorrectionEntry[]),
  );
}

/** Surface 10 — the research queue (§39.7). Export: `web/research_queue.json`. */
export function getResearchQueue(): ResearchTaskCard[] {
  if (dataSource() !== "export") return RESEARCH_QUEUE;
  return readExportArtifact(
    "research_queue.json",
    (p, path) => dropWithdrawn(requireArray(p, path) as ResearchTaskCard[]),
  );
}

/**
 * P36.63 (RQ-04, SIG-RQ-007/010) — the records-request drafts persisted into
 * the export as `web/records_request_drafts.json` (the
 * `sig.records-request-drafts/1` envelope — the detector's
 * `records_requests.json` shape verbatim, DRAFT state). Export mode: a
 * MISSING artifact is honest absence (a pre-drafts export renders the named
 * absence on each eligible task — the same posture `getQueueCampaigns` takes
 * for an absent campaign dir); a malformed envelope, a non-`drafted` row or a
 * nonzero `sent` count fails LOUD (DRAFT, NEVER SEND — SIG-RQ-007). Fixtures
 * mode serves the committed corpus, run through the same never-send gate so a
 * fixture edit can never mint a `sent` state either.
 */
export function getRecordsRequestDrafts(): RecordsRequestDraft[] {
  if (dataSource() !== "export") {
    assertDraftsNeverSent(RECORDS_REQUEST_DRAFTS, "fixture RECORDS_REQUEST_DRAFTS");
    return RECORDS_REQUEST_DRAFTS;
  }
  const path = `${exportDir()}/web/records_request_drafts.json`;
  if (!existsSync(path)) return [];
  let parsed: unknown;
  try {
    parsed = JSON.parse(readFileSync(path, "utf-8"));
  } catch (cause) {
    throw new Error(`${path}: not valid JSON`, { cause });
  }
  return parseDraftsEnvelope(parsed, path);
}

/** Surface 1 — the dossier index / national landing list (§39.2). Export: `web/dossiers/index.json` (v2) or `web/dossier_index.json` (v1). */
export type DossierIndexRow = Pick<Dossier, "slug" | "subject_label" | "jurisdiction" | "asOf"> & {
  // P35.45 (`sig.dossier-index/2`): a keyed index row carries the canonical
  // identity + roll-up. All optional so a v1 row (or a fixture) still fits.
  jkey?: string;
  name?: string;
  display_name?: string;
  level?: string;
  parent_name?: string | null;
  records?: number;
  records_placed_only_here?: number;
  records_appearing?: number;
  conserved?: boolean;
  // P36.34 (JUR-04): the remaining K4 §5.2 row fields the grouped index
  // renders — the scheme/code pair, the located share, sources, evidence
  // classes, open questions, disagreements, freshness and children, the
  // publication-regime country code, the minted-page basis and the slug
  // path a multi-segment row links through.
  slug_path?: string;
  code?: string;
  scheme?: string;
  jurisdictionCode?: string | null;
  parent_jkey?: string | null;
  parent_slug_path?: string | null;
  located?: { by_point?: number; of?: number };
  sources?: { count: number; top?: string[] };
  evidence_types?: {
    site_observations?: number;
    other_classes?: Record<string, number | string>;
  };
  technology?: string[];
  open_questions?: number;
  disagreements?: {
    declared_here_located_elsewhere?: number;
    located_here_declared_elsewhere?: number;
  };
  freshness?: { newest?: string; oldest?: string };
  children?: { count: number; with_records?: number; pages?: number };
  page_threshold_basis?: string;
};

/** The unplaced sibling block the v2 index carries (`unplaced` in `sig.dossier-index/2`). */
export interface UnplacedIndexEntry {
  slug_path: string;
  href: string;
  report: string;
  records: number;
  excluded_from?: string[];
}

/** The index's `unplaced` sibling — null on fixtures or a v1 export. */
export function getUnplacedIndexEntry(): UnplacedIndexEntry | null {
  if (dataSource() !== "export") {
    return {
      slug_path: "unplaced",
      href: unplacedPath(),
      report: "web/unplaced.json",
      records: 0,
    };
  }
  const v2path = `${exportDir()}/web/dossiers/index.json`;
  if (!existsSync(v2path)) return null;
  const parsed = JSON.parse(readFileSync(v2path, "utf-8")) as {
    unplaced?: UnplacedIndexEntry;
  };
  return parsed.unplaced ?? null;
}

export function getDossierIndex(): DossierIndexRow[] {
  const demoRows = () =>
    jurisdictionDemos().map((d) => ({
      slug: d.slug,
      subject_label: d.subject_label,
      jurisdiction: d.jurisdiction,
      asOf: d.asOf,
    }));
  if (dataSource() !== "export") {
    // P36.34 (JUR-04): fixtures mode serves the committed
    // `sig.dossier-index/2` fixture corpus — the same keyed shape an
    // export emits — then the legacy flat demonstration dossiers (the
    // worked OKC example + the SIG-PUB-017 demos) as unkeyed rows so the
    // grouped index's honest tail still names them.
    const flat = DOSSIERS.filter((d) => d.jurisdiction_key === undefined).map(
      (d) => ({
        slug: d.slug,
        subject_label: d.subject_label,
        jurisdiction: d.jurisdiction,
        asOf: d.asOf,
      }),
    );
    return [...GROUPED_INDEX_FIXTURE.dossiers, ...flat];
  }
  // P35.45: the canonical `web/dossiers/index.json` (`sig.dossier-index/2`)
  // supersedes the flat `web/dossier_index.json` — a placement-bound export
  // emits only the v2 form; a pre-keyed export still emits v1.
  // D-P37.68d-3: memoised per build and data root (every dossier page reads
  // the ~40k-row index); callers get a fresh array.
  return [
    ...cachedCorpus(`dossierIndex|export|${exportDir()}`, () => readExportDossierIndex(demoRows)),
  ];
}

function readExportDossierIndex(demoRows: () => DossierIndexRow[]): DossierIndexRow[] {
  const v2path = `${exportDir()}/web/dossiers/index.json`;
  if (existsSync(v2path)) {
    const parsed = JSON.parse(readFileSync(v2path, "utf-8")) as {
      schema?: string;
      dossiers?: DossierIndexRow[];
    };
    if (!Array.isArray(parsed.dossiers)) {
      throw new Error(`${v2path}: expected a sig.dossier-index/2 object with .dossiers`);
    }
    return [...dropWithdrawn(parsed.dossiers), ...demoRows()];
  }
  return readExportArtifact("dossier_index.json", (p, path) => {
    const rows = dropWithdrawn(requireArray(p, path) as DossierIndexRow[]);
    // The export emits the real jurisdictions; the SIG-PUB-017 FR/BE demonstration
    // dossiers ship regardless of data source (as getDossiers appends them), so the
    // index echoes them too and the surface is identical in both modes.
    return [...rows, ...demoRows()];
  });
}

/** The `sig.dossier-index/2` document `web/dossiers/index.json` serves. */
export interface DossierIndexDocument {
  schema: "sig.dossier-index/2";
  dossiers: DossierIndexRow[];
  unplaced?: UnplacedIndexEntry;
  [key: string]: unknown;
}

/**
 * D-P37.65a-11: the `sig.dossier-index/2` document the `/dossier/` index
 * figures resolve into — their pointers are `/dossiers/<i>/<field>` over the
 * page's keyed rows (`indexFigureSpecs`), so `dossiers` is exactly that
 * keyed row set in the order the page indexes it (withdrawals dropped, the
 * unkeyed demo/flat tail excluded); every other field is the document's
 * own (`unplaced`, `counts`, `placement_rules`, …). Fixtures serve the
 * committed fixture document; a v1-only export has no v2 document → null
 * (no route, and the page renders no keyed-row figures).
 */
export function getDossierIndexDocument(): DossierIndexDocument | null {
  let doc: Record<string, unknown>;
  if (dataSource() !== "export") {
    doc = GROUPED_INDEX_FIXTURE;
  } else {
    const v2path = `${exportDir()}/web/dossiers/index.json`;
    if (!existsSync(v2path)) return null;
    doc = JSON.parse(readFileSync(v2path, "utf-8")) as Record<string, unknown>;
  }
  const keyed = getDossierIndex().filter(
    (r) => typeof r.jkey === "string" && r.jkey.length > 0,
  );
  return { ...doc, schema: "sig.dossier-index/2", dossiers: keyed } as DossierIndexDocument;
}

/**
 * P35.37 (SIG-TRANSP-013, J3 §5.4): where a dossier's record sits inside its
 * manifest-listed artifact — the `data-artifact` + `data-pointer` the dossier's
 * figures resolve into. `index` is the dossier's position in the RAW artifact
 * array (before the withdrawal/policy filters the read path applies): the
 * pointer names the released bytes, not the filtered view. `null` when the
 * artifact carries no record for the slug (the registry builder then emits no
 * dossier figures — the pages assert the registry is non-empty instead).
 */
export interface DossierArtifactRef {
  artifact: string;
  /** The array index the pointer prefixes; `null` when the artifact IS the
   * dossier record (a `web/dossiers/<slug-path>.json` per-dossier file —
   * P35.45), so the figure pointer is rooted at the document itself. */
  index: number | null;
}

export function getDossierArtifactRef(slug: string): DossierArtifactRef | null {
  if (dataSource() !== "export") {
    const i = DOSSIERS.findIndex((d) => d.slug === slug);
    return i >= 0 ? { artifact: "web/dossiers.json", index: i } : null;
  }
  // P35.45: a placement-bound export ships one file per dossier —
  // `web/dossiers/<slug-path>.json` — whose slug IS the nested slug path.
  const dossierDir = `${exportDir()}/web/dossiers`;
  const perDossier = `${dossierDir}/${slug}.json`;
  if (existsSync(perDossier)) {
    return { artifact: `web/dossiers/${slug}.json`, index: null };
  }
  if (!existsSync(dossierDir)) {
    const raw = readExportArtifact("dossiers.json", (p, path) =>
      requireArray(p, path),
    ) as { slug?: unknown }[];
    const i = raw.findIndex((d) => d.slug === slug);
    if (i >= 0) return { artifact: "web/dossiers.json", index: i };
  }
  // The SIG-PUB-017 demonstration dossiers live in the optional presentation
  // overlay (never a public build input — see getDossiers).
  const demos = readPresentation<{ slug?: unknown }[]>("jurisdiction_dossiers", []);
  const j = demos.findIndex((d) => d.slug === slug);
  return j >= 0 ? { artifact: "web/presentation/jurisdiction_dossiers.json", index: j } : null;
}

/**
 * `jurisdiction key → compartment` for every site row the export carries —
 * the dossier-class record-list target (`/r/<pub>/c/<comp>/jurisdiction/<j>/`)
 * resolves its compartment from this map. P35.45: a placement-bound export
 * writes `jurisdiction.jkey` + `jurisdiction.slug_path` on each site row; the
 * map is keyed by BOTH so a dossier page can look up its compartment by the
 * canonical key (`dossier.jurisdiction` on a `sig.dossier/2` row) or by the
 * slug path, while pre-keyed exports keep their declared-id key. Fixtures
 * mode yields the empty map (no release is ever bound to a fixture build →
 * the target is a named absence, never a dead link).
 */
// --------------------------------------------------------------------------- //
// P37.39 (R11-K13-QB-01, L3 §5.2, SIG-CONF-011): the per-record quality-basis
// index — `entity_id → sig.record-basis/1`, normalised once from the CONF-07b
// derivation fields the compartment `sites.jsonl` rows carry verbatim.
// Export mode reads the released rows; fixtures mode derives the same index
// from the committed `map.json`-shaped corpus (the fixture assets carry the
// dedup fields the export emits — the wire shape is identical).
// --------------------------------------------------------------------------- //

export function getRecordBasisIndex(): ReadonlyMap<string, RecordBasis> {
  const mode = dataSource();
  const root =
    mode === "national" ? `${nationalDir()}/web` : mode === "export" ? exportDir() : null;
  // Memoised per data root (D-P37.65a-2): every claim/entity page resolves
  // against this index — the compartment `sites.jsonl` corpus parses once.
  return cachedCorpus(`recordBasis|${mode}|${root ?? ""}`, () => {
    const out = new Map<string, RecordBasis>();
    if (mode === "export" || mode === "national") {
      if (!existsSync(root!)) return out;
      for (const entry of readdirSync(root!)) {
        const p = `${root}/${entry}/sites.jsonl`;
        if (!existsSync(p)) continue;
        for (const line of readLinesSync(p)) {
          const t = line.trim();
          if (!t) continue;
          const row = JSON.parse(t) as Record<string, unknown> & { entity_id?: unknown };
          if (typeof row.entity_id !== "string" || out.has(row.entity_id)) continue;
          const basis = recordBasis(row as DedupFields, {
            placementCheck: row["placement_check"] ?? row["placementCheck"],
            jurisdictionName:
              typeof row["jurisdiction_slug_path"] === "string"
                ? (row["jurisdiction_slug_path"] as string)
                : typeof row["jurisdiction"] === "string"
                  ? (row["jurisdiction"] as string)
                  : null,
            technology: row["technology"],
            technologyStatus: row["technology_status"] ?? row["technologyStatus"],
          });
          if (basis) out.set(row.entity_id, basis);
        }
      }
      return out;
    }
    for (const asset of MAP_ASSETS) {
      const basis = recordBasis(asset as DedupFields, {
        placementCheck: asset.placementCheck,
        jurisdictionName: asset.jurisdiction,
        technology: asset.technology,
        technologyStatus: asset.technologyStatus,
        technologySourceName: asset.sources?.[0],
      });
      if (basis) out.set(asset.id, basis);
    }
    return out;
  });
}

/** One record's basis block, or `null` — the sparse absence. */
export function getRecordBasis(entityId: string): RecordBasis | null {
  return getRecordBasisIndex().get(entityId) ?? null;
}

/** The map layer's `count_interval` block (`web/map.json`, CONF-07b) —
 *  `null` on a pre-P35.47 wire; `{"not_evaluable": reason}` stays honest. */
export function getMapCountInterval():
  | { records?: number; lower?: number; upper?: number; declared_distance_m?: number; display?: string; not_evaluable?: string }
  | null {
  let doc: Record<string, unknown> | null = null;
  if (dataSource() === "national") {
    if (!existsSync(`${nationalDir()}/web/map.json`)) return null;
    doc = JSON.parse(readFileSync(`${nationalDir()}/web/map.json`, "utf-8")) as Record<string, unknown>;
  } else if (dataSource() === "export") {
    doc = readExportArtifact("map.json", (p) => p as Record<string, unknown>);
  } else {
    return null;
  }
  const ci = doc?.["count_interval"];
  return ci !== null && typeof ci === "object"
    ? (ci as { records?: number; lower?: number; upper?: number; declared_distance_m?: number; display?: string; not_evaluable?: string })
    : null;
}

export function getJurisdictionCompartments(): Map<string, string> {
  const mode = dataSource();
  const root = mode === "export" ? exportDir() : null;
  // Memoised per data root (D-P37.65a-2): dossier pages look this up per
  // route — the compartment `sites.jsonl` corpus parses once.
  return cachedCorpus(`jurisdictionCompartments|${mode}|${root ?? ""}`, () => {
    const out = new Map<string, string>();
    if (root === null) return out;
    for (const entry of readdirSync(root)) {
      const p = `${root}/${entry}/sites.jsonl`;
      if (!existsSync(p)) continue;
      for (const line of readLinesSync(p)) {
        const t = line.trim();
        if (!t) continue;
        const row = JSON.parse(t) as {
          jurisdiction?: unknown;
          jurisdiction_key?: unknown;
          jurisdiction_slug_path?: unknown;
        };
        const j = row.jurisdiction;
        const jkey =
          typeof row.jurisdiction_key === "string" && row.jurisdiction_key
            ? row.jurisdiction_key
            : j && typeof j === "object" && typeof (j as { jkey?: unknown }).jkey === "string"
              ? ((j as { jkey: string }).jkey)
              : null;
        const slugPath =
          typeof row.jurisdiction_slug_path === "string" && row.jurisdiction_slug_path
            ? row.jurisdiction_slug_path
            : j && typeof j === "object" && typeof (j as { slug_path?: unknown }).slug_path === "string"
              ? ((j as { slug_path: string }).slug_path)
              : null;
        // The release files a keyed row's record under the place it was put in.
        // The id its source declared (often the state) names a list only on a
        // pre-keyed row; elsewhere it would promise a list nobody emits.
        const declared = !jkey && !slugPath && typeof j === "string" && j ? j : null;
        for (const key of [jkey, slugPath, declared]) {
          if (key && !out.has(key)) out.set(key, entry);
        }
      }
    }
    return out;
  });
}

// --------------------------------------------------------------------------- //
// P35.45 (K4 §5, `sig.unplaced-report/1`, `sig.jurisdiction-key-map/1`,
// `sig.jurisdiction-slug-history/1`): the canonical keyed jurisdiction
// artifacts. All absent on a pre-keyed export or fixtures build — each getter
// reads the honest absence, never fabricates the report.
// --------------------------------------------------------------------------- //

/**
 * One row of the canonical jurisdiction key map
 * (`sig.jurisdiction-key-map/1`): jkey → its display facts + slug path.
 */
export interface JurisdictionKeyMapRow {
  jkey: string;
  name?: string;
  display_name?: string;
  level?: string;
  slug_path?: string;
  parent_jkey?: string | null;
}

/** The unplaced data-quality report (`sig.unplaced-report/1`). */
export interface UnplacedReport {
  schema: string;
  kind?: string;
  name?: string;
  /** K4 §5.5's verbatim header sentence — rendered as the page lede. */
  header?: string;
  note?: string;
  as_of?: string;
  records?: number;
  /** reason → record count (reasons are per (record, source) slices). */
  by_reason?: Record<string, number>;
  /** The §5.5 table rows — reason, records, share, sources, fix. */
  reason_rows?: {
    reason: string;
    records: number;
    /** Percentage of the report total (0–100, 1 decimal). */
    share_percent?: number | null;
    sources?: string[];
    definition?: string;
    fix?: string;
  }[];
  by_source?: {
    source_id: string;
    records: number;
    top_reasons?: { reason: string; records: number }[];
  }[];
  /** reason → its honest definition. */
  reason_definitions?: Record<string, string>;
  check_vocabulary?: string[];
  methodology?: string;
  correction?: { corrections?: string; research_queue?: string; note?: string };
  /** The per-compartment download slot — named absence until DSRC-03 fills it. */
  downloads?: { status?: string; note?: string; items?: unknown[] };
  excluded_from?: string[];
  [key: string]: unknown;
}

/** The jurisdiction key map (jkey → row), or null when absent. */
export function getJurisdictionKeyMap(): Map<string, JurisdictionKeyMapRow> | null {
  if (dataSource() === "fixtures") return null;
  const path = `${layoutDir()}/web/jurisdiction_key_map.json`;
  if (!existsSync(path)) return null;
  // D-P37.68d-3: one parse per build and data root (read-only to callers).
  return cachedCorpus(`jurisdictionKeyMap|${path}`, () => readJurisdictionKeyMap(path));
}

function readJurisdictionKeyMap(path: string): Map<string, JurisdictionKeyMapRow> {
  const parsed = JSON.parse(readFileSync(path, "utf-8")) as {
    jurisdictions?: JurisdictionKeyMapRow[];
    entries?: JurisdictionKeyMapRow[];
    rows?: JurisdictionKeyMapRow[];
  };
  const rows = parsed.jurisdictions ?? parsed.entries ?? parsed.rows ?? [];
  const out = new Map<string, JurisdictionKeyMapRow>();
  for (const r of rows) if (r && typeof r.jkey === "string") out.set(r.jkey, r);
  return out;
}

/**
 * P37.19 (K1 MAP-04, OD-09 [B-23] = a "Natural Earth") — the populated-places
 * cities layer the shared typeahead's `kind=place` entries draw from. The
 * real Natural Earth capture stays HG-03-gated (`natural_earth_10m`), so
 * fixtures mode serves the committed `sig.place-cities/1` fixture — public-
 * domain names and coordinates, the same fixture-bypass posture the boundary
 * pack records. An export that has already landed the gated capture may emit
 * `web/cities.json`; absent means the layer honestly is not there yet — an
 * export build without it carries no cities, never a fabricated set.
 */
export function getMapCities(): PlaceCitiesDoc {
  if (dataSource() === "export") {
    const path = `${layoutDir()}/web/cities.json`;
    if (existsSync(path)) {
      const parsed = JSON.parse(readFileSync(path, "utf-8")) as PlaceCitiesDoc;
      if (parsed.schema === "sig.place-cities/1" && Array.isArray(parsed.cities)) {
        return parsed;
      }
    }
    return { ...MAP_CITIES_FIXTURE, cities: [] };
  }
  return MAP_CITIES_FIXTURE;
}

/**
 * jkey → {name, bbox, chain} — the frames the map resolves `jurisdiction=` and
 * `frame=` through. Export mode reads the emitted `sig.map-dict/1`
 * `jurisdictions` map (`web/map/dict.json`); fixtures mode serves the
 * committed frame table for the grouped-registry fixture keys. Missing keys
 * simply do not frame (honest absence — never a guessed extent).
 */
export function getJurisdictionFrames(): Record<string, PlaceFrame> {
  const out: Record<string, PlaceFrame> = {};
  if (dataSource() === "export") {
    const path = `${layoutDir()}/web/map/dict.json`;
    if (existsSync(path)) {
      try {
        const parsed = JSON.parse(readFileSync(path, "utf-8")) as {
          jurisdictions?: Record<string, {
            name?: string;
            bbox?: number[] | null;
            chain?: string[];
          }>;
        };
        for (const [jkey, j] of Object.entries(parsed.jurisdictions ?? {})) {
          out[jkey] = {
            ...(j.name ? { name: j.name } : {}),
            ...(Array.isArray(j.bbox) && j.bbox.length === 4
              ? { bbox: j.bbox as [number, number, number, number] }
              : {}),
            ...(Array.isArray(j.chain) ? { chain: j.chain } : {}),
          };
        }
        return out;
      } catch {
        // a malformed dict is an honest absence — no frames, never a crash
      }
    }
    return out;
  }
  return { ...MAP_PLACE_FRAMES_FIXTURE };
}

/** jkey → slug path, or null when the export is not placement-bound. */
export function getJurisdictionSlugPaths(): Map<string, string> | null {
  const m = getJurisdictionKeyMap();
  if (m === null) return null;
  const out = new Map<string, string>();
  for (const [jkey, row] of m) {
    if (typeof row.slug_path === "string" && row.slug_path) out.set(jkey, row.slug_path);
  }
  return out;
}

/**
 * D-P37.68d-3 (W3): the registry jkey → slug-path pairs whose dossier page this
 * build mints (`getDossiers()`), i.e. the only jkeys a dossier href may point
 * at. The key map names every registry key (~40k nationally) while only the
 * keys at or above the page threshold get a page (5,599 in the 2026-12-23
 * export), so an href table built from the whole key map ships ~34.6k links
 * to pages that do not exist — the R1 defect on the map surfaces. Null when
 * the export carries no key map.
 */
export function getDossierPageSlugPaths(): Map<string, string> | null {
  return memoCorpus("dossierPageSlugPaths", () => {
    const all = getJurisdictionSlugPaths();
    if (all === null) return null;
    const minted = new Set(getDossiers().map((d) => d.slug));
    const out = new Map<string, string>();
    for (const [jkey, slugPath] of all) if (minted.has(slugPath)) out.set(jkey, slugPath);
    return out;
  });
}

/** The unplaced report document, or null when the export carries none
 * (a pre-keyed export — fixtures mode returns the honest empty report). */
export function getUnplacedReport(): UnplacedReport | null {
  if (dataSource() !== "export") {
    return {
      schema: "sig.unplaced-report/1",
      kind: "data_quality_report",
      name: "Not yet placed",
      // K4 §5.5's verbatim header — the same string the export emits.
      header:
        "These records are published, but SIG cannot yet say which jurisdiction " +
        "they belong to. This is a data-quality list, not a place.",
      note:
        "This is a data-quality report, not a jurisdiction and not a place. " +
        "It names WHY each record could not be placed — a record is never " +
        "guessed into a jurisdiction. (Demo data — every fixture record is placed.)",
      records: 0,
      by_reason: {},
      reason_rows: [],
      by_source: [],
      reason_definitions: {},
      correction: {
        corrections: "/corrections/",
        research_queue: "/research-queue/",
        note:
          "A record here is placed nowhere — correcting its declared " +
          "jurisdiction or contributing a verifiable location moves it off " +
          "this report in the next release.",
      },
      downloads: {
        status: "not_emitted",
        note:
          "Per-compartment downloads of this report are not emitted yet — " +
          "they land with the per-dossier downloads work.",
        items: [],
      },
      excluded_from: [
        "jurisdiction counts",
        "the place facet",
        "canonical jurisdiction rows",
      ],
    };
  }
  const path = `${exportDir()}/web/unplaced.json`;
  if (!existsSync(path)) return null;
  return JSON.parse(readFileSync(path, "utf-8")) as UnplacedReport;
}

/**
 * One append-only slug-history row (`sig.jurisdiction-slug-history/1`): an old
 * flat slug → its resolution under the canonical tree (moved / split /
 * corrected). Drives the back-compat stubs at the old `/dossier/<slug>/` URLs.
 * `successor` is a jkey, a jkey list (split), or `"unplaced"`.
 */
export interface SlugHistoryRow {
  slug: string;
  kind: "moved" | "split" | "corrected" | string;
  successor?: string | string[];
  note?: string;
  first_release?: string | null;
  last_release?: string | null;
  [key: string]: unknown;
}

/**
 * P36.34 (JUR-04 / FIG-01a): the index locator sprite's
 * `sig.figure-index-sprite/1` index — jkey → sprite cell — so index rows
 * can paint the same outline glyph the figure kit minted. Fixtures mode
 * serves the committed fixture doc (its sheet at
 * `/dossier/figures/index-sprite.svg`); export mode reads
 * `<exportDir>/web/figure_index_sprite.json` when the export emitted one
 * (absent → null → rows render without a glyph, an honest absence).
 */
export function getIndexSprite(): IndexSpriteDoc | null {
  if (dataSource() !== "export") return INDEX_SPRITE_FIXTURE;
  const path = `${exportDir()}/web/figure_index_sprite.json`;
  if (!existsSync(path)) return null;
  return JSON.parse(readFileSync(path, "utf-8")) as IndexSpriteDoc;
}

/**
 * P36.35 (JUR-05): the fixtures-mode jurisdiction slug history — REAL
 * `_SLUG_HISTORY_SEED` rows (K4 §8.1's published flat slugs) so the stub
 * pages, the derived corrections entries and the redirect generator
 * exercise every kind in the default build: `id` (split — its jkey
 * successors honestly resolve to "not published in this build" without a
 * key map), `bd` (corrected), `unresolved` (moved → the unplaced report,
 * the one successor a fixtures build can resolve).
 */
export const JURISDICTION_SLUG_HISTORY_FIXTURE: { schema: string; rows: SlugHistoryRow[] } = {
  schema: "sig.jurisdiction-slug-history/1",
  rows: [
    {
      slug: "id",
      kind: "split",
      successor: ["iso3166-2:US-ID", "iso3166-1:ID"],
      note: "this page combined Idaho (US) and Indonesia — they are now separate dossiers",
      first_release: null,
      last_release: null,
    },
    {
      slug: "bd",
      kind: "corrected",
      successor: "iso3166-1:SG",
      note: "records were mislabelled Bangladesh — they are located in Singapore; this is a correction page, not a rename",
      first_release: null,
      last_release: null,
    },
    {
      slug: "unresolved",
      kind: "moved",
      successor: "unplaced",
      note: "the unresolved bucket is now the 'Not yet placed' data-quality report — most records formerly here are now placed by location",
      first_release: null,
      last_release: null,
    },
  ],
};

export function getSlugHistory(): SlugHistoryRow[] {
  if (dataSource() !== "export") return JURISDICTION_SLUG_HISTORY_FIXTURE.rows;
  const path = `${exportDir()}/web/jurisdiction_slug_history.json`;
  if (!existsSync(path)) return [];
  const parsed = JSON.parse(readFileSync(path, "utf-8")) as {
    rows?: SlugHistoryRow[];
  };
  return parsed.rows ?? [];
}

/**
 * P36.35 (JUR-05 / SIG-UI-058): the RQ/WX/EV `*_handles_history` artifacts
 * — one `<family>_handles_history.json` per handle family (task, watch,
 * evidence — K11's handle map, EV's claim ids), each row old → new path.
 * No artifact is emitted today (RQ-01/WX-01/EV-02 land them) — absent
 * files are the honest empty set, never a fabricated rename. Fixtures
 * serve the honest empty set too (the fixture corpus has no handles).
 */
export function getHandleHistories(): { old: string; target: string; note?: string }[] {
  if (dataSource() !== "export") return [];
  const root = `${exportDir()}/web`;
  if (!existsSync(root)) return [];
  const out: { old: string; target: string; note?: string }[] = [];
  for (const entry of readdirSync(root).sort()) {
    if (!entry.endsWith("_handles_history.json")) continue;
    const parsed = JSON.parse(readFileSync(`${root}/${entry}`, "utf-8")) as {
      rows?: { old?: unknown; target?: unknown; note?: unknown }[];
    };
    for (const r of parsed.rows ?? []) {
      if (typeof r?.old === "string" && typeof r?.target === "string" && r.old && r.target) {
        out.push({
          old: r.old,
          target: r.target,
          note: typeof r.note === "string" ? r.note : undefined,
        });
      }
    }
  }
  return out;
}

/**
 * P36.29 (K2 GX-03, `sig.slug-history/1`): the entity URL-key history —
 * the append-only record every entity-key request resolves against (rename
 * 301 / split 300 / withdrawn 410 / `/id/<type>/<uuid>` → 302). Export mode
 * reads the emitted `<exportDir>/web/entity_slug_history.json`; an absent
 * file is the honest empty history (the export pre-dates the artifact).
 * Fixtures (and the national overlay, which does not cover this artifact)
 * serve the committed fixture document.
 */
export function getEntitySlugHistory(): EntitySlugHistoryRow[] {
  if (dataSource() !== "export") return ENTITY_SLUG_HISTORY_FIXTURE.rows;
  const path = `${exportDir()}/web/entity_slug_history.json`;
  if (!existsSync(path)) return [];
  const parsed = readJsonArtifact(path) as {
    rows?: EntitySlugHistoryRow[];
  };
  return parsed.rows ?? [];
}

/**
 * P36.41 (K2 §6.2 / A-10, `sig.entity-label/1` rows): the shared label
 * registry — every emitted entity row, keyed and typed-review states
 * alike. Export mode scans `<exportDir>/labels/*.jsonl` (the per-compartment
 * row streams the release ships); a duplicate row across compartments is
 * read once (the registry is entity-keyed). Fixtures serve the committed
 * entity-label fixture rows.
 */
export function getEntityLabelRows(): EntityLabelRow[] {
  const mode = dataSource();
  const root = mode === "export" ? `${exportDir()}/labels` : null;
  // Memoised per data root (D-P37.65a-2): every entity route's getStaticPaths
  // + frontmatter resolves the registry — the `labels/*.jsonl` streams parse
  // once per build, never per page.
  return cachedCorpus(`entityLabelRows|${mode}|${root ?? ""}`, () => {
    if (root === null) return ENTITY_LABEL_FIXTURES;
    if (!existsSync(root)) return [];
    const seen = new Map<string, EntityLabelRow>();
    for (const entry of readdirSync(root)) {
      if (!entry.endsWith(".jsonl")) continue;
      for (const line of readLinesSync(`${root}/${entry}`)) {
        if (line.trim() === "") continue;
        const row = JSON.parse(line) as EntityLabelRow;
        if (!seen.has(row.entity_id)) seen.set(row.entity_id, row);
      }
    }
    return [...seen.values()];
  });
}

/**
 * P36.41 (K2 §6.2 / A-10, `sig.entity-page/1`): the entity-page twins —
 * one doc per licence compartment the entity's facts license to, emitted
 * at `web/entity/<url_type>/<slug>--<hash>/index.<comp>.json`. Export mode
 * reads every compartment twin for the key (the page unions them with the
 * per-compartment licence lines, ADR-106); an absent directory is the
 * honest empty set (a pre-P36.41 export). Fixtures serve the committed
 * twin. `[]` is also the answer for a `not_yet_reviewed` or withheld
 * entity — its typed state rides the label registry, never a broken page.
 */
export function getEntityPageTwins(urlType: string, key: string): EntityPageTwin[] {
  if (dataSource() !== "export") {
    const twin = ENTITY_PAGE_FIXTURES[`${urlType}/${key}`];
    return twin ? [twin] : [];
  }
  const dir = `${exportDir()}/web/entity/${urlType}/${key}`;
  if (!existsSync(dir)) return [];
  const out: EntityPageTwin[] = [];
  for (const entry of readdirSync(dir).sort()) {
    if (!entry.startsWith("index.") || !entry.endsWith(".json")) continue;
    const parsed = JSON.parse(readFileSync(`${dir}/${entry}`, "utf-8")) as unknown;
    if (!isEntityPageTwin(parsed)) {
      throw new Error(`${dir}/${entry}: not a valid sig.entity-page/1 twin`);
    }
    out.push(parsed);
  }
  return out;
}

/**
 * P36.42b (K2 GX-06a 06b / §4.2 rows 7/9/10, SIG-UI-094/130): the entity
 * page's static figure artifacts — the figure kit's emitted ego, timeline
 * and map SVGs plus their meta documents.
 *
 *   - `fixtures` — the committed fixture artifacts under
 *     `web/src/fixtures/entity-figures/<urlType>/<key>/` (generated by
 *     `npm run fixture:entity-figures` from the fixture twin through
 *     `sig-exports figure ego|chart|map` — FIG-01a/b output over invented
 *     data; absent for an entity the fixture does not figure).
 *   - `export`/`national` — `<dir>/web/entity/<urlType>/<key>/<kind>.svg`
 *     (+ `.meta.json`) when the bundle emits it; `null` when absent — an
 *     honest missing artifact the page renders as a typed state, never
 *     the fixture bytes shipped as real.
 */
export interface EntityFigureArtifact {
  /** Root-relative serving path for `withBase()` — the figure endpoint's
   *  own route (`entity/<type>/<key>/<kind>.svg`), identical in every
   *  data-source mode. */
  href: string;
  /** The kit's meta document (legend, table twin, honesty counters). */
  meta: Record<string, unknown> | null;
}
export interface EntityFigureSet {
  ego: EntityFigureArtifact | null;
  timeline: EntityFigureArtifact | null;
  map: EntityFigureArtifact | null;
}

const ENTITY_FIGURE_KINDS = ["ego", "timeline", "map"] as const;
export type EntityFigureKind = (typeof ENTITY_FIGURE_KINDS)[number];

function entityFigureDir(urlType: string, key: string): string {
  return dataSource() !== "export"
    ? `${repoRoot()}/web/src/fixtures/entity-figures/${urlType}/${key}`
    : `${exportDir()}/web/entity/${urlType}/${key}`;
}

export function getEntityFigures(urlType: string, key: string): EntityFigureSet {
  const dir = entityFigureDir(urlType, key);
  const read = (kind: EntityFigureKind) => {
    const metaPath = `${dir}/${kind}.meta.json`;
    if (!existsSync(`${dir}/${kind}.svg`)) return null;
    return {
      href: `entity/${urlType}/${key}/${kind}.svg`,
      meta: existsSync(metaPath)
        ? (JSON.parse(readFileSync(metaPath, "utf-8")) as Record<string, unknown>)
        : null,
    };
  };
  return { ego: read("ego"), timeline: read("timeline"), map: read("map") };
}

/** The emitted SVG bytes a figure endpoint serves — re-checked against the
 *  inline-safety contract at the seam (`assertInlineSvgSafe`); `null` when
 *  this record wave emits no such figure. */
export function getEntityFigureBytes(
  urlType: string,
  key: string,
  kind: EntityFigureKind,
): string | null {
  const path = `${entityFigureDir(urlType, key)}/${kind}.svg`;
  return existsSync(path) ? readFileSync(path, "utf-8") : null;
}

/**
 * P37.23 (K2 GX-06b, §4.2 row 12): the entity downloads' served bytes.
 * The twin's `downloads[]` names emitted files only — the routes serve
 * them so no named download is a dead link (K13 R-6):
 *
 *   - `export` — `<dir>/web/entity/<urlType>/<key>/<file>` verbatim.
 *   - `fixtures` — derived from the committed fixture twin through the
 *     `entity-downloads` composers (the same emitted shapes — the
 *     relationships doc is the twin's groups verbatim, the CSV the
 *     declared column order, the jsonl the statement slice) and the
 *     committed `sig.statement/1` fixtures.
 */
export type EntityDownloadFile =
  | `relationships.${string}.json`
  | `relationships.${string}.csv`
  | `statements.${string}.jsonl`;

export function getEntityDownloadBytes(
  urlType: string,
  key: string,
  file: string,
): string | null {
  if (dataSource() === "export") {
    const path = `${exportDir()}/web/entity/${urlType}/${key}/${file}`;
    return existsSync(path) ? readFileSync(path, "utf-8") : null;
  }
  const twin = getEntityPageTwins(urlType, key).find((t) =>
    file.endsWith(`.${t.compartment}.json`) ||
    file.endsWith(`.${t.compartment}.csv`) ||
    file.endsWith(`.${t.compartment}.jsonl`),
  );
  if (!twin) return null;
  if (file === `relationships.${twin.compartment}.json`)
    return JSON.stringify(relationshipsDoc(twin), null, 2) + "\n";
  if (file === `relationships.${twin.compartment}.csv`) return relationshipsCsv(twin);
  if (file === `statements.${twin.compartment}.jsonl`)
    return statementsJsonl(twin, STATEMENT_FIXTURES);
  return null;
}

/**
 * P36.30 (K2 GX-04 / D-K2-5, `sig.procurement-relevance/1`): the
 * procurement relevance verdicts — ONE classification every surveillance
 * surface filters through (unclassified notices surface only as
 * buyer-page rows, never silently dropped). Export mode reads the emitted
 * `<exportDir>/web/procurement_relevance.json`; an absent file is the
 * honest empty verdict set (the export pre-dates the artifact). Fixtures
 * serve the committed fixture document.
 */
export function getProcurementRelevance(): ProcurementRelevanceRow[] {
  if (dataSource() !== "export") return PROCUREMENT_RELEVANCE_FIXTURE.rows;
  const path = `${exportDir()}/web/procurement_relevance.json`;
  if (!existsSync(path)) return [];
  const parsed = JSON.parse(readFileSync(path, "utf-8")) as unknown;
  if (!isProcurementRelevanceDoc(parsed)) {
    throw new Error(`${path}: expected a ${"sig.procurement-relevance/1"} object`);
  }
  return parsed.rows;
}

/**
 * P37.24 (K2 GX-08a, `sig.graph-overview/1`): the overview docs —
 * `<exportDir>/web/graph/<ov>/<comp>.json` per compartment in export mode
 * (the page unions them, ADR-106); the committed fixture set otherwise.
 * A missing overview directory is the honest empty set.
 */
export function getGraphOverviewDocs(id: string): GraphOverview[] {
  if (dataSource() !== "export") {
    return (GRAPH_OVERVIEW_FIXTURES[id] ?? []).map(decodeOverview);
  }
  const dir = `${exportDir()}/web/graph/${id}`;
  if (!existsSync(dir)) return [];
  const out: GraphOverview[] = [];
  for (const entry of readdirSync(dir).sort()) {
    if (!entry.endsWith(".json")) continue;
    out.push(decodeOverview(JSON.parse(readFileSync(`${dir}/${entry}`, "utf-8"))));
  }
  return out;
}

/** The merged (all-compartment) overview for one id, or null. */
export function getGraphOverview(id: string): GraphOverview | null {
  return mergeOverviews(getGraphOverviewDocs(id));
}

/**
 * P37.25 (GX-08b): the per-place slice docs a folded (matrix) overview
 * emits — `<exportDir>/web/graph/<ov>/places/<comp>.<jkey>.json`, one per
 * compartment, unioned like the national doc. `null` when the release
 * emitted no slice for the place (an unfolded overview's drill-down then
 * filters the national doc — the P37.24 path).
 */
export function getGraphOverviewPlaceDocs(
  id: string,
  placeKey: string,
): GraphOverview[] {
  if (dataSource() !== "export") {
    return (GRAPH_PLACE_FIXTURES[`${id}/${placeKey}`] ?? []).map(decodeOverview);
  }
  const dir = `${exportDir()}/web/graph/${id}/places`;
  if (!existsSync(dir)) return [];
  const out: GraphOverview[] = [];
  for (const entry of readdirSync(dir).sort()) {
    if (!entry.endsWith(`.${placeKey}.json`)) continue;
    const parsed = JSON.parse(readFileSync(`${dir}/${entry}`, "utf-8")) as {
      slice?: string;
    };
    if (parsed.slice === placeKey) out.push(decodeOverview(parsed));
  }
  return out;
}

/** The merged slice for one place, or null when no slice docs exist. */
export function getGraphOverviewPlace(
  id: string,
  placeKey: string,
): GraphOverview | null {
  return mergeOverviews(getGraphOverviewPlaceDocs(id, placeKey));
}

/**
 * P37.25 (GX-08b, K2 §6.4): the `sig.graph-components/1` index docs —
 * `<exportDir>/web/graph/components/<comp>/index.json` per compartment in
 * export mode; the committed fixture rows otherwise. A missing directory
 * is the honest empty index (a pre-P37.25 export).
 */
export function getComponentsIndex(): { compartment: string; components: ComponentsIndexEntry[] }[] {
  if (dataSource() !== "export") return COMPONENTS_INDEX_FIXTURE;
  const dir = `${exportDir()}/web/graph/components`;
  if (!existsSync(dir)) return [];
  const out: { compartment: string; components: ComponentsIndexEntry[] }[] = [];
  for (const entry of readdirSync(dir).sort()) {
    const path = `${dir}/${entry}/index.json`;
    if (!existsSync(path)) continue;
    out.push({
      compartment: entry,
      components: decodeComponentsIndex(JSON.parse(readFileSync(path, "utf-8"))),
    });
  }
  return out;
}

/** The `sig.graph-index/1` overview manifest rows. */
export function getGraphIndex(): GraphIndexEntry[] {
  if (dataSource() !== "export") return GRAPH_INDEX_FIXTURE;
  const path = `${exportDir()}/web/graph/index.json`;
  if (!existsSync(path)) return [];
  return decodeGraphIndex(JSON.parse(readFileSync(path, "utf-8")));
}

/** The bytes of a per-compartment overview download (SVG/CSV/JSON). Export
 *  mode serves the emitted file verbatim; fixtures mode derives the same
 *  shapes from the committed fixture doc so no named download is dead. */
export function getGraphOverviewFile(id: string, file: string): string | null {
  if (dataSource() === "export") {
    const path = `${exportDir()}/web/graph/${id}/${file}`;
    return existsSync(path) ? readFileSync(path, "utf-8") : null;
  }
  const doc = (GRAPH_OVERVIEW_FIXTURES[id] ?? [])[0];
  const ov = doc ? decodeOverview(doc) : null;
  if (!ov) return null;
  if (file === `${ov.compartment}.json`) return JSON.stringify(doc, null, 2) + "\n";
  if (file === `nodes.${ov.compartment}.csv`)
    return (
      "node_id,label,kind,place_key,href,member_count,label_basis\n" +
      ov.nodes.map((n) => `${n.key},"${n.label}",${n.band},${n.place ?? ""},${n.href ?? ""},${n.count || ""},`).join("\n") +
      "\n"
    );
  if (file === `edges.${ov.compartment}.csv`)
    return (
      "source_id,target_id,relation,predicates,date,date_kind,currency,support,sources,claim_ids,evidence_count,member_count,historical\n" +
      ov.edges.map((e) => `${e.src},${e.dst},${e.relation},,${e.date ?? ""},${e.dateKind},${e.currency},,"${e.sources.join(";")}",,${e.evidenceCount},${e.memberCount || ""},`).join("\n") +
      "\n"
    );
  if (file === `overview.${ov.compartment}.svg`) {
    const w = Math.ceil(Math.max(0, ...ov.nodes.map((n) => n.x)) + 60);
    const h = Math.ceil(Math.max(0, ...ov.nodes.map((n) => n.y)) + 40);
    const byKey = new Map(ov.nodes.map((n) => [n.key, n]));
    const lines = ov.edges
      .map((e) => {
        const a = byKey.get(e.src), b = byKey.get(e.dst);
        return a && b ? `<line x1="${a.x}" y1="${a.y}" x2="${b.x}" y2="${b.y}" stroke="#888" stroke-width="0.5" />` : "";
      })
      .join("");
    const dots = ov.nodes.map((n) => `<circle cx="${n.x}" cy="${n.y}" r="4" />`).join("");
    return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${w} ${h}" role="img"><title>${ov.title}</title>${lines}${dots}</svg>`;
  }
  return null;
}

/**
 * P32.13 (SIG-FIND-001/002, ADR-132): the activated-release catalog behind
 * `/releases/`. Fixtures mode returns the demo catalog; export mode reads
 * `<exportDir>/web/releases.json` when present — an absent file is the honest
 * empty catalog (no release was ever built from this export), never a
 * fabricated entry.
 */
/**
 * P37.40 (R11-K13-CHG-01, SIG-UI-072): the bound release's own changes
 * documents — `r/<pub>/transparency/changes/{index,sources,changes}.json`
 * read from the resolved release tree (the same seam the release stamp
 * binds through). Fixtures mode serves the committed demonstration doc.
 * `null` when no release is bound (the honest interim) or the release
 * predates TX-14's changes tree (a typed absence, never a fabricated
 * diff); a bound-but-malformed doc throws — fail closed.
 */
export function getReleaseChanges(): ReleaseChangesDoc | null {
  if (dataSource() !== "export") return CHANGES_FIXTURE;
  const root = releaseRoot();
  const stamp = getReleaseStamp();
  if (root === null || stamp === null) return null;
  const dir = `${root}/r/${stamp.publicationId}/transparency/changes`;
  const indexPath = `${dir}/index.json`;
  if (!existsSync(indexPath)) return null;
  const index = validateChangesIndex(
    JSON.parse(readFileSync(indexPath, "utf-8")),
    indexPath,
  );
  const sourcesPath = `${dir}/sources.json`;
  const sources = existsSync(sourcesPath)
    ? validateSourceChanges(JSON.parse(readFileSync(sourcesPath, "utf-8")), sourcesPath)
    : null;
  const feedPath = `${dir}/changes.json`;
  const feed = existsSync(feedPath)
    ? validateChangesFeed(JSON.parse(readFileSync(feedPath, "utf-8")), feedPath)
    : null;
  return { index, sources, feed };
}

export function getReleaseCatalog(): ReleaseCatalog {
  if (dataSource() !== "export") return RELEASE_CATALOG_FIXTURE;
  const path = `${exportDir()}/web/releases.json`;
  if (!existsSync(path)) {
    return { schema: "sig.publication-catalog/1", publications: [] };
  }
  const parsed = JSON.parse(readFileSync(path, "utf-8")) as ReleaseCatalog;
  if (!Array.isArray(parsed?.publications)) {
    throw new Error(`${path}: expected a sig.publication-catalog/1 object`);
  }
  return parsed;
}

// --------------------------------------------------------------------------- //
// P32.14 (SIG-FIND-003, ADR-133): released-corpus search + complete browse.
// The no-JS surface pins REAL activated release namespaces: one GET form per
// licence compartment targets the release search route (JSON or the no-JS HTML
// representation the API serves — the static host cannot run it, so `format=html`
// is carried explicitly), and the compartment overview gives complete static
// browse pagination that needs no service at all.
// --------------------------------------------------------------------------- //

export interface ReleaseSearchCompartment {
  compartment: string;
  license: string;
  recordCount: number;
  /** GET form target — the released-corpus search route (JSON or no-JS HTML). */
  searchHref: string;
  /** The compartment overview under the release namespace — complete static browse. */
  overviewHref: string;
}

export interface ReleaseSearchTarget {
  publicationId: string;
  recordCount: number;
  landingHref: string;
  /**
   * P36.39 (K3 SRCH-04): the federated v2 search route — ONE GET covering
   * every licence compartment (SIG-SRCH-001), whose `format=html` answer is
   * the API's server-rendered no-JS results page. The per-compartment
   * `searchHref`s below keep the v1 route, which stays serving.
   */
  federatedSearchHref: string;
  compartments: ReleaseSearchCompartment[];
}

/**
 * One released-corpus search target per activated publication, one per
 * compartment. `SIG_RELEASE_SEARCH_BASE` overrides the route origin at build
 * time (default: same-origin `/v1/...` — deployment wiring maps it to the read
 * API that serves the verified indexes; the static build never invents one).
 */
export function getReleaseSearchTargets(): ReleaseSearchTarget[] {
  const base = (process.env.SIG_RELEASE_SEARCH_BASE ?? "").replace(/\/+$/, "");
  return getReleaseCatalog().publications.map((e) => ({
    publicationId: e.publication_id,
    recordCount: e.record_count,
    landingHref: rootPath(`releases/${e.publication_id}/`),
    federatedSearchHref: `${base}/v1/releases/${e.publication_id}/search`,
    compartments: e.compartments.map((c) => ({
      compartment: c.compartment,
      license: c.license,
      recordCount: c.record_count,
      searchHref: `${base}/v1/releases/${e.publication_id}/compartments/${c.compartment}/search`,
      overviewHref: rootPath(`r/${e.publication_id}/c/${c.compartment}/`),
    })),
  }));
}

/**
 * The publication the investigation workspace defaults `release=` to (P32.15,
 * SIG-FIND-004): the last activated entry in the catalog, or null when no
 * release is activated (an honest "none", never a fabricated namespace).
 */
export function getLatestReleaseTarget(): ReleaseSearchTarget | null {
  const targets = getReleaseSearchTargets();
  return targets.length ? targets[targets.length - 1]! : null;
}

/**
 * entity_id → the SPECIFIC released-record route `/r/<pub>/c/<comp>/entity/
 * <type>/<id>/` (ADR-132) — shared by every surface that links a listed item to
 * its citable record (SIG-FIND-004). `null` when no activated release maps the
 * id — callers keep a generic fallback, never invent a route.
 */
export function releasedRecordHref(
  target: ReleaseSearchTarget | null,
  entityComps: Map<string, { compartment: string; entityType: string }>,
  entityId: string,
): string | null {
  if (!target) return null;
  const m = entityComps.get(entityId);
  return m
    ? rootPath(`r/${target.publicationId}/c/${m.compartment}/entity/${m.entityType}/${entityId}/`)
    : null;
}

/**
 * `entity_id → {compartment, entity_type}` for every released record — used to
 * give the interactive island SPECIFIC record hrefs (never `/map/`). Export
 * mode scans each compartment's `sites.jsonl` (the same bound projection the
 * release indexes); fixtures mode returns the empty map (the demo catalog is a
 * stand-in, not a real namespace, so demo items keep generic hrefs).
 */
export function getEntityCompartments(): Map<
  string,
  { compartment: string; entityType: string }
> {
  const mode = dataSource();
  const root = mode === "export" ? exportDir() : null;
  // Memoised per data root (D-P37.65a-2): the compartment `sites.jsonl`
  // corpus parses once per build, never per route.
  return cachedCorpus(`entityCompartments|${mode}|${root ?? ""}`, () => {
    const out = new Map<string, { compartment: string; entityType: string }>();
    if (root === null) return out;
    for (const entry of readdirSync(root)) {
      const p = `${root}/${entry}/sites.jsonl`;
      if (!existsSync(p)) continue;
      for (const line of readLinesSync(p)) {
        const t = line.trim();
        if (!t) continue;
        const row = JSON.parse(t) as { entity_id?: unknown; entity_type?: unknown };
        // P34.19 (F-337): a withdrawn subject has no released record — no route.
        if (typeof row.entity_id === "string" && !isWithdrawn(row.entity_id)) {
          out.set(row.entity_id, {
            compartment: entry,
            entityType: typeof row.entity_type === "string" ? row.entity_type : "deployment",
          });
        }
      }
    }
    return out;
  });
}

/**
 * The emitted published-record key set — `JSON.stringify([compartment,
 * entity_type, entity_id])` for every `sites.jsonl` row, the same
 * compartment → (entity_type, entity_id) attestation the export threads as
 * `record_keys` when it mints a twin's `cite.record_url` (D-P37.65a-15, the
 * web half). A bundle cut before that gate carries record URLs minted for
 * entity-page kinds — org, agency, portal, … — that carry no site slice, so
 * their `/r/<pub>/c/<comp>/entity/<type>/<id>/` route never lands a record
 * (the V1/V5 dead-link family). The web-side existence gate
 * (`liveRecordUrl`) re-derives the attestation from the same bound
 * projection the release indexes — the link emits only where the record
 * lands. Export mode scans each compartment's `sites.jsonl`; fixtures mode
 * returns the empty set (the demo corpus binds no real namespace — its
 * record links name a stand-in release the build never emits).
 */
export function getEmittedRecordKeys(): ReadonlySet<string> {
  const mode = dataSource();
  const root = mode === "export" ? exportDir() : null;
  // Memoised per data root (D-P37.65a-2): the compartment `sites.jsonl`
  // corpus parses once per build, never per route.
  return cachedCorpus(`emittedRecordKeys|${mode}|${root ?? ""}`, () => {
    const out = new Set<string>();
    if (root === null) return out;
    for (const entry of readdirSync(root)) {
      const p = `${root}/${entry}/sites.jsonl`;
      if (!existsSync(p)) continue;
      for (const line of readLinesSync(p)) {
        const t = line.trim();
        if (!t) continue;
        const row = JSON.parse(t) as { entity_id?: unknown; entity_type?: unknown };
        // F-337: a withdrawn subject has no released record — no attestation.
        if (typeof row.entity_id !== "string" || isWithdrawn(row.entity_id)) continue;
        out.add(
          JSON.stringify([
            entry,
            typeof row.entity_type === "string" ? row.entity_type : "deployment",
            row.entity_id,
          ]),
        );
      }
    }
    return out;
  });
}

/**
 * The `claim_id → sig.statement/1` statement index the shared
 * `<ProvenancePanel>` contract reads (P35.36, R11-K13-TX-08a / J3 §5.1,
 * SIG-TRANSP-011).
 *
 *   - `fixtures` mode — the committed fixture rows (`statements-fixture.ts`),
 *     keyed to the claim ids the fixtures name.
 *   - `export` mode — every compartment's `<exportDir>/<comp>/statements.jsonl`
 *     (the same per-compartment files the release tree ships under
 *     `r/<pub>/c/<comp>/statements.jsonl`), scanned by directory like
 *     `getEntityCompartments`.
 *
 * A pre-P35.36 export legitimately carries no statements files — the index is
 * then EMPTY (the named-absence `not_recorded` panel renders for every claim),
 * never a build error and never a fabricated statement.
 */
export function getStatementIndex(): Map<string, StatementRow> {
  const mode = dataSource();
  const root = mode === "export" ? exportDir() : null;
  // Memoised per data root (D-P37.65a-2): every claim panel / entity page
  // resolves against this index — the compartment `statements.jsonl` corpus
  // (multi-GB at national scale) parses once per build, never per route.
  return cachedCorpus(`statementIndex|${mode}|${root ?? ""}`, () => {
    const out = new Map<string, StatementRow>();
    const rows =
      root === null
        ? STATEMENT_FIXTURES
        : (() => {
            const collected: StatementRow[] = [];
            if (!existsSync(root)) return collected;
            for (const entry of readdirSync(root)) {
              const p = `${root}/${entry}/statements.jsonl`;
              if (!existsSync(p)) continue;
              for (const line of readLinesSync(p)) {
                const t = line.trim();
                if (!t) continue;
                collected.push(JSON.parse(t) as StatementRow);
              }
            }
            return collected;
          })();
    for (const row of rows) {
      if (typeof row.claim_id === "string" && !isWithdrawn(row.claim_id)) {
        out.set(row.claim_id, row);
      }
    }
    return out;
  });
}

/**
 * The express-terms disclosure (P34.19, F-403, ADR-183) — `sig.terms-disclosure/1`.
 *
 *   - `fixtures` mode — the demo fixture (one synthetic source, clearly marked).
 *   - `export` mode — `<exportDir>/web/terms_disclosure.json`, emitted by
 *     `sig-exports` when the export carries an affected source's rows.
 *
 * A MISSING artifact is honest absence — an export scoped to sources without
 * express-terms rows emits none — and reads as an empty source list (the
 * interim sources-and-licences page then states "no express-terms sources in
 * this export"), never a fabricated entry.
 */
export function getTermsDisclosure(): TermsDisclosure {
  if (dataSource() !== "export") return TERMS_DISCLOSURE_FIXTURE;
  const path = `${exportDir()}/web/terms_disclosure.json`;
  if (existsSync(path)) {
    const parsed: unknown = JSON.parse(readFileSync(path, "utf-8"));
    if (!isTermsDisclosure(parsed)) {
      throw new Error(`${path}: not a valid sig.terms-disclosure/1 artifact`);
    }
    return parsed;
  }
  // P34.17: the 09-27 release predates the export-side artifact. When the
  // export lacks it BUT actually carries express-terms rows (the
  // `operator_accepted` compartment is present and non-empty), fall back to the
  // committed policy table (`policy/data/express_terms.json`, ADR-183's
  // sig.express-terms-disclosure/1 record) — same terms verbatim, same basis —
  // so the disclosure is never absent where it applies. An export genuinely
  // without express-terms rows still returns the honest empty list.
  const accepted = `${exportDir()}/operator_accepted/sites.jsonl`;
  // hasNonBlankLine streams the check — `sites.jsonl` can exceed the V8
  // string cap (D-P37.65a-2), so a whole-file readFileSync would throw here.
  if (!existsSync(accepted) || !hasNonBlankLine(accepted)) {
    return { ...TERMS_DISCLOSURE_FIXTURE, sources: [] };
  }
  const policyPath = `${repoRoot()}policy/src/policy/data/express_terms.json`;
  const policy = JSON.parse(readFileSync(policyPath, "utf-8")) as {
    basis?: unknown;
    sources?: unknown;
  };
  if (!policy.basis || !Array.isArray(policy.sources)) {
    throw new Error(`${policyPath}: not a valid sig.express-terms-disclosure/1 record`);
  }
  return {
    schema: "sig.terms-disclosure/1",
    basis: policy.basis as TermsDisclosure["basis"],
    sources: policy.sources as TermsDisclosure["sources"],
  };
}

// --------------------------------------------------------------------------- //
// Site metadata — the belief-pinned citation defaults (P27.6, SIG-UI-048/049,
// ADR-093). Every page's permalink + citation pins the resolved as-of pair and the
// ruleset version. These MUST come from the real export MANIFEST, not the frozen
// `fixtures.ts` demo constant — so a citation captured off the public surface names
// the belief the surface was actually built at (SIG-UI-035, reproducible).
//
//   - `fixtures` mode — the committed `AS_OF` / `RULESET_VERSION` demo constants.
//   - `export` mode   — `<exportDir>/manifest.json` `reproducibility_inputs`
//     (`as_of_snapshot` / `as_of_belief` / `ruleset_version`), the four-value
//     BuildSpec §38.1 the whole release is a pure function of. Fails LOUD if the
//     manifest is missing or malformed (never a silent fall-back — that would
//     fabricate the as-of the surface claims to be pinned at).
// --------------------------------------------------------------------------- //

export interface SiteMetadata {
  /** The resolved two-axis as-of pair echoed in every citation (SIG-API-005). */
  asOf: AsOfEcho;
  /** The reconciliation ruleset version the citation pins to (SIG-UI-035). */
  rulesetVersion: string;
  /**
   * The release id the site was built from (the export manifest's `release_id`)
   * — P34.17's interim release stamp prints it on every page. `null` in
   * fixtures mode (a development build has no release).
   */
  releaseId: string | null;
}

/** The reproducibility inputs the export manifest carries (a subset; §38.1 BuildSpec). */
interface ReproducibilityInputs {
  as_of_snapshot: string;
  as_of_belief: string;
  ruleset_version: string;
}

/**
 * The belief-pinned citation defaults for every page (P27.6, deliverable 4). In
 * `export` mode these are read from the real release manifest, so the public
 * surface's canonical origin, permalink and citation are genuinely citable rather
 * than demo values (ADR-093 §5).
 */
/**
 * The per-licence-compartment tile archives the export ships (P30.3, ADR-106;
 * P31.15, ADR-R9-TILES): every manifest artifact under `web/tiles/` ending
 * `-sites.pmtiles`, with its ONE licence. The committed fixtures yield `[]`, which
 * leaves the background-only style and the island's inline fallback points; an
 * export build yields one z0–z14 archive per compartment.
 */
/**
 * The per-source attribution one compartment's ATTRIBUTION.json carries
 * (P34.21a / E2-12): each drawn source's own credit, deduplicated and joined.
 * `undefined` when the export predates the attribution index or no source
 * carries an attribution — the licence-level fallback line stands.
 */
function compartmentAttributionFromIndex(compartment: string): string | undefined {
  const path = `${layoutDir()}/${compartment}/ATTRIBUTION.json`;
  let doc: { sources?: Array<{ attribution?: string }> };
  try {
    doc = JSON.parse(readFileSync(path, "utf-8"));
  } catch {
    return undefined; // an export without the attribution index degrades honestly
  }
  const lines = [
    ...new Set(
      (doc.sources ?? [])
        .map((s) => (typeof s.attribution === "string" ? s.attribution.trim() : ""))
        .filter((a) => a.length > 0),
    ),
  ];
  return lines.length > 0 ? lines.join(" · ") : undefined;
}

export function getCompartmentTileSources(): CompartmentTileSource[] {
  if (dataSource() === "fixtures") return [];
  const path = `${layoutDir()}/manifest.json`;
  let parsed: { artifacts?: Array<{ path?: string; compartment?: string; license?: string }> };
  try {
    parsed = JSON.parse(readFileSync(path, "utf-8"));
  } catch (cause) {
    throw new Error(
      `SIG_DATA_SOURCE=${dataSource()} but the ${dataSource()} manifest is unreadable: ${path}`,
      { cause },
    );
  }
  return (parsed.artifacts ?? [])
    // sig.map-tiles/2 (ADR-156): content-hash names — <comp>-sites.<sha8>.pmtiles;
    // the optional hash group keeps pre-P35.52 un-hashed exports readable.
    .filter(
      (a) =>
        typeof a.path === "string" &&
        /^web\/tiles\/[^/]+-sites(?:\.[0-9a-f]{8})?\.pmtiles$/.test(a.path),
    )
    .map((a) => ({
      compartment: String(a.compartment),
      license: String(a.license),
      path: withBase(`tiles/${a.path!.slice("web/tiles/".length)}`),
      // P34.21a / E2-12: the drawn sources' own credit, never the generic line.
      attribution: compartmentAttributionFromIndex(String(a.compartment)),
    }))
    .sort((x, y) => x.compartment.localeCompare(y.compartment));
}

/**
 * D-P37.68d-3: memoised per build — BaseLayout calls this on every page and
 * the export's manifest.json is 7.6 MB nationally (it was re-read and
 * re-parsed per page; the local national rehearsal measured ~0.4 s on even
 * trivial pages). Callers get a copy.
 */
export function getSiteMetadata(): SiteMetadata {
  return structuredClone(memoCorpus("siteMetadata", readSiteMetadata));
}

function readSiteMetadata(): SiteMetadata {
  if (dataSource() === "fixtures") {
    return { asOf: AS_OF, rulesetVersion: RULESET_VERSION, releaseId: null };
  }
  const path = `${layoutDir()}/manifest.json`;
  let raw: string;
  try {
    raw = readFileSync(path, "utf-8");
  } catch (cause) {
    throw new Error(
      dataSource() === "national"
        ? `SIG_DATA_SOURCE=national but the national fixture manifest is missing: ${path}. ` +
            "Regenerate the fixture (`npm run fixture:national`) first."
        : `SIG_DATA_SOURCE=export but the export manifest is missing: ${path}. ` +
            "Run `sig-exports build --from-spine --dsn <dsn> --out <dir>` (or the local " +
            "fixture-equivalent `npm run export:fixtures -- <dir>`) first.",
      { cause },
    );
  }
  let parsed: unknown;
  try {
    parsed = JSON.parse(raw);
  } catch (cause) {
    throw new Error(`${path}: not valid JSON`, { cause });
  }
  const repro = (parsed as { reproducibility_inputs?: Partial<ReproducibilityInputs> })
    ?.reproducibility_inputs;
  if (
    !repro ||
    typeof repro.as_of_snapshot !== "string" ||
    typeof repro.as_of_belief !== "string" ||
    typeof repro.ruleset_version !== "string"
  ) {
    throw new Error(
      `${path}: expected a manifest with reproducibility_inputs ` +
        "(as_of_snapshot, as_of_belief, ruleset_version) — got a malformed release manifest",
    );
  }
  const asOfWorld = repro.as_of_snapshot.slice(0, 10);
  const asOfBelief = repro.as_of_belief.slice(0, 10);
  return {
    asOf: {
      as_of_world: asOfWorld,
      as_of_belief: asOfBelief,
      world_defaulted: false,
      belief_defaulted: false,
      question: `as-of world ${asOfWorld}, belief ${asOfBelief}`,
      belief_pinned: true,
    },
    rulesetVersion: repro.ruleset_version,
    releaseId:
      typeof (parsed as { release_id?: unknown }).release_id === "string"
        ? ((parsed as { release_id: string }).release_id)
        : null,
  };
}

// --------------------------------------------------------------------------- //
// Build-time pagination / summarisation for national-scale surfaces (P27.5
// deliverable 3). At national scale the freshness table is ~210 sources and the map's
// tabular equivalent is tens of thousands of sites; an unbounded static table blows
// the a11y/perf budget. `capRows` bounds a table at build time and reports the honest
// total so the page can say "showing N of M" rather than silently dropping rows. The
// detailed, paginated table shapes are finalised in P27.7; this is the minimal guard.
// --------------------------------------------------------------------------- //

/** The maximum number of rows a single static table renders before it is capped. */
export const MAX_TABLE_ROWS = 500;

export interface CappedRows<T> {
  /** The rows to render (at most `max`). */
  rows: T[];
  /** The honest total before capping. */
  total: number;
  /** How many rows are shown. */
  shown: number;
  /** Whether rows were dropped (so the page states "showing N of M"). */
  truncated: boolean;
}

/** Cap a table at `max` rows at build time, preserving the honest total (P27.5 d3). */
export function capRows<T>(rows: readonly T[], max: number = MAX_TABLE_ROWS): CappedRows<T> {
  const total = rows.length;
  const shown = Math.min(total, Math.max(0, max));
  return { rows: rows.slice(0, shown), total, shown, truncated: total > shown };
}

// --------------------------------------------------------------------------- //
// Export-emitted presentation analytics — `<exportDir>/web/analytics/<name>.json`
// (P31.14 / SURFACE.1, ADR-R9-ANALYTICS; resolves D-P27.5-1).
//
// The spine export emits every analytic the surfaces render — the national-view
// density bins, network centrality + the ego-focus rule, the watch's tracked
// decision point, the per-surface provenance summaries (with the W4..W0 evidence
// tiers for "How we know this"), and the research-queue metadata — as a
// licence-separated, named-denominator artifact family. In `export` mode each
// getter reads its artifact and FAILS LOUD when it is missing or malformed —
// exactly like the nine P27.1 surface getters — so no DEMO constant is reachable
// in an export build. In `fixtures` mode (the CI default) the committed fixture
// constants serve, as before.
//
// The only remaining `web/presentation/` read is `jurisdiction_dossiers` — the
// SIG-PUB-017 FR/BE demonstration dossiers, intentionally demo (see getDossiers);
// `ops/publish.py` refuses a `web/presentation/` tree in a public build.
// --------------------------------------------------------------------------- //

/** The envelope every `web/analytics/<name>.json` artifact carries (ADR-R9-ANALYTICS). */
interface AnalyticsEnvelope {
  schema: string;
  as_of: string;
  denominator: string;
  is_population_total: boolean;
  source_compartments: string[];
}

/** Read `<layoutDir>/web/analytics/<name>.json` — the export dir under
 * `export`, the national fixture dir under `national` (P35.51: the overlay
 * emits the analytics its declared surfaces need — `density_bins`,
 * `centrality` — and a missing one fails LOUD exactly like an export read).
 * `pick` extracts the payload after the envelope is validated. */
function readAnalytics<T>(name: string, pick: (envelope: AnalyticsEnvelope & Record<string, unknown>, path: string) => T): T {
  const path = `${layoutDir()}/web/analytics/${name}.json`;
  let raw: string;
  try {
    raw = readFileSync(path, "utf-8");
  } catch (cause) {
    throw new Error(
      `SIG_DATA_SOURCE=${dataSource()} but the analytics artifact is missing: ${path}. ` +
        (dataSource() === "national"
          ? "Regenerate the fixture (`npm run fixture:national`, " +
            "scripts/ci/build_national_fixture.py) first."
          : "Run `sig-exports build --from-spine --dsn <dsn> --out <dir>` (or, for a local " +
            "fixture-equivalent bundle, `npm run export:fixtures -- <dir>`) first."),
      { cause },
    );
  }
  let parsed: unknown;
  try {
    parsed = JSON.parse(raw);
  } catch (cause) {
    throw new Error(`${path}: not valid JSON`, { cause });
  }
  const env = parsed as AnalyticsEnvelope & Record<string, unknown>;
  if (
    typeof env?.schema !== "string" ||
    typeof env?.as_of !== "string" ||
    typeof env?.denominator !== "string" ||
    !Array.isArray(env?.source_compartments)
  ) {
    throw new Error(
      `${path}: not a valid analytics artifact (needs schema / as_of / denominator / source_compartments)`,
    );
  }
  return pick(env, path);
}

/**
 * The remaining OPTIONAL presentation artifact — the SIG-PUB-017 demo dossiers
 * (`web/presentation/jurisdiction_dossiers.json`, P30.3). Deliberately demo
 * content the fixture-export harness ships for the e2e surface; absent → the
 * caller's fallback (`[]` for the dossier-LIST use).
 */
function readPresentation<T>(name: string, fallback: T): T {
  return readPresentationOrNull<T>(name) ?? fallback;
}

/**
 * The same read, NULLABLE — `null` when the release carries no
 * `web/presentation/<name>.json` at all. The artifact-payload read
 * (`getReleaseArtifactPayload`) needs this form: a served `/artifact/` route
 * must never be minted for bytes the export does not carry (D-P37.65a-5 —
 * the `[]` fallback that is correct for the dossier list would synthesize a
 * phantom route serving an empty array for an absent artifact).
 */
function readPresentationOrNull<T>(name: string): T | null {
  const path = `${exportDir()}/web/presentation/${name}.json`;
  if (!existsSync(path)) return null;
  try {
    return JSON.parse(readFileSync(path, "utf-8")) as T;
  } catch (cause) {
    throw new Error(`${path}: not valid JSON`, { cause });
  }
}

/**
 * The site-wide "How we know this" default (SIG-UI-044). Fixtures mode → `undefined` (the
 * component falls back to the committed worked-OKC `DEFAULT_PROVENANCE`). Export mode
 * (P31.14) → the `surfaces.site` summary the spine export emits — real W4..W0 evidence
 * tiers over the publishable claims, the published artifacts, the distinct sources,
 * the dated-observation range, and the honest human-review posture.
 */
/** D-P37.68d-3: memoised per build (BaseLayout reads it twice per page; the
 *  national analytics/provenance.json is 3.4 MB). Callers get a copy. */
export function getSiteProvenance(): ProvenanceSummary | undefined {
  const v = memoCorpus("siteProvenance", readSiteProvenance);
  return v === undefined ? undefined : structuredClone(v);
}

function readSiteProvenance(): ProvenanceSummary | undefined {
  if (dataSource() !== "export") return undefined;
  return readAnalytics("provenance", (env, path) => {
    const summary = (env.surfaces as Record<string, unknown> | undefined)?.site;
    if (summary == null) throw new Error(`${path}: provenance carries no surfaces.site summary`);
    // P34.11 (QW-6): carry the artifact's own named denominator through, so the
    // module can say exactly what its site-wide totals are counted against.
    return { ...(summary as ProvenanceSummary), denominator: env.denominator };
  });
}

/** National-zoom density bins for the map (§19.5 H3 bins, SIG-UI-019; export-emitted, P31.14).
 *  P35.51: the national overlay emits the same artifact computed over its
 *  synthetic sites — the fixture corpus's demo bins never masquerade as the
 *  national map's coverage shape. */
/**
 * P36.36 (MAP-05 / SIG-UI-105): the national static-overview figure.
 *
 *   - `fixtures` — the committed demo sheet `map/overview.svg` (generated by
 *     `sig-exports figure map` from `web/scripts/map-overview.spec.json` —
 *     FIG-01a output over invented outlines; the build's demo data).
 *   - `export`/`national` — `<dir>/web/map/overview.svg` when the bundle
 *     emits it, copied into `dist/map/` by the `sigExportTiles` build hook;
 *     `null` when absent — an honest missing artifact, never the fixture
 *     sheet shipped as real (the hook deletes the fixtures' copy in these
 *     modes so it can never be served silently).
 */
export interface MapOverview {
  /** Root-relative path for `withBase()` — `map/overview.svg`. */
  href: string;
  source: "fixture" | "export";
}
export function getMapOverview(): MapOverview | null {
  const ds = dataSource();
  if (ds === "export" || ds === "national") {
    const root = ds === "national" ? nationalDir() : exportDir();
    return existsSync(`${root}/web/map/overview.svg`)
      ? { href: "map/overview.svg", source: "export" }
      : null;
  }
  return { href: "map/overview.svg", source: "fixture" };
}

export function getMapDensityBins(): DensityBin[] {
  if (dataSource() !== "fixtures") {
    return readAnalytics("density_bins", (env, path) => {
      if (!Array.isArray(env.bins)) throw new Error(`${path}: expected a "bins" array`);
      // P35.20b (ED-44, SIG-RECON-058): `recordCount` is the canonical field; a
      // pre-P35.20b artifact's `deviceCount` is folded in at this single seam —
      // the pages never read the deprecated name. The wire's snake_case
      // `jurisdiction_counts` normalises to `jurisdictionCounts` here too.
      return (env.bins as (DensityBin & { jurisdiction_counts?: Record<string, number> })[]).map(
        (b) => ({
          ...b,
          recordCount: b.recordCount ?? b.deviceCount ?? 0,
          jurisdictionCounts: b.jurisdictionCounts ?? b.jurisdiction_counts,
        }),
      );
    });
  }
  return DENSITY_BINS;
}

/**
 * The entity the network explorer centers its ego view on by default (SIG-UI-022).
 * P34.15 (SIG-IDENT-030 by abstention): the centrality `statistics` list is
 * deliberately NOT read — the ranking is withdrawn until organisation entity
 * resolution passes its gate; the artifact's `focus` block remains the pick's
 * stated mechanism (highest undirected degree, ties lexical).
 */
export function getNetworkFocusEntityId(): string {
  // P35.51: the national overlay emits the same `centrality` artifact —
  // its `focus.entity_id` names the synthetic agency the ego view centres on
  // (never the committed demo corpus's focus id inside a national graph).
  if (dataSource() !== "fixtures") {
    return readAnalytics("centrality", (env, path) => {
      const focus = env.focus as { entity_id?: unknown } | undefined;
      if (focus == null) throw new Error(`${path}: expected a "focus" block`);
      return typeof focus.entity_id === "string" ? focus.entity_id : "";
    });
  }
  return FOCUS_ENTITY_ID;
}

/**
 * The upcoming decision the evidence recommender ranks for (§39.5a): the earliest
 * derivable decision date the export's renewal watch carries — `null` when none is
 * tracked (an honest "none tracked", never a fabricated urgency).
 */
export function getDecisionPoint(): DecisionPoint | null {
  if (dataSource() === "export") {
    return readAnalytics("decision_point", (env, path) => {
      if (!("decision_point" in env)) throw new Error(`${path}: expected a "decision_point" field`);
      return (env.decision_point ?? null) as DecisionPoint | null;
    });
  }
  return DECISION_POINT;
}

/**
 * P37.30 (K7 §5.7): the PER-ITEM decision points — `handle → DecisionPoint`.
 * The export's `decision_point.json` carries the `decision_points` list
 * (one entry per produced watch item); a pre-P37.30 export has no list, so
 * each entry is derived from the v2 envelope's items via the same mapping —
 * the ranked list lives on the item page, never nationally.
 */
export function getDecisionPoints(): Map<string, DecisionPoint> {
  const out = new Map<string, DecisionPoint>();
  if (dataSource() === "export") {
    const points = readAnalytics("decision_point", (env) => {
      const list = (env as { decision_points?: unknown }).decision_points;
      return Array.isArray(list) ? (list as DecisionPoint[]) : [];
    });
    for (const p of points) {
      if (typeof p.handle === "string" && p.handle) out.set(p.handle, p);
    }
  }
  // Fixtures and pre-list exports alike: any item without an emitted entry
  // derives locally through the same mapping (never a fabricated scope).
  const items = dataSource() === "export" ? getWatchV2().items : WATCH_V2_FIXTURE.items;
  for (const item of items) {
    if (!out.has(item.handle)) out.set(item.handle, watchDecisionPoint(item));
  }
  return out;
}

/**
 * The two captures the evidence viewer diffs field-by-field (SIG-UI-029) —
 * fixtures mode only. In export mode the export carries no capture-diff
 * payload (the interim artifact list replaces the document views, P34.20 /
 * SIG-EVUI-D05): an export-mode build must never render the committed fixture
 * diff, so this returns `null` and the page skips the section honestly.
 */
export function getCaptureDiff(): [Capture, Capture] | null {
  if (dataSource() === "export") return null;
  return DIFF_CAPTURES;
}

/**
 * The per-dossier "How we know this" summary (ED-41 / SIG-UI-044). Export mode
 * reads `surfaces.dossiers[<slug>]` — the provenance row the spine export emits
 * scoped to the claims backing THAT dossier's sites. When no row was emitted
 * for the key (a pre-P35.20a export, or a non-jurisdiction surface), `undefined`
 * returns so the layout renders the site-wide summary labelled site-wide —
 * the honest fallback, never site totals under the dossier's name. Fixtures
 * mode → `undefined` (the committed demo dossiers have no emitted rows).
 */
export function getDossierProvenance(slug: string): ProvenanceSummary | undefined {
  if (dataSource() !== "export") return undefined;
  return readAnalytics("provenance", (env) => {
    const dossiers = (env.surfaces as Record<string, unknown> | undefined)?.dossiers as
      | Record<string, unknown>
      | undefined;
    if (dossiers == null) return undefined; // a pre-change export has no per-dossier rows
    const summary = dossiers[slug];
    if (summary == null) return undefined;  // no emitted row for this surface → site-wide
    return summary as ProvenanceSummary;
  });
}

/** The provenance summary for the corrections surface ("How we know this", SIG-UI-044). */
export function getCorrectionsProvenance(): ProvenanceSummary | undefined {
  if (dataSource() === "export") {
    return readAnalytics("provenance", (env, path) => {
      const summary = (env.surfaces as Record<string, unknown> | undefined)?.corrections;
      if (summary == null)
        throw new Error(`${path}: provenance carries no surfaces.corrections summary`);
      return summary as ProvenanceSummary;
    });
  }
  return CORRECTIONS_PROVENANCE;
}

/** The provenance summary for the research-queue surface (SIG-UI-044). */
export function getResearchQueueProvenance(): ProvenanceSummary | undefined {
  if (dataSource() === "export") {
    return readAnalytics("provenance", (env, path) => {
      const summary = (env.surfaces as Record<string, unknown> | undefined)?.research_queue;
      if (summary == null)
        throw new Error(`${path}: provenance carries no surfaces.research_queue summary`);
      return summary as ProvenanceSummary;
    });
  }
  return RESEARCH_QUEUE_PROVENANCE;
}

/** Live jurisdiction claims for the research queue (§33.5, priority not exclusivity). */
export function getJurisdictionClaims(): JurisdictionClaim[] {
  if (dataSource() === "export") {
    return readAnalytics("queue_meta", (env, path) => {
      if (!Array.isArray(env.jurisdiction_claims))
        throw new Error(`${path}: expected a "jurisdiction_claims" array`);
      return env.jurisdiction_claims as JurisdictionClaim[];
    });
  }
  return JURISDICTION_CLAIMS;
}

/** The as-of date the research queue is rendered at. */
export function getQueueAsOf(): string {
  if (dataSource() === "export") {
    return readAnalytics("queue_meta", (env, path) => {
      if (typeof env.queue_as_of !== "string") throw new Error(`${path}: expected "queue_as_of"`);
      return env.queue_as_of;
    });
  }
  return QUEUE_AS_OF;
}

/**
 * P36.61 (RQ-03a): the `sig/analytics-queue-meta/2` summary the hub renders —
 * lane counts, the per-dimension facet tallies and the shard index. Export
 * mode reads `web/analytics/queue_meta.json`; fixtures derive the same shape
 * from the committed queue so the two paths can never drift apart.
 */
export function getQueueMeta(): QueueMeta {
  if (dataSource() === "export") {
    return readAnalytics("queue_meta", (env, path) => {
      const meta = env as unknown as QueueMeta;
      if (typeof meta !== "object" || meta === null) {
        throw new Error(`${path}: expected a queue_meta envelope object`);
      }
      return meta;
    });
  }
  const byType: Record<string, number> = {};
  const byAssignee: Record<string, number> = {};
  const byPlace = new Map<string, { slug: string; name: string | null; tasks: number }>();
  for (const card of RESEARCH_QUEUE) {
    byType[card.task_type] = (byType[card.task_type] ?? 0) + 1;
    const a = String(card.assignee_class);
    byAssignee[a] = (byAssignee[a] ?? 0) + 1;
    const slug =
      card.place?.slug ?? (card.jurisdiction.toLowerCase().replace(/\s+/g, "-") || "unplaced");
    const row = byPlace.get(slug) ?? {
      slug,
      name: card.place?.name ?? card.jurisdiction,
      tasks: 0,
    };
    row.tasks += 1;
    byPlace.set(slug, row);
  }
  return {
    card_schema: "sig.queue-card/2",
    handle_grammar: "k11-handle/1",
    queue_as_of: QUEUE_AS_OF,
    lanes: {
      research: RESEARCH_QUEUE.length,
      campaigns: QUEUE_CAMPAIGNS.length,
      campaign_members: QUEUE_CAMPAIGNS.reduce((n, c) => n + c.member_count, 0),
      metric_only_members: 0,
      curation: {
        exported: false,
        note: "curation-lane work happens in the loopback curation app (D-K11-5)",
      },
    },
    tasks_by_type: Object.fromEntries(Object.entries(byType).sort(([a], [b]) => a.localeCompare(b))),
    tasks_by_assignee: Object.fromEntries(
      Object.entries(byAssignee).sort(([a], [b]) => a.localeCompare(b)),
    ),
    tasks_by_place: [...byPlace.values()].sort(
      (a, b) => b.tasks - a.tasks || a.slug.localeCompare(b.slug),
    ),
    shards: [],
  };
}

/**
 * P36.61 (RQ-03a): the `sig.queue-campaign/1` rows — export mode reads the
 * `web/tasks/campaign/*.jsonl.gz` shards (SIG-RQ-010 shard set; an absent
 * directory is the honest "no campaigns emitted" state, never a fabricated
 * row). Fixtures mode returns the committed campaign fixture.
 */
export function getQueueCampaigns(): QueueCampaign[] {
  if (dataSource() !== "export") return QUEUE_CAMPAIGNS;
  const dir = `${exportDir()}/web/tasks/campaign`;
  if (!existsSync(dir)) return [];
  const rows: QueueCampaign[] = [];
  for (const file of readdirSync(dir).filter((f) => f.endsWith(".jsonl.gz")).sort()) {
    const body = gunzipSync(readFileSync(`${dir}/${file}`)).toString("utf-8");
    for (const [i, line] of body.split("\n").entries()) {
      if (!line.trim()) continue;
      const row = JSON.parse(line) as QueueCampaign;
      if (typeof row.handle !== "string" || row.handle === "") {
        throw new Error(
          `${dir}/${file}#${i + 1}: a sig.queue-campaign/1 row lacks its handle (SIG-ENG-042)`,
        );
      }
      rows.push(row);
    }
  }
  return rows;
}

/**
 * The recorded hostile-reader review for the editorial-standards page (§41,
 * SIG-UI-042). P34.17 / ADR-179 (WV-04): the committed fixture review was a
 * fabricated two-reviewer record and is removed; the truth is that the review
 * was NEVER PERFORMED, so the seam returns `null` and the page renders the
 * "not yet performed" notice rather than a review card. Export mode reads
 * `web/hostile_reader_review.json` when a future reviewed export emits one —
 * an absent artifact is honest absence, never a fabricated record. A review
 * that DOES exist still has to clear `assertReviewReleasable` at the page.
 */
export function getHostileReaderReview(): HostileReaderReview | null {
  if (dataSource() !== "export") return null;
  const path = `${exportDir()}/web/hostile_reader_review.json`;
  if (!existsSync(path)) return null;
  const parsed = JSON.parse(readFileSync(path, "utf-8")) as HostileReaderReview;
  if (!Array.isArray(parsed?.findings) || !Array.isArray(parsed?.reviewers)) {
    throw new Error(`${path}: not a valid hostile-reader review record`);
  }
  return parsed;
}

/** The generated rationale templates the style guide gates against the register rules (SIG-UI-046). */
export function getRationaleTemplates(): readonly string[] {
  return GENERATED_RATIONALE_TEMPLATES;
}

/**
 * P34.17 (R1.8-as-reassigned): the per-source licence table behind `/sources/`,
 * aggregated from the export's own compartment `sites.jsonl` `_rights` blocks —
 * the licence and credit shown are exactly what the published download bytes
 * carry. Fixtures mode returns the small demonstration set.
 */
export function getSourceLicenceTable(): SourceLicenceRow[] {
  const mode = dataSource();
  const root = mode === "export" ? exportDir() : null;
  // Memoised per data root (D-P37.65a-2): the sites.jsonl aggregation
  // fallback scans the whole corpus — once per build, never per route.
  return cachedCorpus(`sourceLicenceTable|${mode}|${root ?? ""}`, () => {
    if (root === null) return SOURCES_FIXTURE;
    // P35.37 (SIG-TRANSP-013): `web/sources.json` is the manifest-listed artifact
    // the /sources/ page's figures point at — when the export emits it (P35.37+),
    // the page renders THE artifact rows (never a re-derivation that could drift);
    // a pre-P35.37 export falls back to the sites.jsonl aggregation it was built
    // from (the same computation, honest absence of the artifact).
    const emitted = `${root}/web/sources.json`;
    if (existsSync(emitted)) {
      const parsed: unknown = JSON.parse(readFileSync(emitted, "utf-8"));
      if (!isSourceLicenceArtifact(parsed)) {
        throw new Error(`${emitted}: not a valid sig.source-licence-table/1 artifact`);
      }
      return parsed.rows;
    }
    return sourceLicenceTable(root);
  });
}

// --------------------------------------------------------------------------- //
// P35.40 (SIG-TRANSP-002/026/027, K9 §3.1–3.3): the source universe and the
// lifecycle partition — `transparency/sources.json` (sig.source-row/1: one
// source is one registry row) and `transparency/counts.json`
// (sig.source-counts/1: every count a named predicate over those rows). The
// stale numbers die here — "178 sources tracked" →
// `attributes.site_records.count` ("sources with published site records"),
// "Independent sources" → `lifecycle.published.count` ("sources with
// published claims"), the universe `universe.count`. Anomaly identifiers
// carry `anomalies.ids` — listed, never counted.
//
//   - `fixtures` mode — the committed fixture pair (`source-counts.ts`,
//     derived through the same recompute the artifact carries).
//   - `export` mode — `<exportDir>/transparency/…`, emitted since P35.35 —
//     a missing/malformed artifact fails LOUD (a stale export is rebuilt,
//     never silently patched).
// --------------------------------------------------------------------------- //

function readTransparencyArtifact<T>(
  name: string,
  validate: (parsed: unknown, path: string) => T,
): T {
  const path = `${exportDir()}/transparency/${name}`;
  let raw: string;
  try {
    raw = readFileSync(path, "utf-8");
  } catch (cause) {
    throw new Error(
      `SIG_DATA_SOURCE=export but the transparency artifact is missing: ${path}. ` +
        "Rebuild the export (`sig-exports build` emits transparency/ artifacts since P35.35).",
      { cause },
    );
  }
  let parsed: unknown;
  try {
    parsed = JSON.parse(raw);
  } catch (cause) {
    throw new Error(`${path}: not valid JSON`, { cause });
  }
  return validate(parsed, path);
}

/** The source universe + named-predicate counts (`transparency/counts.json`). */
/** D-P37.68d-3: memoised per build (BaseLayout reads it on every page). The
 *  doc is shared read-only, as the fixtures-mode object always was. */
export function getSourceCounts(): SourceCountsDoc {
  return memoCorpus("sourceCounts", readSourceCounts);
}

function readSourceCounts(): SourceCountsDoc {
  if (dataSource() !== "export") return SOURCE_COUNTS_FIXTURE;
  return readTransparencyArtifact("counts.json", (parsed, path) => {
    if (!isSourceCountsDoc(parsed)) {
      throw new Error(`${path}: not a valid sig.source-counts/1 artifact`);
    }
    return parsed;
  });
}

/** The emitted source rows (`transparency/sources.json`, one per registry row). */
export function getSourceRows(): SourceRowsDoc {
  if (dataSource() !== "export") return SOURCE_ROWS_DOC_FIXTURE;
  return readTransparencyArtifact("sources.json", (parsed, path) => {
    if (!isSourceRowsDoc(parsed)) {
      throw new Error(`${path}: not a valid sig.source-row/1 artifact`);
    }
    return parsed;
  });
}

/** P36.48: the freshness rows as an artifact payload (`freshness.jsonl`) —
 *  `null` when the release emits no file (D-P37.65a-5: an absent artifact
 *  never mints a route serving a synthesized `[]` — the same absent-artifact
 *  contract the table's staleness cells already honour by deriving from this
 *  file only when it exists). */
function getFreshnessRecords(): unknown[] | null {
  if (dataSource() !== "export") {
    return Object.values(SOURCE_FRESHNESS_FIXTURE);
  }
  const path = `${exportDir()}/transparency/freshness.jsonl`;
  if (!existsSync(path)) return null;
  return readJsonlRows(path);
}

/** P36.48: one source's `sig.execution-record/1` feed (P36.46) — `null`
 *  when the source records none (the honest absence). */
function getSourceExecutionsArtifact(sourceId: string): unknown[] | null {
  if (dataSource() !== "export") {
    return SOURCE_EXECUTIONS_FIXTURE[sourceId] ?? null;
  }
  const path = `${exportDir()}/transparency/sources/${sourceId}/executions.jsonl`;
  if (!existsSync(path)) return null;
  return readJsonlRows(path);
}

/**
 * P35.39 (SIG-TRANSP-016, J3 §6.5): the generated `sig.data-dictionary/1`
 * document behind `/data/dictionary/` — `<exportDir>/dictionary.json` in
 * export mode, the committed demonstration document in fixtures mode.
 * Export mode fails LOUD on a missing/malformed artifact (the dictionary is
 * a first-class emitted file since this row — a pre-P35.39 export is stale,
 * never silently patched).
 */
export function getDataDictionary(): DataDictionary {
  if (dataSource() !== "export") return DICTIONARY_FIXTURE;
  const path = `${exportDir()}/dictionary.json`;
  let raw: string;
  try {
    raw = readFileSync(path, "utf-8");
  } catch (cause) {
    throw new Error(
      `SIG_DATA_SOURCE=export but the data dictionary is missing: ${path}. ` +
        "Rebuild the export (`sig-exports build` emits `dictionary.json` since P35.39).",
      { cause },
    );
  }
  const parsed: unknown = JSON.parse(raw);
  if (!isDataDictionary(parsed)) {
    throw new Error(`${path}: not a valid sig.data-dictionary/1 document`);
  }
  return parsed;
}

/** The `sig.source-licence-table/1` artifact shape (`web/sources.json`). */
export interface SourceLicenceArtifact {
  schema: "sig.source-licence-table/1";
  rows: SourceLicenceRow[];
}

function isSourceLicenceArtifact(v: unknown): v is SourceLicenceArtifact {
  const o = v as { schema?: unknown; rows?: unknown };
  return o?.schema === "sig.source-licence-table/1" && Array.isArray(o.rows);
}

// --------------------------------------------------------------------------- //
// The dated attribution-correction record (P34.21b / E2-12, ADR-194): when the
// export's effective rights resolve through append-only attribution-correction
// decisions, `<exportDir>/web/attribution_corrections.json` names each corrected
// source with the decision's `decided_at`. `/sources/` renders the dated note —
// "earlier downloads credited some rows to the wrong source" — only when this
// artifact exists; a pre-backfill export emits none and the page shows nothing
// (honest absence, never a fabricated correction).
// --------------------------------------------------------------------------- //

export interface AttributionCorrection {
  /** The corrected source's public (re-keyed) identifier. */
  source_id: string;
  /** The correction decision's recorded decided_at (ISO-8601). */
  decided_at: string;
}

export interface AttributionCorrections {
  schema: "sig.attribution-corrections/1";
  corrections: AttributionCorrection[];
  /**
   * The latest correction `decided_at` (ISO date rendered by the note) —
   * `null` for an empty list.
   */
  corrected_on: string | null;
}

/** `null` = the export carries no corrections (or fixtures mode) — no note. */
export function getAttributionCorrections(): AttributionCorrections | null {
  if (dataSource() !== "export") return null;
  const path = `${exportDir()}/web/attribution_corrections.json`;
  if (!existsSync(path)) return null;
  const parsed: unknown = JSON.parse(readFileSync(path, "utf-8"));
  const doc = parsed as {
    schema?: unknown;
    corrections?: Array<{ source_id?: unknown; decided_at?: unknown }>;
  };
  if (doc?.schema !== "sig.attribution-corrections/1" || !Array.isArray(doc.corrections)) {
    throw new Error(`${path}: not a valid sig.attribution-corrections/1 artifact`);
  }
  const corrections: AttributionCorrection[] = doc.corrections.map((c) => ({
    source_id: String(c.source_id),
    decided_at: String(c.decided_at),
  }));
  const corrected_on =
    corrections
      .map((c) => c.decided_at.slice(0, 10))
      .sort()
      .at(-1) ?? null;
  return { schema: "sig.attribution-corrections/1", corrections, corrected_on };
}

// --- Reference / component-demo pages (SIG-UI-037). These render the API-wire-contract
// exemplars (not spine surfaces); routed through the data layer so the pages import no
// fixture module directly. Identical in both modes.

// --------------------------------------------------------------------------- //
// P35.37 (SIG-TRANSP-013, DR-C3-03): the resolution evaluation — the numbers
// that measure SIG's own method (§32.5, SIG-METRIC-008b) — is a published
// release artifact, never a hard-coded TypeScript constant.
//
//   - `fixtures` mode — the committed `sig.resolution-eval/1` record
//     (`exports/src/exports/data/resolution_eval.json`), read through the same
//     validator (one canonical record — the exporter emits it verbatim).
//   - `export` mode — `<exportDir>/web/evaluation.json`, the artifact the
//     exporter writes into the manifest; a missing file fails LOUD (never a
//     fall-back to the fixture — that would fabricate the eval).
// --------------------------------------------------------------------------- //

/** The canonical committed eval record the exporter emits verbatim. */
export const RESOLUTION_EVAL_RECORD_PATH = "exports/src/exports/data/resolution_eval.json";

export function getResolutionEval(): ResolutionEval {
  if (dataSource() !== "export") {
    const parsed: unknown = JSON.parse(
      readFileSync(`${repoRoot()}${RESOLUTION_EVAL_RECORD_PATH}`, "utf-8"),
    );
    if (!isResolutionEval(parsed)) {
      throw new Error(`${RESOLUTION_EVAL_RECORD_PATH}: not a valid sig.resolution-eval/1 record`);
    }
    return parsed;
  }
  return readExportArtifact("evaluation.json", (parsed, path) => {
    if (!isResolutionEval(parsed)) {
      throw new Error(`${path}: not a valid sig.resolution-eval/1 artifact`);
    }
    return parsed;
  });
}

// --------------------------------------------------------------------------- //
// P37.44 (CONF-09, SIG-EVAL-003/006 + SIG-CONF-012): the mechanical evaluation
// report — a published release artifact computed at export time from the
// release's latest camera-site ER run, dedup view and the committed corpus
// record. Same seam pattern as the resolution eval:
//
//   - `fixtures` mode — the canonical committed `sig.mech-eval/1` record
//     (`exports/src/exports/data/mech_eval.json`), read through the same
//     validator.
//   - `export` mode — `<exportDir>/web/mech_eval.json`, the artifact the
//     exporter emits; a missing file fails LOUD.
// --------------------------------------------------------------------------- //

/** The canonical committed mechanical-eval record. */
export const MECH_EVAL_RECORD_PATH = "exports/src/exports/data/mech_eval.json";

export function getMechEval(): MechEval {
  if (dataSource() !== "export") {
    const parsed: unknown = JSON.parse(
      readFileSync(`${repoRoot()}${MECH_EVAL_RECORD_PATH}`, "utf-8"),
    );
    if (!isMechEval(parsed)) {
      throw new Error(`${MECH_EVAL_RECORD_PATH}: not a valid sig.mech-eval/1 record`);
    }
    return parsed;
  }
  return readExportArtifact("mech_eval.json", (parsed, path) => {
    if (!isMechEval(parsed)) {
      throw new Error(`${path}: not a valid sig.mech-eval/1 artifact`);
    }
    return parsed;
  });
}

// --------------------------------------------------------------------------- //
// P37.45 (CONF-12, SIG-CONF-011 + SIG-CONF-001/010): the public /quality/ page
// artifact — `web/quality.json` (`sig.quality-page/1`), the ONE source the page
// renders from:
//
//   - `fixtures` mode — the canonical committed record
//     (`exports/src/exports/data/quality_page.json`), generated by
//     `scripts/eval/run_quality_page.py` over the real placement-R harness.
//   - `export` mode — `<exportDir>/web/quality.json`, the artifact the exporter
//     emits; a missing file fails LOUD (never a silent fall-back).
//   - `national` mode — the national overlay's `web/quality.json` when the
//     overlay emits one (absent → the committed record: the overlay only
//     overrides the artifacts it names).
//
// The nightly spine probe's latest run is a SEPARATE artifact —
// `status/quality/latest.json` (`sig.probe-run/1`), the "latest check of the
// working database (not yet published)" panel. Absent → `null` (honest
// absence — a pre-lane export shows the no-read state, never a fabricated
// read). The release-bound and probe populations are never mixed (L3 §5.1).
// --------------------------------------------------------------------------- //

/** The canonical committed quality-page record. */
export const QUALITY_PAGE_RECORD_PATH = "exports/src/exports/data/quality_page.json";

export function getQualityPage(): QualityPage {
  if (dataSource() === "export") {
    return readExportArtifact("quality.json", (parsed, path) => {
      if (!isQualityPage(parsed)) {
        throw new Error(`${path}: not a valid sig.quality-page/1 artifact`);
      }
      return parsed;
    });
  }
  if (dataSource() === "national" && existsSync(`${nationalDir()}/web/quality.json`)) {
    const parsed: unknown = JSON.parse(
      readFileSync(`${nationalDir()}/web/quality.json`, "utf-8"),
    );
    if (!isQualityPage(parsed)) {
      throw new Error(
        `${nationalDir()}/web/quality.json: not a valid sig.quality-page/1 artifact`,
      );
    }
    return parsed;
  }
  const parsed: unknown = JSON.parse(
    readFileSync(`${repoRoot()}${QUALITY_PAGE_RECORD_PATH}`, "utf-8"),
  );
  if (!isQualityPage(parsed)) {
    throw new Error(`${QUALITY_PAGE_RECORD_PATH}: not a valid sig.quality-page/1 record`);
  }
  return parsed;
}

/** The committed fixture probe read — the lane's honest "latest check of
 *  the working database" over the same fixture corpus the page's report
 *  measures (a `sig.probe-run/1` envelope, never the release report). */
const QUALITY_LANE_FIXTURE: QualityProbeRun = {
  version: "sig.probe-run/1",
  generated_at: "2026-10-15T12:00:00Z",
  probe: "sig-quality",
  placement: "M",
  target: "fixture quality-page corpus",
  job: "sig-quality-probe",
  checks: [],
  overall: "not_evaluable",
};

export function getQualityLane(): QualityProbeRun | null {
  if (dataSource() !== "export") return QUALITY_LANE_FIXTURE;
  const path = `${exportDir()}/status/quality/latest.json`;
  if (!existsSync(path)) return null;
  const parsed: unknown = JSON.parse(readFileSync(path, "utf-8"));
  if (!isQualityProbeRun(parsed)) {
    throw new Error(`${path}: not a valid sig.probe-run/1 artifact`);
  }
  return parsed;
}

/**
 * P35.37: the bytes the `/artifact/<export-path>` route serves — the
 * "downloadable file" / release-artifact link target every figure carries. In
 * export mode the file is read from the export directory verbatim; in fixtures
 * mode the same payload is serialised from the data layer (it IS the build's
 * data artifact — the fixture export harness writes identical bytes).
 * `null` → the path is not a figure-addressable artifact (the route 404s).
 */
/**
 * D-P37.65a-29: the entity-label registry stream the `/entity/` count
 * figures cite (`labels/sig_graph.jsonl` — every published non-site entity
 * resolves there). Export mode serves the export's own rows, `null` when the
 * stream is absent (the artifact route then 404s, matching honest absence);
 * fixtures mode serves the committed label fixtures, which stand for the same
 * registry. Only `sig_graph` is figure-cited; other streams stay bundle
 * downloads.
 */
export function getEntityLabelStream(name: "sig_graph"): EntityLabelRow[] | null {
  if (dataSource() === "fixtures") return ENTITY_LABEL_FIXTURES;
  const path = `${exportDir()}/labels/${name}.jsonl`;
  if (!existsSync(path)) return null;
  return readJsonlRows<EntityLabelRow>(path);
}

export function getReleaseArtifactPayload(artifactPath: string): unknown | null {
  switch (artifactPath) {
    // D-P37.65a-29: the stream the `/entity/` count figures cite.
    case "labels/sig_graph.jsonl":
      return getEntityLabelStream("sig_graph");
    case "web/dossier_index.json":
      return getDossierIndex();
    // D-P37.65a-11: the v2 canonical route the index figures name. The
    // figures point at `/dossiers/<i>/<field>`, so this serves the
    // `sig.dossier-index/2` document (not the flat v1 row array).
    case "web/dossiers/index.json":
      return getDossierIndexDocument();
    case "web/dossiers.json":
      return getDossiers();
    // D-P37.68d-3: the unplaced data-quality report the dossier index and
    // the unplaced page cite — listed as a figure artifact but never served.
    case "web/unplaced.json":
      return getUnplacedReport();
    case "web/coverage.json":
      return getCoverage();
    case "web/freshness.json":
      return getFreshness();
    case "web/sources.json":
      return { schema: "sig.source-licence-table/1", rows: getSourceLicenceTable() };
    // P35.40: the source-universe pair the counting surfaces point at.
    case "transparency/counts.json":
      return getSourceCounts();
    case "transparency/sources.json":
      return getSourceRows();
    // P36.48: the freshness verdicts the table's staleness cells point at.
    case "transparency/freshness.jsonl":
      return getFreshnessRecords();
    // D-P37.65a-11: the issues stream + downloads listing the status and
    // data pages link but the artifact route never served.
    case "transparency/issues.jsonl":
      return getIssues();
    case "web/downloads.json":
      return getDownloadListing();
    case "web/evaluation.json":
      return getResolutionEval();
    // P37.44: the mechanical evaluation report — the release artifact the
    // /methodology/ eval table renders from.
    case "web/mech_eval.json":
      return getMechEval();
    // P37.45: the public quality page artifact — the checks' declared and
    // measured states the /quality/ figures point at.
    case "web/quality.json":
      return getQualityPage();
    // P37.45: the nightly probe's latest run — the /quality/ lane panel's
    // figure target (null when absent → the artifact route 404s, matching
    // the panel's honest-absence state).
    case "status/quality/latest.json":
      return getQualityLane();
    case "web/terms_disclosure.json":
      return getTermsDisclosure();
    // P36.43: the status lane document — the figure target for every
    // material count on `/status/` + `/status/sources/` (null when absent
    // → the artifact route 404s, matching the page's honest-absence state).
    case "status/lane.json":
      return getStatusLane();
    case "web/analytics/density_bins.json": {
      // D-P37.65a-16 (emit freshness): non-fixtures mode serves the layout's
      // OWN emitted envelope — its `as_of` IS the release as-of by
      // construction — over the same normalised bins the data layer surfaces.
      // The re-derived envelope below froze `as_of` at the committed fixtures
      // constant, so every figure's served artifact disagreed with the
      // release `as_of_world` (the V6 recorded-failure mass on p-c3a5185e).
      if (dataSource() !== "fixtures") {
        return readAnalytics("density_bins", (env) => ({
          ...env,
          bins: getMapDensityBins(),
        }));
      }
      return {
        schema: "sig/analytics-density-bins/1",
        as_of: AS_OF.as_of_world,
        denominator: "the published site records with a releasable tier-0 point",
        is_population_total: false,
        source_compartments: ["sig_graph"],
        grid: "h3",
        h3_resolution: 3,
        coverage_rule:
          "cell coverage = the number of distinct named sources contributing to the cell",
        bins: getMapDensityBins(),
      };
    }
    case "web/analytics/provenance.json": {
      // D-P37.65a-16: export mode serves the export's OWN emitted
      // `web/analytics/provenance.json` verbatim — the release's real as_of
      // plus the emitted per-surface rows (the real dossier keys), so a figure
      // pointer resolves inside the same document the release carries. The
      // re-derived document stamped the frozen fixtures `AS_OF` constant —
      // the stale `2026-08-20` marker behind V6's recorded-failure mass.
      if (dataSource() === "export") {
        return readAnalytics("provenance", (env) => env);
      }
      // The ADR-R9-ANALYTICS envelope the exporter writes — surfaces.site +
      // surfaces.dossiers — so figure pointers (/surfaces/site/artifact_count)
      // resolve into the served bytes the same way they do in the release.
      const site = DEFAULT_PROVENANCE;
      const dossiers = Object.fromEntries(
        [...DOSSIERS, ...JURISDICTION_DOSSIERS].map((d) => [
          d.slug,
          getDossierProvenance(d.slug) ?? DEFAULT_PROVENANCE,
        ]),
      );
      return {
        schema: "sig/analytics-provenance/1",
        as_of: AS_OF.as_of_world,
        denominator: site.denominator ?? "the published evidence artifacts",
        is_population_total: false,
        source_compartments: ["sig_graph"],
        surfaces: {
          site,
          dossiers,
          corrections: getCorrectionsProvenance() ?? null,
          research_queue: getResearchQueueProvenance() ?? null,
        },
      };
    }
    case "web/leverage.json":
      return getLeverageMetric();
    case "web/presentation/jurisdiction_dossiers.json":
      // D-P37.65a-5: the demo dossiers file is OPTIONAL (P30.3) — a real
      // export carries no `web/presentation/` subtree, and the payload must
      // then be `null` so no `/artifact/` route is emitted for bytes the
      // release does not have. The `[]` fallback belongs to the dossier-LIST
      // reader (`jurisdictionDemos`), never to a served payload.
      return dataSource() !== "export"
        ? JURISDICTION_DOSSIERS
        : readPresentationOrNull<Dossier[]>("jurisdiction_dossiers");
    default: {
      // P36.48: the per-source execution feeds the table's run-cell
      // figures point at (the P36.46 sig.execution-record/1 rows).
      const m = /^transparency\/sources\/([a-z0-9_-]+)\/executions\.jsonl$/.exec(
        artifactPath,
      );
      if (m) return getSourceExecutionsArtifact(m[1]!);
      // P36.69: the per-source page-B documents the sub-pages' figures point
      // at — the sig.source-versions/1 index and the sig.source-entities/1
      // browse list (same payload the data layer surfaces).
      const v = /^transparency\/sources\/([a-z0-9_-]+)\/versions\.json$/.exec(
        artifactPath,
      );
      if (v) return getSourceVersions(v[1]!);
      // P36.69: the per-source capture stream the captures figures point at —
      // null when the source records none (the route then emits no link).
      const c = /^transparency\/sources\/([a-z0-9_-]+)\/captures\.jsonl$/.exec(
        artifactPath,
      );
      if (c) return getSourceCaptures(c[1]!);
      const e = /^transparency\/sources\/([a-z0-9_-]+)\/entities\.json$/.exec(
        artifactPath,
      );
      if (e) {
        const rows = getSourceEntities(e[1]!);
        return rows.length === 0 ? null : { schema: "sig.source-entities/1", source_id: e[1]!, entities: rows };
      }
      // D-P37.65a-11: the assembled sig.source-changelog/1 doc — the
      // changelog page's figure "source" link serves the same payload its
      // machine twin renders (registry-only sources → null → no route).
      const cl = /^transparency\/sources\/([a-z0-9_-]+)\/changelog\.json$/.exec(
        artifactPath,
      );
      if (cl) return getSourceChangelog(cl[1]!);
      // P36.52: the per-dossier sig.dossier-sources/1 documents the explorer's
      // figures point at — served by the same data-layer payload the page
      // renders (fixtures corpus or the export's own emitted file).
      // D-P37.68d-3: slug paths may carry non-ASCII letters (the exporter keeps
      // every `str.isalnum()` character — e.g. `usa/nm/doña-ana-county-35013`),
      // so the path is matched loosely and resolved by exact slug lookup.
      const dsrc = /^web\/dossier_sources\/(.+)\.json$/u.exec(artifactPath);
      if (dsrc) return getDossierSources(dsrc[1]!);
      // D-P37.68d-3: a placement-bound export's per-dossier documents — the
      // artifact every placed dossier's figures cite (getDossierArtifactRef)
      // — served as the data layer surfaces them (publication policy applied).
      const dos = /^web\/dossiers\/(.+)\.json$/u.exec(artifactPath);
      if (dos && dos[1] !== "index") {
        const bySlug = memoCorpus("dossierBySlug", () => new Map(getDossiers().map((d) => [d.slug, d])));
        return bySlug.get(dos[1]!) ?? null;
      }
      return null;
    }
  }
}

/** The reference map's tabular-equivalent sites. */
export function getReferenceMapSites(): MapSite[] {
  return REFERENCE_MAP_SITES;
}

/** The reference sharing graph (nodes + edges). */
export function getReferenceGraph(): { nodes: GraphNode[]; edges: GraphEdge[] } {
  return { nodes: REFERENCE_GRAPH_NODES, edges: REFERENCE_GRAPH_EDGES };
}

/** The worked entity fixture (OKCPD) the reference map's popup renders. */
export function getReferenceEntity(): EntityFixture {
  return OKCPD;
}

/**
 * The `sig.download-listing/1` document the `/data/` downloads center renders
 * (P36.50). `export` mode reads `<exportDir>/web/downloads.json` fail-loud;
 * `fixtures`/`national` serve the committed fixture.
 */
/** D-P37.68d-3: memoised per build and shared read-only — the national
 *  web/downloads.json is 13.4 MB and every one of the ~12.3k dossier
 *  downloads pages re-read and re-parsed it. */
export function getDownloadListing(): DownloadListing {
  return memoCorpus("downloadListing", readDownloadListing);
}

function readDownloadListing(): DownloadListing {
  if (dataSource() === "export") {
    const path = `${exportDir()}/web/downloads.json`;
    let parsed: unknown;
    try {
      parsed = JSON.parse(readFileSync(path, "utf-8"));
    } catch (e) {
      throw new Error(
        `export-mode build requires ${path} — the export predates P36.50 or the file is malformed: ${e}`,
      );
    }
    if (!isDownloadListing(parsed)) {
      throw new Error(`${path}: not a valid sig.download-listing/1 document`);
    }
    return parsed;
  }
  return DOWNLOAD_LISTING_FIXTURE;
}
