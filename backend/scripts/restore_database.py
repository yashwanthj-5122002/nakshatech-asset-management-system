#!/usr/bin/env python3
"""Restore a Backup Center .dump file into a NEW PostgreSQL database.

The live database is never touched: the target is created by this script, and
an existing database name is refused. After checking the restored copy, point
DATABASE_URL at it during a maintenance window.

For encrypted recovery points use scripts/recovery_worker.py restore.
"""
from __future__ import annotations

import argparse
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app" / "modules" / "backup"))
import recovery  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="Restore a NakshaTech .dump into a new database")
    parser.add_argument("dump", type=Path)
    parser.add_argument("--new-database", required=True, help="created by this script; refused if it exists")
    parser.add_argument("--confirm", required=True, help="Must be exactly RESTORE-NAKSHATECH")
    parser.add_argument("--pg-restore-bin", default="pg_restore")
    args = parser.parse_args()
    if args.confirm != "RESTORE-NAKSHATECH":
        print("Confirmation phrase is incorrect.", file=sys.stderr)
        return 2
    if not args.dump.is_file():
        print(f"Dump not found: {args.dump}", file=sys.stderr)
        return 2
    try:
        cfg = recovery.Config.from_env()
        cfg.pg_restore = args.pg_restore_bin
        with args.dump.open("rb") as source:
            counts = recovery.restore_dump(cfg, cfg.database_url, args.new_database, source)
    except recovery.RecoveryError as exc:
        print(f"FAILED: {exc}", file=sys.stderr)
        return 1
    print(f"Restored {len(counts)} tables, {sum(counts.values())} rows into {args.new_database}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
