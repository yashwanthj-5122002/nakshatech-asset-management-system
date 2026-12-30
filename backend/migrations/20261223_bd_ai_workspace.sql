-- NakshaTech ERP - BD AI intelligent workspace and department capability (additive)
-- Adds only new bd_ai_workspaces / bd_ai_workspace_participants /
-- bd_ai_recommendation_versions / bd_ai_messages / bd_ai_documents /
-- bd_ai_document_extractions / bd_department_capabilities tables.
-- No existing table, row or constraint is changed.
-- Reversible: see 20261223_bd_ai_workspace_rollback.sql
--
-- The application also creates these tables at startup through
-- Base.metadata.create_all for both PostgreSQL and SQLite, so running this file
-- is optional on a fresh schema and required only when the deployment process
-- applies explicit SQL migrations.

BEGIN;

SELECT pg_advisory_xact_lock(20261125, 209);

SET LOCAL lock_timeout = '10s';

CREATE TABLE IF NOT EXISTS public.bd_ai_workspaces (
    id SERIAL PRIMARY KEY,
    title VARCHAR(255) NOT NULL,
    client_name VARCHAR(160) NOT NULL,
    project_reference VARCHAR(160) NOT NULL,
    department_code VARCHAR(60),
    requirements_text TEXT NOT NULL,
    client_id INTEGER REFERENCES public.finance_clients(id) ON DELETE RESTRICT,
    project_id INTEGER REFERENCES public.finance_projects(id) ON DELETE RESTRICT,
    owner_user_id INTEGER NOT NULL REFERENCES public.users(id) ON DELETE RESTRICT,
    submission_id INTEGER REFERENCES public.bd_ai_submissions(id) ON DELETE SET NULL,
    ai_consent BOOLEAN NOT NULL DEFAULT FALSE,
    current_version INTEGER NOT NULL DEFAULT 0,
    created_at TIMESTAMP NOT NULL,
    updated_at TIMESTAMP NOT NULL,
    CONSTRAINT ck_bd_ai_workspace_current_version CHECK (current_version >= 0)
);

CREATE INDEX IF NOT EXISTS ix_bd_ai_workspaces_owner_user_id
    ON public.bd_ai_workspaces (owner_user_id);
CREATE INDEX IF NOT EXISTS ix_bd_ai_workspaces_client_id
    ON public.bd_ai_workspaces (client_id);
CREATE INDEX IF NOT EXISTS ix_bd_ai_workspaces_project_id
    ON public.bd_ai_workspaces (project_id);
CREATE INDEX IF NOT EXISTS ix_bd_ai_workspaces_submission_id
    ON public.bd_ai_workspaces (submission_id);
CREATE INDEX IF NOT EXISTS ix_bd_ai_workspaces_created_at
    ON public.bd_ai_workspaces (created_at);
CREATE INDEX IF NOT EXISTS ix_bd_ai_workspaces_updated_at
    ON public.bd_ai_workspaces (updated_at);
CREATE INDEX IF NOT EXISTS ix_bd_ai_workspaces_owner_updated
    ON public.bd_ai_workspaces (owner_user_id, updated_at);

