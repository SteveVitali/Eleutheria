# ADR-264 — SIG-TASK-012's recognition sentence drops "verified" (resolves the ADR-152 decision 7 conflict)

- Date: 2026-12-07
- Status: accepted (wording change only; no requirement level changes)
- Ticket: none — PR #622 (GQ-27 / GQ-14 release-tree scope), under the D-P37.65a-1 ninth-cut preparation
- Authority: the operator, 2026-12-07 (~07:30Z), AskUserQuestion selection **"Reword all three (Recommended)"**, relayed
  to this PR by the D-P37.65a-1 coordinator. It approved exactly the three wordings the coordinator put forward: this
  sentence, copy row MF-12 (replacing MF-05) and the source display name "… 2026 origin-checked refresh". This line
  records the ruling as relayed; it is not a signed GATE DECISIONS row and carries no signature
- Relates: ADR-152 (decision 7: no "human-verified", "independently reviewed", "verified" or "certified" without a B5
  completion marker), ADR-154 (GQ-27), SIG-CONF-001, SIG-CONF-012, SIG-TASK-012

## Context

SIG-TASK-012 (§33–36) ends: "Recognition SHOULD be qualitative and tied to verified contributions." `/research-queue/`
renders that sentence. ADR-152 decision 7 says nothing anywhere may say "verified" without a B5 completion marker, and
SIG-CONF-001 makes it a MUST. GQ-27 (enforce, R placement) found the word on `/research-queue/` in the ninth cut's
rehearsal, once in each site tree. The two spec sentences conflict, and a gate the release cannot waive enforces one
of them.

The sentence means something narrower than a verification claim. A contribution is recognised once the project has
checked it, not for volume. No B5 marker can exist this round (ADR-152), so the word cannot be kept.

## Decision

1. SIG-TASK-012's last sentence becomes: "Recognition SHOULD be qualitative and tied to contributions the project has
   checked." The edit is made in `docs/research/_meta/spec_src/70_partVI_s33to36_research.md` and rebuilt with
   `BUILD.sh`. The requirement's level (SHOULD) and its other two sentences do not change.
2. `/research-queue/` renders the same wording: "Recognition is qualitative and tied to contributions the project has
   checked."
3. No other requirement changes. ADR-152 decision 7 stands as written.

## Consequences

- GQ-27 no longer finds a claim word on `/research-queue/`.
- The spec no longer contradicts ADR-152 decision 7 on this sentence.
- "Checked" makes no claim about who checked. That matches ADR-152's own wording, "checked automatically".

## Alternatives considered

- **Keep "verified" and exempt the page from GQ-27:** rejected. It would hide a claim word on a public page behind a
  checker exception.
- **Keep the spec sentence and change only the page:** rejected. The spec would still require wording that ADR-152
  forbids.

## Revisit trigger

- An independent-human (B5) completion marker exists for contributions (T-EVAL-IND fired). "Verified" may then return
  with its marker.
- The operator rewords the sentence again. Record the new text here.
- Any further spec sentence found by GQ-27 or the claim sentinel to use a SIG-CONF-001 claim word without a marker.
