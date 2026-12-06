# D-P37.65a-25 (part) — quality runner: one check's error no longer aborts the run

Stacked on #614 (`r11/ops-gq20-baseline`).

## Why

`sig-ops quality run` produces the `sig.quality-report/1` that release verify V15 consumes. Before this change, an
exception inside one check's evaluator escaped `run_quality_probe`. Two examples from the sig-audit runbook:
- GQ-15 / GQ-24 hit `permission denied` because the `sig_audit` login lacks grants (another PR adds them);
- GQ-15 hit the 60 s `statement_timeout` at national scale on a small Cloud SQL instance.

The exception aborted the whole run, so no report was written and every other check's measurement was lost. The
`nightly` verb turned this into an error probe-run with no report, and V15 had nothing to read.

## What

`ops/src/ops/quality.py`, runner loop and record writes only. No check's SQL, threshold or mode changes.

- **Per-check containment.** Every evaluator call goes through `_run_evaluator`: the spine checks, the file scans,
  GQ-22 and GQ-20 (ADR-260). An `Exception` it raises becomes that check's `not_evaluable` row, using ADR-204's
  existing vocabulary:
  - the reason reads `evaluator raised <module.Class> (SQLSTATE nnnnn): <message> — not evaluated; …`;
  - `detail.evaluator_error` carries `{class, sqlstate, message}`;
  - offered and evaluated are 0, and measured is null.

  The run then goes on to the remaining checks and writes its report. `BaseException` (interrupt, exit) is not
  contained, so a killed run produces no report and none is claimed complete.
- **Sanitized reason.** For a server-reported error the message is the server's own `diag.message_primary`, which never
  holds the client's conninfo. Otherwise it is `str(exc)`. Either way the runner keeps only the first line, runs it
  through `alerts.scrub_secrets` (env-secret values), redacts conninfo `key=value` fields, URIs, quoted server, socket
  and host names, `/cloudsql/…` paths and IP addresses, then caps it at 240 characters.
- **Transaction handling.** The runner's own session (`connect_readonly`) is autocommit, so a failed statement ends its
  own implicit transaction and the next check starts clean. No extra round-trip is needed and the connection and the
  checks' statement structure are unchanged. For a caller-owned non-autocommit connection (for example the
  `tests/db` fixture), `_recover_session` rolls back a transaction the error left in `INERROR`. The next check then
  runs on a fresh transaction instead of `InFailedSqlTransaction`. It does nothing for a closed or lost connection or
  for a stub. After a lost connection, each later spine check reports its own `not_evaluable`.
- **Gate semantics unchanged (ADR-204).** `exports.quality` is untouched. An `enforce` row that could not evaluate is
  in `not_evaluable_enforce` and `run_release_gate` still fails closed on it, so V15 blocks exactly as before. A ratchet
  or report row that could not evaluate is `not_evaluable` and never a pass, so the run is `partial` at best.
- **Nightly stays loud.** Before, an evaluator error aborted the run into an error probe-run plus a critical alert
  (exit 6). Now the report is written and uploaded first, then the same critical alert fires naming the errored checks
  (exit 6). A run that is `fail` anyway also lists `evaluator_errors` in its alert detail. `run` prints one stderr line
  per errored check. A refused connection (`connect_readonly` failing) is still the run-level error probe-run that
  ADR-205 describes.
- **Atomic writes.** `write_records` used to call `write_text` in place, which a kill could leave truncated. It now
  stages both records as fsynced hidden temp files and then `os.replace`s them, report first (the file V15 reads). The
  `baseline` verb's three records and the suppressed nightly probe-run use the same `_atomic_write_text`. Any failure
  short of a kill removes the temp file.

No ADR. ADR-204 defines `not_evaluable` and fail-closed gating, and nowhere says an evaluator error aborts a run. Its
context asks the harness to say `not_evaluable` "not fail the run on absent machinery". ADR-205's "a failed run (a
refused connection, a fetch failure) writes an error probe-run" still holds for run-level failures. The only behaviour
change is that a check's error no longer aborts the run.

## Evidence

- `tests/ops/test_quality_check_isolation.py` (18 tests, offline):
  - `InsufficientPrivilege` and `QueryCanceled` each give a `not_evaluable` row with class, SQLSTATE and message;
  - every other row is identical to a run where nothing raised, and the report is written;
  - the release gate blocks on the failed enforce row;
  - a failing ratchet row is never a pass;
  - a mid-run connection loss still yields a complete report;
  - file-scan and GQ-20 errors are contained, and `KeyboardInterrupt` is not;
  - the reason carries no DSN, password, host, socket path, URI, IP or env secret;
  - the server's primary message is preferred, and long text is capped;
  - an aborted non-autocommit transaction is rolled back once, and no later check sees `InFailedSqlTransaction`;
  - for the `run` and `nightly` CLIs, the report is written, the alert is critical with exit 6, and the password is
    absent from stderr;
  - atomic writes: no temp file is left, a kill while staging or renaming leaves the previous records byte-identical,
    and an fsync failure leaves no temp file.
- `tests/db/test_quality_check_isolation_pg.py` (Docker, PG18+PostGIS, real driver errors):
  - A login holding SELECT on every table except `relationship` makes the real GQ-15 hit `42501`, and an evaluator
    outliving a 1 s `statement_timeout` hits `57014`. Both rows are `not_evaluable`.
  - GQ-21 and GQ-24 then run real SQL on the same session and fail only on the vacuous-pass guard. The session still
    answers `SELECT 1`, the password is not in the report, and the gate blocks on GQ-15.
  - With the non-autocommit `conn` fixture, `DivisionByZero` in GQ-15 is rolled back and no later check errors.
  - Against the pre-change runner, both DB tests fail.

Gates (real exit codes):
- `ruff check` and `ruff format --check` on the touched files: both 0.
- `uv run mypy -p ops`: 0. `exports` is not touched.
- `uv run pytest -q tests/ops/`: 0, with 2718 passed and 2 skipped (the web build is unavailable locally).
- `SIG_REQUIRE_DB_TESTS=1 uv run pytest -q tests/db/test_quality_check_isolation_pg.py tests/db/test_quality_probe.py`: 0,
  with 5 passed.
- `make docs-check`: 0.

Requirement ids: SIG-CONF-007 (V15 gate unchanged, fail-closed), SIG-CONF-008 (read-only audit session),
SIG-CONF-013 (probe-run record), SIG-ENG-042 (no vacuous pass), HG-09 (no secret in records).

🤖 Generated with [Claude Code](https://claude.com/claude-code)
