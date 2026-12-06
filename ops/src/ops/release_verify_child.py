# SPDX-License-Identifier: Apache-2.0
"""The per-check child of ``sig-ops release verify --isolate-checks`` (ADR-258).

At national scale the in-process §5.5 suite is OS-killed mid-run (live-3:
a ~5.8h memory bound; live-5: a 2h47m low-swap kill), and a kill takes
every sibling row — and the registry event — with it (D-P37.65a-33). The
verb's isolated mode spawns this module once per check::

    python -m ops.release_verify_child --check V5 --suite-index 0 \\
        --origin tree:/path/to/rel --row-out <tmp>/0-V5.json   < spec.json

The spec (``sig.release-verify-child/1``) arrives on **stdin** — it carries
the staging identity-token header, so it is never argv and never a file.
The child rebuilds the parent's context set by the same
``release_pipeline._verify_suite_contexts`` call, takes context
``--suite-index`` (refusing if its origin is not ``--origin``), runs that
ONE check through ``release_verify.run_check`` and writes its row JSON.

Exit codes: ``0`` — the row is written (whatever its status); ``2`` — the
spec/context could not be rebuilt (the parent records the honest fail row,
exactly as for a killed child). The child never journals, never takes the
registry lock and never writes the results dir — the parent owns all three.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m ops.release_verify_child",
        description="run ONE release-verify suite check in this interpreter (ADR-258)",
    )
    parser.add_argument("--check", required=True, help="the check id, e.g. V5")
    parser.add_argument("--suite-index", type=int, required=True, help="the context's index")
    parser.add_argument("--origin", required=True, help="the context's expected origin label")
    parser.add_argument("--row-out", required=True, help="where the row JSON lands")
    args = parser.parse_args(argv)

    from . import release_pipeline as rp
    from . import release_verify as rv

    try:
        spec = json.loads(sys.stdin.buffer.read())
        contexts = rp.verify_contexts_from_spec(spec)
    except (ValueError, KeyError, TypeError, rp.PipelineError) as exc:
        print(f"release_verify_child: bad spec: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    if not 0 <= args.suite_index < len(contexts):
        print(
            f"release_verify_child: suite index {args.suite_index} out of range "
            f"({len(contexts)} contexts rebuilt)",
            file=sys.stderr,
        )
        return 2
    ctx = contexts[args.suite_index]
    if ctx.origin != args.origin:
        print(
            f"release_verify_child: rebuilt context {args.suite_index} is "
            f"{ctx.origin!r}, the parent's is {args.origin!r} — not the same context",
            file=sys.stderr,
        )
        return 2
    if args.check not in rv.suite_checks(ctx.mode):
        print(
            f"release_verify_child: {args.check!r} is not a mode-{ctx.mode} check",
            file=sys.stderr,
        )
        return 2
    row = rv.run_check(ctx, args.check)
    out = Path(args.row_out)
    tmp = out.with_name(out.name + ".partial")
    # the same serialisation write_results applies — the row the parent
    # reads back is byte-for-byte the row it persists
    tmp.write_text(json.dumps(row, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(tmp, out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
