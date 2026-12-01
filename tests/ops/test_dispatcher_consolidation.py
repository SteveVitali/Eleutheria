# SPDX-License-Identifier: Apache-2.0
# Copyright (C) 2026 The SIG project. Code is Apache-2.0; data and documentation
# carry per-artifact licences — see LICENSE and docs/2_canonical_design_spec.md §42.
"""P35.1c (ticket 291a) — the dispatcher-consolidation leg-runner.

Offline layer (fixture-verified): ``ops/gcp/dispatcher-consolidation.sh
--check`` plans the whole contract order (prestate → deploy → verify →
retire → proof) with no ADC and no network, and the closed sets are
drift-checked against ``ops/cadence.toml`` — an uncovered row, a widened
list, a bad disposition, a protected collision or a missing ``[dispatcher]``
each refuse (exit 2, never reconciled). Under a stub ``gcloud`` the apply
legs verify name-checked deletes (an unlisted trigger is never touched, a
trigger pointing at an unexpected job stops the sweep) and the window / ADC
/ author gates. The production run itself is window-gated (a weekday
14:00–20:00Z slot; exit 42) and stays queued — these tests run the
fail-closed checks only.
"""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "ops" / "gcp" / "dispatcher-consolidation.sh"
SCHED_OPS = REPO_ROOT / "ops" / "gcp" / "scheduled-ops.sh"
CADENCE = REPO_ROOT / "ops" / "cadence.toml"
PROJECT = "sig-test-project"
REGION = "us-central1"

# Clock values injected as SIG_CONSOL_NOW — they reproduce the contract
# window offline; no apply ever runs against real infrastructure.
IN_WINDOW = "2026-10-15T15:00:00Z"  # a Thursday inside 14:00–20:00Z
SATURDAY = "2026-10-10T15:00:00Z"
EARLY = "2026-10-15T09:00:00Z"  # a weekday before 14:00Z


def _env(**extra: str) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k not in {"SIG_GCP_PROJECT"}}
    env.pop("GOOGLE_APPLICATION_CREDENTIALS", None)
    env["CLOUDSDK_CONFIG"] = "/nonexistent-sig-adc"
    env["SIG_GCP_PROJECT"] = PROJECT
    env.update(extra)
    return env


def _run(*args: str, **env: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", str(SCRIPT), *args],
        capture_output=True,
        text=True,
        check=False,
        env=_env(**env),
        cwd=str(REPO_ROOT),
    )


def _mutated_cadence(tmp_path: Path, mutate) -> Path:
    out = tmp_path / "cadence.toml"
    out.write_text(mutate(CADENCE.read_text(encoding="utf-8")), encoding="utf-8")
    return out


