BEGIN;

ALTER TABLE management_client_intakes ADD COLUMN IF NOT EXISTS assigned_bd_user_id INTEGER REFERENCES users(id) ON DELETE RESTRICT;

CREATE INDEX IF NOT EXISTS ix_management_client_intakes_assigned_bd_user_id ON management_client_intakes (assigned_bd_user_id);

ALTER TABLE management_project_links ADD COLUMN IF NOT EXISTS bd_managed BOOLEAN NOT NULL DEFAULT FALSE;

COMMIT;
