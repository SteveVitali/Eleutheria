# OPS-EXPORT-GCE-8 — one-off GCE exec leg for a fresh national export (second authorised run)

- **Spec:** `docs/tickets/493_P37.65a__final-release-cut-crawl-scrub-audit.md`
  (the fresh-export half of `D-P37.65a-1`, post-gate unblock). This run follows the
  `docs/build/runs/OPS-EXPORT-GCE-7.md` recipe, the only green run, with the image
  rebuilt at the `r11/P37.65a-live-5` tip.
- **Harness:** claude-code/claude-opus-5-5/subagent
- **Branch / base:** `r11/ops-export-gce-8` at `ec60593d` (the `origin/r11/P37.65a-live-5`
  tip); worktree `/tmp/sig-export-gce8`. I verified the fixes with
  `git merge-base --is-ancestor <c> HEAD` at the start of the leg: `7af5a383`
  (D-P37.65a-19 `denominator_count`), `4802ed0e` (PROV-O bound-source Agent),
  `31b38567` (the GCE-7 image base), `920b9539`, `f43fdbf9` and `b5a3b394` are all
  ancestors.
- **Authorization:** the operator-signed commit `785fdae4` (GATE DECISIONS
  `2026-12-01T09:05Z`, `D-P37.65a-1` "post-gate unblock — fresh national export (GCE
  exec leg, second run)"). It authorises one further one-off GCE exec export leg on the
  OPS-EXPORT-GCE-7 recipe: one `e2-highmem-8` VM with a 200 GB pd-balanced disk in
  `zeta-medley-508121-u7` under SA `sig-export-rt`, an image from the
  `r11/P37.65a-live-5` tip, the GCE-7 read-only pre-flights, then
  `build --from-spine` with as-of set to the launch instant. The run must avoid the
  03:00–06:30Z never-band and finish before the AR-3 freeze (12-06). The upload goes to
  `gs://zeta-medley-508121-u7-sig-restricted/exports/national/<as-of>/`. The VM must be
  torn down with 0 instances and 0 orphan disks, the `sig-export` Cloud Run job must not
  be touched, and the fetch must land outside `exports/out/national`.
- **Why:** the `7af5a383` fix emits a numeric `denominator_count` from
  `exports/analytics.py`, but the 2026-11-25 export (manifest `39e6549b…`) predates it.
  Its `web/analytics/provenance.json` has no such cell, so V6 cannot pass on any re-cut
  of it.
- **Environment:** `SIG_GCP_PROJECT=zeta-medley-508121-u7`, region/zone
  `us-central1`/`us-central1-a`, operator ADC. Every gcloud call passed `--project`
  explicitly.
- **Window:** the leg ran 2026-12-01T08:49Z→12:08Z, outside the 03:00Z→06:30Z never-band.
  The build ran from T0 (`09:37:44Z`) to exit at `12:05:35Z` and finished five days before
  the AR-3 December freeze (12-06). No window refusal.
- **Evidence:** `docs/build/logs/ops-export-gce-8/` (the gitignored subtree):
  `vm-setup.sh`, `vmssh`, `run-probe.sh`, `run-export-on-vm.sh`, `teardown.sh`,
  `probes/*.py` (`probe_common.py` plus the seven probes, `probe_disposition_count.py`
  and `verify_output.py`), and the numbered captures beside them. They contain no
  secrets. The sig-pg password went only into the libpq `PGPASSWORD` env var, which was
  never echoed, and the DSN carried no password.

## Key difference vs attempt 7: the image carries `7af5a383`, and the harness was reconstructed

The host class, invocation, env tuning and live spine are the same as GCE-7. The image
is rebuilt at `ec60593d`, so `analytics._provenance` writes a numeric
`denominator_count` beside every prose `denominator`. That covers the site, corrections
and research_queue rows and each per-dossier row (D-P37.65a-19). The GCE-1…7 harness
scripts lived in the gitignored `docs/build/logs/ops-export-gce-7/`, which no longer
exists, so this leg rebuilt them from the GCE-1…7 ledgers' recorded logic:

- Every DB probe reads through the **real** `exports.spine_export.fetch_export_raw`, with
  `EXPORT_QUERIES` narrowed to the keys the probe needs (`probe_common.py`). The build's
  own `{EFFECTIVE}` / `{PUB_*_GATE}` / `{CAPTURE_SEAL_GATE}` composition, the seal
  post-check and `resolve_public_text` therefore apply. Each probe reads inside one
  `REPEATABLE READ READ ONLY` snapshot with `default_transaction_read_only=on`, and every
  capture reads that back as `transaction_read_only=on`.
