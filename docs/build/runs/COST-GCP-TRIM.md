# COST-GCP-TRIM: re-authorised sig-pg revert (Wave-C L5), dispatcher consolidation, AR cleanup

- **Scope:** three items from the 2026-11-29 GCP spend audit that the operator
  approved. Each one finishes work this repo already planned (ADR-255):
  1. **#2:** re-authorise the queued Wave-C **L5** revert, which takes `sig-pg`
     from `db-custom-2-7680` back to `db-custom-1-3840`;
  2. **#12:** make the P35.1c dispatcher consolidation safe to apply, then
     apply it (79 per-source triggers become one hourly `sig-sched-due`);
  3. **#5:** an Artifact Registry cleanup policy on repo `sig`.
- **Authority:** operator, 2026-11-29, AskUserQuestion in the GCP cost-audit
  session. The selections were "#2 Eleutheria sig-pg revert", "#12 Eleutheria
  dispatcher" and "#3–5 small cleanups".
  - These answers are recorded in **operator-signed GATE DECISIONS rows**,
    which are drafted below (§Gate rows) and committed by the operator alone
    (OP-25 / AGENTS.md Gotcha 9).
  - This PR commits no gate-affecting record.
- **Harness:** claude-code/claude-opus-5-5/subagent
- **Branch / base:** `r11/cost-gcp-trim` (worktree
  `~/cost-worktrees/el-cost`), base `main` @ `27d78f82`.
- **Production mutations by this leg:** **none.** Every live read below was
  read-only and ran with `CLOUDSDK_CORE_DISABLE_PROMPTS=1`. No API was
  enabled. `live-diff` ran without `SIG_OPS_GCS_BUCKET`, so no run row was
  uploaded.

## Live reads (2026-11-29T21:26–21:35Z, read-only)

| Read | Result |
|---|---|
| `gcloud sql instances describe sig-pg` | RUNNABLE `db-custom-2-7680`; disk 25 GB; autoresize cap 40; deletion protection on; maintenance window SUN 09:00Z |
| sig-pg 7-day utilisation (audit) | CPU mean 6.9 % / max 60 % of 2 vCPU; memory 49 %; 3–5 backends; 7.5 of 25 GB |
| `gcloud run jobs executions list --limit=300` | **0 running.** Latest are camreg/dot-511 monthly fires (~2 min each). No `sig-materialize` execution. Last `sig-export` was 2026-11-24 (3 failed). `sig-ingest-osm-overpass` is weekly on its old image (11-23 ok). |
| `gcloud compute instances list` | **0 instances**: no GCE export build in flight |
| Wave-C state (LEDGER PHASE LOG 11-20…11-24) | L1 and L2 GREEN 2026-11-20. **L3 national run never ran** (window missed; 0/12 secrets) and is queued for re-authorisation. L4 had no run to soak. **L5 is queued.** Nothing in flight needs the 2-vCPU tier. |
| `gcloud scheduler jobs list` | 79 jobs, all ENABLED: 77 `[[retire_triggers]]` retired names, `sig-sched-probe` and the `sig-sched-camreg-batch-05` pin. **`sig-sched-due` is absent.** |
| `[[retire_triggers]]` vs live | 89 retired: 77 live, 12 absent (all `state = "paused"` rows). 13 kept-declared-pin: **12 absent** (the paused `dot-511-*` / AU seats, never deployed) and batch-05 live. 3 kept-manual. |
| due targets | 77 non-paused retired rows. **Every job is live.** |
| `gs://…-sig-restricted/ops/declared/live-diff.json` | **absent.** The declaration bundle was never published, so a dispatcher deployed without it fails closed on every fire. |
| `sig-ops live-diff --live` (no upload) | 150 findings: 95 schedule (77 "declared retired … pending", 18 "missing live"), 32 job_config, 12 image, 4 ubla, 3 versioning, 3 lifecycle |
| live cron drift on retired triggers | 9 rows: osm-overpass, legistar, primegov, civicclerk, escribe, eyes-on-flock, sam-gov, openstates, congress-gov. These become the `cadence.toml` crons under the dispatcher (see the ADR-255 consequences). |
| AR repo `sig` | 9,950.8 MB. 99 versions (98 `sig-api`, 1 `sig-web`): 17 OCI indexes, 63 untagged. **No cleanup policy.** |
| AR offline eval (`sig-ops ar-cleanup candidates`, new policy + live refs + declared pins) | **78 candidates out of 99; 21 kept.** 0 candidates are live-referenced or declared pins. All 16 live-referenced digests are single-platform manifests (no index children at risk). |

