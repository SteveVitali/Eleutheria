// SPDX-License-Identifier: Apache-2.0
// Copyright (C) 2026 The SIG project. Code is Apache-2.0; data and documentation
// carry per-artifact licences — see LICENSE and docs/2_canonical_design_spec.md §42.

// D-P37.68d-3: the dossier sites model, built once per build and data root.
// Every dossier page, every sites route and every map-embed doc derived it
// from the whole map layer + dossier set on each call — O(corpus) per route,
// quadratic over a ~40k-dossier placement-bound build. The model and the
// emitted site lists are shared read-only values.
import { getDossierIndex, getDossiers, getJurisdictionKeyMap, getMapSites, memoCorpus } from "./data";
import { buildJurisdictionLookup, buildSitesModel, emittedSiteLists } from "./sites";
import type { SiteList, SitesModel } from "./sites";

/** The build's one sites model (read-only). */
export function getSitesModel(): SitesModel {
  return memoCorpus("sitesModel", () =>
    buildSitesModel(
      getMapSites(),
      buildJurisdictionLookup(getDossiers(), getDossierIndex(), getJurisdictionKeyMap()),
    ),
  );
}

/** The build's emitted site lists (read-only). */
export function getEmittedSiteLists(): SiteList[] {
  return memoCorpus("emittedSiteLists", () => emittedSiteLists(getSitesModel()));
}

/** Slugs of the dossiers that emit a sites list. */
export function getSiteListSlugs(): ReadonlySet<string> {
  return memoCorpus("siteListSlugs", () => new Set(getEmittedSiteLists().map((l) => l.slug)));
}
