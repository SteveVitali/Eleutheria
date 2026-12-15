# Capstone live-leg triage — the promoted release `sig-2026-12-07.1` (agent-drafted, 2026-12-15)

<!-- agent-drafted by the D-P37.65b-1 orchestrator (claude-code/claude-opus-5-5/main) on the operator's
     "Triage, then fix (Recommended)". Classifies every failing assertion of the 2026-12-15 live run
     (D-P37.68a-1…d-1; 102 failures = 22 distinct assertions × their cells). Decides nothing; no code changed. -->

Run: `p37.68{a,b,c,d}-capstone/live-run-20261215.json` — 8 passed · 102 failed · 6 skipped at {1440, 390} × {JS on, off}.

## Root cause 1 — the release has no placed dossiers (60 failures)

The national export behind this release (OPS-EXPORT-GCE-10, 2026-12-07, `exports build --from-spine …`) ran **without
`--boundary-pack` / `--jurisdiction-registry`**, so `run_spine_export` bound no placement engine
(`spine_export.py` ~8333) and emitted the flat `web/dossier_index.json` (58 rows: 28 US states, 4 CA, 3 AU, 3 GB, …)
instead of the keyed `web/dossiers/index.json` set (P35.45). Consequences on the live site: no county/place dossiers,
no "United States → states" grouping (every dossier lands in "Demonstration dossiers"), A–Z letter pages only where a
flat slug sorts (`s`), no Oklahoma City / Texas place targets.
The boundary pack cannot be built today: `census_gazetteer_tiger` and `natural_earth_10m` are
`ingestion_permitted = false`, awaiting the operator's **HG-03** flips (D-K4-1 / OP-26) — `boundaries build` refuses
until both are permitted.

| assertion | n | test |
|---|---|---|
| capstone-advocate:35 | 12 | A2/A3/A4 resolve the place dossier via `/dossier/a-z/o/` → 404 |
| capstone-advocate:120 | 4 | no-JS index path → "Oklahoma City" link absent |
| capstone-advocate:72, :102 | 3 | typeahead "Oklahoma City" → no place, lands on `/sources/` |
| capstone-journalist:47 | 16 | place dossier via A–Z → 404 |
| capstone-journalist:155 | 1 | typeahead → Texas dossier |
| capstone-organizer:51 | 12 | place dossier via A–Z → 404 |
| capstone-per-ask:47 | 4 | located-record dossier via A–Z → 404 |
| capstone-per-ask:415 | 4 | `/dossier/` has no `id="group-us"` |
| capstone-per-ask:546 | 4 | no A–Z dossier with a resolvable source page |

(Even with placement, the OKC fixture sources are seed fixtures the public surface excludes (P34.25); the batteries
already accept any oklahoma-city dossier, so a real OKC place dossier would satisfy them.)

## Root cause 2 — first-release effects (8)

| assertion | n | live state |
|---|---|---|
| capstone-per-ask:373 | 4 | `/search/` renders no release-search forms: they enumerate `web/releases.json` (activated releases), which was empty when this — the first — release was built |
| capstone-journalist:379 | 4 | `/changes/` shows the typed absence "No release diff is bound to this build" (baseline release, no predecessor) — the spec requires `change-range` and does not accept the typed state |

## Root cause 3 — real-scale contracts (12)

| assertion | n | live state |
|---|---|---|
| capstone-per-ask:147 | 4 | no-JS `/map/` document 478,508 B vs the 100 KiB clause |
| capstone-per-ask:326 | 4 | the `/explore/` access overview advertises no drill-down (`/explore/` is 1,730,459 B) |
| capstone-per-ask:262 | 4 | `/explore/` shows bare UUIDs (label coverage — cf. the API's entity `label` → null, D-P37.42-1) |

## Root cause 4 — corpus-dependent spec assumptions (20)

| assertion | n | live state |
|---|---|---|
| capstone-organizer:403 | 4 | the task chosen is not a records request, so its how-to-act text lacks "SIG sends nothing" (that line rides records-request tasks) |
| capstone-per-ask:943 | 4 | no records-request draft among the queue's first tasks |
| capstone-per-ask:797 | 4 | `/sources/pathways_acoustic_drone_location/` has no versions subnav (rendered only when the export carries the source's versions) |
| capstone-per-ask:851 | 4 | no published source page carries every record-contract block |
| capstone-per-ask:270 | 4 | `/entity/agency/` 404 (`/entity/org/` 200) — no `agency` entity index is built for this corpus |

## To check (2)

| assertion | n | live state |
|---|---|---|
| capstone-advocate:92, capstone-journalist:147 | 2 | at 390 px (JS) the header typeahead input is not found — the mobile header may collapse it |

## What fixes what

1. **Placement (60):** operator HG-03 flips of the two boundary sources → capture + `boundaries build` → a national
   export with `--boundary-pack/--jurisdiction-registry` → a new release cut → verify S → HG-11 readout → promote →
   verify P → re-run the batteries. Or re-anchor the journeys on the unplaced corpus (a product decision).
2. **First-release (8):** resolves on the next release; the `/changes/` assertion should also accept the baseline typed
   absence (test fix).
3. **Real-scale (12):** engineering — map no-JS document size (or an ADR-155 `measured_gaps` entry), explore
   drill-down + labels.
4. **Corpus assumptions (20):** test re-anchoring (choose a records-request task; accept absent versions; skip absent
   entity types with the typed state) — no product change.
5. **To check (2):** reproduce at 390 px; fix the UI or the test.
