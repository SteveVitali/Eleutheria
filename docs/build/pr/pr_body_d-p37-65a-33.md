# D-P37.65a-33 — `release verify --isolate-checks`: each suite check in its own interpreter, inside the verb (ADR-258)

## Why

At national scale the in-process §5.5 suite is OS-killed:
- live-3 hit a memory bound at about 5.8 h;
- live-5 was killed by the kernel's low-swap killer at 2 h 47 min.

A kill loses every row from the run and the registry event. The operator therefore ran the suite out of band with a
read-only per-check driver (`verify-percheck-driver-8.py`). That driver records no registry event, so the candidate can
never reach `verified`, and `promote` admits only `verified` (`release_conf.PROMOTABLE_STATES`). D-P37.65a-33 records
this gap.

Operator decision (2026-12-06T17:50Z, AskUserQuestion): "Isolate checks in the verb".

## What

- **`--isolate-checks`** on `sig-ops release verify` (`verb_verify(isolate_checks=True)`).
  - The verb builds the per-origin context set as before (`_verify_suite_contexts`).
  - For each suite (every `--origin` and the `--tree` origin) and each check of the mode, in suite order, it runs
    `python -m ops.release_verify_child` once, serially.
- **The child** (`ops/src/ops/release_verify_child.py`, new):
  - reads a `sig.release-verify-child/1` JSON spec of the verb's own arguments on **stdin**, because it carries the
    staging identity-token header, which must never go on argv or disk;
  - rebuilds the context set by the same `_verify_suite_contexts` call and takes context `--suite-index`, refusing if its
    origin differs from the parent's;
  - runs `release_verify.run_check(ctx, cid)` and writes one row.
- **A dead check is a fail.** These cases get `check could not complete: subprocess exited rc=<n> (<why>) … recorded,
  not smoothed`, with `origin`, `origin_kind` and `elapsed_s`:
  - nonzero exit, SIGKILL included;
  - exit 0 with no row;
  - a row that is unreadable, for another check, or for another origin.
- **The gate is unchanged.** `release_verify.run_suite` is split into `run_check` and `assemble_suite`, a pure refactor,
  and the isolated path uses the same pieces. That keeps identical:
  - the checks, the waiver rule (Class S only, V12 never waivable), the counts and the suite verdict;
  - the verb verdict (`verified` only if the bounded leg is ok and every suite is `pass` or `waived`);
  - `write_results`, the `verified` / `verified-p` / `failed` event, `event_detail` and
    `PipelineError("verify-failed", …)`.

  Isolated suite documents add `"isolation": "per-check-subprocess"` and a per-row `elapsed_s`.
- **Only rebuildable inputs.** With the flag, these refuse with `isolate-unsupported` before anything runs, so no rows
  and no event: an injected `axe_runner` callable, `api_fetcher`, `covers`, a non-JSON `site_kwargs` value, or a store
  with an injected client. Everything the CLI can express is rebuildable.
- **Off by default.** Without the flag the verb is byte-identical to before. The flag is required for a national-scale
  `--mode S` run. ADR-258 decision 6 gives the reasons.
- ADR bookkeeping:
  - ADR-258 plus its `ADR_TRIGGERS.csv` row (home BL-087);
  - an Appendix F row and the rebuilt spec;
  - BL-087 sources, with `BACKLOG.md` re-rendered;
  - the regenerated ADR index;
  - a CHANGELOG entry.

## Evidence

- `tests/ops/test_release_verify_isolate.py`: 13 passed.
  - `test_isolated_run_equals_the_in_process_run`: same rows (minus timing), counts, verdict, waivers and results-dir
    files, over the real-built fixture release.
  - `test_isolated_apply_journals_verified_with_the_same_event_detail`: a Class-S-waived isolated run journals
    `verified`, with the same `event_detail` suite keys.
  - `test_a_killed_child_is_an_honest_fail_row_and_a_failed_event[exit137|sigkill]`: a child that calls `os._exit(137)`,
    or SIGKILLs itself (`rc=-9`), on V5 gets the fail row. Every sibling check still runs, the dead row is persisted, and
    the verb raises `verify-failed` and journals `failed`, with no `verified` event.
  - `test_a_child_that_writes_no_row_is_a_fail_row`: also shows that a waiver on a dead V12 is still ignored.
  - `test_flag_off_never_spawns_a_child`, `test_flag_without_mode_is_the_bounded_scope`: no child is spawned, and the
    output is unchanged.
  - `test_an_unrebuildable_seam_refuses_before_anything_runs` (×4), `test_spec_round_trips_paths_and_carries_headers_off_argv`
    and `test_cli_parses_isolate_checks`.
- Gates:
  - `uv run pytest -q tests/ops/`: exit 0;
  - `uv run mypy -p ops`: exit 0;
  - ruff check and format on touched files: clean;
  - `adr_triggers.py check`: exit 0;
  - `tests/unit/test_policy_adrs.py`: exit 0;
  - `make docs-check`: exit 0.
- Fixture only. No registry, bucket or production state was touched, and no national-scale run is claimed here
  (`live_verification=false`).

🤖 Generated with [Claude Code](https://claude.com/claude-code)