def _stub_gcloud(tmp_path: Path, *, wrong_target: str | None = None) -> Path:
    """A canned gcloud: ADC token; scheduler describe reads a per-name target
    file (``target-<sched>`` holds the job the trigger's httpTarget points at)
    and tracks deletions under ``deleted-<sched>``; everything else is a
    no-op capture into the stub log.
    """
    bindir = tmp_path / "bin"
    statedir = tmp_path / "gcloud-state"
    bindir.mkdir()
    statedir.mkdir()
    (bindir / "gcloud").write_text(
        """#!/usr/bin/env bash
set -u
echo "GCLOUD $*" >> "${GCLOUD_STUB_LOG}"
case "${1:-} ${2:-} ${3:-}" in
  "auth application-default print-access-token") echo stub-token; exit 0 ;;
  "scheduler jobs describe"*)
    name="${4:-}"
    [ -f "${GCLOUD_STUB_STATE}/deleted-${name}" ] && { echo "NOT_FOUND" >&2; exit 1; }
    [ -f "${GCLOUD_STUB_STATE}/absent-${name}" ] && { echo "NOT_FOUND" >&2; exit 1; }
    target="$(cat "${GCLOUD_STUB_STATE}/target-${name}" 2>/dev/null || echo "${name}")"
    sched="0 0 0 0 0"
    oauth=""
    if [ "${name}" = "sig-sched-due" ]; then
      sched="13 * * * *"
      oauth=',"oauthToken":{"serviceAccountEmail":"sig-scheduler@sig-test-project.iam.gserviceaccount.com"}'
    fi
    fmt=""
    for a in "$@"; do [ "${a}" = "yaml" ] && fmt="yaml"; done
    state="$(cat "${GCLOUD_STUB_STATE}/state-${name}" 2>/dev/null || echo ENABLED)"
    if [ "${fmt}" = "yaml" ]; then
      printf 'name: %s\\nschedule: "%s"\\nhttpTarget:\\n  uri: https://x/jobs/%s:run\\n' \
        "${name}" "${sched}" "${target}"
    else
      printf '{"name":"%s","schedule":"%s","state":"%s"' \
        "${name}" "${sched}" "${state}"
      printf ',"httpTarget":{"uri":"https://x/jobs/%s:run","httpMethod":"POST"%s}}\\n' \
        "${target}" "${oauth}"
    fi
    exit 0 ;;
  "scheduler jobs delete"*)
    name="${4:-}"
    touch "${GCLOUD_STUB_STATE}/deleted-${name}"
    exit 0 ;;
  "scheduler jobs pause"*) echo PAUSED > "${GCLOUD_STUB_STATE}/state-${4:-}"; exit 0 ;;
  "scheduler jobs resume"*) echo ENABLED > "${GCLOUD_STUB_STATE}/state-${4:-}"; exit 0 ;;
  "scheduler jobs list"*)
    # value(name): the live set = sig-sched-due + probe + every seeded
    # target-<name> trigger not deleted/absent (the pending retirements).
    case "$*" in
      *"value(name)"*)
        for n in sig-sched-due sig-sched-probe; do
          [ -f "${GCLOUD_STUB_STATE}/absent-${n}" ] || echo "projects/p/locations/l/jobs/${n}"
        done
        for f in "${GCLOUD_STUB_STATE}"/target-*; do
          [ -e "${f}" ] || continue
          n="${f##*/target-}"
          [ -f "${GCLOUD_STUB_STATE}/deleted-${n}" ] && continue
          [ -f "${GCLOUD_STUB_STATE}/absent-${n}" ] && continue
          echo "projects/p/locations/l/jobs/${n}"
        done
        exit 0 ;;
    esac
    printf '[{"name":"projects/p/locations/l/jobs/sig-sched-due"},'
    printf '{"name":"projects/p/locations/l/jobs/sig-sched-probe"}]\\n'
    exit 0 ;;
  "scheduler jobs create"*) exit 0 ;;
  "scheduler jobs update"*) exit 0 ;;
  "run jobs describe"*)
    printf '{"spec":{"template":{"spec":{"template":{"spec":{'
    printf '"serviceAccountName":"sig-ingest-rt@sig-test-project.iam.gserviceaccount.com",'
    printf '"containers":[{"image":"img@sha256:%064d",' 0
    printf '"args":["-c","exec sig-ops dispatch-due"]}]}}}}}}\\n'
    exit 0 ;;
  "run jobs list"*) echo '[]'; exit 0 ;;
  "run jobs deploy"*) exit 0 ;;
  "run jobs delete"*) exit 0 ;;
  "run jobs execute"*) exit 0 ;;
  "run jobs add-iam-policy-binding"*) exit 0 ;;
  "storage cp"*)
    # An upload from stdin (`storage cp - gs://…`) drains its pipe.
    [ "${3:-}" = "-" ] && cat > /dev/null
    echo '{}'; exit 0 ;;
  "storage buckets get-iam-policy"*|"storage buckets add-iam-policy-binding"*|\
  "storage buckets remove-iam-policy-binding"*)
    # The bucket policy: one JSON binding per line under bucket-bindings.jsonl.
    # `iam-noop` makes an add not persist (the read-back refusal path); a
    # remove of an absent binding fails like gcloud does.
    python3 - "${GCLOUD_STUB_STATE}" "$@" <<'PY'
import json
import os
import sys

state, args = sys.argv[1], sys.argv[2:]
path = os.path.join(state, "bucket-bindings.jsonl")
rows = []
if os.path.exists(path):
    rows = [json.loads(ln) for ln in open(path) if ln.strip()]
verb = args[2]
if verb == "get-iam-policy":
    print(json.dumps({"bindings": [
        {"role": r["role"], "members": [r["member"]], "condition": r["condition"]}
        for r in rows
    ]}))
    sys.exit(0)
opt = {}
for a in args[3:]:
    if a.startswith("--") and "=" in a:
        k, _, v = a[2:].partition("=")
        opt[k] = v
cond = dict(kv.partition("=")[::2] for kv in opt.get("condition", "").split(","))
row = {"role": opt.get("role"), "member": opt.get("member"), "condition": cond}
if verb == "add-iam-policy-binding":
    if not os.path.exists(os.path.join(state, "iam-noop")) and row not in rows:
        rows.append(row)
elif row in rows:
    rows.remove(row)
else:
    print("ERROR: binding not found", file=sys.stderr)
    sys.exit(1)
with open(path, "w") as fh:
    fh.write("".join(json.dumps(r) + "\\n" for r in rows))
PY
    exit $? ;;
esac
exit 0
""",
        encoding="utf-8",
    )
    (bindir / "gcloud").chmod(0o755)
    if wrong_target:
        (statedir / f"target-{wrong_target}").write_text("sig-ingest-impostor")
    return bindir, statedir


def _apply_env(tmp_path: Path, **extra: str) -> dict[str, str]:
    bindir, _statedir = _stub_gcloud(tmp_path)
    env = _env(
        SIG_CONSOL_NOW=IN_WINDOW,
        SIG_CONSOL_AUTHOR="operator-test",
        SIG_JOB_IMAGE=f"{REGION}-docker.pkg.dev/{PROJECT}/sig/sig-api@sha256:{'a' * 64}",
        PATH=f"{bindir}:{os.environ['PATH']}",
        GCLOUD_STUB_LOG=str(tmp_path / "gcloud.log"),
        GCLOUD_STUB_STATE=str(tmp_path / "gcloud-state"),
        SIG_CONSOL_IAM_SETTLE_S="0",
        **extra,
    )
    return env


def _retired_names() -> list[str]:
    """The disposition=retired names on the committed contract."""
    import tomllib

    doc = tomllib.loads(CADENCE.read_text())
    return sorted(r["name"] for r in doc["retire_triggers"] if r.get("disposition") == "retired")


def _targets_map() -> dict[str, str]:
    """scheduler → job for the retired rows (the pre-delete target check)."""
    import tomllib

    doc = tomllib.loads(CADENCE.read_text())
    retired = {r["name"] for r in doc["retire_triggers"] if r.get("disposition") == "retired"}
    return {
        row["scheduler"]: row["job"]
        for row in doc["sources"] + doc["batches"]
        if row["scheduler"] in retired
    }


# --- the check plan -------------------------------------------------------------


