-- Petty Cash DUAL management approval funding workflow (ADDITIVE, IDEMPOTENT, BACKWARD COMPATIBLE).
-- Admin raises a request, Vinod Kumar CS and Chethan Kumar KG each approve, Finance releases.
-- No DROP / TRUNCATE / DELETE / RENAME. Safe to run more than once. The tables are also
-- created by Base.metadata.create_all at startup (project convention for new tables);
-- this file is the documented manual/migration artifact.
-- Existing petty cash data is untouched: historical allocations remain valid without
-- retroactive approval, and the ledger tables are not modified.

CREATE TABLE IF NOT EXISTS petty_cash_requests (
    id                       SERIAL PRIMARY KEY,
    -- Generated server side (PCR-<year>-<id>); nullable only because the id builds it,
    -- the application never commits a row without it.
    request_number           VARCHAR(24) UNIQUE,
    submission_key           VARCHAR(36) NOT NULL UNIQUE,
    submission_hash          VARCHAR(64) NOT NULL,
    requested_by_id          INTEGER NOT NULL REFERENCES users(id),
    recipient_id             INTEGER NOT NULL REFERENCES users(id),
    branch_id                INTEGER NOT NULL REFERENCES branches(id),
    amount_paise             BIGINT NOT NULL,
    purpose                  VARCHAR(500) NOT NULL,
    remarks                  TEXT,
    request_date             DATE NOT NULL,
    status                   VARCHAR(24) NOT NULL DEFAULT 'pending_approval',
    created_at               TIMESTAMP NOT NULL DEFAULT NOW(),
    rejected_by_id           INTEGER REFERENCES users(id),
    rejected_at              TIMESTAMP,
    rejection_reason         TEXT,
    released_by_id           INTEGER REFERENCES users(id),
    released_at              TIMESTAMP,
    released_amount_paise    BIGINT,
    payment_mode             VARCHAR(20),
    payment_date             DATE,
    release_reference        VARCHAR(120),
    release_remarks          TEXT,
    released_transaction_id  INTEGER UNIQUE REFERENCES petty_cash_transactions(id),
    release_key              VARCHAR(36) UNIQUE,
    CONSTRAINT ck_petty_cash_request_amount CHECK (amount_paise > 0),
    CONSTRAINT ck_petty_cash_request_status CHECK (
        status IN ('pending_approval', 'partially_approved', 'approved', 'rejected', 'released'))
);

CREATE INDEX IF NOT EXISTS ix_petty_cash_requests_requested_by_id ON petty_cash_requests (requested_by_id);
CREATE INDEX IF NOT EXISTS ix_petty_cash_requests_recipient_id ON petty_cash_requests (recipient_id);
CREATE INDEX IF NOT EXISTS ix_petty_cash_requests_branch_id ON petty_cash_requests (branch_id);
CREATE INDEX IF NOT EXISTS ix_petty_cash_requests_request_date ON petty_cash_requests (request_date);
CREATE INDEX IF NOT EXISTS ix_petty_cash_requests_status ON petty_cash_requests (status);

-- One decision per approver per request: the database refuses duplicate approvals.
CREATE TABLE IF NOT EXISTS petty_cash_request_approvals (
    id               SERIAL PRIMARY KEY,
    request_id       INTEGER NOT NULL REFERENCES petty_cash_requests(id) ON DELETE CASCADE,
    approver_key     VARCHAR(20) NOT NULL,
    approver_user_id INTEGER NOT NULL REFERENCES users(id),
    approver_email   VARCHAR(255) NOT NULL,
    decision         VARCHAR(20) NOT NULL,
    remarks          TEXT,
    decided_at       TIMESTAMP NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_petty_cash_request_approval_once UNIQUE (request_id, approver_email)
);

CREATE INDEX IF NOT EXISTS ix_petty_cash_request_approvals_request_id ON petty_cash_request_approvals (request_id);
CREATE INDEX IF NOT EXISTS ix_petty_cash_request_approvals_approver_user_id ON petty_cash_request_approvals (approver_user_id);

-- Optional supporting document for a request, stored like a petty cash bill.
CREATE TABLE IF NOT EXISTS petty_cash_request_attachments (
    id         SERIAL PRIMARY KEY,
    request_id INTEGER NOT NULL UNIQUE REFERENCES petty_cash_requests(id) ON DELETE CASCADE,
    filename   VARCHAR(255) NOT NULL,
    mime_type  VARCHAR(80) NOT NULL,
    file_size  INTEGER NOT NULL,
    sha256     VARCHAR(64) NOT NULL,
    content    BYTEA NOT NULL,
    created_at TIMESTAMP NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS ix_petty_cash_request_attachments_request_id ON petty_cash_request_attachments (request_id);
CREATE INDEX IF NOT EXISTS ix_petty_cash_request_attachments_sha256 ON petty_cash_request_attachments (sha256);