CREATE TABLE IF NOT EXISTS public.bd_ai_workspace_participants (
    id SERIAL PRIMARY KEY,
    workspace_id INTEGER NOT NULL REFERENCES public.bd_ai_workspaces(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL REFERENCES public.users(id) ON DELETE RESTRICT,
    role VARCHAR(16) NOT NULL DEFAULT 'participant',
    shared_by_id INTEGER REFERENCES public.users(id) ON DELETE SET NULL,
    created_at TIMESTAMP NOT NULL,
    CONSTRAINT uq_bd_ai_workspace_participant UNIQUE (workspace_id, user_id),
    CONSTRAINT ck_bd_ai_workspace_participant_role CHECK (role IN ('owner', 'participant'))
);

CREATE INDEX IF NOT EXISTS ix_bd_ai_workspace_participants_workspace_id
    ON public.bd_ai_workspace_participants (workspace_id);
CREATE INDEX IF NOT EXISTS ix_bd_ai_workspace_participants_user_id
    ON public.bd_ai_workspace_participants (user_id);

CREATE TABLE IF NOT EXISTS public.bd_ai_recommendation_versions (
    id SERIAL PRIMARY KEY,
    workspace_id INTEGER NOT NULL REFERENCES public.bd_ai_workspaces(id) ON DELETE CASCADE,
    version_number INTEGER NOT NULL,
    source VARCHAR(16) NOT NULL,
    analysis JSON NOT NULL,
    remarks TEXT,
    parent_version_id INTEGER REFERENCES public.bd_ai_recommendation_versions(id) ON DELETE SET NULL,
    created_by_id INTEGER REFERENCES public.users(id) ON DELETE SET NULL,
    created_at TIMESTAMP NOT NULL,
    CONSTRAINT uq_bd_ai_workspace_recommendation_version UNIQUE (workspace_id, version_number),
    CONSTRAINT ck_bd_ai_recommendation_version_number CHECK (version_number >= 1),
    CONSTRAINT ck_bd_ai_recommendation_source CHECK (source IN ('ai', 'employee'))
);

CREATE INDEX IF NOT EXISTS ix_bd_ai_recommendation_versions_workspace_id
    ON public.bd_ai_recommendation_versions (workspace_id);
CREATE INDEX IF NOT EXISTS ix_bd_ai_recommendation_versions_created_at
    ON public.bd_ai_recommendation_versions (created_at);

CREATE TABLE IF NOT EXISTS public.bd_ai_messages (
    id SERIAL PRIMARY KEY,
    workspace_id INTEGER NOT NULL REFERENCES public.bd_ai_workspaces(id) ON DELETE CASCADE,
    sender_user_id INTEGER REFERENCES public.users(id) ON DELETE SET NULL,
    sender_type VARCHAR(16) NOT NULL,
    kind VARCHAR(24) NOT NULL DEFAULT 'message',
    content TEXT NOT NULL,
    recommendation_version_id INTEGER REFERENCES public.bd_ai_recommendation_versions(id) ON DELETE SET NULL,
    created_at TIMESTAMP NOT NULL,
    CONSTRAINT ck_bd_ai_message_sender_type CHECK (sender_type IN ('employee', 'manager', 'ai', 'system')),
    CONSTRAINT ck_bd_ai_message_kind CHECK (kind IN ('message', 'analysis', 'remark', 'share', 'submission', 'decision'))
);

CREATE INDEX IF NOT EXISTS ix_bd_ai_messages_workspace_id
    ON public.bd_ai_messages (workspace_id);
CREATE INDEX IF NOT EXISTS ix_bd_ai_messages_workspace_order
    ON public.bd_ai_messages (workspace_id, id);
CREATE INDEX IF NOT EXISTS ix_bd_ai_messages_sender_user_id
    ON public.bd_ai_messages (sender_user_id);

CREATE TABLE IF NOT EXISTS public.bd_ai_documents (
    id SERIAL PRIMARY KEY,
    workspace_id INTEGER NOT NULL REFERENCES public.bd_ai_workspaces(id) ON DELETE CASCADE,
    filename VARCHAR(255) NOT NULL,
    storage_key VARCHAR(512) NOT NULL UNIQUE,
    mime_type VARCHAR(100),
    file_size INTEGER NOT NULL,
    uploaded_by_id INTEGER NOT NULL REFERENCES public.users(id) ON DELETE RESTRICT,
    status VARCHAR(24) NOT NULL DEFAULT 'processing',
    error TEXT,
    created_at TIMESTAMP NOT NULL,
    updated_at TIMESTAMP NOT NULL,
    CONSTRAINT ck_bd_ai_document_status CHECK (status IN ('processing', 'processed', 'needs_ocr', 'failed'))
);

CREATE INDEX IF NOT EXISTS ix_bd_ai_documents_workspace_id
    ON public.bd_ai_documents (workspace_id);

CREATE TABLE IF NOT EXISTS public.bd_ai_document_extractions (
    id SERIAL PRIMARY KEY,
    document_id INTEGER NOT NULL UNIQUE REFERENCES public.bd_ai_documents(id) ON DELETE CASCADE,
    status VARCHAR(24) NOT NULL,
    extracted_text TEXT,
    structure JSON,
    warnings JSON,
    char_count INTEGER NOT NULL DEFAULT 0,
    error TEXT,
    extracted_at TIMESTAMP NOT NULL,
    CONSTRAINT ck_bd_ai_extraction_status CHECK (status IN ('processed', 'needs_ocr', 'failed'))
);

CREATE TABLE IF NOT EXISTS public.bd_department_capabilities (
    id SERIAL PRIMARY KEY,
    department_code VARCHAR(60) NOT NULL UNIQUE,
    services JSON NOT NULL DEFAULT '[]'::json,
    technical_expertise JSON NOT NULL DEFAULT '[]'::json,
    supported_input_data JSON NOT NULL DEFAULT '[]'::json,
    supported_output_formats JSON NOT NULL DEFAULT '[]'::json,
    software_capabilities JSON NOT NULL DEFAULT '[]'::json,
    equipment_capabilities JSON NOT NULL DEFAULT '[]'::json,
    processing_capabilities JSON NOT NULL DEFAULT '[]'::json,
    deliverables JSON NOT NULL DEFAULT '[]'::json,
    technical_limitations JSON NOT NULL DEFAULT '[]'::json,
    dependencies JSON NOT NULL DEFAULT '[]'::json,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    created_by_id INTEGER REFERENCES public.users(id) ON DELETE SET NULL,
    updated_by_id INTEGER REFERENCES public.users(id) ON DELETE SET NULL,
    created_at TIMESTAMP NOT NULL,
    updated_at TIMESTAMP NOT NULL,
    CONSTRAINT uq_bd_department_capability_code UNIQUE (department_code)
);

CREATE INDEX IF NOT EXISTS ix_bd_department_capabilities_is_active
    ON public.bd_department_capabilities (is_active);

COMMIT;
