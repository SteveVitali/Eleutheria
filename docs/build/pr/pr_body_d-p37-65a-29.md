# D-P37.65a-29 — serve `labels/sig_graph.jsonl`, the artifact the `/entity/` count figures cite

## Why

On the seventh re-cut (`p-7cb92041…`, `sig-2026-12-04.1`), V6's only failures left after D-P37.65a-28 are 4 org-count
figures:
- `/entity/#kind-org-count` and `/entity/org/#org-count`, in both v/ and s/;
- each says `artifact 'labels/sig_graph.jsonl' is not in …/artifact/`.

The figures cite the right stream. On the GCE-9 export, all 3,148 published `org` entities resolve from
`labels/sig_graph.jsonl` and no other label stream carries an org. `LABEL_STREAM_RE` admits the stream as a figure
artifact, but `artifact/[...path].json.ts` never emitted it, so the figures' "source" link was dead.

Operator decision (2026-12-05, AskUserQuestion): "Residual now, fix next (Recommended)". After the host panic lost #7:
"Fix -29 before the cut (Recommended)".

## What

- `getEntityLabelStream("sig_graph")` in `web/src/lib/data.ts`:
  - export mode serves the export's own rows;
  - when the stream is absent it returns `null`, so the route 404s (honest absence);
  - fixtures mode serves the committed label fixtures.
- `getReleaseArtifactPayload` serves the stream under `labels/sig_graph.jsonl`.
- The artifact route lists the path, so it emits `artifact/labels/sig_graph.json`.
- Other label streams are not served; they stay bundle downloads.

The figures keep their root pointer, so V6 treats the stream as the derivation root and checks that it resolves.

**Size.** At national scale the stream is 11.5 MB of JSONL. The served JSON array is that size pretty-printed, once in v/
and once in s/. It is a data file, not a page, so ADR-155 page budgets do not apply.

## Evidence

- `web/tests/unit/data.test.ts`, 3 new cases:
  - fixtures mode serves the fixtures;
  - export mode serves the export's rows in order, and another label stream is not served;
  - export without the stream gives `null`.
- Web typecheck: 0 errors. `npm run test:unit`: 109 files, 1,446 tests passed.
- The fixtures build emits `dist/artifact/labels/sig_graph.json` (7 rows), and `/entity/` cites it.

🤖 Generated with [Claude Code](https://claude.com/claude-code)
