# GATE-ANNOUNCE — post-promote state addendum (agent-drafted, 2026-12-15)

<!-- agent-drafted: written by the D-P37.65b-1 orchestrator (claude-code/claude-opus-5-5/main) after the release was
     promoted and publicly verified. It changes nothing in `docs/build/readouts/GATE-ANNOUNCE.md` (Status PENDING,
     sha256 `d5c09976314c…` as recorded by P38.5) and decides nothing; it brings the readout's "rides the promoted
     release" lines up to measured state so the operator's sitting reads current facts. Every line cites a record. -->

The readout was drafted 2026-11-23, when **no release was promoted** ("public 0"). Since then:

- **Promoted:** `sig-2026-12-07.1` (`p-63aeeef6…`) — registry event `000056` (2026-12-11T17:20:52Z) on the operator's
  signed HG-11 go (GATE DECISIONS 2026-12-10T18:54Z, `9aa70048`); `sig-web` serves conf gen 1; `sig-api`
  `sig-api-00014-q8b` (2 GiB) serves the release routes.
- **Publicly verified:** `release verify --mode P` → event `000057` verified (2026-12-15T03:50:16Z), both public origins
  {8 pass / 0 skip / 0 fail}, no waivers. D-P37.65b-1 DONE.
- **HG-11:** the promote ran on the go; the gate's tick is the operator's and is not recorded here.

## Checklist lines whose "live" half was queued behind the promote

| # | D3 §5 line | measured 2026-12-15 | record |
|---|---|---|---|
| 3 | All 13 journeys pass both walkthroughs | **agent half executed RED on the promoted origin**: advocate 0/20 (4 skipped), journalist 0/22 (2 skipped), organizer 0/16, per-ask 8/52 — at all four {1440, 390} × {JS on, off} cells. Causes: fixture-corpus assumptions (Oklahoma City place dossier; the release has 120 country/state dossiers and no place dossiers), real-scale overages (no-JS `/map/` 478,508 B vs 100 KiB), live surface gaps. Operator walkthroughs `D-P37.68*-2` still OPEN | `p37.68{a,b,c,d}-capstone/PACKET.md` live-leg sections; D-P37.68a-1…d-1 PARTIAL; **D-P37.68d-3** |
| 4 | The §3(b) correctness criteria hold live | the release is live and integrity-verified (465,587 artifacts, 0 mismatched); the journey batteries that read the criteria on the public surface are red (line 3) | 000057; D-P37.68d-3 |
| 6 | Every page shows a pinned citation and its release id | the live API names the release on every release route (`X-SIG-Basis-Release: p-63aeeef6…`) and V4 (P-mode sample, 200 pages per origin) passed the page↔`release.json` binding; a whole-site citation read was not run | 000057 V4 evidence |
| 8 | Cost at 100× traffic within $300/mo | still unmeasured — the billing export holds no rows (`D-P34.5-2`); sig-api memory raised 512 Mi → 2 GiB on the operator's choice (+≈$10/mo estimate) | run ledger 2026-12-11 |
| 11 | §1 text, known-issues page, PROVISIONAL disclosures live | `/`, `/about/`, `/quality/` answer 200 on the promoted origin; content was not re-audited line by line | spot check 2026-12-15 |

## New since the readout (bounded findings)

- **API:** `/v1/coverage/entity:<id>` and `/v1/dossier/entity:<id>` answer 500 (D-P37.65b-4); `GET /v1/task` OOMs
  (D-P37.65b-2, pre-existing). D-P37.42-1 PARTIAL: the old-vs-new parity sample has two untraced differences
  (`coverage.complete` true→false, entity `label`→null).
- **Ops:** `release verify` V10 leaks a ~10M-file registry view per run (D-P37.65b-3).

Unchanged: lines 1, 2, 5, 7, 9, 10, 12 and §§2–5 of the readout (the MUSTs register, waivers, REVIEW-R11 — its S1
dispositioned `ed3e2f0c` — and the outreach-owed list).
