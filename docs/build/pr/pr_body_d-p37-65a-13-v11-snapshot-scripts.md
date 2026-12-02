# D-P37.65a-13 (part) — V11 admits a snapshot page's own registered scripts

## Why

The D-P37.65a-1 live-5 fifth re-cut's V11 recorded 289,077 zero-JS violations. All are s/ T1 pages, and the srcs the messages name (up to three per page) are all `/s/<pub>/_kit/sig-*.js`; v/ had none. `_t1_script_admitted` compared `src` verbatim with the registered `/_kit/…` entries. The operator chose on 2026-12-02: "Yes, strict and tested".

## What

On an s/ page the admitted src is exactly `/s/<that pub>` + a registered `sig.t1-module-entries/1` entry, `type="module"`. Everything else still fails there, including the unprefixed form, another publication's base, a deeper or doubled prefix, an unregistered entry, an absolute URL and a classic script. v/ is unchanged and never accepts the snapshot base.

## Verification

`tests/ops/test_release_verify.py`: 58 passed (10 new cases). ruff and mypy clean on the changed file.

Not verified: V11 over the real tree. The scan's 289,077 rows name at most three scripts per page, so a fourth could in principle be something else; the next suite will show it. The page-size leg of V11 is untouched.

🤖 Generated with [Claude Code](https://claude.com/claude-code)
