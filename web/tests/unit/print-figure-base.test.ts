// SPDX-License-Identifier: Apache-2.0
// Copyright (C) 2026 The SIG project. Code is Apache-2.0; data and documentation
// carry per-artifact licences — see LICENSE and docs/2_canonical_design_spec.md §42.

/**
 * D-P37.68d-3 (SIG-REL-008): every seam that inlines a produced figure SVG —
 * whose `<a href="/…">` links the export bakes in canonical root form — must
 * rebase those links through `withBaseSvgHrefs`, or a `/s/<pub>/` snapshot
 * links out of itself. The tenth candidate's sites step refused 2,624 such
 * links on dossier print pages (2026-12-26T18:03Z): the print seam inlined
 * the drawn map raw while the interactive seams rebased it.
 */

import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { afterEach, describe, expect, it, vi } from "vitest";

const src = (p: string) =>
  readFileSync(fileURLToPath(new URL(`../../src/${p}`, import.meta.url)), "utf-8");

describe("produced figure SVG seams rebase their links (SIG-REL-008)", () => {
  it("PrintFigure routes its inlined SVG through withBaseSvgHrefs", () => {
    const text = src("components/print/PrintFigure.astro");
    expect(text).toMatch(/withBaseSvgHrefs\(\s*assertInlineSvgSafe\(\s*Astro\.props\.svg/);
    expect(text).toMatch(/<Fragment set:html=\{svg\} \/>/);
  });

  it.each([
    ["components/dossier/DossierMapFigure.astro", "map.svg"],
    ["components/dossier/NetworkFigureSlot.astro", "drawn.svg"],
    ["components/dossier/NetworkFigureSlot.astro", "drawn.svg_narrow"],
  ])("%s inlines %s through withBaseSvgHrefs", (file, expr) => {
    const text = src(file);
    expect(text).toContain(`set:html={withBaseSvgHrefs(${expr})}`);
  });
});

describe("withBaseSvgHrefs under a snapshot base", () => {
  afterEach(() => {
    vi.unstubAllEnvs();
    vi.resetModules();
  });

  it("joins the /s/<pub>/ prefix onto every root-absolute href, targets unchanged", async () => {
    vi.stubEnv("BASE_URL", "/s/p-abc123/");
    vi.resetModules();
    const { withBaseSvgHrefs } = await import("../../src/lib/dossier-visuals");
    const svg =
      '<svg><a href="/dossier/bel/wht/"><path d="M0 0"/></a>' +
      '<a href="/dossier/bel/bru/"><path d="M1 1"/></a><use href="#fig-hatch"/></svg>';
    const out = withBaseSvgHrefs(svg);
    expect(out).toContain('href="/s/p-abc123/dossier/bel/wht/"');
    expect(out).toContain('href="/s/p-abc123/dossier/bel/bru/"');
    expect(out).toContain('href="#fig-hatch"');
    expect(out).not.toMatch(/href="\/dossier\//);
  });
});