def test_check_plans_the_whole_contract_order(tmp_path: Path) -> None:
    ev = tmp_path / "ev"
    proc = _run("--check", "--evidence-dir", str(ev))
    assert proc.returncode == 0, proc.stderr + proc.stdout
    out = proc.stdout
    assert "check OK" in out
    # The closed-set banner names every retired trigger with its target job.
    for name, job in _targets_map().items():
        assert f"retire: {name} → was /jobs/{job}:run" in out
    assert "keep (pin, enabled): sig-sched-camreg-batch-05" in out
    # ADR-255: the paused seats are named as such (absent live is their posture).
    assert "keep (pin, paused): sig-sched-dot-511-fl" in out
    assert "dispatcher: sig-sched-due ← sig-sched-due ('13 * * * *'" in out
    # Every leg plans: prestate → deploy → verify → retire → proof.
    plans = [ln for ln in out.splitlines() if ln.startswith("PLAN:")]
    joined = "\n".join(plans)
    assert "scheduler jobs list" in joined and "run jobs list" in joined
    assert "run jobs deploy sig-sched-due" in joined
    assert "run invoker" in joined.lower().replace("_", " ") or "run.invoker" in joined
    assert "scheduler jobs create http sig-sched-due" in joined
    assert "run jobs execute sig-sched-due" in joined  # the staged dry-run
    # ADR-255: the declaration bundle is published before the dispatcher runs,
    # the trigger is held paused until retire, and resume enables it after.
    assert "--emit-declared" in joined
    assert "scheduler jobs pause sig-sched-due" in joined
    assert "scheduler jobs resume sig-sched-due" in joined
    assert joined.index("assert uri targets") < joined.index("scheduler jobs resume sig-sched-due")
    # The retire leg plans a describe→target-check→delete per retired name —
    # and only those names.
    retire_plans = [ln for ln in plans if "assert uri targets" in ln]
    assert len(retire_plans) == len(_retired_names()) == 89
    # Proof plans the poststate list + the closing live-diff.
    assert "post/scheduler-jobs.json" in joined
    assert "live-diff" in joined
    assert "leg order: prestate → deploy → verify → retire → resume → proof" in out
    assert (ev / "check-targets.txt").is_file()


def test_check_mode_needs_no_adc_or_project(tmp_path: Path) -> None:
    env = _env()
    env.pop("SIG_GCP_PROJECT")
    proc = subprocess.run(
        ["bash", str(SCRIPT), "--check", "--evidence-dir", str(tmp_path / "ev")],
        capture_output=True,
        text=True,
        check=False,
        env=env,
        cwd=str(REPO_ROOT),
    )
    assert proc.returncode == 0, proc.stderr
    assert "PLAN:" in proc.stdout and "check OK" in proc.stdout


def test_rollback_check_mode_prints_the_declared_map(tmp_path: Path) -> None:
    proc = _run("--check", "rollback", "--evidence-dir", str(tmp_path / "ev"))
    assert proc.returncode == 0, proc.stderr
    out = proc.stdout
    assert "scheduler jobs delete sig-sched-due" in out
    assert "run jobs delete sig-sched-due" in out
    assert "per-source" in out


# --- closed-set drift refuses ----------------------------------------------------


def test_uncovered_row_refuses(tmp_path: Path) -> None:
    victim = _retired_names()[0]
    # Remove the whole [[retire_triggers]] block for `victim`.
    block_re = re.compile(
        rf'\n\[\[retire_triggers\]\]\nname = "{re.escape(victim)}"'
        rf".*?(?=\n\[\[retire_triggers\]\]|\Z)",
        re.S,
    )
    mutated = _mutated_cadence(tmp_path, lambda t: block_re.sub("\n", t))
    proc = _run("--check", SIG_CONSOL_CADENCE_TOML=str(mutated))
    assert proc.returncode == 2
    assert "not on [[retire_triggers]]" in proc.stderr or "count" in proc.stderr


def test_widened_list_refuses(tmp_path: Path) -> None:
    # Flipping the kept pin to retired widens the count 89 → 90 — a refusal,
    # never a silent scope change.
    mutated = _mutated_cadence(
        tmp_path,
        lambda t: t.replace('disposition = "kept-declared-pin"', 'disposition = "retired"', 1),
    )
    proc = _run("--check", SIG_CONSOL_CADENCE_TOML=str(mutated))
    assert proc.returncode == 2
    assert "count" in proc.stderr


def test_bad_disposition_refuses(tmp_path: Path) -> None:
    mutated = _mutated_cadence(
        tmp_path,
        lambda t: t.replace('disposition = "kept-manual"', 'disposition = "maybe"', 1),
    )
    proc = _run("--check", SIG_CONSOL_CADENCE_TOML=str(mutated))
    assert proc.returncode == 2


def test_missing_reason_refuses(tmp_path: Path) -> None:
    text = CADENCE.read_text()
    idx = text.index('disposition = "retired"')
    end = text.index("\n", text.index("reason", idx)) + 1
    mutated = _mutated_cadence(tmp_path, lambda t: t[:idx] + t[end:])
    proc = _run("--check", SIG_CONSOL_CADENCE_TOML=str(mutated))
    assert proc.returncode == 2
    assert "reason" in proc.stderr


def _extra_retire_row(name: str) -> str:
    return f'\n[[retire_triggers]]\nname = "{name}"\ndisposition = "retired"\nreason = "x"\n'


def test_non_cadence_name_refuses(tmp_path: Path) -> None:
    mutated = _mutated_cadence(tmp_path, lambda t: t + _extra_retire_row("sig-sched-invented"))
    proc = _run("--check", SIG_CONSOL_CADENCE_TOML=str(mutated))
    assert proc.returncode == 2
    assert "sig-sched-invented" in proc.stderr


def test_protected_collision_refuses(tmp_path: Path) -> None:
    mutated = _mutated_cadence(tmp_path, lambda t: t + _extra_retire_row("sig-sched-probe"))
    proc = _run("--check", SIG_CONSOL_CADENCE_TOML=str(mutated))
    assert proc.returncode == 2
    assert "protected" in proc.stderr


def test_missing_dispatcher_table_refuses(tmp_path: Path) -> None:
    text = CADENCE.read_text()
    start = text.index("[dispatcher]")
    end = text.index("[[retire_triggers]]")
    mutated = _mutated_cadence(tmp_path, lambda t: t[:start] + t[end:])
    proc = _run("--check", SIG_CONSOL_CADENCE_TOML=str(mutated))
    assert proc.returncode == 2
    assert "[dispatcher]" in proc.stderr


# --- the gates -------------------------------------------------------------------


