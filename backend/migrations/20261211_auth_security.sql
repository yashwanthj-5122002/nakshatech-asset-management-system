-- Additive PostgreSQL migration. Startup applies the equivalent schema changes.
BEGIN;
SELECT pg_advisory_xact_lock(20261125, 209);

ALTER TABLE users ADD COLUMN IF NOT EXISTS failed_login_attempts INTEGER NOT NULL DEFAULT 0;
ALTER TABLE users ADD COLUMN IF NOT EXISTS locked_until TIMESTAMP;
ALTER TABLE users ADD COLUMN IF NOT EXISTS password_locked_at TIMESTAMP;

CREATE TABLE IF NOT EXISTS auth_rate_limits (
    key VARCHAR(64) PRIMARY KEY,
    attempts INTEGER NOT NULL,
    expires_at TIMESTAMP NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_auth_rate_limits_expires_at ON auth_rate_limits (expires_at);

COMMIT;
