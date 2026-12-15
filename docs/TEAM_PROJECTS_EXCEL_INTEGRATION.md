# Team Projects and Excel Export Integration

## Team Projects

The existing Team Projects module requires explicit activation
and authorized department-level permission grants.

Enable the following environment variable in the backend:

TEAM_PROJECTS_ENABLED=true

Alternatively, use the existing Compose overlay:

docker-compose.team-projects.local-master.yml

Recreate the backend using the deployment's existing Compose
configuration and verify backend health.

Check the Team Projects database tables:

python -m app.modules.team_projects.migrate check

If module tables are missing, apply the module migration:

python -m app.modules.team_projects.migrate apply

## Authorized department manager permissions

Run the following commands inside the backend container,
after confirming that the accounts are authorized managers:

python -m app.modules.team_projects.migrate grant --email ortho@nakshatech.com --permission manager
python -m app.modules.team_projects.migrate grant --email lidar@nakshatech.com --permission manager
python -m app.modules.team_projects.migrate grant --email mobilemapping@nakshatech.com --permission manager
python -m app.modules.team_projects.migrate grant --email laserscanning@nakshatech.com --permission manager
python -m app.modules.team_projects.migrate grant --email civil@nakshatech.com --permission manager
python -m app.modules.team_projects.migrate grant --email bd@nakshatech.com --permission manager

Management accounts:

- chethan@nakshatech.com
- vinod@nakshatech.com

Management oversight is provided through the existing
management authorization rules.

Do not bypass role checks or grant manager access to
ordinary employees.

## Excel export improvements

- Human-readable production, QC and QA durations.
- Seconds, minutes and hours displayed automatically.
- Numeric Excel duration values retained.
- Employee Productivity duration formatting.
- File Activity duration formatting.
- Activity History duration formatting.
- Legacy Tile Activity duration formatting.
- Project completion summary below the Area Master table.
- Actual production quantities and tracked stage totals.

## Validation after merge

- Backend health must return healthy.
- Verify Team Projects for authorized managers.
- Verify management oversight for both management accounts.
- Verify department-level access restrictions.
- Verify client management and existing security features.
- Download and inspect the updated Project Workbook.
- Reconcile completion summary against actual activity records.
- Run production reporting regression tests on a test database.

Do not upload local environment files, database backups,
passwords, authentication tokens or production credentials.