def test_apply_outside_window_queues_42(tmp_path: Path) -> None:
    for now in (SATURDAY, EARLY):
        proc = _run(
            "--apply",
            "retire",
            "--evidence-dir",
            str(tmp_path / "ev"),
            SIG_CONSOL_NOW=now,
        )
        assert proc.returncode == 42, (now, proc.stdout)
        assert "QUEUED" in proc.stdout


def test_apply_in_window_needs_adc(tmp_path: Path) -> None:
    proc = _run(
        "--apply",
        "retire",
        "--evidence-dir",
        str(tmp_path / "ev"),
        SIG_CONSOL_NOW=IN_WINDOW,
    )
    assert proc.returncode == 3
    assert "gate pending" in proc.stderr or "gcloud" in proc.stderr


def test_apply_in_window_needs_the_recorded_author(tmp_path: Path) -> None:
    env = _apply_env(tmp_path)
    env.pop("SIG_CONSOL_AUTHOR")
    proc = subprocess.run(
        ["bash", str(SCRIPT), "--apply", "retire", "--evidence-dir", str(tmp_path / "ev")],
        capture_output=True,
        text=True,
        check=False,
        env=env,
        cwd=str(REPO_ROOT),
    )
    assert proc.returncode == 42
    assert "SIG_CONSOL_AUTHOR" in proc.stdout


def test_retire_refuses_without_the_recorded_prestate(tmp_path: Path) -> None:
    proc = subprocess.run(
        ["bash", str(SCRIPT), "--apply", "retire", "--evidence-dir", str(tmp_path / "ev")],
        capture_output=True,
        text=True,
        check=False,
        env=_apply_env(tmp_path),
        cwd=str(REPO_ROOT),
    )
    assert proc.returncode == 2
    assert "prestate" in proc.stderr


def test_retire_refuses_without_the_verified_dispatcher(tmp_path: Path) -> None:
    ev = tmp_path / "ev"
    (ev / "pre").mkdir(parents=True)
    (ev / "pre" / "date-start.txt").write_text("2026-10-15T15:00:00Z\n")
    proc = subprocess.run(
        ["bash", str(SCRIPT), "--apply", "retire", "--evidence-dir", str(ev)],
        capture_output=True,
        text=True,
        check=False,
        env=_apply_env(tmp_path),
        cwd=str(REPO_ROOT),
    )
    assert proc.returncode == 2
    assert "verified dispatcher" in proc.stderr


# --- stubbed apply legs ----------------------------------------------------------


def _seed_apply_prereqs(tmp_path: Path) -> tuple[Path, dict[str, str]]:
    """pre/ + verify/ markers plus the per-trigger target map the stub reads."""
    ev = tmp_path / "ev"
    (ev / "pre").mkdir(parents=True)
    (ev / "verify").mkdir(parents=True)
    (ev / "pre" / "date-start.txt").write_text("2026-10-15T15:00:00Z\n")
    (ev / "verify" / "verified.txt").write_text("2026-10-15T15:05:00Z\n")
    env = _apply_env(tmp_path)
    statedir = tmp_path / "gcloud-state"
    for sched, job in _targets_map().items():
        (statedir / f"target-{sched}").write_text(job)
    kept = statedir / "target-sig-sched-camreg-batch-05"
    kept.write_text("sig-ingest-camreg-batch-05")
    return ev, env


def test_retire_leg_is_name_checked_describe_first(tmp_path: Path) -> None:
    ev, env = _seed_apply_prereqs(tmp_path)
    proc = subprocess.run(
        ["bash", str(SCRIPT), "--apply", "retire", "--evidence-dir", str(ev)],
        capture_output=True,
        text=True,
        check=False,
        env=env,
        cwd=str(REPO_ROOT),
    )
    assert proc.returncode == 0, proc.stderr + proc.stdout
    log = (tmp_path / "gcloud.log").read_text()
    retired = _retired_names()
    deletes = re.findall(r"GCLOUD scheduler jobs delete (\S+)", log)
    assert sorted(deletes) == retired == sorted(_targets_map())
    for name in retired:
        assert log.index(f"scheduler jobs describe {name}") < log.index(
            f"scheduler jobs delete {name}"
        ), name
        assert (ev / "retire" / f"pre-{name}.json").is_file()
        assert (ev / "retire" / f"pre-{name}.yaml").is_file()
    retired_txt = (ev / "retire" / "retired.txt").read_text()
    assert retired_txt.count("deleted") == len(retired)
    # The kept pin was VERIFIED, never deleted; nothing else was mutated.
    assert "scheduler jobs delete sig-sched-camreg-batch-05" not in log
    assert "keep-list: sig-sched-camreg-batch-05 live" in proc.stdout
    for verb in ("run jobs delete", "scheduler jobs create", "jobs execute"):
        assert verb not in log
    assert (ev / "sha256s.txt").is_file()


def test_retire_leg_records_an_already_absent_trigger(tmp_path: Path) -> None:
    ev, env = _seed_apply_prereqs(tmp_path)
    statedir = tmp_path / "gcloud-state"
    victim = _retired_names()[0]
    (statedir / f"absent-{victim}").touch()
    proc = subprocess.run(
        ["bash", str(SCRIPT), "--apply", "retire", "--evidence-dir", str(ev)],
        capture_output=True,
        text=True,
        check=False,
        env=env,
        cwd=str(REPO_ROOT),
    )
    assert proc.returncode == 0, proc.stderr + proc.stdout
    assert f"{victim}: already absent" in proc.stdout
    retired_txt = (ev / "retire" / "retired.txt").read_text()
    assert f"absent {victim}" in retired_txt


