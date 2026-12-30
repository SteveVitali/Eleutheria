// SPDX-License-Identifier: Apache-2.0
// Copyright (C) 2026 The SIG project. Code is Apache-2.0; data and documentation
// carry per-artifact licences — see LICENSE and docs/2_canonical_design_spec.md §42.

import { useEffect, useState } from "preact/hooks";

/** An island's place table: null while it loads, `empty` when it cannot be
 *  read (jurisdictions then show as unresolved; everything else works). */
export function usePlaces<T>(href: string, empty: T): T | null {
  const [places, setPlaces] = useState<T | null>(null);
  useEffect(() => {
    let live = true;
    fetch(href)
      .then((r) => (r.ok ? (r.json() as Promise<T>) : empty))
      .catch(() => empty)
      .then((p) => {
        if (live) setPlaces(p);
      });
    return () => {
      live = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [href]);
  return places;
}
