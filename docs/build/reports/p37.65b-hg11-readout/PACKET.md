<!-- SPDX-License-Identifier: CC-BY-4.0 -->
<!-- Copyright (C) 2026 The SIG project. Documentation is CC-BY-4.0; see LICENSE and §42. -->

# P37.65b — the HG-11 final Class S readout + promotion packet (`prepared_not_executed`)

`sig.hg11-readout/1` — see `packet.json` for the machine row.

Ticket `494_P37.65b__final-readout-and-promotion.md` /
**R11-K13-TX-16 b-half** — the journalist/researcher/skeptic journey
re-runs + the final HG-11 Class S readout + the promote leg. The promote
is **the operator's act at the readout** — this packet stages the evidence
and the verb; it never promotes, never signs, never ticks HG-11.

**Status: `prepared_not_executed`** — nothing was promoted, signed, rolled
or cut. The promote leg is QUEUED for the OM-19 re-run below.

## Authority — the plan cells, verbatim

- **Gate status (contract cell, verbatim):**
  `IN-TICKET PAUSE: HG-11 final Class S readout (covers MAP-07, ACC-EXPLORE, TX-12 exposure, Wave C/D sources, CONF-12)`
- **OM-20 status:** `never pre-authorised` — the promote leg runs only on
  the operator's verbatim go at the readout; it is never pre-authorised.
- **Live window (contract cell, verbatim — the leg stays queued, never
  executed here):**
  `final release cut never inside AR-3 windows (12-06 -> 12-13T12:00Z)`
- **Live leg (contract cell, verbatim — queued, never run here):**
  `1: promote after HG-11` (0.5 leg run).
- **Production mutation (OM-14, none executed this run):** the promote leg
  itself — metadata-only (`registry/conf/<gen+1>` + the api→web digest
  rolls; zero release bytes copied). Restore point: the prior release
  stays published; `sig-ops release rollback` re-points `latest`.

## The readout — what the operator is asked to decide

Sign (or decline) the final Class S readout for the transparency
republish: the release whose acceptance evidence is folded in below. The
decision the readout asks is whether the candidate — once P37.65a's
deferred `release-cut` + `live-crawl` legs stage and verify it — may be
promoted `class_s` (the `1: promote after HG-11` leg). The signable
`sig.release-readout/1` pair is drafted at the sitting by
`sig-ops release classify --apply` under `registry/readouts/<pub>.{json,md}`
— agent-drafted, signature slot empty by construction. This packet is the
evidence set the decision reads; it is not the document signed.

## The coverage the readout folds in (the plan cell's five areas)

| area | evidence | layer reached |
|---|---|---|
| **MAP-07** (P37.63 map acceptance) | `docs/build/reports/p37.63-map-acceptance/PACKET.md` — J1–J10 10/10 fixtures + 10/10 at real size (232,500-site national build); tile verify PASS; budgets 523/523; LHCI `/map/` green | fixture-verified; the candidate/live legs (`live-journeys`, `live-lhci`, `live-tiles`, `cost-7d`) ride `D-P37.63-1` — `prepared_not_executed` |
| **ACC-EXPLORE** (P37.64 entity/graph/dossier-figure acceptance) | `docs/build/reports/p37.64-explore-acceptance/PACKET.md` — 15/15 dist sweep over 515 emitted routes (D20 + DV01…DV12 incl. the records-side parity chain + print composition) + 15/15 journey battery (K2 J-1…J-6, K6 VJ-1…VJ-6, K13 §8 capstone legs, axe in interaction states) | fixture-verified; `live-verify` rides `D-P37.64-1` — `prepared_not_executed` |
| **TX-12 exposure** (P37.36 raw archive) | `docs/build/reports/p37.36-raw-archive/PACKET.md` — the raw-ok lane (`D-J3-1 [B-19] = yes` verbatim): `raw-archive build` over the hosted evidence store after the Part VIII byte screen, P8-5/6/8 as new-capture reserialisations, push by content-hash key, the withdrawal rehearsal receipt | the archive-write legs are `prepared_not_executed` (never pre-authorised — verbatim go + hosted env absent); the exposure this readout covers is recorded as riding HG-11 — nothing links the raw bytes publicly before it |
| **Wave C/D sources** | Wave C: `docs/build/reports/p37.2-wave-c/WAVE_C_PACKET.md` (`prepared_not_executed` — L1–L5 queued inside `2026-11-16→20`, verbatim ING-GO-C recorded at GATE-G5) · Wave D: `docs/build/reports/WAVE_D_RUNBOOK.md` + `WAVE_D_FLIP_LIST.md` (146 flag rows, all `ingestion_permitted=false`; legs gated `2026-11-23→12-04` / `2026-12-14→12-18` under verbatim ING-GO-D + OP-26 flips) | both waves' hosted legs are queued `prepared_not_executed` — the readout records the wave posture; it neither flips a source nor claims a wave ran |
| **CONF-12** (P37.45 public `/quality/` page) | `web/quality.json` (`sig.quality-page/1`) + `web/src/pages/quality/index.astro` — every registered check rendered with its state (failing + ratchet shown), "no human check performed" verbatim, the basis table's independent-review row `none`; coverage `SIG-CONF-011 → MET-ENGINEERED(D-R10-PUBLISH-1)` | engineered + fixture-verified (`quality.spec.ts` re-ran green in this row's journey set); the served-layer half rides the publish path |
| **TX-16** (P37.65a transparency acceptance) | `docs/build/reports/p37.65a-transparency-acceptance/PACKET.md` + `scrub-audit.json` (`sig.scrub-audit/1`) — the publish-set scrub audit over 273 published-transparency files, **0 secret-shaped hits**; J1/J4 deterministic legs 4/4; budgets 523/523 | fixture-verified; `release-cut` + `live-crawl` ride `D-P37.65a-1` — `prepared_not_executed` (the hosted registry 404s under `D-P35.53-1`, OPEN, owner: the operator OP-24) |

