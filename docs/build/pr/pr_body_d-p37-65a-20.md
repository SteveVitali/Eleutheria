# D-P37.65a-20 — release stage token refresh: a failed refresh never aborts while the cached token is valid

## Why

During the D-P37.65a-1 live-5 fifth re-cut (`p-6f7f954a…`, `sig-2026-12-01.1`), `sig-ops release stage --apply --workers 32` acquired the lock at 18:53:15Z and died at 19:44:42Z:

```
ops.gcs.GcsError: no GCS access token available (metadata server + gcloud ADC both absent, retried)
```

Timings taken after the failure: with the host load average at ~39, `gcloud auth application-default print-access-token` took 5.6–16.5 s wall-clock. `CachingTokenProvider` (D-P37.65a-3) allows it **15 s** × 3 attempts × 0.25 s backoff. **The cause is likely, not proven:** a failed 45-min refresh and a failed re-resolve after an HTTP 401 raise the same error, and the run died ~62 min after process start. The longer timeout and backoff below cover both paths; the valid-token fallback covers only the refresh path. The leg recovered with an operator-chosen workaround (a fresh token per run through `SIG_GCS_ACCESS_TOKEN` plus resume), which costs a full restart about every hour. Run ledger: `docs/build/runs/P37.65a-live-5.md`.

## What

`ops/src/ops/gcs.py` `CachingTokenProvider`:

- **Valid-token fallback.** The provider now tracks the cached token's real validity (`_GCLOUD_TOKEN_LIFETIME_S` = 55 min for gcloud tokens; `expires_in` − 5 s for metadata tokens) separately from its refresh point. A refresh with a still-valid token in hand tries resolution **once**. On failure it keeps serving the cached token and retries `_TOKEN_REFRESH_RETRY_S` (60 s) later, never past the validity.
- **Fail closed where it should.** A token past its validity, or one dropped on an HTTP 401 (`invalidate()`), gets the full bounded retry and then `None` → the caller's honest `GcsError`, as before.
- **Loaded-host bounds.** The gcloud subprocess timeout goes from 15 s to `_GCLOUD_TOKEN_TIMEOUT_S` = 60 s, and the resolution backoff from 0.25 s to `_TOKEN_RESOLVE_BACKOFF_S` = 5 s × attempt. Request-level retry (`_RETRY_BACKOFF_S`) is unchanged.

## Tests

`tests/ops/test_release_stage_throughput.py`, four new cases:

- the refresh failure: refresh at 45 min, gcloud times out → the cached token is served, one attempt, retried every 60 s until it lands;
- the fallback never outlives the token's validity (fails closed after 55 min);
- after a 401 the dropped token is never reused;
- gcloud gets the 60 s timeout, and the backoff is in seconds.

`uv run pytest tests/ops/test_release_stage_throughput.py` → 26 passed. Every test that touches `ops.gcs` → 249 passed, 2 skipped (web build env). `ruff check`, `ruff format --check` and `mypy ops` are clean.

## Scope

Tooling only: no release bytes, schemas or registry formats change. The live-5 #5 stage stays on the candidate's own code (`ae0afe6b`), per the operator's choice. This fix serves later candidates. D-P37.65a-20's row lives on `r11/P37.65a-live-5`, and its status moves there once this lands.

🤖 Generated with [Claude Code](https://claude.com/claude-code)
