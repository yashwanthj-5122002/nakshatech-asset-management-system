-- Login brute-force protection (additive, safe to re-run).
-- A user gets a temporary lock after LOGIN_MAX_FAILED_ATTEMPTS wrong passwords.
BEGIN;

ALTER TABLE users ADD COLUMN IF NOT EXISTS failed_login_attempts INTEGER NOT NULL DEFAULT 0;

ALTER TABLE users ADD COLUMN IF NOT EXISTS locked_until TIMESTAMP NULL;

COMMIT;