- `fetch_export_raw` turns a failing query into `[]` (honest absence), so the harness
  **fails any probe whose requested key comes back empty**. On the first labels run this
  guard fired on `label_entity_dispositions` = 0 rows
  (`15-labels-probe-run1-harness-guard.txt`). A direct read-only count
  (`15a-disposition-count.txt`) showed `publication_disposition` holds **0 rows of any
  `target_kind`**, so the empty result is genuine and not a masked error. That one key
  was then allowed empty, and the labels probe re-ran green.
- The effective-rights probes (1–4) use one replica query: label_facts' `claim_source`
  + `latest_decision` + `COALESCE(ld.rights_id, c.rights_id)` chain over every current
  tier-0 claim that passes `{PUB_CLAIM_GATE}`, without the label-predicate filter.

## Code-delta scan `31b38567..ec60593d -- exports/ policy/` (new fail-closed gates?)

`02-code-delta-scan.txt`: eight files changed under `exports/` (751+/12−) and nothing
changed under `policy/`. Every added `raise` (4 × `ValueError`) is in
`exports/api_slice.py`. That module is imported only by `exports/release.py`, the
release/cut path, and never by `spine_export.py`. The `build --from-spine` path delta
adds no raise or assert:

- `analytics.py`: five `denominator_count` ints.
- `entity_page.py`: a `has_record` gate on `cite.record_url` (D-P37.65a-15).
- `spine_export.py`: the `page_record_keys` dict comprehension.

The `published_record.py` / `release_pages.py` / `release.py` changes are release-path
only. **No new fail-closed gate in the export path, so no eighth probe was added.**

## Verdict

