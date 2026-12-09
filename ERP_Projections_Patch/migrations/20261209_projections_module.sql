-- NakshaTech ERP — Projections module (additive)
-- Adds only new prj_* tables. No existing table, row or constraint is changed.
-- Reversible: see 20261209_projections_module_rollback.sql
--
-- The application also creates these tables at startup through
-- Base.metadata.create_all for both PostgreSQL and SQLite, so running this file
-- is optional on a fresh schema and required only when the deployment process
-- applies explicit SQL migrations.

BEGIN;

SET LOCAL lock_timeout = '10s';

CREATE TABLE IF NOT EXISTS public.prj_business_projections (
    id SERIAL PRIMARY KEY,
    opportunity_code VARCHAR(40) NOT NULL,
    name VARCHAR(255) NOT NULL,
    expected_project_name VARCHAR(255),
    client_id INTEGER REFERENCES public.finance_clients(id) ON DELETE SET NULL,
    client_name VARCHAR(255),
    is_existing_client BOOLEAN NOT NULL DEFAULT FALSE,
    client_organization VARCHAR(255),
    country VARCHAR(100),
    project_location VARCHAR(255),
    department_code VARCHAR(30),
    project_category VARCHAR(120),
    service_type VARCHAR(120),
    description TEXT,
    scope_of_work TEXT,
    opportunity_source VARCHAR(120),
    bd_employee_id INTEGER REFERENCES public.users(id) ON DELETE SET NULL,
    bd_manager_id INTEGER REFERENCES public.users(id) ON DELETE SET NULL,
    project_manager_id INTEGER REFERENCES public.users(id) ON DELETE SET NULL,
    bd_opportunity_id INTEGER REFERENCES public.ops_v701_bd_opportunities(id) ON DELETE SET NULL,
    project_type VARCHAR(20) NOT NULL DEFAULT 'regular',
    stage VARCHAR(40) NOT NULL DEFAULT 'new_opportunity',
    status VARCHAR(30) NOT NULL DEFAULT 'draft',
    expected_work_order_date DATE,
    expected_start_date DATE,
    expected_end_date DATE,
    expected_delivery_date DATE,
    expected_value NUMERIC(18, 2),
    currency VARCHAR(8) NOT NULL DEFAULT 'INR',
    estimated_execution_cost NUMERIC(18, 2),
    manpower_cost NUMERIC(18, 2),
    survey_cost NUMERIC(18, 2),
    equipment_cost NUMERIC(18, 2),
    software_cost NUMERIC(18, 2),
    travel_logistics_cost NUMERIC(18, 2),
    subcontracting_cost NUMERIC(18, 2),
    other_cost NUMERIC(18, 2),
    winning_probability NUMERIC(5, 2),
    probability_overridden BOOLEAN NOT NULL DEFAULT FALSE,
    probability_updated_at TIMESTAMP,
    revision_number INTEGER NOT NULL DEFAULT 1,
    submitted_at TIMESTAMP,
    reviewed_by_id INTEGER REFERENCES public.users(id) ON DELETE SET NULL,
    approved_by_id INTEGER REFERENCES public.users(id) ON DELETE SET NULL,
    approved_at TIMESTAMP,
    review_comments TEXT,
    linked_project_id INTEGER REFERENCES public.finance_projects(id) ON DELETE SET NULL,
    confirmed_at TIMESTAMP,
    created_by_id INTEGER REFERENCES public.users(id) ON DELETE SET NULL,
    updated_by_id INTEGER REFERENCES public.users(id) ON DELETE SET NULL,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_prj_business_projection_code UNIQUE (opportunity_code),
    CONSTRAINT uq_prj_business_projection_bd_link UNIQUE (bd_opportunity_id),
    CONSTRAINT uq_prj_business_projection_project_link UNIQUE (linked_project_id),
    CONSTRAINT ck_prj_business_probability CHECK (
        winning_probability IS NULL OR (winning_probability >= 0 AND winning_probability <= 100)
    )
);

CREATE INDEX IF NOT EXISTS ix_prj_business_projections_status ON public.prj_business_projections (status);
CREATE INDEX IF NOT EXISTS ix_prj_business_projections_stage ON public.prj_business_projections (stage);
CREATE INDEX IF NOT EXISTS ix_prj_business_projections_department ON public.prj_business_projections (department_code);
CREATE INDEX IF NOT EXISTS ix_prj_business_projections_client ON public.prj_business_projections (client_id);
CREATE INDEX IF NOT EXISTS ix_prj_business_projections_expected_start ON public.prj_business_projections (expected_start_date);
CREATE INDEX IF NOT EXISTS ix_prj_business_projections_expected_end ON public.prj_business_projections (expected_end_date);
CREATE INDEX IF NOT EXISTS ix_prj_business_projection_pipeline ON public.prj_business_projections (status, stage);
CREATE INDEX IF NOT EXISTS ix_prj_business_projection_dates ON public.prj_business_projections (expected_start_date, expected_end_date);

