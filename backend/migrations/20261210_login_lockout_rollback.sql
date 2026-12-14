-- Rollback for 20261210_login_lockout.sql.
-- This drops the two lockout columns and their values. No user row is deleted.
BEGIN;

ALTER TABLE users DROP COLUMN IF EXISTS locked_until;

ALTER TABLE users DROP COLUMN IF EXISTS failed_login_attempts;

COMMIT;