| leg | verdict |
|---|---|
| prestate `instances list` + `sig-export-gce` disks | 0 instances, 0 disks in the project (`00-prestates.txt`) |
| `sig-export` Cloud Run job prestate | gen 10, `Ready`, digest `…7dd590e8`, SA `sig-export-rt`, 4 cpu / 16Gi; spec sha256 `00763029…59fcb` (`00-prestates.txt`) |
| local disk gate | 32Gi free at 08:50Z before the build, 34Gi before the save (≥12Gi). Local footprint: the build context was deleted after the build and the 1.0 GB tarball right after `docker load`. The local tag had already been reaped by 08:56Z, and `docker builder prune -f` freed 0B (`18a-local-cleanup.txt`) |
| image | **DONE**: a fresh local `docker build --platform linux/amd64 -f ops/Dockerfile --build-arg SIG_CODE_COMMIT=ec60593d23b6a4cba41c757d1024ea3d78618424` from a `git archive HEAD` context, tagged `sig-api-export:gce8-ec60593d`. Local id `sha256:d5454db6…` (containerd index); saved-tarball config `sha256:85b24056bf3fa5000efd1fd6ce5ee1567d9f75183b9dfe3a776d6aadb211adbf` == the VM's loaded image id. OCI `revision` label + `SIG_CODE_COMMIT` env read back `ec60593d23b6a4cba41c757d1024ea3d78618424` on the VM. The image's `/app/exports/src/exports/analytics.py` carries **5** `denominator_count` lines (687/704/720/763/795) (`01-image-build.log`, `03-image-local.txt`, `07-image-transfer.txt`, `08-image-id-chain.txt`) |
| VM create `sig-export-gce-8` | **DONE**: `e2-highmem-8` (8 vCPU / 64,313 MiB) + 32 GiB swap safety net, Debian 12, 200 GB pd-balanced, SA `sig-export-rt` (scopes: cloud-platform), label `purpose=sig-export-gce-8`, us-central1-a, external IP 35.239.34.15 (`04-create.txt`, `05-poststate-instances.txt`, `06-vm-setup.txt`) |
| cloud-sql-proxy + secret + DB | **OK**: proxy v2.18.3 on `127.0.0.1:5432` under the VM SA; `sig-pg-password` fetched via Secret Manager REST into `PGPASSWORD` only (`09-proxy.txt`) |
| code-delta scan | no new fail-closed gate in `build --from-spine`, so no eighth probe (`02-code-delta-scan.txt`, see above) |
| pre-flight 6, empty-compartment tiles | **PASS**: tippecanoe v2.79.0 on PATH, `tippecanoe_available()=True`. The all-`geometry:null` emit takes the pure-python path (427 B, `points:0`); the located emit takes the real tippecanoe path (4,919 B, `points:2`); `assert_path_documented` resolves `web/tiles/*-sites.*.pmtiles` → `sites` and `index.json` → `None` (`10-empty-tiles-probe.txt`) |
| pre-flight 1, licence gate | **PASS**: 223 distinct effective (source, rights_record) rows, 220 sources, 2,869,224 tier-0 claims. Every exportable record resolves inside the registry (14 licences); `decp_fr` is effective `etalab-2.0` (60,319 claims); 1 record is refused and goes to exclusions (`muckrock`, not-redistributable, 6 claims) (`11-rights-probe.txt`) |
| pre-flight 2, E2-12 attribution | **PASS, 0 violations** over 223 distinct effective (source → rights_record) pairs (`12-attribution-probe.txt`) |
| pre-flight 3, emit gates | **PASS**: every exportable effective record maps to a compartment; 14 compartments, each with one licence (`assert_separated` replica); 0 `row_rights` E2-12 violations from the real `attribution_gate_violations`; 1 licence-refused record (`13-emit-gates-probe.txt`) |
| pre-flight 4, queue compartment | **PASS**: the real `_queue_shard_compartment` sends the attempt-4 union and the 14-member all-effective union to `web`; each single licence goes to its real compartment; bare `compartment_for_license` still raises on the union (`14-queue-compartment-probe.txt`) |
| pre-flight 5, SIG-UI-111 labels | **PASS** (second run, after the empty-guard harness fix above): the real `_label_registry` + `freeze_hashes` + `check_unique_labels` over 262,370 entities. The read took 286.9 s, and label + freeze + unique-check took 42.9 s. Both incident `dot_511_wa` cameras emit tier-0 `source_name` labels: `01a0b0d1…` → `'SR 167 at MP 21.3: 84th Ave S'`, `01a0b0e6…` → `'SR 16 at MP 7.5: TNB EB East Anchorage'`. 17,808 labels carry a `#` disambiguator and 0 are withheld. Those counts are not comparable with GCE-7's 207,322 / 2,995 because this probe passes an **empty** shaped dataset (no place hints) and counts `label_state == "withheld"` (`15-labels-probe.txt`, `15a-disposition-count.txt`, `15-labels-probe-run1-harness-guard.txt`) |
| pre-flight 7, PROV-O bound-source Agent | **PASS**: the real `claim_binding_detail` read returned 5,004,411 rows (1,488 s) → 220 distinct bound `artifact_source_id`, all minted `prov:Agent`. `okc_council_statement` is bound and an Agent; `bound − agents = ∅`. `export_lineage(fmt="nt")` → `validate_prov_graph` **passed**, producing 1,368,908 bytes of n-triples and 726 captures (`16-prov-agents-probe.txt`) |
| `python -m exports build --from-spine` (as-of `2026-12-01T09:37:44Z` → `exports/national/2026-12-01T093744Z/`) | **SUCCESS: rc=0 at 12:05:35Z, wall time 147.9 min** (docker run 09:37:44Z → exit 12:05:35Z), `--environment production`, `PGOPTIONS=--work_mem=2GB`, `PYTHONMALLOC=malloc`, `MALLOC_TRIM_THRESHOLD_=65536`. Summary: **1,419 artifacts, 17 compartments** (14 licence compartments + `metadata` + `web` + `web_mixed`), release_id `sig-export-20261201T093744Z-8c72a4fc`, host-clock skew 0.81 s. Tiles: 13 per-compartment `sig.map-tiles/2` archives (12 via tippecanoe, `derived_facts` pure-python) + `web/tiles/index.json`, the same set as GCE-7. Exclusions are 0 refused rows, 0 refused slices and 0 withdrawn. Output: **1,422 files, 4,555,487,438 bytes (4.3G)**; `provenance.ttl` 1,393,594 B, `provenance.jsonld` 893,927 B, `sbom.cdx.json` 242,618 B, `SHA256SUMS` 150,279 B / 1,421 lines (unsigned: `SIG_RELEASE_MINISIGN_SECRET` is not provisioned). `web/evaluation.json` parses as `sig.resolution-eval/1`. **Peaks: 51.87 GiB container** (12:01:23Z) / host `mem_used` 54,304 MB, swap 0, from 279 samples at a 30 s cadence (`17-export-launch.txt`, `19-export-run-log.txt`, `20-mem-series.txt`, `21-verify-output.txt`) |
| `denominator_count` (D-P37.65a-19) | **PRESENT, numeric on every row**: 61 surface rows in `web/analytics/provenance.json` carry a prose `denominator`, and all 61 carry an int `denominator_count` (0 missing). Values: `site` **2,869,218**, `corrections` **0**, `research_queue` **243,761**. The 58 `dossiers/*` rows sum to 940,794 (min 18 `iso3166-1-ps`, max 523,453 `unresolved`); every per-dossier value is in `21b-denominator-counts.txt` |
| manifest | `manifest.json` sha256 **`4fe303aaadc8397f05f2f510c63f493cc7ae54ad887714eb46efa6c52d3b3e09`** (466,165 B), the same on the VM and re-read from the bucket object; `SHA256SUMS` sha256 `c30bbc6a31b76c65dd55a0e12a4649f78b5290799eebd33b75e597e345eec1f1` |
| upload → `gs://zeta-medley-508121-u7-sig-restricted/exports/national/2026-12-01T093744Z/` | **DONE**: `gcloud storage rsync -r` from the VM as `sig-export-rt`, 12:06:54Z→12:07:14Z @273.4 MiB/s. **1,422 objects**, equal to the local file count. The bucket read-back of `manifest.json` sha256 matches, and `web/evaluation.json` reads back as `sig.resolution-eval/1`, provisional, deferral `D-R6.1-EVAL` (`18-bucket-prestate.txt`, `22-bucket-rsync.txt`, `23-bucket-poststate.txt`) |
| teardown | **DONE**: `sig-export-gce-8` deleted at 12:07:27Z→12:07:52Z. Poststate `instances list` = `[]` and `disks list` = `[]`, so **0 orphan disks** (`24-teardown.txt`) |
| `sig-export` Cloud Run job poststate | **unchanged**: gen 10, `Ready`, digest `…7dd590e8`; spec sha256 `00763029…59fcb` matches the prestate (`25-job-poststate.txt`) |
| local fetch → `/tmp/sig-export-gce8-out/national` | **DEFERRED for disk**: at 12:08:07Z `df -h /tmp` showed 9.1Gi free, below the coordinator's 12Gi fetch floor (the shared host's s/ dist build is consuming disk). Under the coordinator's directive the fetch was skipped and the directory was not created. The orchestrator fetches later from the prefix above. The manifest sha256 above was computed by streaming the bucket object (`26-fetch-deferred.txt`) |