## Why each item never landed

- **#2 (L5):** the `wave-c-gate` window is strict (before 2026-11-21T00:00Z).
  The operator acknowledged the consequence at 2026-11-20T06:45Z: "tier stays
  `db-custom-2-7680` until a re-authorized revert leg runs". The gate had no
  re-authorisation path.
- **#12 (dispatcher):** `return_pass.toml` P35.1c is "OM-20 never pre-auth
  (needs explicit GATE-G4 amendment naming row 291a)". That amendment was
  never recorded, so `dispatcher-consolidation.sh --apply all` never ran. The
  read-only rehearsal above also showed the leg would have failed in three
  ways:
  - it refused at the kept-pin check after `deploy` (the 12 absent paused
    seats), leaving the dispatcher deployed beside the per-source triggers;
  - its trigger was live during the retire window, so it would double-dispatch;
  - the declaration bundle was absent, so every dispatch would fail closed.

  Its closing proof also judged unrelated image and bucket drift, so it could
  never pass. ADR-255 fixes all of this.
- **#5 (AR):** P35.1b's `ar-dryrun` / `ar-apply` legs exist in
  `fleet-sweep.sh`. Their OM-20 pre-authorisation expired at GATE-G6 and the
  sweep never ran live.

## What changed

- `ops/src/ops/wave_c.py`:
  - `REAUTH_LEGS = ("L5",)` plus a `revert_reauth` criterion
    (`{verbatim, recorded_at, ledger_ref}`). It lifts only the window's end,
    and only for L5. The never-band, order, exclusions and close evidence still
    bind.
  - `tests/ops/test_wave_c.py` gains 13 cases.
- `ops/gcp/wave-c.sh`: documents the `revert_reauth` input in the header and
  the check-mode template.
- `ops/gcp/config.sh`: `SIG_SQL_TIER` changes from `db-f1-micro` to
  `db-custom-1-3840` (ADR-107). The only consumer is `provision.sh`'s
  plan-only alternative.
- `ops/gcp/dispatcher-consolidation.sh`:
  - keep-list pre-flight before the first mutation, where a paused seat may be
    absent;
  - `deploy` publishes the declaration bundle and holds `sig-sched-due` PAUSED
    while retired triggers are live;
  - new `resume` leg after `retire`;
  - `proof` asserts the trigger is ENABLED and judges only the consolidation's
    own scope, writing everything else to `post/residual-drift.txt`.

  `tests/ops/test_dispatcher_consolidation.py` gains 7 cases and a stateful
  stub (pause/resume/list).
- `ops/gcp/scheduled-ops.sh`: holds `sig-sched-due` PAUSED while any retired
  name is live, so no reconcile can double-dispatch.
- AR:
  - `ops/gcp/ar-cleanup-policy.json` adds `delete-untagged-older-than-14d`
    and changes the age keep to `keep-tagged-younger-than-30d`;
  - `ops/src/ops/ar_cleanup.py` adds `declared_pin_digests` (`[[pins]]` plus
    the roll record);
  - `ops/gcp/fleet-sweep.sh` `ar-dryrun` unions declared pins into the keep;
  - `tests/ops/test_ar_cleanup.py` gains 3 cases.
- `docs/adr/ADR-255-…` and the regenerated `docs/adr/README.md`.

## Gate rows: drafted for the operator to sign (NOT committed here)

The three rows go in `docs/build/LEDGER.md` `## GATE DECISIONS`, appended
directly after the last row (2026-11-26T18:55Z) with no blank line in
between (P38.3c's placement lesson). The operator commits them with:

```
git -c gpg.format=ssh -c user.signingkey=~/.ssh/sig_gate_key.pub commit -S \
  -m "GATE DECISIONS — GCP cost trim (L5 re-auth, P35.1c consolidation, P35.1b AR legs)" \
  -m "Harness: operator"
```

The rows are staged alone in this worktree's index at hand-off. Their exact
text is in the PR body under "Gate rows".

## Apply runbooks (for the audit session or operator; none run by this leg)

All three runbooks run from a checkout of this PR's head (or `main` after
merge) with operator ADC, and only **after** the signed gate-row commit
exists. Set this first:

