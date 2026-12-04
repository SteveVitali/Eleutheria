# OPS-EXPORT-GCE-9 — one-off GCE exec leg for a fresh national export (third authorised run)

- **Spec:** `docs/tickets/493_P37.65a__final-release-cut-crawl-scrub-audit.md`
  (the fresh-export half of `D-P37.65a-1`, post-gate unblock, for `D-P37.65a-26`). This
  run copies the `docs/build/runs/OPS-EXPORT-GCE-8.md` recipe, the last green run (itself
  the GCE-7 recipe), with the image rebuilt at the `r11/P37.65a-live-5` tip that now
  carries #604 and #605.
- **Harness:** claude-code/claude-opus-5-5/subagent
- **Branch / base:** `r11/ops-export-gce-9` at `447e3fbd` (the `origin/r11/P37.65a-live-5`
  tip); worktree `/tmp/sig-export-gce9`. I verified with
  `git merge-base --is-ancestor <c> HEAD` at 17:15Z, before any GCP call, that all of these
  are ancestors (`00-ancestors.txt`): `d4c511c5` (#605, D-P37.65a-26 / ADR-256),
  `ac425ba7` (#604, D-P37.65a-27), `7af5a383` (D-P37.65a-19 `denominator_count`),
  `4802ed0e` (PROV-O bound-source Agent), `31b38567` (the GCE-7 image base) and
  `ec60593d` (the GCE-8 image).
- **Authorization:** the operator-signed commit `4711867a` (GATE DECISIONS
  `2026-12-03T20:45Z`, `D-P37.65a-1` "post-gate unblock — fresh national export (GCE exec
  leg, third run) for D-P37.65a-26", on `r11/P38.3c-round11-integration-plan-2`). Its (1)
  authorises one further one-off GCE exec export leg on the OPS-EXPORT-GCE-7/8 recipe:
  - a single `e2-highmem-8` VM (64 GiB, 200 GB pd-balanced) in `zeta-medley-508121-u7`
    under SA `sig-export-rt`;
  - an image built from the `r11/P37.65a-live-5` tip once it carries #604 and #605;
  - the GCE read-only pre-flight probes, then `sig-exports build --from-spine` with
    as-of = the launch instant, outside the 03:00–06:30Z never-band and only if it can
    finish before 2026-12-06T00:00Z (AR-3);
  - upload to `gs://zeta-medley-508121-u7-sig-restricted/exports/national/<as-of>/`;
  - VM torn down with 0 instances / 0 orphan disks verified; `sig-export` Cloud Run job
    untouched.

  Its (2) requires the fetch to land in its own local directory and be scanned with
  `RetiredTextScanner` (counts only, no values) before any cut; any retired hit stops the
  leg and returns it to the operator. Its (3), the seventh re-cut, is the parent's.
- **Why:** the GCE-8 export (`2026-12-01T093744Z`, manifest `4fe303aa…`) carries retired
  identifiers: 33 retired source ids through the per-source freshness aggregates, plus
  owner handles in registry prose. The fix (#605, ADR-256) projects registry prose and the
  per-source aggregates at export, and it reaches a release only through a fresh export.
- **Environment:** `SIG_GCP_PROJECT=zeta-medley-508121-u7`, region/zone
  `us-central1`/`us-central1-a`, operator ADC. Every gcloud call passed `--project`
  explicitly.
- **Window:** the leg ran 2026-12-04T17:14Z→20:32Z, outside the 03:00Z→06:30Z never-band.
  Every sig-pg contact fell between 17:22Z and 20:21Z. The build ran from T0 (`18:00:51Z`) to exit at `20:21:41Z`,
  about 27.6 h before the AR-3 window opens (2026-12-06T00:00Z). No window refusal.
- **Evidence:** `docs/build/logs/ops-export-gce-9/` (the gitignored subtree): the GCE-8
  harness copied and renamed (`vm-setup.sh`, `vmssh`, `run-probe.sh`,
  `run-export-on-vm.sh`, `upload-on-vm.sh`, `teardown.sh`, `probes/*.py`), the new
  `probes/probe_aliases.py` and `scan_retired.py`, and the numbered captures beside them.
  They contain no secrets. The sig-pg password went only into the libpq `PGPASSWORD` env
  var. It was never echoed, and the DSN carried no password. Captures record only the
  payload length (40).

## Differences from GCE-8

1. **Image at `447e3fbd`** (carries #604 + #605). The code delta adds ADR-256's alias-load
   gate, so an **eighth, no-DB pre-flight** was added (`probe_aliases.py`, see below).
2. **Harness renames:** VM `sig-export-gce-9`, label `purpose=sig-export-gce-9`, image tag
   `sig-api-export:gce9-447e3fbd`, on-VM dir `/tmp/gce9`. In `vm-setup.sh`,
   `swapon --show` became `sudo swapon --show`: GCE-8's `06-vm-setup.txt` shows
   `swapon: command not found` on the unprivileged PATH.
3. **sig-pg OOM on the first probe pass, then the DB probes were serialised.** GCE-8 ran
   the labels and PROV-O probes concurrently. Here that pairing, started detached at
   17:22:59Z, drove `sig-pg` (`db-custom-1-3840`, 1 vCPU / 3.75 GB) out of memory at
   17:24:34Z. Cloud SQL OOM-killed one backend, postgres terminated every server process,
   ran automatic crash recovery and was accepting connections again at 17:24:36.5Z
   (`15b-sigpg-oom-diagnosis.txt`). Both probes died with
   `psycopg.OperationalError: the connection is lost`. That is a harness/DB-capacity
   failure, not a gate result (`15-labels-probe-run1-sigpg-oom.txt`,
   `16-prov-agents-probe-run1-sigpg-oom.txt`). The rights probe started at 17:24:43Z,
   after recovery, and passed. From then on, every DB probe ran **one at a time** in a
   single detached serial chain on the VM (emit-gates → queue → labels → PROV-O). The
   build ran with no other DB reader. The session reads were all read-only, so the crash
   cost the instance only a restart. During the build, a watcher polled the Cloud SQL log
   for OOM, kill and recovery events: **0** OOM, kill or recovery events and **0** ERROR-or-worse entries over 18:00:51Z→20:21:41Z. The proxy log shows one connection, accepted 18:00:53Z and closed by the client 20:21:13Z (`19b-sigpg-build-window.txt`). So no build query could have been silently emptied by a dropped connection.
4. **`sig-export` job spec digest method.** GCE-8 did not record how it computed its
   `00763029…` spec sha256, and I could not reproduce it. This leg uses
   `gcloud run jobs describe --format=json | jq -cS .spec | sha256`, giving `1ef21e4f…`.
   The pre- and post-state use the same method. Generation and image digest match GCE-8's.
5. **Scanner positive control:** before trusting a zero, `scan_retired.py` was run on
   GCE-8's `web/freshness.json` (the seam D-P37.65a-26 names). It reported **1 file, 32
   retired identifiers** (`27a-scanner-positive-control.txt`, count only).

## Code-delta scan `ec60593d..447e3fbd -- exports/ policy/` (new fail-closed gates?)

`02-code-delta-scan.txt`: six files changed (175+/14−): `map_dict.py`, `release.py`,
`shaping.py`, `transparency.py`, `policy/data/source_aliases.json` and
`policy/source_aliases.py`. The only added raises are the two `ValueError`s in
`policy.source_aliases._validate`. They reject a malformed `released_redactions` entry
or one that names a digest the table never held, and they fire when the alias table
**loads**. The build reaches that load through `shaping.load_source_aliases` and through
`map_dict` / `transparency`'s `public_registry_rows`. That makes it a new fail-closed gate
on the `build --from-spine` path, so pre-flight 8 was added. It also guards the silent
failure mode: an absent alias data file degrades to the identity table, and the projection
would then do nothing.

## Verdict

| leg | verdict |
|---|---|
| prestate `instances list` + `disks list` | 0 instances, 0 disks in the project (`00-prestates.txt`, 17:15:56Z) |
| `sig-export` Cloud Run job prestate | gen 10, `Ready`, digest `…7dd590e8`, SA `sig-export-rt`, 4 cpu / 16Gi (all as in GCE-8); spec sha256 (`jq -cS .spec`) `1ef21e4f4eb2ad439370948fcdd1fdfdd3c2df8c283d09050ab9e089bdb1fa3c` (`00-prestates.txt`) |
| local disk gate | 23Gi free at 17:16Z before the build. The build context was deleted after the build and the 240 MB tarball after the VM readback. The local tag had already been reaped outside this leg by 17:22Z (`18a-local-cleanup.txt`) |
| image | **DONE**: a fresh local `docker build --platform linux/amd64 -f ops/Dockerfile --build-arg SIG_CODE_COMMIT=447e3fbd51ffffae6d4e6bab46176540de0592ac` from a `git archive HEAD` context (17:16:42Z→17:19:24Z, rc=0), tagged `sig-api-export:gce9-447e3fbd`. Local id `sha256:d2e93994…` (containerd index); saved-tarball config `sha256:591abe801a202a8ab6c00f68c2421300d4b658aa003b0024d7f7671f6193b9cf` == the VM's loaded image id. The OCI `revision` label and `SIG_CODE_COMMIT` env read back `447e3fbd51ffffae6d4e6bab46176540de0592ac` on the VM. In the image: `public_registry_rows` + `RetiredTextScanner` present (2), `released_redactions` in the alias JSON (1), `_pub_sid` in `shaping.py` (6), `denominator_count` in `analytics.py` (5) (`01-image-build.log`, `03-image-local.txt`, `07-image-transfer.txt`, `08-image-id-chain.txt`) |
| VM create `sig-export-gce-9` | **DONE** 17:19:47Z→17:20:06Z: `e2-highmem-8` (8 vCPU / 64,313 MiB) + 32 GiB swap safety net, Debian 12, 200 GB pd-balanced, SA `sig-export-rt` (scopes: cloud-platform), label `purpose=sig-export-gce-9`, us-central1-a, external IP 34.56.37.210 (`04-create.txt`, `05-poststate-instances.txt`, `06-vm-setup.txt`) |
| cloud-sql-proxy + secret + DB | **OK**: proxy v2.18.3 on `127.0.0.1:5432` under the VM SA (17:22:28Z); `sig-pg-password` fetched via Secret Manager REST into `PGPASSWORD` only (`09-proxy.txt`) |
| code-delta scan | new alias-load gate (ADR-256), so pre-flight 8 was added (`02-code-delta-scan.txt`, see above) |
| pre-flight 6, empty-compartment tiles | **PASS**: tippecanoe v2.79.0 on PATH, `tippecanoe_available()=True`. The empty emit takes the pure-python path (427 B, `points:0`); the located emit takes the tippecanoe path (4,919 B, `points:2`); `assert_path_documented` → `sites` / `None` as expected (`10-empty-tiles-probe.txt`) |
| pre-flight 8 (new), ADR-256 alias load | **PASS** (no DB): the committed alias table loads non-empty in the image (source 32 / target 32 / token 67 / phrase 5 / redaction 187 after `released_redactions` / suppressed 190, restricted-map digest set). `map_dict.load_source_registry_sources` and `transparency.load_source_registry` each project 614 registry rows. **0 rows** whose projected values carry a retired identifier, by `RetiredTextScanner` count (`10b-aliases-probe.txt`) |
| pre-flight 1, licence gate | **PASS**: 223 distinct effective (source, rights_record) rows, 220 sources, 2,894,366 tier-0 claims (GCE-8: 2,869,224). Every exportable record resolves inside the registry (14 licences); `decp_fr` is effective `etalab-2.0` (60,319 claims); 1 record is refused and goes to exclusions (`muckrock`, not-redistributable, 6 claims) (`11-rights-probe.txt`) |
| pre-flight 2, E2-12 attribution | **PASS, 0 violations** over 223 distinct effective (source → rights_record) pairs (`12-attribution-probe.txt`) |
| pre-flight 3, emit gates | **PASS**: 14 compartments, each with one licence; 222 stamped records; 0 `row_rights` E2-12 violations; 1 licence-refused record (`13-emit-gates-probe.txt`) |
| pre-flight 4, queue compartment | **PASS**: the real `_queue_shard_compartment` sends the attempt-4 union and the 14-member union to `web`; each single licence goes to its real compartment; bare `compartment_for_license` still raises on the union (`14-queue-compartment-probe.txt`) |
| pre-flight 5, SIG-UI-111 labels | **PASS** (serial re-run after the sig-pg OOM above): the read took 237.5 s and label + freeze + unique-check took 37.8 s over **263,246** entities (GCE-8: 262,370). Both incident `dot_511_wa` cameras emit tier-0 `source_name` labels (`'SR 167 at MP 21.3: 84th Ave S'`, `'SR 16 at MP 7.5: TNB EB East Anchorage'`). 17,808 labels carry a `#` disambiguator and 0 are withheld. `label_entity_dispositions` is allowed empty; the re-run `15a-disposition-count.txt` again shows 0 `publication_disposition` rows (`15-labels-probe.txt`, `15-labels-probe-run1-sigpg-oom.txt`, `15b-sigpg-oom-diagnosis.txt`) |
| pre-flight 7, PROV-O bound-source Agent | **PASS** (serial re-run): `claim_binding_detail` returned **5,061,597** rows in 1,297.6 s (GCE-8: 5,004,411 / 1,488 s) → 220 distinct bound `artifact_source_id`, all minted `prov:Agent`. `okc_council_statement` is bound and an Agent; `bound − agents = ∅`. `validate_prov_graph` **passed**, producing 1,400,605 B of n-triples and 743 captures (`16-prov-agents-probe.txt`, `16-prov-agents-probe-run1-sigpg-oom.txt`) |
| `python -m exports build --from-spine` (as-of `2026-12-04T18:00:51Z` → `exports/national/2026-12-04T180051Z/`) | **SUCCESS: rc=0 at 20:21:41Z, wall time 140.8 min** (docker run 18:00:51Z → exit 20:21:41Z; GCE-8 took 147.9), `--environment production`, `PGOPTIONS=--work_mem=2GB`, `PYTHONMALLOC=malloc`, `MALLOC_TRIM_THRESHOLD_=65536`. Summary: **1,419 artifacts, 17 compartments** (14 licence compartments + `metadata` + `web` + `web_mixed`), 16 licences, 1,285 web artifacts, release_id `sig-export-20261204T180051Z-5d698f74`. Tiles: 13 per-compartment archives + `web/tiles/index.json`. Exclusions: 0 refused rows, 0 refused slices. Output: **1,422 files, 4,566,509,027 bytes (4.3G)**; `SHA256SUMS` 150,279 B / 1,421 lines (unsigned: `SIG_RELEASE_MINISIGN_SECRET` is not provisioned). `web/evaluation.json` parses as `sig.resolution-eval/1`. **Peaks: 52.31 GiB container** (20:18:08Z) / host `mem_used` 54,754 MB, swap 0, from 269 samples at a 30 s cadence (GCE-8: 51.87 GiB) (`17-export-launch.txt`, `19-export-run-log.txt`, `19b-sigpg-build-window.txt`, `20-mem-series.txt`, `21-verify-output.txt`) |
| `denominator_count` (D-P37.65a-19) | **PRESENT, numeric on every row**: 61 surface rows carry a prose `denominator`, and all 61 carry an int `denominator_count` (0 missing). Values: `site` **2,894,360**, `corrections` **0**, `research_queue` **243,761**; the 58 `dossiers/*` rows sum to 940,794 (min 18, max 523,453) (`21-verify-output.txt`) |
| manifest | `manifest.json` sha256 **`84d53473e9fcbd8629c3be74daae874605fb7564421e49f349e0ed5707c08bd2`** (466,166 B). It is the same on the VM, in the bucket object and in the local fetch. `SHA256SUMS` sha256 `5dd518ce332463c2b5e8d1cae3825c07f49d1a8fb8d549f06b4d22a5b1a15f32` |
| upload → `gs://zeta-medley-508121-u7-sig-restricted/exports/national/2026-12-04T180051Z/` | **DONE**. Prestate: the target prefix matched no objects (20:23:40Z); the sibling prefixes were the four earlier exports plus GCE-8's `2026-12-01T093744Z/`. Upload: `gcloud storage rsync -r` from the VM as `sig-export-rt`, 20:23:43Z→20:24:07Z @221.9 MiB/s. Poststate: **1,422 objects**, equal to the local file count, and `du -s` = 4,566,509,027 B. The bucket read-back of `manifest.json` and `SHA256SUMS` sha256 match, and `web/evaluation.json` reads back as `sig.resolution-eval/1`, provisional, deferral `D-R6.1-EVAL` (`18-bucket-prestate.txt`, `22-bucket-rsync.txt`, `23-bucket-poststate.txt`) |
| teardown | **DONE**: `sig-export-gce-9` deleted 20:24:39Z→20:25:04Z (rc=0). Poststate `instances list` = `[]` and `disks list` = `[]`, so **0 instances and 0 orphan disks** (`24-teardown.txt`). VM lifetime 17:19:47Z→20:25:04Z |
| `sig-export` Cloud Run job poststate | **unchanged**: gen 10, `Ready`, digest `…7dd590e8`, SA `sig-export-rt`, 4 cpu / 16Gi; spec sha256 `1ef21e4f…` equals the prestate. Its newest execution is from 2026-11-24, so none ran in this leg (`25-job-poststate.txt`) |
| local fetch → `/tmp/sig-export-gce9-out/2026-12-04T180051Z/` | **FULL fetch**. Gate at 20:25:48Z: 21Gi free, export 4.25 GiB, about 16.7Gi projected after the fetch (≥ 8Gi floor). `gcloud storage rsync -r` 20:25:48Z→20:26:50Z @79.6 MiB/s: **1,422 files, 4,566,509,027 B (4.4G on disk)**; `shasum -c SHA256SUMS` 1,421 OK / 0 not-OK; manifest sha256 matches. 17Gi free afterwards (`26-fetch.txt`) |
| retired-identifier scan (authority (2), D-P37.65a-26) | **CLEAN: 0 files with retired identifiers.** The branch's own `RetiredTextScanner` (`uv run` from this worktree at `447e3fbd`) ran over the local fetch, following V12's retired leg (`ops/src/ops/release_verify.py` `check_v12`, reusing its `_V12_BINARY_SUFFIXES` and `_sqlite_text`), 20:27:26Z→20:31:52Z. **1,422 files**: **877** text files scanned, **485** `.gz` members scanned decompressed and **17** `.sqlite` files scanned by their TEXT values, which makes **1,379 scanned**. **43** binary containers (17 `.parquet` + 26 `.pmtiles`) were counted and not decoded. 0 unreadable. **Elapsed 265.8 s**, 1.24 GB peak RSS, run as the only heavy local job (`nice 10`). Output is paths and counts only; no token or value was printed, logged or committed. One difference from V12: text and gzip are streamed in 64 MiB line-aligned chunks to protect host memory. Tokens and phrase n-grams never span a newline, so a zero is exact. Positive control: the same script finds 32 in GCE-8's `web/freshness.json` (`scan_retired.py`, `27-retired-scan.txt`, `27-retired-scan.json`, `27a-scanner-positive-control.txt`) |

## Mutations performed (exact receipts)

| utc | mutation | prestate → poststate |
|---|---|---|
| 17:19:47→17:20:06 | `gcloud compute instances create sig-export-gce-9` (e2-highmem-8, debian-12, 200 GB pd-balanced, SA `sig-export-rt`, scopes cloud-platform, label `purpose=sig-export-gce-9`, us-central1-a) | 0 instances → RUNNING (`04-create.txt`, `05-poststate-instances.txt`) |
| 17:20:31→17:20:47 | VM setup (no GCP mutation): `docker.io` + `jq` apt; `cloud-sql-proxy` v2.18.3; 32 GiB swapfile (`06-vm-setup.txt`) | — |
| 17:20:53→17:22:03 | image `docker save` → ssh `docker load` → `sig-api-export:gce9-447e3fbd` | image absent on VM → present (config `591abe80…`) |
| 17:22:28 | `cloud-sql-proxy` up on `127.0.0.1:5432` (VM SA) | — |
| 17:22:45→17:22:52 | read-only tile + alias pre-flights (no DB) | **PASS** |
| 17:22:59→17:24:34 | read-only labels + PROV-O pre-flights, run 1, **concurrent** | no DB write; **sig-pg OOM-killed a backend at 17:24:34Z**, crash recovery, ready 17:24:36.5Z; both probes lost their connection (not a gate result) |
| 17:24:41→17:26:23 | read-only licence-gate pre-flight | **PASS** |
| 17:26:26→17:28:49 | read-only E2-12 pre-flight | **PASS, 0 violations** |
| 17:29:33→18:00:12 | read-only serial chain: emit-gates (→17:30:48), queue (→17:33:16), labels (→17:37:55), PROV-O (→18:00:12) | no DB write; all **PASS** |
| 18:00:42→18:00:44 | read-only `publication_disposition` count | 0 rows |
| 18:00:51→20:21:41 | `docker run -d sig-export-build`: `python -m exports build --from-spine --dsn postgresql://sig@127.0.0.1:5432/sig --as-of 2026-12-04T18:00:51Z --environment production --out /out/exports/national/2026-12-04T180051Z` (password via `PGPASSWORD` env) | container created → **rc=0**; 1,422 files / 4.3G local on the VM |
| 20:23:43→20:24:07 | `gcloud storage rsync -r /export-out/…/2026-12-04T180051Z gs://…-sig-restricted/exports/national/2026-12-04T180051Z/` | prefix absent → **1,422 objects** |
| 20:24:39→20:25:04 | `gcloud compute instances delete sig-export-gce-9` | RUNNING → **absent**; 0 instances, 0 disks |

Unchanged: the `sig-export` job (spec sha256 matches), bucket policy, IAM, firewall,
authorized networks, Artifact Registry (no push), `registry/`, `sources.toml`,
`licenses.toml` and the alias table. The spine was only read: every session was
`REPEATABLE READ READ ONLY` under `default_transaction_read_only=on`, and no UPDATE,
DELETE or INSERT ran. The one side effect on `sig-pg` was the 17:24:34Z OOM restart
described above. `exports/out/national` was never touched.

## What this leg proved

1. **ADR-256 holds in real export bytes.** A production `build --from-spine` from an
   image carrying #605 emitted 1,422 files with **0** text, gzip or sqlite files that
   `RetiredTextScanner` flags. On GCE-8's export the same scanner finds 32 retired
   identifiers in `web/freshness.json` alone. The per-source freshness aggregates and the
   registry prose are now projected at export. The seventh re-cut authorised by
   `4711867a` (3) has an input that should clear V12's retired leg, subject to V12 itself
   running over the cut's own publish set.
2. **The GCE-7/8 recipe reproduced green on the live spine at `447e3fbd`.** It needed one
   harness change: the DB pre-flights must run serially. sig-pg is a 1 vCPU / 3.75 GB
   instance, and two concurrent heavy reads at `work_mem=2GB` OOM it.
3. **Substrate margin:** the spine grew again (2,894,366 tier-0 claims;
   `claim_binding_detail` 5.06M rows; 263,246 label entities). The build peak was
   **52.31 GiB**, about 10.5 GiB of e2-highmem-8 headroom, with swap 0. Wall time was
   140.8 min.

## Notes for the record

- **Executing identity:** the VM ran as `sig-export-rt` (`cloudsql.client`,
  `secretAccessor` on `sig-pg-password`, `storage.objectUser` on `…-sig-restricted`). The
  image was built under the operator's local Docker and transferred by
  `docker save | ssh docker load`. No IAM change, AR push or other GCP mutation was made
  beyond the one VM and the upload prefix.
- **sig-pg side effect:** the 17:24:34Z OOM restart was caused by this leg's concurrent
  probes. Every session was read-only, so no data was at risk. Other `sig-pg` clients
  connected at that moment would also have been dropped. A future leg should keep DB
  probes serial or drop the probes' `work_mem` from 2GB.
- **Fetch location:** `/tmp/sig-export-gce9-out/2026-12-04T180051Z/` (4.4G on disk, full).
  The leg leaves it in place for the seventh re-cut. `exports/out/national` was never
  touched.
- `D-P37.65a-1` stays OPEN. This leg delivered the objects and the clean scan. The
  seventh re-cut (new as-of → new label, under `99018e1b`) and closeout belong to the
  parent. Promotion stays NOT authorised (D-P37.65b-1).
