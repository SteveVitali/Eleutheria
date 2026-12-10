# SPDX-License-Identifier: Apache-2.0
"""D-P37.65a-1 (ninth candidate) — the V11 axe leg records WHY it skipped.

The ninth candidate's mode-S verify skipped V11's axe leg with the bare
reason "axe runner unavailable (node/web deps/browser absent)" although
node, ``web/node_modules`` and a playwright browser were all present: the
runner discarded the subprocess's exit code, timeout and stderr, so the
cause was unmeasurable. These tests pin the fix:

* a present runner that fails (non-zero exit, timeout, bad stdout, OS
  error) raises :class:`release_verify.AxeRunFailed` carrying the reason
  and the stderr tail — and the V11 skip reason records it;
* genuinely absent deps still return ``None`` (the honest "unavailable"
  skip), and a skip still blocks;
* the default subprocess budget scales with the page count.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest

from ops import release_verify as rv


def _fake_run(*, rc: int = 0, stdout: str = "", stderr: str = "", raise_: Exception | None = None):
    calls: list[dict[str, Any]] = []

    def run(cmd: list[str], **kw: Any) -> subprocess.CompletedProcess[str]:
        calls.append({"cmd": cmd, **kw})
        if raise_ is not None:
            raise raise_
        return subprocess.CompletedProcess(cmd, rc, stdout=stdout, stderr=stderr)

    return run, calls


@pytest.fixture
def runner_present(monkeypatch: pytest.MonkeyPatch) -> None:
    """node on PATH; the repo's own web/scripts/axe_scan.mjs; node_modules present."""
    monkeypatch.setattr(rv.shutil, "which", lambda name: "/usr/bin/node")
    real_is_dir = Path.is_dir

    def is_dir(self: Path) -> bool:
        if self.name == "node_modules":
            return True
        return real_is_dir(self)

    monkeypatch.setattr(Path, "is_dir", is_dir)


def test_nonzero_exit_raises_with_stderr_tail(
    runner_present: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    run, _ = _fake_run(rc=1, stderr="browserType.launch: Executable doesn't exist\nline two\n")
    monkeypatch.setattr(rv.subprocess, "run", run)
    with pytest.raises(rv.AxeRunFailed) as ei:
        rv.playwright_axe("http://127.0.0.1:1", ["/"])
    assert ei.value.reason == "exit 1"
    assert "Executable doesn't exist | line two" in ei.value.stderr


def test_timeout_raises_and_names_the_budget(
    runner_present: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    run, _ = _fake_run(
        raise_=subprocess.TimeoutExpired(["node"], 5.0, output="", stderr=b"still scanning /map/")
    )
    monkeypatch.setattr(rv.subprocess, "run", run)
    with pytest.raises(rv.AxeRunFailed) as ei:
        rv.playwright_axe("http://127.0.0.1:1", ["/"], timeout=5.0)
    assert ei.value.reason == "timed out after 5s"
    assert ei.value.stderr == "still scanning /map/"


@pytest.mark.parametrize("stdout", ["not json", '{"no_results": 1}', "[]"])
def test_unusable_stdout_raises(
    runner_present: None, monkeypatch: pytest.MonkeyPatch, stdout: str
) -> None:
    run, _ = _fake_run(rc=0, stdout=stdout)
    monkeypatch.setattr(rv.subprocess, "run", run)
    with pytest.raises(rv.AxeRunFailed):
        rv.playwright_axe("http://127.0.0.1:1", ["/"])


def test_os_error_raises(runner_present: None, monkeypatch: pytest.MonkeyPatch) -> None:
    run, _ = _fake_run(raise_=OSError("exec format error"))
    monkeypatch.setattr(rv.subprocess, "run", run)
    with pytest.raises(rv.AxeRunFailed) as ei:
        rv.playwright_axe("http://127.0.0.1:1", ["/"])
    assert "exec format error" in str(ei.value)


def test_success_returns_results_and_uses_scaled_timeout(
    runner_present: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    run, calls = _fake_run(rc=0, stdout='{"results": {"/": [], "/map/": []}}')
    monkeypatch.setattr(rv.subprocess, "run", run)
    assert rv.playwright_axe("http://127.0.0.1:1", ["/", "/map/"]) == {"/": [], "/map/": []}
    assert calls[0]["timeout"] == rv.axe_timeout_s(2)


def test_absent_node_is_still_none(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(rv.shutil, "which", lambda name: None)
    assert rv.playwright_axe("http://127.0.0.1:1", ["/"]) is None


def test_timeout_scales_with_page_count() -> None:
    assert rv.axe_timeout_s(1) == rv.AXE_TIMEOUT_BASE_S + rv.AXE_TIMEOUT_PER_PAGE_S
    # the ninth candidate's 11-page set gets 13 min, not the old flat 120 s
    assert rv.axe_timeout_s(11) == 780.0
    assert rv.axe_timeout_s(0) == rv.axe_timeout_s(1)


def test_stderr_tail_is_bounded() -> None:
    tail = rv._tail("x" * 5000)
    assert len(tail) == rv.AXE_STDERR_TAIL


def test_run_axe_records_the_failure_reason() -> None:
    def failing(base: str, urls: list[str]) -> None:
        raise rv.AxeRunFailed("exit 1", "boom")

    status, reason, serious = rv._run_axe(failing, "http://127.0.0.1:1", ["/"])
    assert status == "skip"
    assert reason == "axe runner failed on http://127.0.0.1:1: exit 1; stderr: boom"
    assert serious == []


def test_run_axe_records_an_unexpected_crash() -> None:
    def crashing(base: str, urls: list[str]) -> None:
        raise ValueError("bad url")

    status, reason, _ = rv._run_axe(crashing, "http://127.0.0.1:1", ["/"])
    assert status == "skip"
    assert reason == "axe runner raised on http://127.0.0.1:1: ValueError: bad url"


def test_run_axe_absent_runner_is_the_honest_unavailable_skip() -> None:
    status, reason, _ = rv._run_axe(lambda b, u: None, "http://127.0.0.1:1", ["/"])
    assert (status, reason) == ("skip", "axe runner unavailable (node/web deps/browser absent)")