def test_retire_leg_refuses_a_trigger_on_an_unexpected_job(tmp_path: Path) -> None:
    ev, env = _seed_apply_prereqs(tmp_path)
    statedir = tmp_path / "gcloud-state"
    victim = _retired_names()[0]
    (statedir / f"target-{victim}").write_text("sig-ingest-impostor")
    proc = subprocess.run(
        ["bash", str(SCRIPT), "--apply", "retire", "--evidence-dir", str(ev)],
        capture_output=True,
        text=True,
        check=False,
        env=env,
        cwd=str(REPO_ROOT),
    )
    assert proc.returncode == 2
    assert "never deleted" in proc.stderr
    # The sweep stopped AT the bad trigger — the impostor trigger was not deleted.
    log = (tmp_path / "gcloud.log").read_text()
    assert f"scheduler jobs delete {victim}" not in log


def test_retire_leg_refuses_an_absent_kept_pin(tmp_path: Path) -> None:
    ev, env = _seed_apply_prereqs(tmp_path)
    (tmp_path / "gcloud-state" / "absent-sig-sched-camreg-batch-05").touch()
    proc = subprocess.run(
        ["bash", str(SCRIPT), "--apply", "retire", "--evidence-dir", str(ev)],
        capture_output=True,
        text=True,
        check=False,
        env=env,
        cwd=str(REPO_ROOT),
    )
    assert proc.returncode == 2
    assert "kept-declared-pin" in proc.stderr


def test_verify_leg_stages_the_dry_run_execution(tmp_path: Path) -> None:
    ev, env = _seed_apply_prereqs(tmp_path)
    proc = subprocess.run(
        ["bash", str(SCRIPT), "--apply", "verify", "--evidence-dir", str(ev)],
        capture_output=True,
        text=True,
        check=False,
        env=env,
        cwd=str(REPO_ROOT),
    )
    assert proc.returncode == 0, proc.stderr + proc.stdout
    log = (tmp_path / "gcloud.log").read_text()
    assert "run jobs execute sig-sched-due" in log
    assert "--dry-run" in log
    assert (ev / "verify" / "verified.txt").is_file()
    assert (ev / "verify" / "execute.txt").is_file()


def test_deploy_leg_binds_the_due_invokers(tmp_path: Path) -> None:
    ev, env = _seed_apply_prereqs(tmp_path)
    # Pre-consolidation live state: the dispatcher trigger does not exist
    # yet — the deploy must take the create path.
    (tmp_path / "gcloud-state" / "absent-sig-sched-due").touch()
    proc = subprocess.run(
        ["bash", str(SCRIPT), "--apply", "deploy", "--evidence-dir", str(ev)],
        capture_output=True,
        text=True,
        check=False,
        env=env,
        cwd=str(REPO_ROOT),
    )
    assert proc.returncode == 0, proc.stderr + proc.stdout
    log = (tmp_path / "gcloud.log").read_text()
    assert "run jobs deploy sig-sched-due" in log
    # Scheduler OIDC invoker on the dispatcher itself.
    assert re.search(r"add-iam-policy-binding sig-sched-due .*sig-scheduler@sig-test-project", log)
    # One due-invoker binding per non-paused retired job — and only those.
    # (run-job invoker bindings only — the bucket grants are asserted below)
    binds = re.findall(
        r"run jobs add-iam-policy-binding (\S+) .*serviceAccount:sig-ingest-rt@", log
    )
    due_jobs = {
        j
        for s, j in _targets_map().items()
        # the paused rows' jobs are never dispatcher-dispatched
    }
    import tomllib

    doc = tomllib.loads(CADENCE.read_text())
    retired = {r["name"] for r in doc["retire_triggers"] if r.get("disposition") == "retired"}
    due_jobs = {
        row["job"]
        for row in doc["sources"] + doc["batches"]
        if row["scheduler"] in retired and row.get("state", "enabled") != "paused"
    }
    assert set(binds) == due_jobs
    assert "scheduler jobs create http sig-sched-due" in log


# --- scheduled-ops.sh under both shapes ----------------------------------------


def test_scheduled_ops_check_consolidated_plans_the_dispatcher(tmp_path: Path) -> None:
    proc = subprocess.run(
        ["bash", str(SCHED_OPS), "--check"],
        capture_output=True,
        text=True,
        check=False,
        env=_env(),
        cwd=str(REPO_ROOT),
    )
    assert proc.returncode == 0, proc.stderr + proc.stdout
    out = proc.stdout
    assert "due dispatcher" in out
    assert "run jobs deploy sig-sched-due" in out
    assert "scheduler jobs create http sig-sched-due" in out
    # Consolidated shape: per-row triggers are reported as retired, never
    # reconciled — no `create http sig-sched-<row>` for a retired name.
    creates = re.findall(r"scheduler jobs create http (\S+)", out)
    retired = set(_retired_names())
    assert not retired & set(creates), retired & set(creates)


def test_scheduled_ops_check_per_source_restores_row_triggers(tmp_path: Path) -> None:
    proc = subprocess.run(
        ["bash", str(SCHED_OPS), "--check", "--shape", "per-source"],
        capture_output=True,
        text=True,
        check=False,
        env=_env(),
        cwd=str(REPO_ROOT),
    )
    assert proc.returncode == 0, proc.stderr + proc.stdout
    out = proc.stdout
    assert "shape: per-source" in out
    assert "due dispatcher" not in out
    # Every non-paused retired row's trigger is back on the create list —
    # except `existing = true` rows (muckrock, P25.7), which get the
    # verify-or-recreate plan (the rollback map recreates them from the
    # cadence row when the consolidation deleted them).
    import tomllib

    doc = tomllib.loads(CADENCE.read_text())
    retired = {r["name"] for r in doc["retire_triggers"] if r.get("disposition") == "retired"}
    creates = set(re.findall(r"scheduler jobs create http (\S+)", out))
    missing = {
        row["scheduler"]
        for row in doc["sources"] + doc["batches"]
        if row["scheduler"] in retired
        and row.get("state", "enabled") != "paused"
        and not row.get("existing")
    } - creates
    assert not missing, missing
    # The existing row's rollback plan is present and honest.
    assert re.search(
        r"verify sig-sched-muckrock .*recreate from the cadence row if absent",
        out,
    )


# --- ADR-255: no double dispatch, keep-list pre-flight ---------------------------