CREATE TABLE IF NOT EXISTS public.prj_manpower_requirements (
    id SERIAL PRIMARY KEY,
    projection_id INTEGER NOT NULL REFERENCES public.prj_business_projections(id) ON DELETE CASCADE,
    department_code VARCHAR(30) NOT NULL,
    role_title VARCHAR(120),
    employee_count INTEGER NOT NULL DEFAULT 0,
    required_hours NUMERIC(14, 2),
    allocation_percent NUMERIC(5, 2),
    start_date DATE,
    end_date DATE,
    estimated_cost NUMERIC(18, 2),
    notes TEXT,
    CONSTRAINT ck_prj_manpower_count CHECK (employee_count >= 0),
    CONSTRAINT ck_prj_manpower_allocation CHECK (
        allocation_percent IS NULL OR (allocation_percent >= 0 AND allocation_percent <= 100)
    )
);

CREATE INDEX IF NOT EXISTS ix_prj_manpower_requirements_projection ON public.prj_manpower_requirements (projection_id);
CREATE INDEX IF NOT EXISTS ix_prj_manpower_requirements_department ON public.prj_manpower_requirements (department_code);
CREATE INDEX IF NOT EXISTS ix_prj_manpower_projection_department ON public.prj_manpower_requirements (projection_id, department_code);

CREATE TABLE IF NOT EXISTS public.prj_billing_milestones (
    id SERIAL PRIMARY KEY,
    projection_id INTEGER NOT NULL REFERENCES public.prj_business_projections(id) ON DELETE CASCADE,
    kind VARCHAR(20) NOT NULL DEFAULT 'invoice',
    sequence INTEGER NOT NULL DEFAULT 1,
    label VARCHAR(160),
    expected_amount NUMERIC(18, 2),
    expected_date DATE,
    payment_terms_days INTEGER,
    notes TEXT,
    CONSTRAINT ck_prj_milestone_kind CHECK (kind IN ('invoice', 'payment'))
);

CREATE INDEX IF NOT EXISTS ix_prj_billing_milestones_projection ON public.prj_billing_milestones (projection_id);
CREATE INDEX IF NOT EXISTS ix_prj_billing_milestones_expected_date ON public.prj_billing_milestones (expected_date);
CREATE INDEX IF NOT EXISTS ix_prj_milestone_projection_kind ON public.prj_billing_milestones (projection_id, kind);

CREATE TABLE IF NOT EXISTS public.prj_projection_revisions (
    id SERIAL PRIMARY KEY,
    entity_type VARCHAR(20) NOT NULL,
    entity_id INTEGER NOT NULL,
    revision_number INTEGER NOT NULL DEFAULT 1,
    action VARCHAR(60) NOT NULL,
    from_status VARCHAR(30),
    to_status VARCHAR(30),
    comments TEXT,
    changes_json TEXT,
    snapshot_json TEXT,
    actor_id INTEGER REFERENCES public.users(id) ON DELETE SET NULL,
    actor_role VARCHAR(30),
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS ix_prj_projection_revisions_entity ON public.prj_projection_revisions (entity_type, entity_id);
CREATE INDEX IF NOT EXISTS ix_prj_revision_entity ON public.prj_projection_revisions (entity_type, entity_id, revision_number);
CREATE INDEX IF NOT EXISTS ix_prj_projection_revisions_created ON public.prj_projection_revisions (created_at);

CREATE TABLE IF NOT EXISTS public.prj_project_forecasts (
    id SERIAL PRIMARY KEY,
    project_id INTEGER NOT NULL REFERENCES public.finance_projects(id) ON DELETE CASCADE,
    version INTEGER NOT NULL DEFAULT 1,
    is_baseline BOOLEAN NOT NULL DEFAULT FALSE,
    planned_duration_days INTEGER,
    planned_production_hours NUMERIC(14, 2),
    planned_qc_hours NUMERIC(14, 2),
    planned_qa_hours NUMERIC(14, 2),
    planned_rework_hours NUMERIC(14, 2),
    planned_delivery_date DATE,
    planned_manpower_count INTEGER,
    planned_quantity NUMERIC(18, 3),
    planned_execution_cost NUMERIC(18, 2),
    planned_revenue NUMERIC(18, 2),
    planned_profit NUMERIC(18, 2),
    planned_profit_margin NUMERIC(5, 2),
    currency VARCHAR(8) NOT NULL DEFAULT 'INR',
    revision_reason TEXT,
    created_by_id INTEGER REFERENCES public.users(id) ON DELETE SET NULL,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_prj_project_forecast_version UNIQUE (project_id, version)
);

CREATE INDEX IF NOT EXISTS ix_prj_project_forecasts_project ON public.prj_project_forecasts (project_id);
CREATE INDEX IF NOT EXISTS ix_prj_project_forecasts_delivery ON public.prj_project_forecasts (planned_delivery_date);
CREATE INDEX IF NOT EXISTS ix_prj_project_forecast_project_version ON public.prj_project_forecasts (project_id, version);

CREATE TABLE IF NOT EXISTS public.prj_projection_config (
    id SERIAL PRIMARY KEY,
    key VARCHAR(80) NOT NULL,
    value_json TEXT NOT NULL,
    updated_by_id INTEGER REFERENCES public.users(id) ON DELETE SET NULL,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_prj_projection_config_key UNIQUE (key)
);

CREATE INDEX IF NOT EXISTS ix_prj_projection_config_key ON public.prj_projection_config (key);

COMMIT;