```
export SIG_GCP_PROJECT=zeta-medley-508121-u7 CLOUDSDK_CORE_DISABLE_PROMPTS=1
```

### L5: the sig-pg revert

**Preconditions** (record each with `date -u`):

- `now` is outside 03:00–06:30Z (the never-band). Prefer a weekday between
  14:00 and 20:00Z, and stay away from the SUN 09:00Z maintenance window.
- `gcloud run jobs executions list --region us-central1 --limit 100 --format='value(metadata.name,status.completionTime)' | awk 'NF==1'`
  prints nothing: no running execution, and in particular no
  `sig-materialize`, `sig-export` or ingest run.
- `gcloud compute instances list` is empty (no GCE export build).
- No release cut or G2 slot is active.
- `gcloud sql instances describe sig-pg --format='value(state,settings.tier)'`
  reads `RUNNABLE db-custom-2-7680`.
- The newest `gcloud sql backups list --instance sig-pg --limit 1` row is
  `SUCCESSFUL`.

**Admit inputs** (`l5-admit.json`): fill `now` with `date -u` and fill
`<SIGNED_SHA>`.

```json
{"action": "admit", "leg": "L5",
 "completed": [{"leg": "L1", "day": "2026-11-20"}, {"leg": "L2", "day": "2026-11-20"}],
 "held_reports": {"L3": "LEDGER PHASE LOG 2026-11-20 post-gate live-legs status (L3 queued for reauthorization)",
                  "L4": "no national run to soak — L3 held"},
 "now": "<date -u>",
 "go": {"verbatim": "Approve ING-GO-C (rec.)", "recorded_at": "2026-10-25T18:40:00Z"},
 "revert_reauth": {"verbatim": "#2 Eleutheria sig-pg revert", "recorded_at": "<the signed row's date>",
                   "ledger_ref": "GATE DECISIONS COST-GCP-TRIM / L5 re-authorisation — operator-signed <SIGNED_SHA>"},
 "q23": {"answered": true, "answer": "a"},
 "review_status": {"osm_overpass": "green"},
 "run_set": [], "materialize_active": false, "g2_slot_active": false,
 "release_cut_active": false, "active_manual_run": null,
 "wave_b_pauses": {"r11-layers-01": {"paused": true}, "r11-layers-02": {"paused": true},
                   "r11-ate-01": {"paused": true}, "r11-procurement-01": {"paused": true}}}
```

On the last two fields:

- The four `wave_b_pauses` rows are `state = "paused"` in `cadence.toml` and
  absent live.
- `osm_overpass` is green: `sig-connectors review-status --source
  osm_overpass` reads loadable now = True.

**Run:**

```
uv run sig-ops wave-c-gate --inputs l5-admit.json            # exit 0 (go); 42 = queued, stop
bash ops/gcp/wave-c.sh --apply --leg L5 --inputs l5-admit.json
```

The second command patches `--tier=db-custom-1-3840 --async`, polls the
operation to DONE (≤20 min), reads back the tier, checks api `/health`, and
lists the schedulers. Expect **one instance restart**: `sig-api` (min 1)
returns 503 for a few seconds, then reconnects.

**Verify, then close:**

```
gcloud sql instances describe sig-pg --format='value(state,settings.tier)'   # RUNNABLE db-custom-1-3840
curl -sS -o /dev/null -w '%{http_code}\n' "$(gcloud run services describe sig-api --region us-central1 --format='value(status.url)')/health"   # 200
# l5-close.json = l5-admit.json + "action":"close", "now":<date -u>,
#   "tier":{"tier":"db-custom-1-3840","recorded":true}, "revert":{"post_state_recorded":true}
uv run sig-ops wave-c-gate --inputs l5-close.json             # exit 0
bash ops/gcp/wave-c.sh --apply --leg L5 --inputs l5-close.json
```

**Post-checks (24–48 h):**

- sig-pg CPU stays under 70 % sustained, and no `/health` 503s beyond the
  restart.
- Record the leg (commands, times, outcome) in this file and in a PHASE LOG
  line.
- A future national run re-asks L2's own tier go.

**Rollback:** if the revert patch fails, the tier stays recorded and the leg
stops. Re-bumping is L2's own go, never implied here.

### Dispatcher consolidation (P35.1c)

**Preconditions:**

