# Projections module patch

This bundle adds the Projections module to NakshaTech ERP. It contains only the
new files and the three edited files. No existing module is rewritten.

## Contents

| Path | Purpose |
|---|---|
| `files/` | Full copy of every file, at its project-relative path |
| `manifest.json` | Patch list with the before and after SHA-256 of each file |
| `projections_module.diff` | Unified diff of the same change (reference) |
| `apply_projections.ps1` | Safe file apply script |
| `rollback_projections.ps1` | Restores the backup made by the apply script |
| `migrations/` | Forward and rollback SQL for the six `prj_*` tables |
| `README_Projections.md` | This file |

## Apply

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\apply_projections.ps1 `
  -TargetPath "E:\nakshatech-erp-shreeyansh1"
```

The script:

1. Checks the target folder for `backend/app/main.py` and `frontend/src`.
2. Checks every file hash before it writes. It stops if a local edit is found.
3. Backs up every file it touches to `projection_patch_backup_<timestamp>`.
4. Copies the files and verifies the result.

Use `-Force` only when you accept overwriting a file that has local changes.

## Database

Startup calls `Base.metadata.create_all`, so the six tables are created on the
first backend start. To run the SQL yourself:

```bash
psql "$DATABASE_URL" -f backend/migrations/20261209_projections_module.sql
```

No existing table, column or row is changed. The script never deletes data.

## Restart

```bash
docker compose up -d --build backend frontend
```

## Check

```bash
cd backend
.venv/Scripts/python.exe -m pytest tests/test_projections_module.py -q
cd ../frontend && npx tsc -b && npm run build
```

Open `/projections` as Management, Finance, BD or a technical Project Manager.

## Rollback

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\rollback_projections.ps1 `
  -TargetPath "E:\nakshatech-erp-shreeyansh1"
```

It restores the backed-up files and removes files that the patch added. It does
not touch the database. To drop the projection tables, export `prj_*` data first
and then run `migrations/20261209_projections_module_rollback.sql`. Projections
created after deployment will be lost by that SQL rollback; the business
opportunities and confirmed projects stay intact.

## Test evidence

`pytest tests/test_projections_module.py tests/test_module_route_contracts.py -q`
gave 11 passed. `npx tsc -b` and `npm run build` passed. See
`docs/PROJECTIONS_MODULE.md` for formulas, endpoints, the permission matrix and
the known limits.
