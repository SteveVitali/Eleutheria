-- SPDX-License-Identifier: Apache-2.0
-- Copyright (C) 2026 The SIG project. Code is Apache-2.0; data and documentation
-- carry per-artifact licences — see LICENSE and docs/2_canonical_design_spec.md §42.
-- Deploy sig:audit_quality_read_surface to pg
--
-- D-P37.65a-25 (ADR-261; operator decisions 2026-12-06T19:31Z "Grant exact
-- tables" and 2026-12-06T20:07Z "fix the placement-M gap"): the read-only
-- `sig_audit` login gets SELECT on EXACTLY the relations the quality checks it
-- runs read and the public read role does not already give it. Those checks
-- are every implemented spine evaluator in placement M (the nightly probe and
-- the baseline leg) and placement R (the release gate; ADR-262) in
-- ops/src/ops/quality.py:
--
--   * ingest_run             — eval_gq05 (M: the run order between two runs)
--   * resolution             — eval_gq13 (M: current resolutions + considered claims)
--   * relationship           — eval_gq15 (M, R: live edges — dating, epoch, duplicates)
--   * camera_site_execution  — eval_gq24 (M, R: the latest completed execution's run)
--   * camera_site_match      — eval_gq24 (M, R: auto-written / inferential decisions)
--
-- Everything else those checks read — claim, claim_evidence, evidence_capture,
-- evidence_artifact, entity (GQ-03/05/07/11/13/18/21) — is on the public read
-- role's §37 surface and stays read through `sig_read_public` on purpose: the
-- tier-0 RLS ceiling on claim / evidence_* binds, so those checks measure the
-- public tier. Nothing is re-granted for them.
--
-- Why a grant is needed: `sig_audit`'s read surface is `sig_read_public`
-- membership plus the two NEW-16 tables (audit_login), and
-- public_read_allowlist took these five off the public read role. Without the
-- grants the checks raise "permission denied" and the uncaught error aborts
-- the whole `sig-ops quality run` / nightly probe.
--
-- Scope: `sig_audit` ONLY — never `sig_read_public` (the §37 allow-list is
-- unchanged) and never a write privilege. Catalog-only (five ACL entries); no
-- table definition, no row touched. RLS: none of the five tables has row
-- level security enabled, so no policy is needed — the grant exposes every
-- row of the five tables to this one internal, read-only, 60s-bounded login
-- (ADR-261 records why that is acceptable). The hosted deploy is NOT part of
-- the landing PR: it runs in a sig-pg window after the AR-3 window ends
-- (future-ok: scheduled: 2026-12-13T12:00Z), under its own signed go.

BEGIN;

SET LOCAL lock_timeout = '5s';

GRANT SELECT ON ingest_run, resolution, relationship, camera_site_execution, camera_site_match TO sig_audit;

COMMIT;