def _consol(tmp_path: Path, env: dict[str, str], *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", str(SCRIPT), *args],
        capture_output=True,
        text=True,
        check=False,
        env=env,
        cwd=str(REPO_ROOT),
    )


def test_deploy_publishes_the_bundle_and_holds_the_trigger_paused(tmp_path: Path) -> None:
    ev, env = _seed_apply_prereqs(tmp_path)
    (tmp_path / "gcloud-state" / "absent-sig-sched-due").touch()
    proc = _consol(tmp_path, env, "--apply", "deploy", "--evidence-dir", str(ev))
    assert proc.returncode == 0, proc.stderr + proc.stdout
    log = (tmp_path / "gcloud.log").read_text()
    # The declaration bundle lands before the dispatcher job is deployed.
    assert "storage cp" in log and "ops/declared/live-diff.json" in log
    assert log.index("storage cp") < log.index("run jobs deploy sig-sched-due")
    assert (ev / "deploy" / "declared-bundle.json").is_file()
    # Retired per-row triggers are still live → the dispatcher trigger is paused.
    assert "scheduler jobs pause sig-sched-due" in log
    assert log.index("scheduler jobs create http sig-sched-due") < log.index(
        "scheduler jobs pause sig-sched-due"
    )
    assert "held PAUSED" in proc.stdout


def test_resume_refuses_without_a_recorded_retire(tmp_path: Path) -> None:
    ev, env = _seed_apply_prereqs(tmp_path)
    proc = _consol(tmp_path, env, "--apply", "resume", "--evidence-dir", str(ev))
    assert proc.returncode == 2
    assert "no recorded retire" in proc.stderr
    assert "scheduler jobs resume" not in (tmp_path / "gcloud.log").read_text()


def test_resume_refuses_while_a_retired_trigger_is_live(tmp_path: Path) -> None:
    ev, env = _seed_apply_prereqs(tmp_path)
    (ev / "retire").mkdir()
    (ev / "retire" / "retired.txt").write_text("deleted x y\n")
    proc = _consol(tmp_path, env, "--apply", "resume", "--evidence-dir", str(ev))
    assert proc.returncode == 2
    assert "double-dispatch" in proc.stderr
    assert "scheduler jobs resume" not in (tmp_path / "gcloud.log").read_text()


def test_retire_then_resume_enables_the_dispatcher(tmp_path: Path) -> None:
    ev, env = _seed_apply_prereqs(tmp_path)
    (tmp_path / "gcloud-state" / "state-sig-sched-due").write_text("PAUSED")
    retire = _consol(tmp_path, env, "--apply", "retire", "--evidence-dir", str(ev))
    assert retire.returncode == 0, retire.stderr + retire.stdout
    proc = _consol(tmp_path, env, "--apply", "resume", "--evidence-dir", str(ev))
    assert proc.returncode == 0, proc.stderr + proc.stdout
    assert "scheduler jobs resume sig-sched-due" in (tmp_path / "gcloud.log").read_text()
    assert "ENABLED" in proc.stdout


def test_absent_paused_seat_is_recorded_not_refused(tmp_path: Path) -> None:
    ev, env = _seed_apply_prereqs(tmp_path)
    (tmp_path / "gcloud-state" / "absent-sig-sched-dot-511-fl").touch()
    proc = _consol(tmp_path, env, "--apply", "retire", "--evidence-dir", str(ev))
    assert proc.returncode == 0, proc.stderr + proc.stdout
    assert "sig-sched-dot-511-fl absent — a paused seat never deployed" in proc.stdout


def test_all_refuses_an_absent_enabled_pin_before_any_mutation(tmp_path: Path) -> None:
    _ev, env = _seed_apply_prereqs(tmp_path)
    (tmp_path / "gcloud-state" / "absent-sig-sched-camreg-batch-05").touch()
    proc = _consol(tmp_path, env, "--apply", "all", "--evidence-dir", str(tmp_path / "ev2"))
    assert proc.returncode == 2
    assert "kept-declared-pin" in proc.stderr
    log = (tmp_path / "gcloud.log").read_text()
    for verb in (
        "run jobs deploy",
        "scheduler jobs create",
        "scheduler jobs delete",
        "storage cp",
        "storage buckets add-iam-policy-binding",
    ):
        assert verb not in log, verb


def test_scheduled_ops_check_plans_the_paused_hold(tmp_path: Path) -> None:
    proc = subprocess.run(
        ["bash", str(SCHED_OPS), "--check"],
        capture_output=True,
        text=True,
        check=False,
        env=_env(),
        cwd=str(REPO_ROOT),
    )
    assert proc.returncode == 0, proc.stderr + proc.stdout
    assert "scheduler jobs pause sig-sched-due" in proc.stdout


# --- the dispatcher's conditioned bucket grants (2026-11-30 403 fix) ---------------
# `sig-ops dispatch-due` (--dry-run included) GETs the declaration bundle under
# ops/declared/ and POSTs one new run row under ops/runs/_dispatcher/ on the
# restricted bucket — the dispatcher SA gets exactly those two prefix-scoped
# grants, nothing broader.

DUE_SA = f"sig-ingest-rt@{PROJECT}.iam.gserviceaccount.com"
BUCKET = f"{PROJECT}-sig-restricted"
GRANTS = {
    "roles/storage.objectViewer": (
        "dispatcher-reads-declared",
        f'resource.name.startsWith("projects/_/buckets/{BUCKET}/objects/ops/declared/")',
    ),
    "roles/storage.objectCreator": (
        "dispatcher-writes-runs",
        f'resource.name.startsWith("projects/_/buckets/{BUCKET}/objects/ops/runs/_dispatcher/")',
    ),
}


