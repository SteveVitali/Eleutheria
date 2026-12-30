// SPDX-License-Identifier: Apache-2.0
// Copyright (C) 2026 The SIG project. Code is Apache-2.0; data and documentation
// carry per-artifact licences — see LICENSE and docs/2_canonical_design_spec.md §42.

/**
 * The place tables the /map/ and /explore/ islands resolve jurisdictions
 * through. Nationally they are 1–4 MB, so each is its own static file the
 * island loads, not JSON inside the page (D-P37.68d-3).
 */
import { getDossierIndex, getDossierPageSlugPaths, getJurisdictionFrames } from "./data";
import { dossierPath } from "./dossier";
import { withBase } from "./paths";
import { jkeyChain, jkeyParentMap } from "./scoped-search";

export const MAP_PLACES_PATH = "map/places.json";
export const EXPLORE_PLACES_PATH = "explore/places.json";

export interface MapPlaces {
  /** jkey → dossier href. */
  jurisdictionHrefs: Record<string, string>;
  /** jkey → {name, bbox, chain}; chains come off the canonical parent map so
   *  a place without a page still resolves. */
  jurisdictionFrames: Record<
    string,
    { name?: string; bbox?: [number, number, number, number]; chain?: string[] }
  >;
}

export function mapPlaces(): MapPlaces {
  const parents = jkeyParentMap(getDossierIndex());
  const jurisdictionFrames: MapPlaces["jurisdictionFrames"] = {};
  for (const [jkey, frame] of Object.entries(getJurisdictionFrames())) {
    jurisdictionFrames[jkey] = { ...frame, chain: jkeyChain(jkey, parents) };
  }
  const jurisdictionHrefs: Record<string, string> = {};
  for (const [jkey, slugPath] of getDossierPageSlugPaths() ?? []) {
    if (slugPath) jurisdictionHrefs[jkey] = withBase(dossierPath(slugPath).replace(/^\//, ""));
  }
  return { jurisdictionHrefs, jurisdictionFrames };
}

/** jkey → the place prefix the overview docs' place keys carry. */
export function explorePlaces(): { jkey: string; place: string; label: string }[] {
  const out = new Map<string, { jkey: string; place: string; label: string }>();
  for (const d of getDossierIndex()) {
    const slug = d.slug_path ?? d.slug;
    if (typeof d.jkey !== "string" || typeof slug !== "string") continue;
    out.set(d.jkey, {
      jkey: d.jkey,
      place: slug.replace(/\//g, "-"),
      label: d.display_name ?? d.name ?? d.jkey,
    });
  }
  return [...out.values()];
}
