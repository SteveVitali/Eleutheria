-- SPDX-License-Identifier: Apache-2.0
-- Copyright (C) 2026 The SIG project. Code is Apache-2.0; data and documentation
-- carry per-artifact licences — see LICENSE and docs/2_canonical_design_spec.md §42.
-- Revert sig:audit_quality_read_surface from pg
--
-- D-P37.65a-25 (ADR-261): take back exactly the five SELECT grants the deploy
-- made. `sig_audit` itself, its sig_read_public membership and the NEW-16
-- grants belong to audit_login and are untouched; no other role's ACL changes.

BEGIN;

SET LOCAL lock_timeout = '5s';

REVOKE SELECT ON ingest_run, resolution, relationship, camera_site_execution, camera_site_match FROM sig_audit;

COMMIT;