## This row's own evidence — the journey re-runs

`WALKTHROUGHS.md` beside this packet: the journalist / researcher /
skeptic re-runs — **599/599 agent-verified legs green** on 2026-11-18 over
the emitted fixture build (528 pages / 530 classified routes), never user
research. J1, J2, J-2, VJ-3, VJ-5, J5 (journalist); J4's deterministic
half, J-5 (researcher); J3, `/quality/`, methodology, corrections log,
dispute path, open questions (skeptic). J4's durable-pin half rides
`D-P37.65a-1`'s live crawl — recorded, never claimed.

## The queued leg — promote after HG-11 (0.5 run)

Runs only after **both** hold: (a) the operator's verbatim go at this
readout — recorded as a `sig.promotion-approval/1`
`kind=signed_readout` record under `registry/approvals/` naming the
candidate `p-<sha256>` (`class_s`, `signature` + `basis` present — the
verb checks the record, it never creates one); and (b) a staged
candidate exists — `D-P37.65a-1`'s `release-cut` + `live-crawl` legs must
land first (blocked on `D-P35.53-1`, the release-infra apply leg, owner:
the operator OP-24). Sequence the leg-runner executes:

```
# 0. resolve the candidate — the staged pub id (journal / staged/ tree)
PUB=<p-<sha256>>

# 1. the promote (metadata-only; --apply performs the writes)
sig-ops release promote --registry "$SIG_RELEASE_REGISTRY" \
  --publication "$PUB" --approval <readout-name> --class class_s \
  --api-image <repo>/sig-api@sha256:<64> --web-image <repo>/sig-web@sha256:<64> \
  --project <gcp-project> --region <gcp-region> --min-instances 1 \
  --apply --execute-rolls

# 2. the post-promote P-mode verify on every public origin
sig-ops release verify --registry "$SIG_RELEASE_REGISTRY" \
  --work-dir <tree> --publication "$PUB" --mode P \
  --origin <each public origin> --api-origin <api origin> --apply
```

`promote` checks the approval → writes `registry/conf/<gen+1>` (latest
pointer, `promoted.map += pub`, carried barrier files) → rolls `sig-api`
then `sig-web` by digest (`min-instances=1` through the flip) → post-
promote checks → journals `promoted`. An absent/refused approval fails
closed; a red P-mode check stays recorded — the restore point is the prior
release. The promote unlocks the downstream verify legs: `D-P37.63-1`
(map live legs + cost-7d), `D-P37.64-1` (explore live-verify), and the
P37.66 coverage-outcome closeout.

## Environment the leg needs (absent here — never fabricated)

- `SIG_RELEASE_REGISTRY` (the private release bucket) + ADC /
  `SIG_GCP_PROJECT` — none present in this run shell;
  `gs://eleutheria-sig-release` 404s under `D-P35.53-1` (OPEN, owner: the
  operator OP-24 — recorded verbatim, never papered over).
- The staged candidate `p-<sha256>` — `D-P37.65a-1`'s cut/build/stage +
  `verify --mode S` legs, themselves queued on the registry.