- a weekday between 14:00 and 20:00Z;
- `SIG_CONSOL_AUTHOR=<operator id>`;
- `SIG_JOB_IMAGE` set to a `sig-api` image **built from a commit that
  contains `sig-ops dispatch-due`** (P35.1c, already on `main`), pinned by
  digest;
- the signed P35.1c row exists.

Then:

```
bash ops/gcp/dispatcher-consolidation.sh --check all          # plan; exit 0
SIG_CONSOL_AUTHOR=<id> SIG_JOB_IMAGE=<…/sig/sig-api@sha256:…> \
  bash ops/gcp/dispatcher-consolidation.sh --apply all --evidence-dir <dir>
```

The legs run in this order:

1. keep-list pre-flight;
2. prestate captures;
3. deploy: bundle publish, the `sig-sched-due` job, invoker bindings on the 77
   due jobs, and the trigger, held PAUSED;
4. verify: staged `dispatch-due --dry-run`;
5. retire: 77 name-checked deletes and 12 recorded absences;
6. resume: `sig-sched-due` ENABLED;
7. proof.

**Verify:**

- `gcloud scheduler jobs list` shows exactly `sig-sched-due` (ENABLED,
  `13 * * * *`), `sig-sched-probe` and `sig-sched-camreg-batch-05`;
- after the next `:13`, the run row appears under `ops/runs/_dispatcher/`;
- `post/residual-drift.txt` lists only out-of-scope drift.

**Rollback:** `--apply rollback` deletes the dispatcher and runs
`scheduled-ops.sh --apply --shape per-source`, which needs `SIG_JOB_IMAGE` and
re-rolls the fleet. The `retire/pre-*.yaml` files are the per-trigger
recreation recipes.

### AR cleanup (P35.1b `ar-*` legs only)

**Preconditions:** a weekday between 14:00 and 20:00Z;
`SIG_SWEEP_AUTHOR=<operator id>`; the signed P35.1b-AR row exists.

All three commands share one evidence dir:

```
bash ops/gcp/fleet-sweep.sh --check ar-dryrun
SIG_SWEEP_AUTHOR=<id> bash ops/gcp/fleet-sweep.sh --apply backup    --evidence-dir <dir>   # ar-apply requires the AR-2 backup record
SIG_SWEEP_AUTHOR=<id> bash ops/gcp/fleet-sweep.sh --apply ar-dryrun --evidence-dir <dir>   # records candidates; server-side --dry-run policy
#   eyeball <dir>/ar/candidates.json (expect ≈78 of 99, none live-referenced or pinned)
SIG_SWEEP_AUTHOR=<id> bash ops/gcp/fleet-sweep.sh --apply ar-apply  --evidence-dir <dir>   # --no-dry-run; asserts policies live
```

**Verify:**

- `gcloud artifacts repositories describe sig --location us-central1`
  shows 5 policies (4 static plus the keep-live-referenced rule) and
  `cleanupPolicyDryRun` is false;
- repo size drops within about 24 h (AR runs cleanup asynchronously).

**Rollback:** `gcloud artifacts repositories delete-cleanup-policies sig
--policynames=…`. This stops further deletes; deleted versions are gone.

## Verification (this leg)

| Command | Result |
|---|---|
| `uv run pytest tests/ops/test_wave_c.py` | 87 passed |
| `uv run pytest tests/ops/test_dispatcher_consolidation.py` | 30 passed |
| `uv run pytest tests/ops/test_ar_cleanup.py` | 25 passed |
| `bash -n` on the four edited scripts | OK |
| CI (head-bound) | recorded in the PR |

## Apply record — 2026-11-30 (GCP cost-audit session; operator-approved "Yes, at 14:00 UTC")

Run from a detached checkout of `main` @ c474e94e with operator ADC; evidence and logs are kept
in the operator's cost-audit workspace (`gcp-spend-audit/data/eleutheria-*`).

**L5: the sig-pg revert — DONE.**
- Preconditions (2026-11-30T14:02Z): no running execution; no GCE instance; `sig-pg`
  `RUNNABLE db-custom-2-7680`; newest backup `SUCCESSFUL` (2026-11-30T05:00Z, AUTOMATED);
  `osm_overpass` loadable now = True; no release cut / G2 slot / materialize active.
- Admit inputs: `revert_reauth.ledger_ref` = the operator-signed GATE DECISIONS commit
  `a937a38141cbb4637012d1464c7ac18025ee1ebc` (rows recorded 2026-11-29T22:29Z).
