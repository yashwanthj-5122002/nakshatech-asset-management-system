-- Rollback for 20261223_bd_ai_workspace.sql.
--
-- DESTRUCTIVE: drops the seven additive BD AI workspace/capability tables and
-- every workspace conversation, document reference and recommendation version
-- created after deployment. Existing business data is NOT touched:
--   * bd_ai_submissions / bd_ai_submission_revisions / bd_ai_submission_events
--     (the manager approval workflow) are preserved.
--   * users, finance_clients, finance_projects and every other module table
--     are preserved.
--
-- Before running, export workspace data if it must be retained:
--   COPY public.bd_ai_messages TO '/tmp/bd_ai_messages.csv' CSV HEADER;
--   COPY public.bd_ai_recommendation_versions TO '/tmp/bd_ai_recommendation_versions.csv' CSV HEADER;

BEGIN;

DROP TABLE IF EXISTS public.bd_ai_document_extractions;
DROP TABLE IF EXISTS public.bd_ai_documents;
DROP TABLE IF EXISTS public.bd_ai_messages;
DROP TABLE IF EXISTS public.bd_ai_recommendation_versions;
DROP TABLE IF EXISTS public.bd_ai_workspace_participants;
DROP TABLE IF EXISTS public.bd_ai_workspaces;
DROP TABLE IF EXISTS public.bd_department_capabilities;

COMMIT;

-- Code rollback: remove the workspace_models/workspace_router include lines
-- from backend/app/modules/bd_ai/router.py, delete
-- backend/app/modules/bd_ai/{workspace_models,workspace_schemas,
-- workspace_service,workspace_router,extraction,storage}.py and revert the
-- additive guardrails/providers changes. No other module imports the new
-- files; the legacy /summarize, /refine and submission endpoints stay intact.
