# ADR-256 — Released redactions (append-only) and retired-identifier hygiene at every export seam

- Date: 2026-12-03
- Status: accepted (engineering + records; no production mutation is made by this change — the fresh national export and
  the re-cut it enables run later, under the operator-signed GATE DECISIONS row they name)
- Ticket: none — the D-P37.65a-1 live-5 leg, obligation D-P37.65a-26 (`docs/tickets/DEFERRALS.md`)
- Base: `main`
- Authority: the operator, 2026-12-03, AskUserQuestion in the D-P37.65a-1 orchestration session — selections
  "Blocker: fix + 7th cut (Recommended)", "Not a handle: keep public (Recommended)", "Code fix + fresh GCE export
  (Recommended)", "Fix every seam, aim pre-12-06 (Recommended)" and "Release 'metric' (Recommended), Release the PG County
  host (Recommended)", recorded verbatim in `docs/build/runs/P37.65a-live-5.md` (branch `r11/P37.65a-live-5`)
- Relates: ADR-178 (append-only identifier aliases; keyed digests; TS-04), SIG-PUB-002, SIG-STORE-011, release verify
  V12 (never waivable)

## Context

ADR-178 keys every retired identifier by digest. `resolve_public_text` projects them at the export and API seams: a
retired source/target token resolves to its neutral id, a retired phrase to its neutral wording, and an owner or account
handle on the `redaction_aliases` list to `[account withheld]`. The export applied the projection to spine rows only. The
committed source registry (`connectors/src/connectors/data/sources.toml`) carries handles in its prose (source names,
rights attribution, ground-truth URLs), and four exports readers turned that prose into published artifacts unprojected.
sig-api projects every JSON body at the response boundary, so the API and the release's own bytes disagreed. The D-P37.65a-1
#6 candidate's V7 preview found it: 15 of 731 API slice documents differed only by withheld text, and the same text sat in
plain form across the static v/ and s/ trees. No verify check looked for retired identifiers.

A scan of the candidate's inputs for every alias-table digest then found 47 distinct retired entries. Besides the registry
prose, 33 retired **source ids** (re-keyed under P34.18; most derived from personal names or account handles) reached the
export through the per-source aggregates that shaping builds straight from spine rows (`source_stats`, `source_runs`,
`source_completions`, `freshness_observations`, `freshness_predicates`). Claims were resolved, but these aggregates were not,
so the old ids surfaced in `freshness.*` and in every listing derived from it (`dictionary.json`, `datapackage.json`,
`provenance.*`).

Three redaction digests are not account handles: two open-data portal host names (a state's and a county's) recorded as
`camera_operator` values, and a common English word that is also a requirement-id segment (`SIG-METRIC-*`). Withholding them
rewrote licence attribution and ground-truth URLs into `https://[account withheld]/…` and the word everywhere the API answered.
The operator ruled none of the three is a handle.

## Decision

1. **Registry prose is projected at load.** `policy.source_aliases.public_registry_rows` applies `resolve_public_text` to
   every string value of every registry row; row keys (the recorded source ids) are untouched. Every exports reader whose
   rows reach a published artifact loads through it: `transparency.load_source_registry` (transparency sources, the
   statements' attribution), `map_dict.load_source_registry_sources`, and the release's search-index source names.
   Readers that take only scheme or volatility fields, and the boundary-pack rights gate, are unchanged.
2. **Per-source aggregates resolve and merge.** `build_shaped_dataset` resolves each aggregate row's source id the way
   claims resolve, and merges rows that land on the same public id: claim counts add, instants take the latest, the run
   status follows the latest run. The spine is untouched (SIG-STORE-011).
3. **Released redactions are append-only.** A new `released_redactions` list in `source_aliases.json` records a digest
   with the ADR that released it. The loader stops applying that digest's redaction. The `redaction_aliases` entry itself
   stays, so the table still records that the value was once withheld. `suppressed_value_digests` is a separate list and
   a release does not touch it: claims whose `camera_operator` value carries that digest stay non-publishable until a
   separate decision. A release must name an ADR and a digest the table held, or the table refuses to load.
4. **This ADR releases three digests**, per the operator rulings: the state open-data portal host (`sha256:91dd58cb…`),
   the county open-data portal host and the common word.
5. **V12 gains a retired-identifier leg.** `RetiredTextScanner` flags exactly the text `resolve_text` would rewrite
   (tokens, owner redactions, `-` segments, phrases). It decides each distinct token and n-gram once, cached, so a
   national publish set scans in minutes rather than hours. `.gz` members are scanned decompressed and `.sqlite` files by
   their text values. Other binary containers (parquet, pmtiles, images, fonts) are counted in the evidence, not decoded:
   the export writes them from the same projected rows as their scanned text siblings, and decoding them as text splits
   strings into fragments that falsely match short tokens (measured on the GCE-8 export). Evidence names files and counts,
   never the token. V12 stays never-waivable.

## Consequences

- The next national export carries no retired identifier in registry prose. Releases built from older exports fail V12
  until re-exported, as intended.
- Any other redaction digest that is not really a handle now fails V12 wherever its word appears. Each such case needs
  an operator ruling and a `released_redactions` entry under an ADR. The API's response projection shares the table, so
  a release corrects the API too.
- The committed `sources.toml` keeps its recorded text. Its copy in public repo history is outside this ADR.

## Alternatives considered

- **Project at release build over the unchanged export:** rejected — r/ bytes would diverge from the export's pinned
  digests.
- **Reword `sources.toml`:** rejected by the operator's choice; the registry stays the record of what sources call
  themselves, and the projection belongs at the public seam (ADR-178).
- **Delete the digest from `redaction_aliases`:** rejected — the table is append-only (ADR-178).

## Revisit trigger

Revisit when a released digest needs to be withheld again, when a binary container is published without a scanned text
sibling, when the restricted map is re-keyed, when a second publish-set
seam (other than exports and sig-api) renders registry prose, or when V12's retired-identifier leg exceeds 60 minutes on a
national publish set.
