-- SPDX-License-Identifier: Apache-2.0
-- Copyright (C) 2026 The SIG project. Code is Apache-2.0; data and documentation
-- carry per-artifact licences — see LICENSE and docs/2_canonical_design_spec.md §42.
-- Verify sig:audit_quality_read_surface on pg
--
-- D-P37.65a-25 (ADR-261): the five quality-check grants exist on `sig_audit`,
-- they were NOT widened onto the public read role, and `sig_audit` holds no
-- INSERT/UPDATE/DELETE/TRUNCATE on any relation in any non-system schema
-- (table- or column-level, direct, inherited or via PUBLIC). The refused
-- writes under a real `sig_audit` login are first-class pytest.raises in
-- tests/db/test_audit_quality_read_surface.py.

BEGIN;

SET LOCAL lock_timeout = '5s';

-- The grants: SELECT on exactly the M/R quality-check read set the public
-- read role does not already cover (GQ-05, GQ-13, GQ-15, GQ-24).
SELECT 1/(CASE WHEN
      has_table_privilege('sig_audit', 'ingest_run', 'SELECT')
  AND has_table_privilege('sig_audit', 'resolution', 'SELECT')
  AND has_table_privilege('sig_audit', 'relationship', 'SELECT')
  AND has_table_privilege('sig_audit', 'camera_site_execution', 'SELECT')
  AND has_table_privilege('sig_audit', 'camera_site_match', 'SELECT')
    THEN 1 ELSE 0 END);

-- Never the public read role: public_read_allowlist's §37 surface is unchanged,
-- so sig_audit's new reach is its own direct grant, not the membership's.
SELECT 1/(CASE WHEN
      NOT has_table_privilege('sig_read_public', 'ingest_run', 'SELECT')
  AND NOT has_table_privilege('sig_read_public', 'resolution', 'SELECT')
  AND NOT has_table_privilege('sig_read_public', 'relationship', 'SELECT')
  AND NOT has_table_privilege('sig_read_public', 'camera_site_execution', 'SELECT')
  AND NOT has_table_privilege('sig_read_public', 'camera_site_match', 'SELECT')
    THEN 1 ELSE 0 END);

-- No write anywhere: no relation (table, partitioned table, view, matview,
-- foreign table) outside the system schemas on which sig_audit holds INSERT,
-- UPDATE, DELETE or TRUNCATE — and no column-level INSERT/UPDATE either.
SELECT 1/(CASE WHEN NOT EXISTS (
    SELECT 1
      FROM pg_class c
      JOIN pg_namespace n ON n.oid = c.relnamespace
     WHERE c.relkind IN ('r', 'p', 'v', 'm', 'f')
       AND n.nspname NOT IN ('pg_catalog', 'information_schema')
       AND n.nspname NOT LIKE 'pg\_toast%'
       AND n.nspname NOT LIKE 'pg\_temp\_%'
       AND (   has_table_privilege('sig_audit', c.oid, 'INSERT, UPDATE, DELETE, TRUNCATE')
            OR has_any_column_privilege('sig_audit', c.oid, 'INSERT, UPDATE')))
    THEN 1 ELSE 0 END);

-- And no write-bearing membership rides in with the grant.
SELECT 1/(CASE WHEN
      NOT pg_has_role('sig_audit', 'sig_materialize', 'USAGE')
  AND NOT pg_has_role('sig_audit', 'sig_recovery', 'USAGE')
  AND NOT pg_has_role('sig_audit', 'sig_intake_bridge', 'USAGE')
    THEN 1 ELSE 0 END);

ROLLBACK;
