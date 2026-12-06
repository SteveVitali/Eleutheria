-- SPDX-License-Identifier: Apache-2.0
-- Copyright (C) 2026 The SIG project. Code is Apache-2.0; data and documentation
-- carry per-artifact licences — see LICENSE and docs/2_canonical_design_spec.md §42.
-- Deploy sig:audit_quality_read_surface to pg
--
-- D-P37.65a-25 (ADR-261; operator decision 2026-12-06T19:31Z "Grant exact
-- tables"): the read-only `sig_audit` login gets SELECT on EXACTLY the three
-- relations the two release-gate (placement R) spine checks GQ-15 and GQ-24
-- read in ops/src/ops/quality.py, and nothing more:
--
--   * relationship           — eval_gq15 (live edges: dating, epoch, duplicates)
--   * camera_site_execution  — eval_gq24 (the latest completed execution's run)
--   * camera_site_match      — eval_gq24 (auto-written / inferential decisions)
--
-- Why a grant is needed: `sig_audit`'s read surface is `sig_read_public`
-- membership plus the two NEW-16 tables (audit_login), and
-- public_read_allowlist took relationship and camera_site_* off the public
-- read role. Without these grants both checks raise "permission denied" and
-- the uncaught error aborts the whole `sig-ops quality run`.
--
-- Scope: `sig_audit` ONLY — never `sig_read_public` (the §37 allow-list is
-- unchanged) and never a write privilege. Catalog-only (three ACL entries);
-- no table definition, no row touched. RLS: none of the three tables has row
-- level security enabled, so no policy is needed — the grant exposes every
-- row of the three tables to this one internal, read-only, 60s-bounded login
-- (ADR-261 records why that is acceptable). The hosted deploy is NOT part of
-- the landing PR: it runs in a sig-pg window after the AR-3 window ends
-- (future-ok: scheduled: 2026-12-13T12:00Z), under its own signed go.

BEGIN;

SET LOCAL lock_timeout = '5s';

GRANT SELECT ON relationship, camera_site_execution, camera_site_match TO sig_audit;

COMMIT;
