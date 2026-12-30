// SPDX-License-Identifier: Apache-2.0
// Copyright (C) 2026 The SIG project. Code is Apache-2.0; data and documentation
// carry per-artifact licences — see LICENSE and docs/2_canonical_design_spec.md §42.

// The /explore/ island's place table (lib/island-places.ts).
import type { APIRoute } from "astro";
import { explorePlaces } from "../../lib/island-places";

export const GET: APIRoute = () =>
  new Response(JSON.stringify(explorePlaces()), {
    headers: { "content-type": "application/json; charset=utf-8" },
  });
