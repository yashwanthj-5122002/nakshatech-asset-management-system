#!/bin/bash
# Encrypted recovery point for native Linux/cPanel. Does not need the ERP running.
# Cron, every 10 minutes (runs at most once per hour, and catches up after downtime):
#   */10 * * * * /path/to/cpanel/cron/run_recovery_point.sh
set -euo pipefail
umask 077

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_ROOT="${NAKSHA_APP_ROOT:-$(cd "$SCRIPT_DIR/../.." && pwd)}"
BACKEND_DIR="${NAKSHA_BACKEND_DIR:-$APP_ROOT/backend}"
PYTHON_BIN="${NAKSHA_PYTHON_BIN:-python3}"
ENV_FILE="${NAKSHA_ENV_FILE:-$BACKEND_DIR/.env}"

# Read only the settings the worker needs. The file is parsed, never executed.
if [[ -f "$ENV_FILE" ]]; then
  while IFS='=' read -r name value || [[ -n "$name" ]]; do
    case "$name" in
      DATABASE_URL|MINIO_*|RECOVERY_*|BACKUP_TIMEZONE|PG_DUMP_BIN|PG_RESTORE_BIN)
        value="${value%$'\r'}"
        if [[ "$value" =~ ^\"(.*)\"$ || "$value" =~ ^\'(.*)\'$ ]]; then value="${BASH_REMATCH[1]}"; fi
        export "$name=$value" ;;
    esac
  done < "$ENV_FILE"
fi

VAULT="${RECOVERY_VAULT_ROOT:-$HOME/nakshatech_recovery_vault}"
export RECOVERY_VAULT_ROOT="$VAULT"
mkdir -p "$VAULT"
exec "$PYTHON_BIN" "$BACKEND_DIR/scripts/recovery_worker.py" once >> "$VAULT/recovery.log" 2>&1
