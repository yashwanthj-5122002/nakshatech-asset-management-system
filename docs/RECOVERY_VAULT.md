# Encrypted recovery vault

Complete, verified copies of the ERP (PostgreSQL and every MinIO document), made every hour by a separate
`backup-worker`. It needs the database and MinIO, but not the ERP backend, so it keeps working while the ERP is down.

The Excel exports and the existing Backup Center features are unchanged. Excel files are for reading; only recovery
points can rebuild the ERP.

## What is kept

| Kept | Default | Setting |
|---|---|---|
| Every hourly point | 48 hours | `RECOVERY_HOURLY_RETENTION_HOURS` |
| Last point of each day | 365 days | `RECOVERY_DAILY_RETENTION_DAYS` |
| Last point of each month | 12 months | `RECOVERY_MONTHLY_RETENTION_MONTHS` |

The newest 24 points are always kept, even if the clock is wrong. Days follow `BACKUP_TIMEZONE`.

Each point is a full copy of all documents. Allow roughly **420 x (database dump + documents)** of disk space. When
space is short (`RECOVERY_MIN_FREE_GB`, default 5), the worker stops and reports it; it never deletes early to make room.

## Set up on Windows with Docker

1. In `.env`, optionally set `RECOVERY_VAULT_HOST_PATH` and `RECOVERY_KEY_HOST_DIR`. The defaults are folders beside the
   repository: `E:\NakshaTech_ERP_Recovery_Vault` and `E:\NakshaTech_ERP_Recovery_Key`.
2. Run `SETUP_RECOVERY_VAULT_WINDOWS.cmd`. It starts only the worker.
3. **Copy `recovery.key` somewhere safe, away from this computer** (for example a password manager and a sealed USB
   stick). Without it, no backup can be opened by anyone. Never store it in the vault or in Git.
4. Run `docker compose up -d --build backend` at a quiet time, so the Backup Center can read the vault. This restarts
   the ERP backend briefly.

Docker Desktop must be set to start when you sign in. After any downtime the worker makes one catch-up point at once;
hours missed while the computer was off cannot be recreated.

## Set up on native Linux or cPanel

Install `pg_dump` and `pg_restore` with the **same major version as the server**. Set `RECOVERY_VAULT_ROOT` and
`RECOVERY_KEY_FILE` in the private environment file (see `cpanel/backend.env.example`), both outside `public_html`.

```bash
cd ~/crm_backend
RECOVERY_KEY_FILE=$HOME/.nakshatech/recovery.key ~/crm_venv/bin/python scripts/recovery_worker.py keygen
```

Then add a cron job. It runs at most once per hour, and the ten-minute interval gives retries and catch-up:

```cron
*/10 * * * * NAKSHA_BACKEND_DIR=$HOME/crm_backend NAKSHA_PYTHON_BIN=$HOME/crm_venv/bin/python bash $HOME/repositories/nakshatech-asset-management-system/cpanel/cron/run_recovery_point.sh
```

## Copy archives to an office PC

The PC connects out to the hosted server over HTTPS, so it needs no open ports. Files stay encrypted, and the key is
never sent.

1. On the server set `LOCAL_BACKUP_AGENT_ENABLED=true`, a `LOCAL_BACKUP_AGENT_TOKEN` of at least 32 characters, and
   `RECOVERY_TRANSFER_ENABLED=true`.
2. On the PC run `INSTALL_LOCAL_BACKUP_AGENT_WINDOWS.cmd` as Administrator and answer `y` to the recovery archive
   question.

Each file is checked by SHA-256 before it is kept. The PC applies its own retention, and deletes nothing in a run where
any download failed.

## Check it

The Backup Center shows health, history and failures to Admin, Software Team and Management. From a terminal:

```bash
docker compose exec backup-worker python scripts/recovery_worker.py list
docker compose exec backup-worker python scripts/recovery_worker.py health
docker compose exec backup-worker python scripts/recovery_worker.py verify latest
```

`incomplete` consistency means the ERP refers to documents that are not in MinIO, or that differ from their recorded
checksum. The backup itself is sound; the ERP's own document store needs attention.

## Recover

Restores only write to a **new** database and to empty buckets. There is no option to overwrite.

1. Restore into new names beside the live system, and note the point you choose from `list`:

   ```bash
   docker compose exec backup-worker python scripts/recovery_worker.py restore latest --new-database erp_recovered --bucket-prefix recovered-
   ```

   The command checks the archive first, then compares row counts for every table and re-hashes every document.
2. Check the recovered data.
3. At an agreed time stop the backend, point `DATABASE_URL` and `MINIO_BUCKET` at the recovered names, and start it.
   Keep the old database until everyone is satisfied.

To recover onto a different server, set these for the command: `RESTORE_DATABASE_URL`, `RESTORE_MINIO_ENDPOINT`,
`RESTORE_MINIO_USER`, `RESTORE_MINIO_PASSWORD`. On blank servers use `--bucket-prefix ""` to keep the original bucket
names. MinIO rejects host names that contain underscores.

If the hosting account cannot create databases, create an empty one in the control panel and use
`--empty-database NAME`. The PostGIS extensions may need to be allowed by the host.

`extract latest /some/empty/folder` writes decrypted files for manual work. Delete them afterwards.

Practise a restore at least every three months, using the off-site copy of the key.

## Not included

- `.env` files, the encryption key, Redis data, application code and PostgreSQL roles. Keep secrets in a password
  manager.
- Old versions of documents, if MinIO versioning is turned on.
- Changes made since the last hourly point: up to one hour of work can be lost.
- Email alerts. Failures appear in the Backup Center and in `docker compose logs backup-worker`.
