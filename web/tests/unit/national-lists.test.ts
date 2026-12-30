// SPDX-License-Identifier: Apache-2.0
// Copyright (C) 2026 The SIG project. Code is Apache-2.0; data and documentation
// carry per-artifact licences — see LICENSE and docs/2_canonical_design_spec.md §42.

// D-P37.68d-3: list pages built for a few hundred places met a national
// release's 5,600 — the downloads page was 15.7 MB, one source's place list
// 13 MB. These pin what a list folds, pages or leaves out.
import { describe, expect, it } from "vitest";
import { FOLDER_ROW_MIN, folderOf, groupRows, type DownloadFile } from "../../src/lib/downloads";
import { getDossierIndex } from "../../src/lib/data";
import { contributionLabel } from "../../src/lib/source-page";

const file = (path: string, license = "CC-BY-4.0"): DownloadFile =>
  ({ path, license, byte_size: 10, sha256: "a".repeat(64), href: "#", format: "json" }) as DownloadFile;

describe("groupRows", () => {
  it("folds a folder of many files into one row and keeps the rest", () => {
    const many = Array.from({ length: 3000 }, (_, i) => file(`web/dossiers/usa/tx/town-${i}.json`));
    const { files, folders } = groupRows([file("web/stats.json"), ...many, file("web/graph/a.json")]);
    expect(files.map((f) => f.path)).toEqual(["web/stats.json", "web/graph/a.json"]);
    expect(folders).toEqual([
      { folder: "web/dossiers", files: 3000, byte_size: 30000, licenses: ["CC-BY-4.0"] },
    ]);
  });

  it("lists every file of a folder below the threshold", () => {
    const few = Array.from({ length: FOLDER_ROW_MIN - 1 }, (_, i) => file(`web/tasks/${i}.json`));
    expect(groupRows(few)).toEqual({ files: few, folders: [] });
  });

  it("groups per-place slices under by-dossier, whatever the country", () => {
    expect(folderOf("by-dossier/usa/ok/sig_graph/LICENCE.txt")).toBe("by-dossier");
    expect(folderOf("web/dossiers/usa.json")).toBe("web/dossiers");
    expect(folderOf("web/stats.json")).toBeNull();
  });
});

describe("contributionLabel", () => {
  it("names the place from the dossier index when the row carries no key", () => {
    const place = getDossierIndex()[0];
    const label = contributionLabel({ dossier_slug: place.slug, dossier_jkey: "x:y", records: 1 });
    expect(label).toBe(place.subject_label);
  });

  it("falls back to the slug, then the key — never an empty link", () => {
    expect(contributionLabel({ dossier_slug: "zz/nowhere", records: 1 })).toBe("zz/nowhere");
    expect(contributionLabel({ dossier_jkey: "x:y", records: 1 })).toBe("x:y");
  });
});
