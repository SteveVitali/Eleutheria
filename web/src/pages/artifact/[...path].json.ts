// SPDX-License-Identifier: Apache-2.0
// Copyright (C) 2026 The SIG project. Code is Apache-2.0; data and documentation
// carry per-artifact licences — see LICENSE and docs/2_canonical_design_spec.md §42.

// P35.37 (SIG-TRANSP-013, J3 §5.4): `/artifact/<export-path>.json` — the
// downloadable form of a figure-addressable release artifact. Every <Figure>'s
// "source" link resolves here: the route serves the SAME bytes the data layer
// surfaces (the "downloadable file that recomputes it" in the J3 §5.4 headline
// row) — fixtures mode serialises the data-layer payloads; export mode would
// serve the export's own bytes. A path that is not a figure-addressable
// artifact emits no route (404), so the link set and the artifact set can
// never drift.
import type { APIRoute, GetStaticPaths } from "astro";
import { fixtureArtifactPaths } from "../../lib/figures";
import { getDossierArtifactRef, getDossiers, getDossierSourcesMap, getReleaseArtifactPayload } from "../../lib/data";
import { getSourcePageIds } from "../../lib/source-page";

// One pre-rendered route per figure-addressable artifact. The committed list
// (figure-artifacts.json) is the fixture manifest; in export mode the same
// allow-list bounds what the route serves — compartment row streams stay
// bundle-download territory, not page-served JSON. P36.48: the per-source
// `transparency/sources/<id>/executions.jsonl` feeds the table's run-cell
// figures point at — enumerated per source like the slug-bound paths.
export const getStaticPaths: GetStaticPaths = () =>
  [
    ...fixtureArtifactPaths(),
    // D-P37.65a-11: the fixed-path artifacts pages link but the committed
    // fixture list does not enumerate — the issues stream, the source-rows
    // table artifact and the downloads listing.
    "transparency/issues.jsonl",
    "transparency/sources.json",
    "web/downloads.json",
    // D-P37.65a-29: the entity-label stream the `/entity/` count figures
    // cite — it was admitted as a figure artifact (LABEL_STREAM_RE) but
    // never emitted here, so those figures' "source" links were dead.
    "labels/sig_graph.jsonl",
    ...getSourcePageIds().flatMap((id) => [
      `transparency/sources/${id}/executions.jsonl`,
      // P36.69: the page-B per-source artifacts the sub-pages' figures
      // point at — the capture stream, the versions index and the
      // entities browse list. D-P37.65a-11: the assembled changelog doc —
      // its figure "source" link resolves at the same route.
      `transparency/sources/${id}/captures.jsonl`,
      `transparency/sources/${id}/versions.json`,
      `transparency/sources/${id}/entities.json`,
      `transparency/sources/${id}/changelog.json`,
    ]),
    // P36.52: every emitted sig.dossier-sources/1 document — the pattern-
    // admitted family the explorer's figures name as data-artifact, so the
    // visible "source" link resolves in fixtures AND export mode (the real
    // manifest lists slugs the committed fixture list cannot enumerate).
    ...[...getDossierSourcesMap().keys()].map(
      (slug) => `web/dossier_sources/${slug}.json`,
    ),
    // D-P37.68d-3: the per-dossier `web/dossiers/<slug-path>.json` documents
    // placed dossiers' figures cite (getDossierArtifactRef) — only the ones
    // the export actually ships (the ref resolves to that per-dossier file).
    ...getDossiers()
      .map((d) => getDossierArtifactRef(d.slug))
      .filter((r): r is { artifact: string; index: null } => r !== null && r.index === null)
      .map((r) => r.artifact),
  ]
    .filter((p) => getReleaseArtifactPayload(p) !== null)
    .map((p) => ({
      // Route is `artifact/[...path].json` → params.path drops the suffix:
      // `web/coverage.json` → `web/coverage`. A `.jsonl` stream serves at
      // the `.json` twin path (the emitted JSON array of its rows).
      params: { path: p.replace(/\.jsonl$/, "").replace(/\.json$/, "") },
      props: { artifactPath: p },
    }));

export const GET: APIRoute = ({ props }) => {
  const { artifactPath } = props as { artifactPath: string };
  const payload = getReleaseArtifactPayload(artifactPath);
  if (payload === null) {
    return new Response("not a figure-addressable artifact", { status: 404 });
  }
  return new Response(JSON.stringify(payload, null, 2) + "\n", {
    headers: { "content-type": "application/json; charset=utf-8" },
  });
};
