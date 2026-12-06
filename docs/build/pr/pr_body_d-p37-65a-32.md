# D-P37.65a-32 — re-key the eight handle-bearing source ids P34.18 missed (ADR-259)

Satisfies: D-P37.65a-32 (engineering half) · SIG-PUB-002 · SIG-STORE-011 · ADR-178 (amended) · ADR-256 (trigger answered)
· RULING E-1 (guard scope extended)

## Why

The eighth re-cut `p-3ea09fc9…` (`sig-2026-12-04.2`) failed release verify **V12**, which is never waivable, on 462
publish-set files. Every hit is a `-`-segment hit:
- 8 of the 614 registry source ids each carry a withheld account handle (a `redaction_aliases` digest) as one
  `_`-component;
- the site's kebab slugs split it out;
- P34.18 re-keyed 32 ids from a curated list, and these 8 were not on it.

The operator ruled on 2026-12-06T17:50Z ("Re-key all 8") that they are re-keyed as the 32 were.

## What

- **Ids.** The 8 ids become `camreg_und_030` … `camreg_und_037`, and their targets `camreg_und_03N_<descriptor>`.
- **Alias table.** `policy/data/source_aliases.json` gains 8 `source_aliases` and 8 `target_aliases` rows. No existing
  row changes; `released_redactions` is kept and `restricted_map_digest` moves.
- **Re-key tool** (`connectors/personal_id_rekey.py`), as ADR-259 decision 2 sets out:
  - it numbers new ids after the prior map;
  - it scrubs and suppresses a name token only if it contains an already-withheld handle. The old substring rule would
    have suppressed 3 generic words site-wide, two of them present in 222 and 486 other registry rows;
  - it drops a handle component found later in a target descriptor. Its own post-apply verification caught one such
    case;
  - it carries over fields it does not derive (`released_redactions`).
- **Tracked records.** Re-keyed in place under ADR-178 decision 8: 48 files rewritten and 18 paths moved. The tool's
  verification reports **0 functional leftovers**, and no tracked file or path carries any of the 40 retired ids.
- **Reappearance guard.** `record_policy/redaction_guard.json` grows from 32 to 40 full-id digests; `--selfcheck`
  matches the 40-entry gitignored list.
- **Docs.**
  - ADR-259, with its trigger row; ADR-256's trigger is marked `fired-answered(ADR-259)`.
  - The Appendix F row and the rebuilt spec; BL-087 sources, with `BACKLOG.md` re-rendered; the ADR index.
  - A dated addendum to `docs/governance/identifier-rekey-note.md`, and a CHANGELOG entry.
- **`sources.toml`.** The key rename is a **separate, operator-signed commit**. Each renamed group keeps
  `ingestion_permitted = true`, which G4c reads as a flip (AGENTS.md Gotcha 9).

The restricted map now holds 40 relations (digest `sha256:da6622ae…`). It is not committed: it lives in the
gitignored restricted location plus an operator-held copy, both mode 0600. Its hosted insert joins the OPEN
D-P34.18-1 leg.

## What this does not do

- **No production mutation.** The spine keeps its recorded ids. Publication needs a fresh national export after the AR-3
  window (2026-12-13T12:00Z), under its own signed decision, and then a ninth re-cut.
- **Residual bare tokens are reported, not scrubbed.** 58 token-bounded occurrences of the 8 handle components remain,
  across 35 tracked files. Export-time `redaction_aliases` already withholds them in projected text. One component
  accounts for 27 of them, including in a 511 connector module; whether it is an agency token is left to an operator
  ruling (ADR-259, Consequences).
- **Two corrections records lose their digest pins.** `p34_21a_corrections.json` and `….minus3.json` no longer match the
  digests their run ledgers pin. The applied bytes remain in history at `d13391f5`.

## Verification

- `make check` (local, with the 40-entry gitignored handle list present, so the handle-hygiene tests ran): lint,
  format and typecheck pass. pytest: 12,632 passed, 13 failed, 714 errors. Of these:
  - 3 were this branch's and are fixed: the ADR-178 `Amended by ADR-259` status line, and the description batches
    regenerated after the id rename (248 rows across 11 files; 0 rows were operator-`confirmed`, so no status was lost).
  - The rest are the local host's Docker, not this change. Every `tests/db` error is `all predefined address pools have
    been fully subnetted` at network create. The `tests/e2e` failures are `compose up` network errors and one missing
    `postgis` image. `test_gcp_project_id_is_env_resolved_not_committed` fails because `SIG_GCP_PROJECT` is unset
    locally. CI's `python`/`composed` jobs run all of these with a working daemon.
- `tests/unit/test_p34_18_aliases.py`: 23 passed. This includes `test_rekey_is_idempotent_and_clean` and
  `test_no_handle_in_any_tracked_file`, both over the 40-entry list.
- `tests/unit/test_adr259_rekey_followup.py`: 7 passed. It covers continued numbering, known-handle-only name tokens, the
  target-descriptor drop, carry-over, and the append-only table.
- `redaction_guard.py --selfcheck`: pass. 9,229 tracked files scanned, 0 handle hits; 40 of 40 digests match.
- `adr_triggers.py check`: 256 rows OK.

🤖 Generated with [Claude Code](https://claude.com/claude-code)