def _plan_grants(plans: list[str], verb: str) -> dict[str, str]:
    """role → the condition PLAN line following each storage `verb` line."""
    out: dict[str, str] = {}
    for i, ln in enumerate(plans):
        if f"storage buckets {verb} gs://{BUCKET}" not in ln:
            continue
        assert f"--member=serviceAccount:{DUE_SA}" in ln, ln
        m = re.search(r"--role=(\S+)", ln)
        assert m, ln
        role = m.group(1)
        assert role not in out, f"{role} planned twice"
        out[role] = plans[i + 1]
    return out


def test_check_deploy_plans_the_two_conditioned_grants_before_verify(tmp_path: Path) -> None:
    proc = _run("--check", "--evidence-dir", str(tmp_path / "ev"))
    assert proc.returncode == 0, proc.stderr + proc.stdout
    plans = [ln for ln in proc.stdout.splitlines() if ln.startswith("PLAN:")]
    grants = _plan_grants(plans, "add-iam-policy-binding")
    # Exactly the two roles — nothing broader (no objectUser/objectAdmin, no
    # unconditioned binding).
    assert set(grants) == set(GRANTS)
    for role, (title, expr) in GRANTS.items():
        assert f"--condition=expression={expr},title={title}" in grants[role], grants[role]
    storage_binds = [ln for ln in plans if "storage buckets add-iam-policy-binding" in ln]
    assert len(storage_binds) == 2
    # The grants land inside the deploy leg, before the verify leg's staged run.
    joined = "\n".join(plans)
    first_grant = joined.index("storage buckets add-iam-policy-binding")
    assert first_grant < joined.index("run jobs execute sig-sched-due")
    assert joined.index("bucket-iam-before.json") < first_grant
    assert first_grant < joined.index("bucket-iam-after.json")


def test_rollback_check_removes_the_conditioned_grants(tmp_path: Path) -> None:
    proc = _run("--check", "rollback", "--evidence-dir", str(tmp_path / "ev"))
    assert proc.returncode == 0, proc.stderr
    plans = [ln for ln in proc.stdout.splitlines() if ln.startswith("PLAN:")]
    removes = _plan_grants(plans, "remove-iam-policy-binding")
    assert set(removes) == set(GRANTS)
    for role, (title, expr) in GRANTS.items():
        assert f"--condition=expression={expr},title={title}" in removes[role], removes[role]
    assert "add-iam-policy-binding" not in proc.stdout


def _bindings(tmp_path: Path) -> list[dict]:
    import json

    path = tmp_path / "gcloud-state" / "bucket-bindings.jsonl"
    if not path.exists():
        return []
    return [json.loads(ln) for ln in path.read_text().splitlines() if ln.strip()]


def test_deploy_grants_then_verify_passes_on_the_live_paused_state(tmp_path: Path) -> None:
    # The 2026-11-30 live state: the dispatcher job + trigger already exist
    # (trigger PAUSED, retired per-row triggers still live), the bundle is
    # published, and the dispatcher SA holds no bucket grant. Re-running
    # deploy → verify must add the grants before the staged dry-run.
    ev, env = _seed_apply_prereqs(tmp_path)
    (ev / "verify" / "verified.txt").unlink()
    (tmp_path / "gcloud-state" / "state-sig-sched-due").write_text("PAUSED")
    deploy = _consol(tmp_path, env, "--apply", "deploy", "--evidence-dir", str(ev))
    assert deploy.returncode == 0, deploy.stderr + deploy.stdout
    verify = _consol(tmp_path, env, "--apply", "verify", "--evidence-dir", str(ev))
    assert verify.returncode == 0, verify.stderr + verify.stdout
    log = (tmp_path / "gcloud.log").read_text()
    assert "scheduler jobs update http sig-sched-due" in log  # the existing trigger
    binds = _bindings(tmp_path)
    assert len(binds) == 2
    for b in binds:
        title, expr = GRANTS[b["role"]]
        assert b["member"] == f"serviceAccount:{DUE_SA}"
        assert b["condition"]["title"] == title
        assert b["condition"]["expression"] == expr
    adds = [m.start() for m in re.finditer(r"storage buckets add-iam-policy-binding", log)]
    assert len(adds) == 2
    assert max(adds) < log.index("run jobs deploy sig-sched-due")
    assert max(adds) < log.index("run jobs execute sig-sched-due")
    for f in ("bucket-iam-before.json", "bucket-iam-after.json"):
        assert (ev / "deploy" / f).is_file(), f
        assert f"deploy/{f}" in (ev / "sha256s.txt").read_text()
    assert (ev / "verify" / "verified.txt").is_file()


def test_deploy_grants_are_idempotent(tmp_path: Path) -> None:
    ev, env = _seed_apply_prereqs(tmp_path)
    first = _consol(tmp_path, env, "--apply", "deploy", "--evidence-dir", str(ev))
    assert first.returncode == 0, first.stderr + first.stdout
    log_path = tmp_path / "gcloud.log"
    log_path.write_text("")
    again = _consol(tmp_path, env, "--apply", "deploy", "--evidence-dir", str(ev))
    assert again.returncode == 0, again.stderr + again.stdout
    # The re-run reads the policy, finds both bindings, writes nothing.
    log = log_path.read_text()
    assert "storage buckets get-iam-policy" in log
    assert "storage buckets add-iam-policy-binding" not in log
    assert again.stdout.count("already bound — no-op") == 2
    assert len(_bindings(tmp_path)) == 2


def test_deploy_refuses_when_a_grant_does_not_read_back(tmp_path: Path) -> None:
    ev, env = _seed_apply_prereqs(tmp_path)
    (tmp_path / "gcloud-state" / "iam-noop").touch()
    proc = _consol(tmp_path, env, "--apply", "deploy", "--evidence-dir", str(ev))
    assert proc.returncode == 2
    assert "does not read back" in proc.stderr
    assert "run jobs deploy" not in (tmp_path / "gcloud.log").read_text()