## Mutations performed (exact receipts)

| utc | mutation | prestate → poststate |
|---|---|---|
| 08:53:0x→08:53:26 | `gcloud compute instances create sig-export-gce-8` (e2-highmem-8, debian-12, 200 GB pd-balanced, SA `sig-export-rt`, scopes cloud-platform, label `purpose=sig-export-gce-8`, us-central1-a) | 0 instances → RUNNING (`04-create.txt`, `05-poststate-instances.txt`) |
| 08:54→08:55 | VM setup (no GCP mutation): `docker.io` + `jq` apt; `cloud-sql-proxy` v2.18.3; 32 GiB swapfile (`06-vm-setup.txt`) | — |
| 08:55:18→08:56:13 | image `docker save` → ssh `docker load` → `sig-api-export:gce8-ec60593d` | image absent on VM → present (config `85b24056…`) |
| 08:58:56 | `cloud-sql-proxy` up on `127.0.0.1:5432` (VM SA) | — |
| 08:59:16 | read-only tile pre-flight (no DB) | **PASS** |
| 08:59:27→09:01:25 | read-only licence-gate pre-flight | no DB mutation, **PASS** |
| 09:01:34→09:06:03 | read-only labels pre-flight, run 1 | no DB mutation; the harness empty-guard stopped it (not a gate result) |
| 09:01:35→09:04:39 | read-only E2-12 pre-flight | no DB mutation, **PASS, 0 violations** |
| 09:04:49→09:07:10 | read-only emit-gates pre-flight | no DB mutation, **PASS** |
| 09:07:19→09:09:32 | read-only queue-compartment pre-flight | no DB mutation, **PASS** |
| 09:09:51→09:09:53 | read-only `publication_disposition` count (harness check) | no DB mutation; 0 rows |
| 09:10:05→09:15:38 | read-only labels pre-flight, run 2 | no DB mutation, **PASS** |
| 09:10:05→09:35:38 | read-only PROV-O pre-flight (5.0M binding rows) | no DB mutation, **PASS** |
| 09:37:44→12:05:35 | `docker run -d sig-export-build`: `python -m exports build --from-spine --dsn postgresql://sig@127.0.0.1:5432/sig --as-of 2026-12-01T09:37:44Z --environment production --out /out/exports/national/2026-12-01T093744Z` (password via `PGPASSWORD` env; `PGOPTIONS=--work_mem=2GB`, `PYTHONMALLOC=malloc`, `MALLOC_TRIM_THRESHOLD_=65536`) | container created → **rc=0**; 1,422 files / 4.3G local on the VM |
| 12:06:54→12:07:14 | `gcloud storage rsync -r /export-out/…/2026-12-01T093744Z gs://…-sig-restricted/exports/national/2026-12-01T093744Z/` | prefix absent → **1,422 objects** |
| 12:07:27→12:07:52 | `gcloud compute instances delete sig-export-gce-8` | RUNNING → **absent**; 0 instances, 0 disks |