- The operator's verbatim go at this readout + the signed-readout object
  name under `registry/approvals/` (written at the sitting, never by this
  row).
- Digest-pinned `sig-api`/`sig-web` images + `--project`/`--region` for
  the roll legs (the operator's `--execute-rolls` posture).
- Window: the promote runs **after the operator's verbatim go**, never
  inside the AR-3 windows the plan cell names
  (`12-06 -> 12-13T12:00Z`, verbatim).

## Re-run prompt (verbatim — OM-19)

```
implement-spec spec=docs/tickets/494_P37.65b__final-readout-and-promotion.md live_verification=true
```

Obligation: `D-P37.65b-1` (OPEN) — closed by the journaled `promoted`
event + a green P-mode verify on the promoted release.

## Named limits (recorded, never silently skipped)

- **No candidate exists yet in this environment** — the pub id is resolved
  at the sitting; the packet names the verb, never a fabricated id. Even
  the operator's "go" cannot promote a release whose cut has not run —
  `D-P37.65a-1` is the recorded prerequisite.
- **The signable readout is the classifier's** — this packet packages the
  acceptance evidence; `release classify` produces the
  `sig.release-readout/1` pair at the sitting.
- **No live or public claim** — every verdict recorded here is engineered
  or fixture-verified; nothing asserts a staging, live or public state
  (SIG-ENG-042).

*This packet records the pause; it never implies the operator signed, the
release promoted, or HG-11 ticked.*

## Addendum 2026-12-08 — the ninth candidate and the waivers disclosed at the readout

This addendum records facts measured after the packet above was written.
It overrides the first named limit: **a candidate now exists.** It is
`p-63aeeef6…` (label `sig-2026-12-07.1`), cut from `r11/P37.65a-cut9` @
`12652be7`. Registry events: 000046 `cut`, 000047 `built`, 000049 `sites`,
000050 `staged`. Its mode-S verify (`release verify --mode S --tree
--isolate-checks --apply --class class_s`) is queued for its end-window
start, about 2026-12-09T02:30Z. **Verify results: PENDING.** They are added
here once the verify event is written, and never before.

The verify passes exactly three waivers, each under Class S and for this
first release only. Each one is disclosed below, as its signed row requires.

<a id="waiver-V9"></a>
### Waiver V9 — boundary oracle (D-P37.65a-23)

- **Signed row:** GATE DECISIONS 2026-12-06T18:34Z (`2fb1934a`).
- **What is waived:** V9's boundary legs have no `covers` oracle. Both
  boundary sources are still `ingestion_permitted = false`, and the export
  is not bound to a placement.
- **What the readout must know:** the boundary leg proves nothing about
  coverage edges for this release.
- **Fix:** a PR makes the 0-dossier leg record a skip instead of a pass.
  D-P37.65a-23 stays OPEN.

<a id="waiver-V14"></a>
### Waiver V14 — no baseline (D-P37.65a-24)

- **Signed row:** GATE DECISIONS 2026-12-06T18:34Z (`2fb1934a`).
- **What is waived:** `registry/latest.json` names no prior publication,
  so there is no release-to-release delta check. This is the first release.
- **Lapses:** at the second release, when this one becomes the baseline.

<a id="waiver-V15"></a>
### Waiver V15 — quality gate fail (D-P37.65a-25, fix owned by D-P37.65a-35)

- **Signed row:** GATE DECISIONS 2026-12-08T13:41Z (`89b15f19`).
- **The measured R-placement quality run:** over `p-63aeeef6…`, from
  2026-12-08 12:46:25Z to 13:02:41Z.
  - It connected as `sig_audit` through the impersonated Cloud SQL proxy
    (`transaction_read_only=on`).
  - It reported **`R → fail`**, with 1,562,982 of 1,562,984 measurements
    evaluated.
- **GQ-24 fail (the inferential auto-write lock):** the latest camera-site
  execution auto-wrote **4,693** same-device decisions in identity-inference
  tiers with no B5 certification.
  - Those 4,693 are out of 12,427 inferential decisions in that run.
  - Counts: 21,268 historical; 60,203 auto-writes in all.
- **GQ-18 not evaluable:** statement timeout (SQLSTATE 57014) at
  `sig_audit`'s 60 s role cap. This matches an ADR-262 stop rule.
- **Other checks:**
  - GQ-06/08/09/16/17: not evaluable by design.
  - GQ-15: pass (130 evaluated, 0 violations).
  - GQ-20: pass (baseline established).
- **Report bound to verify through `--quality-report`:**
  - `quality-report.json` sha256 `68f2fd6bf61c…`
  - `probe-run.json` sha256 `1dfbb7810122…`
- **Rollback done:** the temporary `roles/cloudsql.client` binding on the
  quality probe account was removed after the run, with a read-back check.
- **Fix, owned by D-P37.65a-35 (OPEN; trigger: the first promotion):**
  before the second release's verify,
  - an append-only camera-site re-run sends identity-inference tiers to
    review instead of auto-write;
  - GQ-18 evaluates within its bound (an index or a bounded query, never a
    raised role cap);
  - an R-placement run reports GQ-24 `pass`, and GQ-18 as `pass` or `fail`
    (never `not_evaluable`).

## Addendum 2026-12-10 — the first verify result, and waiver V11

**First verify run: `failed`.** The one `release verify --mode S --tree
--isolate-checks --apply --class class_s` over `p-63aeeef6…` ran from
2026-12-09T02:32Z to 13:42:39Z (40,186 s wall) from `r11/P37.65a-cut9` @
`12652be7`. It wrote a `failed` event: suite verdict `blocked`, with
11 pass, 3 skip and 1 fail.

- **Pass:** V1, V2, V3, V4, V5, V6, V7, V8, V10, V12, V13.
  - V1: `validate_release=complete`; 465,501 of 465,587 artifacts fetched
    and hashed; 0 mismatched; 0 unfetchable.
  - V5: 1,004,663 same-origin routes; 0 containment escapes; 0 dead links.
  - V6: 4,257,964 figures recompute clean.
  - V12: 1,326,450 publish-set files scanned; 0 secret-shaped hits.
- **Covered by the signed waivers above:** V9 (skip), V14 (skip) and V15
  (fail, GQ-24 — the failure the V15 waiver row names).
- **Uncovered, so blocking: V11 only.** Its legs were `zero_js=pass`,
  `budgets=pass`, `axe=skip`. The skip reason was "axe runner unavailable
  (node/web deps/browser absent)".

**Why V11 skipped (what is measured, and what is not).**

- node 24.21.0, `web/node_modules` and the playwright browser were present.
- After the run, a read-only reproduction served the same release tree
  through the harness's own `LocalOriginServer`. It scanned the same 11
  URLs with **0 violations** in 23.6 s. This is a diagnosis, not verify
  evidence.
- `playwright_axe` reported every runner failure (non-zero exit, timeout,
  unparseable output) as "absent" and discarded stderr. The run's cause is
  therefore **unrecorded**. The likely cause is the flat 120 s subprocess
  timeout under suite load, but that is **not measured**.
- **Fix:** PR #625 (`fbe081a1`) records the exit code or timeout and the
  stderr tail in the skip reason, and scales the timeout to
  120 s + 60 s per page (13 min for the 11-URL set). A skip still blocks.

The re-run passes exactly **four** waivers: V9, V14, V15 and V11. Its
results are added here once its event is written, and never before.

<a id="waiver-V11"></a>
### Waiver V11 — axe leg did not run (D-P37.65a-1)

- **Signed row:** GATE DECISIONS 2026-12-10T03:42Z (`287807b2`).
- **What is waived:** V11 as a whole, under Class S, for this first
  release only. In the first run its zero-JS and page-budget legs passed;
  only the accessibility (axe) leg did not run.
- **What the axe leg is:** axe-core WCAG 2.x A/AA automated checks over 11
  URLs (the landing page, the Lighthouse URL set and one snapshot page). It
  requires 0 serious or critical violations. It is a template-level floor,
  not a full accessibility audit.
- **What the readout must know:** the re-run's V11 row is disclosed here
  verbatim — a pass, or the skip/fail reason the fixed runner records.
- **No rule change:** the 11-URL set stays, and a skip still blocks.
- **Lapses:** at the D-P37.65b-1 promotion readout or 2026-12-13T12:00Z,
  whichever comes first.

## Addendum 2026-12-10 — the re-run result: `verified` (waived)

**Re-run: `verified`.** The one re-run the 2026-12-10T03:42Z row
pre-authorises ran `release verify --mode S --tree --isolate-checks
--apply --class class_s` over `p-63aeeef6…` (label `sig-2026-12-07.1`)
from `r11/P37.65a-cut9` @ `fbe081a1`. It started at 2026-12-10T06:31:19Z
(after the 03:00–06:30Z band) and ended 15:00:15Z with exit 0. It wrote
registry event `000054-20261210T150010-verified-p-63aeeef6.json`
(`verb=verified`, `validation_state=complete`, 465,587 artifacts checked,
0 mismatched, 0 missing). Under the journal's last-lifecycle-event-wins
fold this supersedes the first run's `failed` event `000053`. The suite
file `suite-S-tree_…release-work9.json` has sha256 `136a4706…3673`.

- **Suite verdict `waived`;** `promotion_blocked=false`; `uncovered=[]`;
  `waivers_ignored=[]`. 12 pass, 2 skip, 1 fail.
- **Pass (12):** V1, V2, V3, V4, V5, V6, V7, V8, V10, V11, V12, V13.
  - V1: `validate_release=complete`; 465,501 of 465,587 fetched and hashed;
    0 mismatched; 0 unfetchable.
  - V4: 1,063,868 of 1,063,868 pages; 0 stamp/header violations.
  - V5: 1,004,663 same-origin routes; 0 containment escapes; 0 dead links.
  - V6: 4,257,964 figures recompute clean.
  - V12: 1,326,450 publish-set files scanned; 0 secret-shaped hits; 0 files
    with retired identifiers.
- **Waived (applied by the suite): V9 (skip), V14 (skip), V15 (fail).** The
  rows are the same as the first run's. V15's enforce failure is GQ-24, the
  one its waiver row names (`evidence.gate.enforce_failures=["GQ-24"]`).
  Its detail string ends `baseline established (first release): ['GQ-20']`.
  That GQ-20 is the first-release baseline list, **not** a second failure.
- **V11 passed on its own, so its waiver was passed but not applied.** The
  suite's `waivers` list holds V9, V14 and V15 only.
- **Wall time:** 30,536 s (8.5 h). The checks took 26,634 s; the rest was
  setup (the tree, the API and the registry mount).

**The V11 row, verbatim (as the 03:42Z row requires):**

- `status`: `pass`
- `detail`: `zero-JS/budgets/a11y — zero_js=pass, budgets=pass, axe=pass`
- `legs`: `{"axe": "pass", "budgets": "pass", "zero_js": "pass"}`
- `axe_serious`: `[]` · `budget_violations`: `[]` · `zero_js_violations`: 0
  · `skipped_legs`: `[]` · `pages_scanned`: 1,063,868 · duration 440.99 s
- `axe_urls_scanned` (11): `/`, `/dispute/index.html`, `/index.html`,
  `/sources/index.html`, `/sources/runs/index.html`, `/entity/index.html`,
  `/coverage-metrics/index.html`, `/explore/index.html`, `/map/index.html`,
  `/search/index.html`, `/s/p-63aeeef6…/403/`
- `axe_urls_absent` (not in this release's tree): `/dossier/brussels-alpr/print/index.html`,
  `/releases/index.html`, `/research-dossier/okc-alpr/index.html`,
  `/curate/index.html`

**Disk pauses during the run (recorded, not smoothed).** Host free space fell
below 1 GiB twice while V10 ran. The cause was outside SIG: macOS
`fseventsd` grew to ~29 GB of memory and pushed swap to ~23.8 GB. A guard
(`disk-guard9b.sh`) paused the V10 check process with SIGSTOP and resumed
it with SIGCONT. It deleted nothing.

| paused (UTC) | free at pause | resumed (UTC) | free at resume |
|---|---|---|---|
| 13:26:49Z | 804 MiB | 13:29:10Z | 2,900 MiB |
| 13:30:40Z | 845 MiB | 13:33:01Z | 3,315 MiB |

That is 4 min 42 s paused in total. V10's 5,148 s duration includes it.
The parent waits on each check with no timeout, and V10 passed.

## Addendum — 2026-12-15: promoted and publicly verified

- Promote: registry event `000056` promoted, 2026-12-11T17:20:52Z, on the operator's signed HG-11 go (GATE
  DECISIONS 2026-12-10T18:54Z, `9aa70048`) and the signed_readout approval
  `registry/approvals/hg11-63aeeef6d2cd-20261210.json`. `sig-web` serves gen 1; `sig-api` serves
  `sig-api-00014-q8b` (2 GiB) with `X-SIG-Release: sig-2026-12-07.1 p-63aeeef6…`.
- Post-promote public check: `release verify --mode P` (sampled, GATE DECISIONS 2026-12-14T16:56Z, `4f6768ed`) —
  event `000057` **verified**, both public origins `pass` {8/0/0}, no waivers. D-P37.65b-1 → DONE.
