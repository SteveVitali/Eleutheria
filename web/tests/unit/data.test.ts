// SPDX-License-Identifier: Apache-2.0
// Copyright (C) 2026 The SIG project. Code is Apache-2.0; data and documentation
// carry per-artifact licences — see LICENSE and docs/2_canonical_design_spec.md §42.

import { afterEach, beforeAll, describe, expect, it } from "vitest";
import { mkdtempSync, mkdirSync, writeFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

import {
  capRows,
  getCaptureDiff,
  getCorrections,
  getCorrectionsProvenance,
  getCoverage,
  getDecisionPoint,
  getDossierArtifactRef,
  getDossierIndex,
  getDossierProvenance,
  getDossiers,
  getEvidence,
  getFreshness,
  getJurisdictionClaims,
  getJurisdictionCompartments,
  getJurisdictionKeyMap,
  getJurisdictionSlugPaths,
  getDossierPageSlugPaths,
  getMapDensityBins,
  getMapSites,
  getNetwork,
  getNetworkFocusEntityId,
  getQueueAsOf,
  getEntityLabelRows,
  getReleaseArtifactPayload,
  getResearchQueue,
  getResearchQueueProvenance,
  getSiteMetadata,
  getSiteProvenance,
  getSlugHistory,
  getUnplacedIndexEntry,
  getUnplacedReport,
  getWatch,
} from "../../src/lib/data";
import { dossierActions, dossierPageHref, hasDossierPage } from "../../src/lib/dossier-routes";
import { AS_OF, RULESET_VERSION } from "../../src/lib/fixtures";
import { getSourceChangelogIds } from "../../src/lib/source-changelog";
import type { DossierIndexRow } from "../../src/lib/data";
import { indexFigureSpecs, isKeyedIndexRow } from "../../src/lib/dossier-index";
import { MAP_ASSETS, NETWORK_NODES, ACCESS_PATHS } from "../../src/lib/map-network-fixture";
import { FRESHNESS_ROWS, COVERAGE_METRICS, CORRECTIONS, RESEARCH_QUEUE } from "../../src/lib/corrections-methodology-fixture";
import { WATCH_ITEMS, EVIDENCE_ARTIFACTS, CLAIM_VIEWS } from "../../src/lib/watch-evidence-fixture";

// data.ts reads env at CALL time, so a static import is fine — restore env between cases.
const saved = { source: process.env.SIG_DATA_SOURCE, dir: process.env.SIG_EXPORT_DIR };
afterEach(() => {
  if (saved.source === undefined) delete process.env.SIG_DATA_SOURCE;
  else process.env.SIG_DATA_SOURCE = saved.source;
  if (saved.dir === undefined) delete process.env.SIG_EXPORT_DIR;
  else process.env.SIG_EXPORT_DIR = saved.dir;
});

// A complete export bundle, in the P27.1 contract shape the getters parse.
let bundle: string;
beforeAll(() => {
  bundle = mkdtempSync(join(tmpdir(), "sig-export-"));
  const web = join(bundle, "web");
  mkdirSync(web, { recursive: true });
  const w = (name: string, payload: unknown) => writeFileSync(join(web, name), JSON.stringify(payload));
  w("map.json", { layers: [], assets: MAP_ASSETS, jurisdiction_indicators: [] });
  w("network.json", { nodes: NETWORK_NODES, edges: [], access_paths: ACCESS_PATHS });
  w("freshness.json", FRESHNESS_ROWS);
  w("coverage.json", COVERAGE_METRICS);
  w("watch.json", WATCH_ITEMS);
  w("evidence.json", { artifacts: EVIDENCE_ARTIFACTS, claim_views: CLAIM_VIEWS });
  w("corrections.json", CORRECTIONS);
  w("research_queue.json", RESEARCH_QUEUE);
  w("dossier_index.json", []);
  // The release manifest at the export-dir ROOT (getSiteMetadata reads it in export mode).
  writeFileSync(
    join(bundle, "manifest.json"),
    JSON.stringify({
      reproducibility_inputs: {
        as_of_snapshot: "2026-09-01",
        as_of_belief: "2026-09-15",
        ruleset_version: "resolver-ruleset-2026.09",
      },
    }),
  );
});

const MISSING = join(tmpdir(), "sig-export-does-not-exist-xyz");

describe("P27.5 web data layer — fixtures mode returns the committed constants", () => {
  it("every surface getter returns its fixture", () => {
    process.env.SIG_DATA_SOURCE = "fixtures";
    expect(getMapSites()).toEqual(MAP_ASSETS);
    expect(getNetwork().nodes).toEqual(NETWORK_NODES);
    expect(getNetwork().accessPaths).toEqual(ACCESS_PATHS);
    expect(getFreshness()).toEqual(FRESHNESS_ROWS);
    expect(getCoverage()).toEqual(COVERAGE_METRICS);
    expect(getWatch()).toEqual(WATCH_ITEMS);
    expect(getEvidence().artifacts).toEqual(EVIDENCE_ARTIFACTS);
    expect(getEvidence().claimViews).toEqual(CLAIM_VIEWS);
    expect(getCorrections()).toEqual(CORRECTIONS);
    expect(getResearchQueue()).toEqual(RESEARCH_QUEUE);
    // The dossier index includes the SIG-PUB-017 FR/BE demonstration dossiers.
    expect(getDossierIndex().length).toBeGreaterThan(0);
  });
});

describe("P27.5 web data layer — export mode reads <exportDir>/web/*.json", () => {
  it("every surface getter reads the export bytes", () => {
    process.env.SIG_DATA_SOURCE = "export";
    process.env.SIG_EXPORT_DIR = bundle;
    expect(getMapSites()).toEqual(MAP_ASSETS);
    expect(getNetwork().nodes).toEqual(NETWORK_NODES);
    expect(getNetwork().accessPaths).toEqual(ACCESS_PATHS);
    expect(getFreshness()).toEqual(FRESHNESS_ROWS);
    expect(getCoverage()).toEqual(COVERAGE_METRICS);
    expect(getWatch()).toEqual(WATCH_ITEMS);
    expect(getEvidence().artifacts).toEqual(EVIDENCE_ARTIFACTS);
    expect(getEvidence().claimViews).toEqual(CLAIM_VIEWS);
    expect(getCorrections()).toEqual(CORRECTIONS);
    expect(getResearchQueue()).toEqual(RESEARCH_QUEUE);
  });
});

describe("P27.5 web data layer — export mode FAILS LOUD on a missing artifact", () => {
  const cases: [string, () => unknown][] = [
    ["getMapSites", getMapSites],
    ["getNetwork", getNetwork],
    ["getFreshness", getFreshness],
    ["getCoverage", getCoverage],
    ["getWatch", getWatch],
    ["getEvidence", getEvidence],
    ["getCorrections", getCorrections],
    ["getResearchQueue", getResearchQueue],
    ["getDossierIndex", getDossierIndex],
  ];
  for (const [name, fn] of cases) {
    it(`${name} throws when the artifact is missing (never a silent fixtures fall-back)`, () => {
      process.env.SIG_DATA_SOURCE = "export";
      process.env.SIG_EXPORT_DIR = MISSING;
      expect(() => fn()).toThrow(/export artifact is missing/);
    });
  }
});

describe("P27.5 web data layer — malformed artifact fails loud", () => {
  it("getMapSites rejects a bundle whose map.json lacks an assets array", () => {
    const bad = mkdtempSync(join(tmpdir(), "sig-export-bad-"));
    mkdirSync(join(bad, "web"), { recursive: true });
    writeFileSync(join(bad, "web", "map.json"), JSON.stringify({ layers: [] }));
    process.env.SIG_DATA_SOURCE = "export";
    process.env.SIG_EXPORT_DIR = bad;
    expect(() => getMapSites()).toThrow(/assets/);
    rmSync(bad, { recursive: true, force: true });
  });
});

describe("P27.6 site metadata — belief-pinned defaults from the export manifest", () => {
  it("fixtures mode returns the committed AS_OF / RULESET_VERSION constants", () => {
    process.env.SIG_DATA_SOURCE = "fixtures";
    const meta = getSiteMetadata();
    expect(meta.asOf).toEqual(AS_OF);
    expect(meta.rulesetVersion).toBe(RULESET_VERSION);
  });

  it("export mode reads reproducibility_inputs from <exportDir>/manifest.json", () => {
    process.env.SIG_DATA_SOURCE = "export";
    process.env.SIG_EXPORT_DIR = bundle;
    const meta = getSiteMetadata();
    expect(meta.asOf.as_of_world).toBe("2026-09-01");
    expect(meta.asOf.as_of_belief).toBe("2026-09-15");
    expect(meta.asOf.belief_pinned).toBe(true);
    expect(meta.rulesetVersion).toBe("resolver-ruleset-2026.09");
    // NOT the frozen fixtures constant (real metadata, ADR-093).
    expect(meta.asOf.as_of_world).not.toBe(AS_OF.as_of_world);
  });

  it("export mode fails loud when the manifest is missing", () => {
    process.env.SIG_DATA_SOURCE = "export";
    process.env.SIG_EXPORT_DIR = MISSING;
    expect(() => getSiteMetadata()).toThrow(/export manifest is missing/);
  });

  it("export mode fails loud on a manifest without reproducibility_inputs", () => {
    const bad = mkdtempSync(join(tmpdir(), "sig-export-badmanifest-"));
    writeFileSync(join(bad, "manifest.json"), JSON.stringify({ release_id: "x" }));
    process.env.SIG_DATA_SOURCE = "export";
    process.env.SIG_EXPORT_DIR = bad;
    expect(() => getSiteMetadata()).toThrow(/reproducibility_inputs/);
    rmSync(bad, { recursive: true, force: true });
  });
});

// --- P31.14: the web/analytics/ family -------------------------------------

// A bundle carrying the export-emitted analytics envelopes (the ADR-R9-ANALYTICS
// shape the getters validate).
let analyticsBundle: string;
const ANALYTICS_BINS = [
  {
    h3: "8326c2fffffffff",
    jurisdiction: "iso3166-2:US-OK",
    jurisdictionCounts: { "iso3166-2:US-OK": 3 },
    recordCount: 3,
    coverage: "low",
  },
];
// P34.15 (SIG-IDENT-030 by abstention): the centrality artifact carries NO
// statistics — the `focus` block is the only part the surfaces read.
const ANALYTICS_STATS: never[] = [];
const ANALYTICS_DECISION = {
  decision_type: "renewal",
  subject_id: "c1",
  label: "Contract 1",
  date: "2027-04-01",
};
const SITE_PROVENANCE = {
  artifact_count: 4,
  tier_distribution: { W4: 6 },
  source_independence_count: 2,
  date_range: { earliest: "2026-05-01", latest: "2026-05-01" },
  rules_applied: ["ruleset/1"],
  human_review_status: "unreviewed",
  // D-P37.65a-19: the numeric twin the denominator figure's pointer resolves.
  denominator_count: 6,
};
// P35.20a / ED-41: the per-dossier provenance row the export emits scoped to the
// dossier's own evidence set — distinct from the site totals.
const DOSSIER_PROVENANCE = {
  artifact_count: 1,
  tier_distribution: { W4: 3 },
  source_independence_count: 1,
  date_range: { earliest: "2026-05-01", latest: "2026-05-01" },
  rules_applied: ["ruleset/1"],
  human_review_status: "unreviewed",
  denominator: "3 publishable tier-0 claims about the test dossier's subjects",
  denominator_count: 3,
};

function analyticsEnvelope(schema: string, fields: Record<string, unknown>) {
  return {
    schema,
    as_of: "2026-09-22",
    denominator: "n named units (test)",
    is_population_total: false,
    source_compartments: ["sig_graph"],
    ...fields,
  };
}

beforeAll(() => {
  analyticsBundle = mkdtempSync(join(tmpdir(), "sig-export-analytics-"));
  const web = join(analyticsBundle, "web", "analytics");
  mkdirSync(web, { recursive: true });
  const w = (name: string, payload: unknown) =>
    writeFileSync(join(web, `${name}.json`), JSON.stringify(payload));
  w("density_bins", analyticsEnvelope("sig/analytics-density-bins/1", { bins: ANALYTICS_BINS }));
  w(
    "centrality",
    analyticsEnvelope("sig/analytics-centrality/1", {
      statistics: ANALYTICS_STATS,
      focus: { entity_id: "n-okcpd", degree: 4, rule: "max degree" },
    }),
  );
  w(
    "decision_point",
    analyticsEnvelope("sig/analytics-decision-point/1", {
      rule: "earliest derivable date",
      decision_point: ANALYTICS_DECISION,
    }),
  );
  w(
    "provenance",
    analyticsEnvelope("sig/analytics-provenance/1", {
      surfaces: {
        site: SITE_PROVENANCE,
        corrections: { artifact_count: 2 },
        research_queue: { artifact_count: 1 },
        dossiers: { "test-dossier": DOSSIER_PROVENANCE },
      },
    }),
  );
  w(
    "queue_meta",
    analyticsEnvelope("sig/analytics-queue-meta/2", {
      queue_as_of: "2026-09-22",
      jurisdiction_claims: [{ jurisdiction_id: "j1" }],
    }),
  );
});

describe("P31.14 web data layer — export mode reads web/analytics/*.json", () => {
  it("every analytics getter reads its envelope", () => {
    process.env.SIG_DATA_SOURCE = "export";
    process.env.SIG_EXPORT_DIR = analyticsBundle;
    expect(getMapDensityBins()).toEqual(ANALYTICS_BINS);
    expect(getNetworkFocusEntityId()).toBe("n-okcpd");
    expect(getDecisionPoint()).toEqual(ANALYTICS_DECISION);
    // P34.11 (QW-6): the site summary additionally carries the artifact's own
    // named denominator so the module can say what its totals are counted against.
    expect(getSiteProvenance()).toEqual({ ...SITE_PROVENANCE, denominator: "n named units (test)" });
    expect(getCorrectionsProvenance()).toEqual({ artifact_count: 2 });
    expect(getResearchQueueProvenance()).toEqual({ artifact_count: 1 });
    expect(getJurisdictionClaims()).toEqual([{ jurisdiction_id: "j1" }]);
    expect(getQueueAsOf()).toBe("2026-09-22");
  });
});

describe("P35.20a web data layer — per-dossier provenance + the honest fallback", () => {
  it("an emitted dossier row is returned scoped to that dossier, never the site row", () => {
    process.env.SIG_DATA_SOURCE = "export";
    process.env.SIG_EXPORT_DIR = analyticsBundle;
    expect(getDossierProvenance("test-dossier")).toEqual(DOSSIER_PROVENANCE);
  });

  it("a dossier with NO emitted row falls back — undefined, so the layout labels site-wide", () => {
    process.env.SIG_DATA_SOURCE = "export";
    process.env.SIG_EXPORT_DIR = analyticsBundle;
    // A slug the export did not emit must NOT be handed the site totals under
    // its name — the honest-fallback contract (ED-41: site numbers are never
    // presented as dossier numbers).
    expect(getDossierProvenance("some-other-dossier")).toBeUndefined();
  });

  it("a pre-change export (no surfaces.dossiers map at all) falls back cleanly", () => {
    const old = mkdtempSync(join(tmpdir(), "sig-export-oldprov-"));
    mkdirSync(join(old, "web", "analytics"), { recursive: true });
    writeFileSync(
      join(old, "web", "analytics", "provenance.json"),
      JSON.stringify(
        analyticsEnvelope("sig/analytics-provenance/1", {
          surfaces: { site: SITE_PROVENANCE },
        }),
      ),
    );
    process.env.SIG_DATA_SOURCE = "export";
    process.env.SIG_EXPORT_DIR = old;
    expect(getDossierProvenance("test-dossier")).toBeUndefined();
    rmSync(old, { recursive: true, force: true });
  });

  it("fixtures mode has no emitted dossier rows → always the site-wide fallback", () => {
    process.env.SIG_DATA_SOURCE = "fixtures";
    expect(getDossierProvenance("oklahoma-city")).toBeUndefined();
  });
});

describe("P31.14 web data layer — export mode FAILS LOUD on a missing analytic", () => {
  // The P27.1 `bundle` deliberately carries NO web/analytics/ — each getter must
  // throw (never a demo constant, never a silent empty state).
  const cases: [string, () => unknown][] = [
    ["getMapDensityBins", getMapDensityBins],
    ["getNetworkFocusEntityId", getNetworkFocusEntityId],
    ["getDecisionPoint", getDecisionPoint],
    ["getSiteProvenance", getSiteProvenance],
    ["getCorrectionsProvenance", getCorrectionsProvenance],
    ["getResearchQueueProvenance", getResearchQueueProvenance],
    ["getJurisdictionClaims", getJurisdictionClaims],
    ["getQueueAsOf", getQueueAsOf],
  ];
  for (const [name, fn] of cases) {
    it(`${name} throws when the analytics artifact is missing (never demo/empty)`, () => {
      process.env.SIG_DATA_SOURCE = "export";
      process.env.SIG_EXPORT_DIR = bundle; // the ten-surface bundle, no analytics
      expect(() => fn()).toThrow(/analytics artifact is missing/);
    });
  }

  it("throws when the whole export dir is missing", () => {
    process.env.SIG_DATA_SOURCE = "export";
    process.env.SIG_EXPORT_DIR = MISSING;
    expect(() => getMapDensityBins()).toThrow(/analytics artifact is missing/);
  });

  it("a malformed analytics envelope fails loud", () => {
    const bad = mkdtempSync(join(tmpdir(), "sig-export-badanalytics-"));
    mkdirSync(join(bad, "web", "analytics"), { recursive: true });
    writeFileSync(
      join(bad, "web", "analytics", "density_bins.json"),
      JSON.stringify({ bins: ANALYTICS_BINS }), // no schema/as_of/denominator/compartments
    );
    process.env.SIG_DATA_SOURCE = "export";
    process.env.SIG_EXPORT_DIR = bad;
    expect(() => getMapDensityBins()).toThrow(/not a valid analytics artifact/);
    rmSync(bad, { recursive: true, force: true });
  });
});

describe("P31.14 web data layer — fixtures mode still serves the committed constants", () => {
  it("the analytics getters return their fixture values in fixtures mode", () => {
    process.env.SIG_DATA_SOURCE = "fixtures";
    expect(getMapDensityBins().length).toBeGreaterThan(0);
    expect(getNetworkFocusEntityId()).toBeTruthy();
    expect(getDecisionPoint()).not.toBeNull();
    expect(getJurisdictionClaims().length).toBeGreaterThan(0);
    expect(getQueueAsOf()).toBeTruthy();
  });
});

describe("P34.20 — the fixture capture diff never reaches an export build (SIG-EVUI-D05)", () => {
  it("export mode returns null — no fixture diff can render off real bytes", () => {
    process.env.SIG_DATA_SOURCE = "export";
    expect(getCaptureDiff()).toBeNull();
  });
  it("fixtures mode still returns the committed diff pair (SIG-UI-029)", () => {
    process.env.SIG_DATA_SOURCE = "fixtures";
    const pair = getCaptureDiff();
    expect(pair).not.toBeNull();
    expect(pair!.length).toBe(2);
  });
});

describe("P35.43 — the sig/watch/2 envelope bridges to ContractWatchItem[]", () => {
  // The export now emits the versioned `sig/watch/2` envelope; the web data
  // layer projects the contract-kind items (the only ones carrying
  // `termination`) onto the legacy row contract until the surface renders v2.
  const v2Bundle = (() => {
    const dir = mkdtempSync(join(tmpdir(), "sig-export-watchv2-"));
    mkdirSync(join(dir, "web"), { recursive: true });
    writeFileSync(
      join(dir, "web", "watch.json"),
      JSON.stringify({
        schema: "sig/watch/2",
        as_of: "2026-09-22",
        generated_at: "2026-09-22T00:00:00Z",
        build: { ruleset: "watch-derivation/1" },
        coverage: { places: [], by_kind: {}, items_total: 2, last_checked: "2026-09-22T00:00:00Z" },
        items: [
          {
            schema: "sig.watch-item/1",
            handle: "W-iso3166-2-us-ok-renewal-c100-ab12",
            title: "City of Test: contract C-100 renewal decision",
            kind: "renewal_deadline",
            date: "2027-04-01",
            date_kind: "notice_deadline",
            date_certainty: "derived",
            place: { key: "iso3166-2:US-OK", chain: ["iso3166-1:US", "iso3166-2:US-OK"] },
            body: "City of Test",
            subjects: ["contract:test:tenant:t1:C-100"],
            status: "upcoming",
            contested: true,
            termination: { auto_renews: true, notice_window_days: 90, expiry_date: "2027-06-30" },
            source_ids: ["src_a"],
          },
          {
            schema: "sig.watch-item/1",
            handle: "W-iso3166-1-us-solicitation-n9-cd34",
            title: "CBP: solicitation N-9",
            kind: "solicitation_deadline",
            date: "2026-10-15",
            date_certainty: "stated",
            place: { key: "iso3166-1:US" },
            subjects: ["procurement_notice:sam_gov:fed:N-9"],
            status: "upcoming",
            contested: false,
            source_ids: ["sam_gov"],
          },
        ],
      }),
    );
    return dir;
  })();

  it("projects contract-kind items onto the legacy row and drops the rest", () => {
    process.env.SIG_DATA_SOURCE = "export";
    process.env.SIG_EXPORT_DIR = v2Bundle;
    const rows = getWatch();
    expect(rows.length).toBe(1);
    const row = rows[0];
    expect(row.contract_id).toBe("contract:test:tenant:t1:C-100");
    expect(row.jurisdiction).toBe("iso3166-2:US-OK");
    expect(row.subject_label).toBe("City of Test");
    expect(row.approving_body).toBe("City of Test");
    expect(row.renewal_window_days).toBe(90);
    expect(row.contested).toBe(true);
    // SIG-UI-014b — the web derivation (never a stored field) still applies:
    // expiry − 90d notice = the decision date the watch keys on.
    expect(row.termination).toEqual({
      auto_renews: true,
      notice_window_days: 90,
      expiry_date: "2027-06-30",
    });
  });

  it("an empty v2 envelope reads as an empty watch (honest absence)", () => {
    const empty = mkdtempSync(join(tmpdir(), "sig-export-watchv2empty-"));
    mkdirSync(join(empty, "web"), { recursive: true });
    writeFileSync(
      join(empty, "web", "watch.json"),
      JSON.stringify({ schema: "sig/watch/2", items: [], coverage: { places: [] } }),
    );
    process.env.SIG_DATA_SOURCE = "export";
    process.env.SIG_EXPORT_DIR = empty;
    expect(getWatch()).toEqual([]);
    rmSync(empty, { recursive: true, force: true });
  });
});

// --- P35.45: the canonical keyed-dossier artifacts ------------------------
//
// `web/dossiers/<slug-path>.json` per-dossier files (nested paths mirroring
// the jurisdiction chain), the `sig.dossier-index/2` index, the
// `sig.unplaced-report/1`, the `sig.jurisdiction-key-map/1` and the
// append-only `sig.jurisdiction-slug-history/1` — plus the honest fallbacks a
// pre-keyed export keeps working through.

function keyedDossierDoc(slugPath: string, jkey: string, name: string) {
  return {
    schema: "sig.dossier/2",
    kind: "inventory_overview",
    slug: slugPath,
    slug_path: slugPath,
    jurisdiction: jkey,
    jurisdiction_key: jkey,
    jurisdictionCode: "US",
    level: "state_province",
    name,
    display_name: `${name}, United States`,
    subject_label: `Surveillance infrastructure — ${name}, United States`,
    parent_jkey: "iso3166-1:US",
    parent_slug_path: "usa",
    chain: [
      { jkey: "iso3166-1:US", name: "United States", slug_path: "usa" },
      { jkey, name, slug_path: slugPath },
    ],
    rollup: { records: 3, records_placed_only_here: 1, conserved: true },
    children: [],
    sections: [],
    gaps: [],
    asOf: { as_of_world: "2026-09-22", as_of_belief: "2026-09-22", belief_pinned: true },
    rulesetVersion: "ruleset/1",
  };
}

let keyedBundle: string;
beforeAll(() => {
  keyedBundle = mkdtempSync(join(tmpdir(), "sig-export-keyed-"));
  const web = join(keyedBundle, "web");
  mkdirSync(join(web, "dossiers", "usa"), { recursive: true });
  const w = (rel: string, payload: unknown) =>
    writeFileSync(join(web, rel), JSON.stringify(payload));
  w("dossiers/usa.json", keyedDossierDoc("usa", "iso3166-1:US", "United States"));
  w("dossiers/usa/ca.json", keyedDossierDoc("usa/ca", "iso3166-2:US-CA", "California"));
  w(
    "dossiers/index.json",
    {
      schema: "sig.dossier-index/2",
      dossiers: [
        {
          slug: "usa",
          slug_path: "usa",
          jkey: "iso3166-1:US",
          jurisdiction: "iso3166-1:US",
          subject_label: "Surveillance infrastructure — United States",
          name: "United States",
          display_name: "United States",
          level: "country",
          records: 4,
          asOf: { as_of_world: "2026-09-22", as_of_belief: "2026-09-22" },
        },
        {
          slug: "usa/ca",
          slug_path: "usa/ca",
          jkey: "iso3166-2:US-CA",
          jurisdiction: "iso3166-2:US-CA",
          subject_label: "Surveillance infrastructure — California, United States",
          name: "California",
          display_name: "California, United States",
          level: "state_province",
          parent_name: "United States",
          records: 3,
          asOf: { as_of_world: "2026-09-22", as_of_belief: "2026-09-22" },
        },
      ],
      unplaced: {
        slug_path: "unplaced",
        href: "/dossier/unplaced/",
        report: "web/unplaced.json",
        records: 2,
      },
    },
  );
  w(
    "unplaced.json",
    {
      schema: "sig.unplaced-report/1",
      kind: "data_quality_report",
      name: "Not yet placed",
      records: 2,
      by_reason: { no_point: 1, name_ambiguous: 1 },
      by_source: [{ source_id: "src_a", records: 2, top_reasons: [{ reason: "no_point", records: 1 }] }],
      reason_definitions: { no_point: "no usable point geometry", name_ambiguous: "matched several" },
    },
  );
  w(
    "jurisdiction_key_map.json",
    {
      schema: "sig.jurisdiction-key-map/1",
      entries: [
        { jkey: "iso3166-1:US", slug_path: "usa", name: "United States", level: "country" },
        { jkey: "iso3166-2:US-CA", slug_path: "usa/ca", name: "California", display_name: "California, United States", level: "state_province" },
        // A registry key below the page threshold: in the key map, no dossier page (W3).
        { jkey: "us.census.geoid.county:06003", slug_path: "usa/ca/alpine-county-06003", name: "Alpine County", level: "county" },
      ],
    },
  );
  w(
    "jurisdiction_slug_history.json",
    {
      schema: "sig.jurisdiction-slug-history/1",
      rows: [
        { slug: "ca", kind: "moved", successor: "iso3166-2:US-CA", note: "now at /dossier/usa/ca/" },
        { slug: "id", kind: "split", successor: ["iso3166-2:US-ID", "iso3166-1:ID"], note: "combined" },
      ],
    },
  );
  // A compartment row stream — getJurisdictionCompartments resolves jkey AND
  // slug_path to the same compartment.
  mkdirSync(join(keyedBundle, "sig_graph"), { recursive: true });
  writeFileSync(
    join(keyedBundle, "sig_graph", "sites.jsonl"),
    JSON.stringify({
      entity_id: "s1",
      jurisdiction: { id: "ca", jkey: "iso3166-2:US-CA", slug_path: "usa/ca" },
      jurisdiction_key: "iso3166-2:US-CA",
    }) + "\n",
  );
});

describe("P35.45 web data layer — the keyed dossier artifact set", () => {
  it("getDossiers walks web/dossiers/**/*.json — nested slug paths included", () => {
    process.env.SIG_DATA_SOURCE = "export";
    process.env.SIG_EXPORT_DIR = keyedBundle;
    const slugs = getDossiers().map((d) => d.slug).sort();
    expect(slugs).toEqual(["usa", "usa/ca"]);
    const ca = getDossiers().find((d) => d.slug === "usa/ca")!;
    expect(ca.jurisdiction_key).toBe("iso3166-2:US-CA");
    expect(ca.display_name).toBe("California, United States");
  });

  it("getDossierIndex prefers the sig.dossier-index/2 rows (jkey + roll-up)", () => {
    process.env.SIG_DATA_SOURCE = "export";
    process.env.SIG_EXPORT_DIR = keyedBundle;
    const rows = getDossierIndex();
    expect(rows.length).toBe(2);
    const ca = rows.find((r) => r.slug === "usa/ca")!;
    expect(ca.jkey).toBe("iso3166-2:US-CA");
    expect(ca.records).toBe(3);
    expect(ca.display_name).toBe("California, United States");
  });

  it("a v2 index without .dossiers fails loud (never silent empty)", () => {
    const bad = mkdtempSync(join(tmpdir(), "sig-export-badindex-"));
    mkdirSync(join(bad, "web", "dossiers"), { recursive: true });
    writeFileSync(join(bad, "web", "dossiers", "index.json"), JSON.stringify({ schema: "sig.dossier-index/2" }));
    process.env.SIG_DATA_SOURCE = "export";
    process.env.SIG_EXPORT_DIR = bad;
    expect(() => getDossierIndex()).toThrow(/sig.dossier-index\/2/);
    rmSync(bad, { recursive: true, force: true });
  });

  it("getDossierArtifactRef resolves the per-dossier file (index: null)", () => {
    process.env.SIG_DATA_SOURCE = "export";
    process.env.SIG_EXPORT_DIR = keyedBundle;
    expect(getDossierArtifactRef("usa/ca")).toEqual({
      artifact: "web/dossiers/usa/ca.json",
      index: null,
    });
    expect(getDossierArtifactRef("missing")).toBeNull();
  });

  it("getUnplacedReport + getUnplacedIndexEntry read the sibling artifacts", () => {
    process.env.SIG_DATA_SOURCE = "export";
    process.env.SIG_EXPORT_DIR = keyedBundle;
    const report = getUnplacedReport()!;
    expect(report.records).toBe(2);
    expect(report.by_reason).toEqual({ no_point: 1, name_ambiguous: 1 });
    expect(getUnplacedIndexEntry()!.records).toBe(2);
    expect(getUnplacedIndexEntry()!.href).toBe("/dossier/unplaced/");
  });

  it("the unplaced artifacts are honest absences on a pre-keyed export", () => {
    process.env.SIG_DATA_SOURCE = "export";
    process.env.SIG_EXPORT_DIR = bundle; // the P27.1 bundle — no keyed artifacts
    expect(getUnplacedReport()).toBeNull();
    expect(getUnplacedIndexEntry()).toBeNull();
    expect(getJurisdictionKeyMap()).toBeNull();
    expect(getJurisdictionSlugPaths()).toBeNull();
    expect(getSlugHistory()).toEqual([]);
  });

  it("getJurisdictionKeyMap/SlugPaths resolve jkey → slug_path", () => {
    process.env.SIG_DATA_SOURCE = "export";
    process.env.SIG_EXPORT_DIR = keyedBundle;
    expect(getJurisdictionSlugPaths()!.get("iso3166-2:US-CA")).toBe("usa/ca");
    expect(getJurisdictionKeyMap()!.get("iso3166-1:US")!.name).toBe("United States");
  });

  it("getDossierPageSlugPaths keeps only the keys whose dossier page is minted (W3)", () => {
    process.env.SIG_DATA_SOURCE = "export";
    process.env.SIG_EXPORT_DIR = keyedBundle;
    const all = getJurisdictionSlugPaths()!;
    const paged = getDossierPageSlugPaths()!;
    const minted = new Set(getDossiers().map((d) => d.slug));
    expect(paged.size).toBeGreaterThan(0);
    for (const [jkey, slug] of paged) {
      expect(all.get(jkey)).toBe(slug);
      expect(minted.has(slug)).toBe(true);
    }
    const unpaged = [...all].filter(([, slug]) => !minted.has(slug));
    expect(unpaged.length).toBeGreaterThan(0); // the fixture registry has no-page keys
    for (const [jkey] of unpaged) expect(paged.has(jkey)).toBe(false);
  });

  it("getDossierPageSlugPaths is an honest absence on a pre-keyed export", () => {
    process.env.SIG_DATA_SOURCE = "export";
    process.env.SIG_EXPORT_DIR = bundle;
    expect(getDossierPageSlugPaths()).toBeNull();
  });

  it("getSlugHistory returns the append-only moved/split rows", () => {
    process.env.SIG_DATA_SOURCE = "export";
    process.env.SIG_EXPORT_DIR = keyedBundle;
    const rows = getSlugHistory();
    expect(rows.length).toBe(2);
    expect(rows.find((r) => r.slug === "id")!.successor).toEqual(["iso3166-2:US-ID", "iso3166-1:ID"]);
  });

  it("getJurisdictionCompartments ignores the declared id of a placed row", () => {
    const root = mkdtempSync(join(tmpdir(), "sig-export-declared-"));
    mkdirSync(join(root, "ccby3"), { recursive: true });
    writeFileSync(
      join(root, "ccby3", "sites.jsonl"),
      // a camera declared to Maryland and placed in Baltimore
      JSON.stringify({ entity_id: "s1", jurisdiction: "iso3166-2:US-MD", jurisdiction_key: "us.census.geoid.place:2404000" }) + "\n" +
        JSON.stringify({ entity_id: "s2", jurisdiction: "iso3166-1:BD" }) + "\n",
    );
    process.env.SIG_DATA_SOURCE = "export";
    process.env.SIG_EXPORT_DIR = root;
    const m = getJurisdictionCompartments();
    expect(m.get("us.census.geoid.place:2404000")).toBe("ccby3");
    expect(m.has("iso3166-2:US-MD")).toBe(false);
    expect(m.get("iso3166-1:BD")).toBe("ccby3"); // pre-keyed row: the declared id is the list key
  });

  it("a place links to its dossier only when that page is built", () => {
    process.env.SIG_DATA_SOURCE = "export";
    process.env.SIG_EXPORT_DIR = keyedBundle;
    expect(hasDossierPage("usa/ca")).toBe(true);
    expect(dossierPageHref("usa/ca")).toMatch(/dossier\/usa\/ca\/$/u);
    expect(dossierActions("usa/ca", "t")).toHaveLength(1);
    expect(hasDossierPage("usa/ak/adak-city-0200065")).toBe(false);
    expect(dossierPageHref("usa/ak/adak-city-0200065")).toBeUndefined();
    expect(dossierPageHref(null)).toBeUndefined();
    expect(dossierActions("usa/ak/adak-city-0200065", "t")).toEqual([]);
  });

  it("getJurisdictionCompartments keys on jkey AND slug_path", () => {
    process.env.SIG_DATA_SOURCE = "export";
    process.env.SIG_EXPORT_DIR = keyedBundle;
    const m = getJurisdictionCompartments();
    expect(m.get("iso3166-2:US-CA")).toBe("sig_graph");
    expect(m.get("usa/ca")).toBe("sig_graph");
  });

  it("the legacy monolith still reads when no web/dossiers/ dir exists", () => {
    const old = mkdtempSync(join(tmpdir(), "sig-export-v1dossiers-"));
    mkdirSync(join(old, "web"), { recursive: true });
    writeFileSync(
      join(old, "web", "dossiers.json"),
      JSON.stringify([{ slug: "old-place", jurisdiction: "OP", sections: [] }]),
    );
    writeFileSync(
      join(old, "web", "dossier_index.json"),
      JSON.stringify([{ slug: "old-place", subject_label: "Old Place", jurisdiction: "OP", asOf: {} }]),
    );
    process.env.SIG_DATA_SOURCE = "export";
    process.env.SIG_EXPORT_DIR = old;
    expect(getDossiers().map((d) => d.slug)).toContain("old-place");
    expect(getDossierIndex().map((d) => d.slug)).toContain("old-place");
    expect(getDossierArtifactRef("old-place")).toEqual({
      artifact: "web/dossiers.json",
      index: 0,
    });
    rmSync(old, { recursive: true, force: true });
  });
});

describe("D-P37.65a-5 — an absent optional artifact yields no payload (no phantom /artifact/ route)", () => {
  it("web/presentation/jurisdiction_dossiers.json reads null when the export carries no file", () => {
    // `bundle` has no web/presentation/ subtree — the real export's shape
    // (the P27.5 harness alone ships the demo dossiers file).
    process.env.SIG_DATA_SOURCE = "export";
    process.env.SIG_EXPORT_DIR = bundle;
    expect(
      getReleaseArtifactPayload("web/presentation/jurisdiction_dossiers.json"),
    ).toBeNull();
  });

  it("web/presentation/jurisdiction_dossiers.json serves its own bytes when shipped", () => {
    const withDemo = mkdtempSync(join(tmpdir(), "sig-export-demo-"));
    mkdirSync(join(withDemo, "web", "presentation"), { recursive: true });
    const demos = [{ slug: "sig-pub-017-demo", sections: [] }];
    writeFileSync(
      join(withDemo, "web", "presentation", "jurisdiction_dossiers.json"),
      JSON.stringify(demos),
    );
    process.env.SIG_DATA_SOURCE = "export";
    process.env.SIG_EXPORT_DIR = withDemo;
    expect(
      getReleaseArtifactPayload("web/presentation/jurisdiction_dossiers.json"),
    ).toEqual(demos);
    rmSync(withDemo, { recursive: true, force: true });
  });

  it("fixtures mode still serves the committed demo dossiers payload", () => {
    process.env.SIG_DATA_SOURCE = "fixtures";
    const payload = getReleaseArtifactPayload(
      "web/presentation/jurisdiction_dossiers.json",
    );
    expect(Array.isArray(payload)).toBe(true);
    expect((payload as unknown[]).length).toBeGreaterThan(0);
  });

  it("transparency/freshness.jsonl reads null when the export emits no file (same []-mask class)", () => {
    // `bundle` carries no transparency/ subtree.
    process.env.SIG_DATA_SOURCE = "export";
    process.env.SIG_EXPORT_DIR = bundle;
    expect(getReleaseArtifactPayload("transparency/freshness.jsonl")).toBeNull();
  });

  it("transparency/freshness.jsonl serves the emitted rows when shipped", () => {
    const withFresh = mkdtempSync(join(tmpdir(), "sig-export-fresh-"));
    mkdirSync(join(withFresh, "transparency"), { recursive: true });
    writeFileSync(
      join(withFresh, "transparency", "freshness.jsonl"),
      `${JSON.stringify({ source_id: "demo_source", freshness_state: "ok" })}\n`,
    );
    process.env.SIG_DATA_SOURCE = "export";
    process.env.SIG_EXPORT_DIR = withFresh;
    expect(getReleaseArtifactPayload("transparency/freshness.jsonl")).toEqual([
      { source_id: "demo_source", freshness_state: "ok" },
    ]);
    rmSync(withFresh, { recursive: true, force: true });
  });
});

describe("P27.5 build-time pagination/summarisation (capRows)", () => {
  it("passes through when under the cap and reports the honest total", () => {
    const r = capRows([1, 2, 3], 10);
    expect(r).toEqual({ rows: [1, 2, 3], total: 3, shown: 3, truncated: false });
  });
  it("truncates over the cap, preserving the total", () => {
    const r = capRows([1, 2, 3, 4, 5], 2);
    expect(r.rows).toEqual([1, 2]);
    expect(r.total).toBe(5);
    expect(r.shown).toBe(2);
    expect(r.truncated).toBe(true);
  });
});

describe("D-P37.65a-11 — the artifact-route payload cases pages link", () => {
  it("serves the fixed-path artifacts the tables + feeds name", () => {
    expect(getReleaseArtifactPayload("transparency/issues.jsonl")).not.toBeNull();
    expect(getReleaseArtifactPayload("transparency/sources.json")).not.toBeNull();
    expect(getReleaseArtifactPayload("web/downloads.json")).not.toBeNull();
  });
  it("serves web/dossiers/index.json as the sig.dossier-index/2 doc the index figures point into", () => {
    // the v1 twin stays the flat row array
    expect(Array.isArray(getReleaseArtifactPayload("web/dossier_index.json"))).toBe(true);
    const doc = getReleaseArtifactPayload("web/dossiers/index.json") as {
      schema?: string;
      dossiers?: DossierIndexRow[];
      unplaced?: unknown;
    };
    expect(Array.isArray(doc)).toBe(false);
    expect(doc.schema).toBe("sig.dossier-index/2");
    expect(doc.unplaced).toBeDefined();
    // `/dossiers/<i>/<field>` resolves exactly as the /dossier/ page's
    // figures register them: over the keyed rows, in page order
    const keyed = getDossierIndex().filter(isKeyedIndexRow);
    expect(keyed.length).toBeGreaterThan(0);
    expect(doc.dossiers).toEqual(keyed);
    const specs = indexFigureSpecs(keyed);
    expect(specs.length).toBeGreaterThan(0);
    for (const s of specs) {
      expect(s.artifact).toBe("web/dossiers/index.json");
      const leaf = s.pointer
        .split("/")
        .slice(1)
        .reduce<unknown>((o, k) => (o as Record<string, unknown> | undefined)?.[k], doc);
      expect(leaf, `${s.id} ${s.pointer}`).toBe(s.value);
    }
  });
  it("serves the assembled per-source changelog doc the figure names", () => {
    const id = getSourceChangelogIds()[0]!;
    const doc = getReleaseArtifactPayload(`transparency/sources/${id}/changelog.json`);
    expect(doc).not.toBeNull();
    expect((doc as { schema?: string }).schema).toBe("sig.source-changelog/1");
  });
});

describe("D-P37.65a-16 — the analytics artifact routes serve the release's own envelope", () => {
  it("web/analytics/provenance.json serves the export's own bytes (as_of tracks the release)", () => {
    process.env.SIG_DATA_SOURCE = "export";
    process.env.SIG_EXPORT_DIR = analyticsBundle;
    const payload = getReleaseArtifactPayload("web/analytics/provenance.json") as {
      as_of?: string;
      schema?: string;
      surfaces?: { dossiers?: Record<string, unknown> };
    };
    // The served as_of is the artifact's OWN — never the frozen fixtures
    // `AS_OF` constant (the stale `2026-08-20` marker behind V6's
    // recorded-failure mass on p-c3a5185e).
    expect(payload.schema).toBe("sig/analytics-provenance/1");
    expect(payload.as_of).toBe("2026-09-22");
    expect(payload.as_of).not.toBe(AS_OF.as_of_world);
    // The emitted dossier keys — the export's real set, not fixture slugs —
    // so `/surfaces/dossiers/<emitted-slug>/…` figure pointers resolve.
    expect(Object.keys(payload.surfaces?.dossiers ?? {})).toEqual(["test-dossier"]);
  });

  it("web/analytics/density_bins.json serves the layout's own emitted envelope", () => {
    process.env.SIG_DATA_SOURCE = "export";
    process.env.SIG_EXPORT_DIR = analyticsBundle;
    const payload = getReleaseArtifactPayload("web/analytics/density_bins.json") as {
      as_of?: string;
      bins?: unknown[];
    };
    expect(payload.as_of).toBe("2026-09-22");
    expect(payload.as_of).not.toBe(AS_OF.as_of_world);
    expect(payload.bins).toEqual(ANALYTICS_BINS);
  });

  it("fixtures mode still serves the serialised data-layer envelope", () => {
    process.env.SIG_DATA_SOURCE = "fixtures";
    const prov = getReleaseArtifactPayload("web/analytics/provenance.json") as {
      as_of?: string;
    };
    expect(prov.as_of).toBe(AS_OF.as_of_world);
    const bins = getReleaseArtifactPayload("web/analytics/density_bins.json") as {
      as_of?: string;
      bins?: unknown[];
    };
    expect(bins.as_of).toBe(AS_OF.as_of_world);
    expect((bins.bins ?? []).length).toBeGreaterThan(0);
  });
});

// D-P37.65a-29: the `/entity/` count figures cite `labels/sig_graph.jsonl`;
// the artifact route must serve it so the figures' source links resolve.
describe("D-P37.65a-29 — labels/sig_graph.jsonl is a served figure artifact", () => {
  it("fixtures mode serves the committed label fixtures", () => {
    process.env.SIG_DATA_SOURCE = "fixtures";
    const payload = getReleaseArtifactPayload("labels/sig_graph.jsonl");
    expect(payload).toEqual(getEntityLabelRows());
    expect((payload as unknown[]).length).toBeGreaterThan(0);
  });

  it("export mode serves the export's own stream rows, in order", () => {
    const dir = mkdtempSync(join(tmpdir(), "sig-export-labels-"));
    mkdirSync(join(dir, "labels"), { recursive: true });
    const rows = [
      { entity_id: "e-1", kind: "org", label: "First" },
      { entity_id: "e-2", kind: "site", label: "Second" },
    ];
    writeFileSync(
      join(dir, "labels", "sig_graph.jsonl"),
      rows.map((r) => JSON.stringify(r)).join("\n") + "\n\n",
    );
    process.env.SIG_DATA_SOURCE = "export";
    process.env.SIG_EXPORT_DIR = dir;
    expect(getReleaseArtifactPayload("labels/sig_graph.jsonl")).toEqual(rows);
    // Other label streams stay bundle downloads, never served here.
    writeFileSync(join(dir, "labels", "osm_physical.jsonl"), JSON.stringify(rows[1]) + "\n");
    expect(getReleaseArtifactPayload("labels/osm_physical.jsonl")).toBeNull();
    rmSync(dir, { recursive: true, force: true });
  });

  it("export mode reads null when the export emits no sig_graph stream", () => {
    process.env.SIG_DATA_SOURCE = "export";
    process.env.SIG_EXPORT_DIR = bundle; // carries no labels/ subtree
    expect(getReleaseArtifactPayload("labels/sig_graph.jsonl")).toBeNull();
  });
});
