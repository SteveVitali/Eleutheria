# ADR-259 — Follow-up re-key of the eight handle-bearing source ids P34.18 missed

- Date: 2026-12-06
- Status: accepted (engineering + records; no production mutation is made by this change — the fresh national export
  and the ninth re-cut that publish it run later, after the AR-3 window closes 2026-12-13T12:00Z, under their own
  operator-signed GATE DECISIONS rows)
- Ticket: none — the D-P37.65a-1 live-5 leg, obligation D-P37.65a-32 (`docs/tickets/DEFERRALS.md`, branch
  `r11/P37.65a-live-5`)
- Base: `main` @ `d13391f5`
- Authority: the operator, 2026-12-06T17:50:44Z, AskUserQuestion in the D-P37.65a-1 orchestration session — selection
  "Re-key all 8 (Recommended)", recorded as the GATE DECISIONS `decision` row of 2026-12-06T17:50Z (D-P37.65a-1), which
  names the eight neutral ids
- Amends: ADR-178 (the re-key tool's derivation rules; the alias table and restricted map grow append-only)
- Relates: ADR-256 (released redactions; its revisit trigger "when the restricted map is re-keyed" fires and is answered
  here), RULING E-1 (the reappearance guard), SIG-PUB-002, SIG-STORE-011, release verify V12 (never waivable)

## Context

The eighth re-cut candidate `p-3ea09fc9…` (`sig-2026-12-04.2`) failed V12, the never-waivable retired-identifier
check, on 462 site files. The cause: 8 of the 614 registry source ids each carry, as one `_`-component, a token
whose digest is on the `redaction_aliases` list — a retired owner/account handle. P34.18 (ADR-178) re-keyed 32 ids
from a hand-curated list; these 8 were not on it. Their handles are withheld as `[account withheld]` in every
projected text field, but the ids themselves are public: the web build derives kebab slugs from them, and the scanner
reads the `-`-split slug components (ADR-256) and finds the handle.

None of the 8 components is a dictionary word, 5 also appear in their own source's name, and all 8 sources are
ingestion-permitted. The operator ruled that they are handles and that they be re-keyed as the 32 were.

## Decision

1. **Eight neutral ids, numbered after the prior map.** The 8 ids become `camreg_und_030` … `camreg_und_037` (none is
   a NY-resolved layer). Their targets become `camreg_und_03N_<descriptor>`. The alias table grows by 8 `source_aliases`
   and 8 `target_aliases` rows; no existing row is changed or removed (`tests/unit/test_adr259_rekey_followup.py`
   pins this). The neutral ids carry no information about the old ids beyond the family `und`.
2. **Re-key tool changes (`connectors.personal_id_rekey`).**
   - *Continued numbering.* `build_plan` takes the prior restricted map's `sources` relation. An id it already maps
     keeps its assignment, and a new id is numbered after the family's highest prior number, so a later re-key can
     never reuse a published neutral id. Without a prior map the numbering is unchanged.
   - *Known-handle name tokens.* When a row's handle component is already on the committed `redaction_aliases` list,
     only a `name`-paren token **containing** it is scrubbed and suppressed. P34.18's substring rule (`bare in id`)
     would otherwise have caught 3 short generic words that the ids merely contain — two of them occur in 222 and 486
     other registry rows — and adding them to the redaction list would have withheld them across the whole site and
     failed V12 everywhere. A first-time re-key, with no known component, keeps the original rule unchanged.
   - *Handle components in target descriptors.* A target id that does not lead with the source's handle run can still
     carry the handle as a later component (one of the 8 does). Every such component is dropped from the descriptor
     (empty → `cameras`). The tool's own post-apply verification caught the case on the first apply.
   - *Carry-over.* `emit` copies alias-table fields it does not derive (ADR-256's `released_redactions`) verbatim from
     the committed table, so a re-key never drops another ADR's records.
3. **Restricted map.** The plaintext old→new map grows append-only to 40 sources and 40 targets (the 32 prior relations
   are byte-identical). Its digest moves from `sha256:baa8b12f…` to `sha256:da6622ae…` (recorded in the alias table). It is
   written only to the gitignored restricted location (mode 0600) and an operator-held 0600 copy, never committed. Its
   hosted insert into `sig-restricted` joins the still-OPEN D-P34.18-1 L2 leg, which now covers 40 sources. The
   `sig-ops renamed-routes` N-5 barrier conf is generated from this map at deploy time, so the 8 old `/sources/<id>/`
   routes join the barrier with no committed list.
4. **Tracked records re-keyed in place (ADR-178 decision 8).** The tool's tree sweep rewrote 48 tracked files and moved
   18 paths (8 rights-annex files, the `live_runs/p2616/` directories and one test fixture directory). Afterwards
   no tracked file or path carries any of the 40 retired ids, and its verification reports 0 functional leftovers. Two
   rewritten records — `docs/build/reports/rights/p34_21a_corrections.json` and `….minus3.json` — have historical
   sha256 pins in their run ledgers, in `e212_attribution_corrections.json` and in the DONE row D-P34.21a-1. Those pins
   name the bytes the hosted backfill applied, and those bytes remain in git history at `d13391f5`. The re-keyed rows
   take the same shape as the 29 prior re-keyed rows in those files.
5. **Reappearance guard.** `record_policy/redaction_guard.json` grows from 32 to 40 full-id digests, extending RULING
   E-1's fail-closed tip guard to these ids. `--selfcheck` against the 40-entry gitignored list matches.
6. **The signed rename.** Each renamed `[sources.<id>]` group keeps `ingestion_permitted = true`. G4c reads a renamed
   permitted group as a false→true flip, so the `sources.toml` change is a separate commit that the operator makes and
   signs. The agent stages it alone.
7. **Publication is a later, separate act.** Nothing public changes until a fresh national export resolves the spine's
   recorded ids through the new table and a ninth re-cut is built and verified. The export reads `sig-pg`, so it runs
   after the AR-3 window closes (2026-12-13T12:00Z), under its own signed decision. The eighth candidate is not reused.

## Consequences

- V12's slug leg clears on a candidate built from a re-export with this table. The 462 flagged files are all slug-derived.
- The recorded spine is untouched: claims keep their recorded `source_id` (SIG-STORE-011), and resolution is the
  export- and read-time projection, as for the 32.
- **Residual bare tokens (counts only).** After the sweep, 58 token-bounded occurrences of the 8 handle components
  remain across 35 tracked files. They are outside ADR-178's full-id criterion: prose, CSV records, a connector module
  and its tests. Export-time `redaction_aliases` already withhold them in every projected text field, which is why V12's
  only finding was the slug. One component accounts for 27 of the 58, including code in a 511 connector. That pattern
  suggests it may be an agency token rather than a personal handle. The operator delegated the call to the
  orchestrator (2026-12-06), whose judgement is to **keep it withheld**. A structural, counts-only reading of the 27
  sites is inconclusive. The token is a 6-letter non-dictionary word, lower-case 23 times and title-case 4 times, near an
  agency word 12 times and an account word 2 times, and never a domain label. Withholding a public word costs some
  readability, while releasing a real handle cannot be undone. Release under ADR-256's `released_redactions` therefore
  needs positive evidence that the token is not a handle, and it stays an operator ruling under a new ADR.
- ADR-256's revisit trigger "when the restricted map is re-keyed" fires. It is answered here: the released digests are
  carried over unchanged, and none of the 8 handle digests is released.

## Alternatives considered

- **Release the 8 digests (ADR-256 `released_redactions`).** This needs a per-digest ruling that the token is not a
  handle. The operator ruled the opposite. It would also leave the API and static text showing `[account withheld]`
  against public slugs that spell the handle.
- **Neutral slugs in the web build only.** Ids would differ between the API, the export bundles and the site, and the
  handle would still be public in every id-bearing JSON. Rejected: ADR-178 re-keys the id itself.
- **Keep the substring name-token rule.** It would have suppressed 3 generic words across the whole site (see 2).
  Rejected.

## Revisit trigger

Revisit when another registry id is found to carry a `redaction_aliases` component, when the residual bare-token count
grows above the 58 recorded here, when an operator ruling releases any of the 8 handle digests, or when the D-P34.18-1
hosted leg inserts the restricted map.