def test_rollback_removes_the_grants_and_tolerates_absence(tmp_path: Path) -> None:
    ev, env = _seed_apply_prereqs(tmp_path)
    deploy = _consol(tmp_path, env, "--apply", "deploy", "--evidence-dir", str(ev))
    assert deploy.returncode == 0, deploy.stderr + deploy.stdout
    assert len(_bindings(tmp_path)) == 2
    # Rollback also replays scheduled-ops.sh --shape per-source (against the
    # stub gcloud); the dispatcher's own teardown is what is asserted here.

    def rollback() -> subprocess.CompletedProcess[str]:
        return _consol(tmp_path, env, "--apply", "rollback", "--evidence-dir", str(ev))

    proc = rollback()
    assert proc.returncode == 0, proc.stderr + proc.stdout
    assert _bindings(tmp_path) == []
    log = (tmp_path / "gcloud.log").read_text()
    removes = re.findall(r"storage buckets remove-iam-policy-binding .*--role=(\S+)", log)
    assert sorted(removes) == sorted(GRANTS)
    # A second rollback meets absent bindings — recorded, never fatal.
    again = rollback()
    assert again.returncode == 0, again.stderr + again.stdout
    assert again.stdout.count("binding absent already") == 2


# --- the single-day signed window waiver ------------------------------------------


def _waiver_repo(
    tmp_path: Path, *, row: str, sign: bool = True, listed: bool = True
) -> tuple[Path, Path, str]:
    """A throwaway git repo whose HEAD adds ``row`` to docs/build/LEDGER.md,
    signed (or not) by a throwaway SSH key generated here (never committed).
    Returns (repo, allowed_signers, sha)."""
    repo = tmp_path / "waiver-repo"
    (repo / "docs" / "build").mkdir(parents=True)
    key = tmp_path / "throwaway_key"
    subprocess.run(
        ["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "throwaway", "-f", str(key)],
        check=True,
    )
    signers = tmp_path / "allowed_signers"
    pub = (tmp_path / "throwaway_key.pub").read_text().strip()
    signers.write_text(f"operator@test {pub}\n" if listed else "# header only\n")

    def git(*args: str) -> str:
        return subprocess.run(
            ["git", "-C", str(repo), "-c", "user.name=op", "-c", "user.email=operator@test", *args],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()

    git("init", "-q")
    (repo / "docs" / "build" / "LEDGER.md").write_text("# LEDGER\n")
    git("add", "-A")
    git("commit", "-q", "--no-gpg-sign", "-m", "base")
    (repo / "docs" / "build" / "LEDGER.md").write_text(f"# LEDGER\n{row}\n")
    git("add", "-A")
    if sign:
        git(
            "-c",
            "gpg.format=ssh",
            "-c",
            f"user.signingkey={key}",
            "commit",
            "-q",
            "-S",
            "-m",
            "waiver",
        )
    else:
        git("commit", "-q", "--no-gpg-sign", "-m", "waiver")
    return repo, signers, git("rev-parse", "HEAD")


WAIVER_ROW = (
    '| 2026-10-15T08:00Z | P35.1c | COST-GCP-TRIM — window waiver | run now | "go" | '
    "authorised: the consolidation leg outside the slot, valid: 2026-10-15 | waiver |"
)


def _run_waived(
    tmp_path: Path, repo: Path, signers: Path, sha: str
) -> subprocess.CompletedProcess[str]:
    return _run(
        "--apply",
        "retire",
        "--evidence-dir",
        str(tmp_path / "ev"),
        SIG_CONSOL_NOW=EARLY,
        SIG_CONSOL_WINDOW_WAIVER=sha,
        SIG_CONSOL_WAIVER_GIT_DIR=str(repo),
        SIG_CONSOL_ALLOWED_SIGNERS=str(signers),
    )


def test_signed_same_day_waiver_passes_the_window_only(tmp_path: Path) -> None:
    repo, signers, sha = _waiver_repo(tmp_path, row=WAIVER_ROW)
    proc = _run_waived(tmp_path, repo, signers, sha)
    # Past the window; the ADC gate still stands (no ADC offline → exit 3).
    assert proc.returncode == 3, proc.stdout + proc.stderr
    assert "window WAIVED" in proc.stdout
    ev = (tmp_path / "ev" / "window-waiver.txt").read_text()
    assert f"waiver_commit: {sha}" in ev
    assert "clock: 2026-10-15T09:00:00Z" in ev


def test_unsigned_waiver_refuses(tmp_path: Path) -> None:
    repo, signers, sha = _waiver_repo(tmp_path, row=WAIVER_ROW, sign=False)
    proc = _run_waived(tmp_path, repo, signers, sha)
    assert proc.returncode == 42
    assert "not G" in proc.stdout


def test_waiver_signed_by_an_unlisted_key_refuses(tmp_path: Path) -> None:
    repo, signers, sha = _waiver_repo(tmp_path, row=WAIVER_ROW, listed=False)
    proc = _run_waived(tmp_path, repo, signers, sha)
    assert proc.returncode == 42


def test_waiver_for_another_day_refuses(tmp_path: Path) -> None:
    repo, signers, sha = _waiver_repo(
        tmp_path, row=WAIVER_ROW.replace("valid: 2026-10-15", "valid: 2026-10-14")
    )
    proc = _run_waived(tmp_path, repo, signers, sha)
    assert proc.returncode == 42
    assert "valid: 2026-10-15" in proc.stdout


def test_waiver_naming_another_ticket_refuses(tmp_path: Path) -> None:
    repo, signers, sha = _waiver_repo(tmp_path, row=WAIVER_ROW.replace("| P35.1c |", "| P35.1b |"))
    proc = _run_waived(tmp_path, repo, signers, sha)
    assert proc.returncode == 42


def test_unknown_waiver_commit_refuses(tmp_path: Path) -> None:
    repo, signers, _sha = _waiver_repo(tmp_path, row=WAIVER_ROW)
    proc = _run_waived(tmp_path, repo, signers, "0" * 40)
    assert proc.returncode == 42
    assert "no such commit" in proc.stdout
