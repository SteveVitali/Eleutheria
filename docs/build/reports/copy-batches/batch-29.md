# Copy batch 29 — agent-drafted public sentences awaiting operator verbatim confirmation

<!-- Created by D-P37.68d-3 (W6, the operator's "Tree + paginate" decision,
     2026-12-23): /dossier/ now renders countries and first-level
     subdivisions only, and the sort / A–Z letter / facet listings paginate
     at 100 rows (page 1 at the listing URL, `…/page/<n>/` for the rest).
     Two /dossier/ sentences stopped being true and are re-drafted here:
     DI-08 supersedes batch-01's DI-07 (the index no longer lists counties
     and places itself), and DI-09 replaces the United States group note
     "States and territories under the United States — counties and places
     nest under their state." (never a batch row; it was untracked copy).
     The pagers reuse SourcePager's existing words; no other new sentence
     ships. Append-only, same convention as batch-01. -->

## Convention

Identical to `batch-01.md`: one row per drafted public sentence — **page**,
exact **text** as it renders, **sha256** (UTF-8, no trailing newline),
**status** (`pending` · `confirmed`). An agent never confirms — the
confirmation is the operator's words, recorded verbatim (OM-07/08).

## Rows

| id | page | text | sha256 | status |
|---|---|---|---|---|
| DI-08 | /dossier/ | This index lists every jurisdiction SIG has researched to a publishable standard — countries and states or provinces here, counties and places on their state's dossier and in the A–Z directory. | 64edf0b653a8c09f68cc0b547a1e655f4812905773040c0c8db34713ee9e5167 | confirmed |
| DI-09 | /dossier/ | States and territories under the United States — a state's counties and places are listed on its dossier page. | 6e2715294c0d5168bd48cdba2d715e35068e83334667a460b6af723c97e1f038 | confirmed |

## Confirmation log

<!-- The operator's verbatim confirmation lands here at the copy-batch sitting:
     one line per sitting naming the rows confirmed, the operator's words
     verbatim, and a `date -u` stamp. Nothing is written until that sitting. -->

| id | status | recorded at | note |
|---|---|---|---|
| DI-08 | confirmed | 2026-12-24T00:31:00Z | Operator's AskUserQuestion selection "Confirm both verbatim (Recommended)" to the question quoting this sentence exactly (D-P37.68d-3, tenth release candidate, W6 "Tree + paginate"). Status cell flipped pending → confirmed; text and sha256 unchanged. Recorded verbatim; not an agent self-confirmation and not a signed record. |
| DI-09 | confirmed | 2026-12-24T00:31:00Z | Same selection, same question (quoted this sentence exactly). Status cell flipped pending → confirmed; text and sha256 unchanged. Recorded verbatim; not an agent self-confirmation and not a signed record. |