Unchanged: the `sig-export` job (spec sha256 matches), bucket policy, IAM, firewall,
authorized networks, Artifact Registry (no push), `registry/` (this leg does not re-cut),
`sources.toml`, `licenses.toml`, and the alias table. The spine was only read: every
session was `REPEATABLE READ READ ONLY` under `default_transaction_read_only=on`, and no
UPDATE, DELETE or INSERT ran. `exports/out/national` was never touched.

## What this leg proved

1. **The D-P37.65a-19 fix is in real export bytes.** `web/analytics/provenance.json` from
   a production `build --from-spine` carries a numeric `denominator_count` on all 61
   denominator rows (`site` 2,869,218 / `corrections` 0 / `research_queue` 243,761 / 58
   dossiers), which is the bare-number cell V6's figure pointer needs. The fifth re-cut
   authorised by `785fdae4` (4) now has an input that can pass V6.
2. **The GCE-7 recipe reproduced green on a rebuilt harness.** All seven pre-flights were
   rewritten from the ledgers, run on the real code paths in the real image against the
   live spine, and passed. The build then cleared every gate end to end (rc=0, 0
   exclusions).
3. **The substrate still suffices, but the margin is thinner.** The spine grew
   (`claim_binding_detail` went from 4.81M to 5.00M rows; label entities from 260,822 to
   262,370), so the peak rose from 50.66 to **51.87 GiB** and the wall time from 124.1 to
   **147.9 min** (the binding read alone took 24.8 min in the probe). Swap stayed at 0, but
   e2-highmem-8 now has about 11 GiB of container headroom.

## Notes for the record

- **Executing identity:** the VM ran as `sig-export-rt`, using its declared
  `cloudsql.client`, `secretAccessor` on `sig-pg-password` and `storage.objectUser` on
  `…-sig-restricted` bindings. The image was built under the operator's local Docker and
  transferred by `docker save | ssh docker load`. No IAM change, AR push or other GCP
  mutation was made beyond the one VM and the upload prefix.
- **Secret hygiene:** unlike the GCE-1…7 DSN form `postgresql://sig:…@…`, this leg kept
  the password out of argv entirely. libpq read `PGPASSWORD` from the env, as the CLI
  `--dsn` help prescribes. Captures record only the payload length (40), never the value.
- The build and the slow probes ran detached on the VM (`docker run -d` + nohup watcher
  and sampler; `nohup` for the labels/prov probes), so an ssh drop could not kill them.
- The reconstructed harness is kept beside the captures
  (`probes/probe_common.py` + probes) for the next leg. The empty-key guard is a deliberate
  hardening: `fetch_export_raw` turns any query error into `[]`.
- `D-P37.65a-1` stays OPEN. This leg delivered the objects, and the fetch, the fifth
  re-cut (new as-of → label `sig-2026-12-xx.1` per `785fdae4` (4), under `99018e1b`) and closeout belong to the parent.
  Promotion stays NOT authorised (D-P37.65b-1).