- `sig-ops wave-c-gate` admit → `decision: go`, `refusals: []`; `wave-c.sh --apply --leg L5`
  exit 0 at 14:08:28Z. Read-back: `sig-pg` `RUNNABLE db-custom-1-3840`; `sig-api /health`
  200 ×3. Close gate → `go`; `wave-c.sh --apply --leg L5` (close) exit 0.
- Post-checks owed (24–48 h): sig-pg CPU < 70 % sustained; no `/health` 503s beyond the restart.

**P35.1c dispatcher consolidation — HELD at verify (safe state).**
- `--check all` exit 0. `--apply all` (14:09–14:19Z) ran keep-list → prestate → deploy: the
  bundle was published (`ops/declared/live-diff.json`, 129,968 B), `sig-sched-due` deployed
  digest-pinned (`sig-api@sha256:9aaec866…`, the live `sig-probe` image, built from
  80ec72ba6534 which contains P35.1c; `dispatch-due`/`live-diff` code unchanged since) and its
  trigger created PAUSED.
- Verify's staged `dispatch-due --dry-run` execution (`sig-sched-due-7vrh2`) failed:
  `declaration bundle unreadable … HTTP 403`. The dispatcher runs as `sig-ingest-rt`, which
  holds **no grant on `sig-restricted`** (no project role; the bucket grants only
  `sig-export-rt` objectUser and `sig-release-rt` conditional objectViewer). Its intended grants
  live in `ops/gcp/evidence-store.sh` (the unapplied evidence-store migration). The live ingest
  jobs run as the default compute SA, which is why they never hit this.
- Script exited 2 before retire, by design: **no trigger was retired**; `sig-sched-due` stays
  PAUSED; all per-source triggers run unchanged. Fix owed (not improvised): grant the
  dispatcher SA read on `ops/declared/` and create on `ops/runs/_dispatcher/` (or apply the
  evidence-store IAM leg), then re-run `--apply all` (idempotent).

**P35.1b AR cleanup — HELD at backup (nothing changed).**
- `--check ar-dryrun` exit 0. `--apply backup` refused (exit 4): AR-2's bucket clause requires
  object versioning ON for `gs://…-sig-restricted`; it reads empty (off). Enabling versioning is
  a bucket-config change outside this runbook; left for the evidence-store/AR owner.

## Fix — 2026-11-30: the dispatcher's prefix-scoped bucket grants (branch `r11/cost-dispatcher-iam`)

