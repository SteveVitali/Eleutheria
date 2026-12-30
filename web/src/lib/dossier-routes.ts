// SPDX-License-Identifier: Apache-2.0
// Copyright (C) 2026 The SIG project. Code is Apache-2.0; data and documentation
// carry per-artifact licences — see LICENSE and docs/2_canonical_design_spec.md §42.

// Which places have a dossier page. A place can publish a site list, a sources
// page or an old address without one, so anything that links to a dossier by
// slug asks here first — a missing page renders as plain text, never a dead link.
import { getDossiers, memoCorpus } from "./data";
import { dossierPath } from "./dossier";
import type { PageAction } from "./nav";
import { withBase } from "./paths";

const slugs = (): ReadonlySet<string> =>
  memoCorpus("dossierPageSlugs", () => new Set(getDossiers().map((d) => d.slug)));

/** True when this build emits `/dossier/<slug>/` as a dossier. */
export function hasDossierPage(slug: string): boolean {
  return slugs().has(slug);
}

/** The base-prefixed dossier link, or undefined when the place has no page. */
export function dossierPageHref(slug: string | null | undefined): string | undefined {
  return slug && hasDossierPage(slug) ? withBase(dossierPath(slug).replace(/^\//, "")) : undefined;
}

/** The page band's "Dossier" action — none when the place has no page. */
export function dossierActions(slug: string, testId: string): PageAction[] {
  const href = dossierPageHref(slug);
  return href ? [{ label: "Dossier", href, testId }] : [];
}
