-- NakshaTech ERP — Projections module rollback
--
-- DESTRUCTIVE: drops the six additive prj_* tables and every projection row
-- created after deployment. Existing business data (projects, clients, BD
-- opportunities, invoices, payments, expenses, employees) is NOT touched.
--
-- Before running, export projection data if it must be retained:
--   COPY public.prj_business_projections TO '/tmp/prj_business_projections.csv' CSV HEADER;
--   COPY public.prj_project_forecasts TO '/tmp/prj_project_forecasts.csv' CSV HEADER;
--   COPY public.prj_projection_revisions TO '/tmp/prj_projection_revisions.csv' CSV HEADER;
--   COPY public.prj_manpower_requirements TO '/tmp/prj_manpower_requirements.csv' CSV HEADER;
--   COPY public.prj_billing_milestones TO '/tmp/prj_billing_milestones.csv' CSV HEADER;
--   COPY public.prj_projection_config TO '/tmp/prj_projection_config.csv' CSV HEADER;

BEGIN;

DROP TABLE IF EXISTS public.prj_projection_config;
DROP TABLE IF EXISTS public.prj_project_forecasts;
DROP TABLE IF EXISTS public.prj_projection_revisions;
DROP TABLE IF EXISTS public.prj_billing_milestones;
DROP TABLE IF EXISTS public.prj_manpower_requirements;
DROP TABLE IF EXISTS public.prj_business_projections;

COMMIT;

-- Code rollback: revert the two additive imports/include_router lines in
-- backend/app/main.py and remove backend/app/modules/projections plus the
-- frontend feature folder and its route/navigation entries. No other module
-- imports the projections package.