The verify-leg 403 above is closed in the consolidation script itself, inside the signed P35.1c
scope (GATE DECISIONS `a937a381`; ADR-255) — a defect fix, not a new decision. Read from code:
`sig-ops dispatch-due` (`--dry-run` included — the run row is stored either way) touches exactly
two prefixes on `sig-restricted`: a GET of `ops/declared/live-diff.json`
(`load_dispatcher_cadence`, `SIG_OPS_DECLARED_GCS`) and a POST of one new run row at
`ops/runs/_dispatcher/<date>/<ts>.json` (`store_run_row` → `run_object_name`; `[runs].gcs_prefix`
+ `DISPATCH_SOURCE`). No list, no overwrite, no delete.
- `ops/gcp/dispatcher-consolidation.sh` `deploy` now binds, for the `[dispatcher]` sa_class SA
  (`sig-ingest-rt`), two conditioned bucket bindings on `gs://<project>-sig-restricted` before the
  job deploy (so before verify's staged run): `roles/storage.objectViewer` under
  `resource.name.startsWith("projects/_/buckets/<bucket>/objects/ops/declared/")`
  (title `dispatcher-reads-declared`) and `roles/storage.objectCreator` under
  `…/objects/ops/runs/_dispatcher/` (title `dispatcher-writes-runs`). Idempotent: the bucket
  policy is captured to `deploy/bucket-iam-before.json`, a binding already present is a no-op,
  `deploy/bucket-iam-after.json` must read both back (else exit 2); a fresh grant settles 60 s
  (`SIG_CONSOL_IAM_SETTLE_S`) before the staged run. `rollback` removes both (absent → recorded).
- Nothing else changed: keep-list pre-flight, leg order, PAUSED → retire → resume. The live
  state (job deployed, trigger PAUSED, bundle published, no trigger retired) re-runs `--apply all`
  unchanged: deploy updates in place and verify then passes.
- Tests: `tests/ops/test_dispatcher_consolidation.py` (plan + stubbed-apply: exact roles and
  prefixes, grants before the staged execution, idempotent re-run, read-back refusal, rollback
  removal). No gcloud mutation was run by this fix; the re-apply waits for a weekday
  14:00–20:00Z window.

### Window waiver seam — 2026-12-01 (P35.1c, ADR-255; no scope change)

- The operator asked to run the P35.1c re-apply at ~06:30Z rather than wait for the weekday
  14:00–20:00Z slot that the signed row `a937a381` names. `assert_window` had no lawful path past
  the slot, and spoofing the clock with the offline `SIG_CONSOL_NOW` seam would write a false time
  into the evidence.
- `ops/gcp/dispatcher-consolidation.sh` adds `assert_window_waiver`, reached only outside the slot
  when `SIG_CONSOL_WINDOW_WAIVER=<commit>` is set. It is fail-closed: the commit must have landed on
  the checked-out HEAD, verify `G` against the committed `allowed_signers` (SIG-SEC-010; an agent
  cannot mint one), and add a `docs/build/LEDGER.md` row naming `| P35.1c |`, `window waiver` and
  `valid: <the run's UTC date>`, so each waiver covers one day. Only the clock is relaxed: ADC,
  `SIG_CONSOL_AUTHOR`, the closed sets and the per-leg preconditions still gate. The real clock and
  the waiver commit are written to `window-waiver.txt` in the evidence dir.
- Tests: signed same-day waiver passes the window, then stops at ADC; unsigned, unlisted key,
  other day, other ticket and unknown commit each refuse with exit 42.

### Apply record — 2026-12-01 re-run (P35.1c; signed waiver `876182fb`)

- `dispatcher-consolidation.sh --apply all` from main `f0fe417b` (#589 IAM fix + #595 waiver seam),
  started 07:18:14Z, outside the slot under the operator-signed single-day waiver `876182fb`
  (verified G; `window-waiver.txt` records the real clock). Author
  `operator-stevevitali/claude-code-cost-audit`; image `sig-api@sha256:9aaec866…` (carries
  `dispatch-due`).
- Keep-list: `sig-sched-camreg-batch-05` live (declared pin, untouched); the 12 paused seats were
  absent (never deployed) and recorded; the 3 manual jobs were untouched.
- prestate → deploy (both conditioned bucket grants read back; the trigger was held PAUSED) →
  verify (staged `--dry-run` execution passed) → retire (89 names recorded in
  `retire/retired.txt`) → resume (`sig-sched-due` ENABLED at 07:33:58Z) → proof. Live
  scheduler after the run: `sig-sched-due`, `sig-sched-camreg-batch-05` and `sig-sched-probe`,
  all ENABLED.
- Proof exited 2 on one in-scope finding: `image sig-sched-due: live 9aaec866… != declared
  6ad5477d…`. The declared value is the fleet roll record's `after_digest` (October), which
  predates `dispatch-due`, so the dispatcher cannot run on it. Fix: a `[[pins]]` row for
  `sig-sched-due` at the deployed digest (expiry 2027-03-01, re-declare at the next fleet roll).
  This is a declaration, not a roll. A read-only `live-diff --live` with the pin shows no
  `sig-sched-due` finding. The proof leg is re-run after this lands.

### P35.1c closed — 2026-12-01

- #597 (`bc224498`) landed the `sig-sched-due` image pin. The read-only `--apply proof` was re-run at 08:43:41Z
  under the same signed waiver (`876182fb`) and exited 0: 89 retired names absent, `sig-sched-due` ENABLED,
  closing live-diff 70 findings with **0 unrecorded on the consolidation's scope** (58 out-of-scope residuals
  recorded, owned by P35.1b / `protect.sh`). The 07:34Z failed proof's captures are kept beside it.
- First live dispatch, 08:13Z: scheduler HTTP 200; execution `sig-sched-due-sdvdw` succeeded; run row
  `ops/runs/_dispatcher/2026-12-01/2026-12-01T08-14-45.547191+00-00.json` was `mode=live`, `outcome=ok`, with
  "102 evaluated, 0 due, 25 skipped". No enabled cadence row fires between 07 and 08Z, so no dispatch was missed
  across the retirement. The first enqueuing dispatch is the hour-05 daily rows on 2026-12-02.
- Rollback stays `--apply rollback`. P35.1b (AR legs) is still held on the sig-restricted versioning precondition.
