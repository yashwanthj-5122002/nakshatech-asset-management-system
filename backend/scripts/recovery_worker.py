#!/usr/bin/env python3
"""Independent ERP recovery worker and command-line tool.

  keygen                      create the encryption key (never replaces one)
  loop                        stay running; used by the backup-worker container
  once [--force]              back up if due; used by cron on native Linux/cPanel
  list | verify | health      inspect the vault
  restore | extract           recover into a NEW or EMPTY target only

The FastAPI application is never imported, so this works while the ERP is down.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta
import os
from pathlib import Path
import sys
import threading
import time

# Load recovery.py directly: importing it as app.modules.backup would pull in the ERP.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app" / "modules" / "backup"))
import recovery as rv  # noqa: E402

RETRY_SECONDS = 300


def log(message: str) -> None:
    print(f"{rv.utcnow().isoformat(timespec='seconds')} {message}", flush=True)


class Status:
    def __init__(self, cfg: rv.Config, mode: str):
        self.path = cfg.vault / rv.STATUS_FILE
        self.lock = threading.Lock()
        self.data = rv.read_status(cfg.vault)
        self.update(mode=mode, state="idle", interval_minutes=cfg.interval_minutes,
                    retention={"hourly_hours": cfg.hourly_hours, "daily_days": cfg.daily_days,
                               "monthly_months": cfg.monthly_months})

    def update(self, **changes) -> None:
        with self.lock:
            # Re-read first: a manual run may have recorded results since this process last did.
            self.data = {**(rv.read_status(self.path.parent) or self.data), **changes,
                         "heartbeat_at": rv.utcnow().isoformat()}
            try:
                rv.write_json(self.path, self.data)
            except OSError as exc:
                log(f"WARNING status file could not be written: {exc}")


def scrub(cfg: rv.Config, status: Status, key: bytes) -> None:
    """Authenticate every manifest and re-hash the point checked longest ago.

    The dashboard has no key, so it relies on this to learn about edited or rotting points.
    """
    points, problems = rv.list_points(cfg.vault, key)
    checked = {p["id"]: status.data.get("scrubbed", {}).get(p["id"], "") for p in points}
    damaged = {k: v for k, v in status.data.get("damaged_points", {}).items() if k in checked}
    damaged.update(problem.split(": ", 1) for problem in problems)
    if checked:
        point = min(checked, key=lambda name: (checked[name], name))
        files = next(p["files"] for p in points if p["id"] == point)
        bad = [n for n, d in files.items() if rv.file_sha256(cfg.points_dir / point / n) != d["sha256"]]
        checked[point] = rv.utcnow().isoformat()
        if bad:
            damaged[point] = ", ".join(bad)
            log(f"ERROR integrity re-check failed: {point}: {damaged[point]}")
        else:
            damaged.pop(point, None)
    status.update(scrubbed=checked, damaged_points=damaged)


def backup(cfg: rv.Config, status: Status, trigger: str) -> bool:
    status.update(state="running", last_attempt_at=rv.utcnow().isoformat())
    try:
        key = rv.load_key(cfg.key_file)
        manifest = rv.create_point(cfg, key, trigger)
    except rv.AlreadyRunning as exc:
        log(str(exc))
        status.update(state="idle")
        return True
    except Exception as exc:
        failure = {"at": rv.utcnow().isoformat(), "error": f"{type(exc).__name__}: {exc}"[:1500]}
        log(f"ERROR backup failed: {failure['error']}")
        status.update(state="failed", last_error=failure["error"],
                      consecutive_failures=status.data.get("consecutive_failures", 0) + 1,
                      failures=[failure, *status.data.get("failures", [])][:20])
        return False
    log(f"VERIFIED {manifest['id']}: {manifest['database']['tables']} tables, {manifest['database']['rows']} rows, "
        f"documents={manifest['documents']}, consistency={manifest['consistency']['status']}, "
        f"{manifest['duration_seconds']}s")
    status.update(state="idle", last_error=None, consecutive_failures=0)
    try:
        for point in rv.prune(cfg, key):
            log(f"Removed expired {point}")
        scrub(cfg, status, key)
    except Exception as exc:
        log(f"ERROR maintenance failed: {exc}")
        status.update(last_error=f"Maintenance failed: {exc}"[:1500])
    return True


def loop(cfg: rv.Config) -> int:
    status = Status(cfg, "loop")

    def beat() -> None:
        while True:
            time.sleep(60)
            status.update()

    threading.Thread(target=beat, daemon=True).start()
    log(f"Worker started: every {cfg.interval_minutes} minutes into {cfg.vault}")
    retry_at = 0.0
    first = True
    while True:
        points, _ = rv.list_points(cfg.vault)
        if time.monotonic() >= retry_at and rv.is_due(points, rv.utcnow(), cfg.interval_minutes):
            if not backup(cfg, status, "catch-up" if first else "scheduled"):
                retry_at = time.monotonic() + RETRY_SECONDS
        first = False
        time.sleep(15)


def once(cfg: rv.Config, force: bool, trigger: str) -> int:
    # A manual run beside the container must not relabel the container's status as cron.
    mode = "loop" if rv.read_status(cfg.vault).get("mode") == "loop" else "cron"
    status = Status(cfg, mode)
    points, _ = rv.list_points(cfg.vault)
    if not force and not rv.is_due(points, rv.utcnow(), cfg.interval_minutes):
        log("Not due")
        return 0
    return 0 if backup(cfg, status, trigger) else 1


def health(cfg: rv.Config) -> int:
    points, problems = rv.list_points(cfg.vault)
    state, reasons = rv.assess_health(points, problems, rv.read_status(cfg.vault), rv.utcnow(), cfg.interval_minutes)
    print(state, *reasons, sep="\n  ")
    return 0 if state in {"healthy", "warning"} else 1


def alive(cfg: rv.Config) -> int:
    heartbeat = rv.read_status(cfg.vault).get("heartbeat_at")
    return 0 if heartbeat and rv.utcnow() - datetime.fromisoformat(heartbeat) < timedelta(minutes=5) else 1


def pick(cfg: rv.Config, key: bytes, requested: str) -> str:
    if requested != "latest":
        return requested
    points, _ = rv.list_points(cfg.vault, key)
    if not points:
        raise rv.RecoveryError("The vault has no usable recovery point")
    return points[0]["id"]


def restore(cfg: rv.Config, key: bytes, args) -> int:
    env = os.environ.get
    database = args.new_database or args.empty_database
    if not database and args.bucket_prefix is None:
        raise rv.RecoveryError("Choose --new-database or --empty-database, and/or --bucket-prefix")
    point = pick(cfg, key, args.point)
    if database:
        result = rv.restore_database(cfg, point, key, env("RESTORE_DATABASE_URL") or cfg.database_url,
                                     database, into_empty=bool(args.empty_database))
        log(f"DATABASE RESTORED from {point}: {result}")
    if args.bucket_prefix is not None:
        client = rv.minio_client(env("RESTORE_MINIO_ENDPOINT") or cfg.minio_endpoint,
                                 env("RESTORE_MINIO_USER") or cfg.minio_user,
                                 env("RESTORE_MINIO_PASSWORD") or cfg.minio_password, cfg.minio_secure)
        log(f"DOCUMENTS RESTORED from {point}: {rv.restore_documents(cfg, point, key, client, args.bucket_prefix)}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("keygen", "loop", "list", "health", "alive"):
        commands.add_parser(name)
    run = commands.add_parser("once")
    run.add_argument("--force", action="store_true")
    run.add_argument("--trigger", default="scheduled")
    commands.add_parser("verify").add_argument("point", nargs="?", default="latest")
    recover = commands.add_parser("restore")
    recover.add_argument("point")
    target = recover.add_mutually_exclusive_group()
    target.add_argument("--new-database", help="create this database; refused if it exists")
    target.add_argument("--empty-database", help="use this existing database; refused if it has tables")
    recover.add_argument("--bucket-prefix", help="restore documents to PREFIX+bucket; '' uses original names")
    extract = commands.add_parser("extract")
    extract.add_argument("point")
    extract.add_argument("destination", type=Path)
    args = parser.parse_args()

    os.umask(0o077)
    try:
        cfg = rv.Config.from_env()
        if args.command == "keygen":
            print(f"Created {cfg.key_file} (key id {rv.generate_key(cfg.key_file)}).\n"
                  "Copy this file to a safe place away from this computer: without it NO backup can be restored.")
            return 0
        if args.command in {"loop", "once"}:
            cfg.vault.mkdir(parents=True, exist_ok=True)
            return loop(cfg) if args.command == "loop" else once(cfg, args.force, args.trigger)
        if args.command == "health":
            return health(cfg)
        if args.command == "alive":
            return alive(cfg)
        key = rv.load_key(cfg.key_file)
        if args.command == "list":
            points, problems = rv.list_points(cfg.vault, key)
            tiers = rv.retention_tiers(points, rv.utcnow(), cfg)
            for p in points:
                print(p["id"], f"rows={p['database']['rows']}", f"documents={(p['documents'] or {}).get('objects')}",
                      p["consistency"]["status"], ",".join(tiers.get(p["id"], ["expired"])))
            for item in problems:
                print(f"PROBLEM {item}")
            return 1 if problems else 0
        if args.command == "verify":
            manifest = rv.verify_point(cfg, pick(cfg, key, args.point), key)
            log(f"OK {manifest['id']}: checksums, decryption, full dump read and every document hash passed")
            return 0
        if args.command == "extract":
            rv.extract_point(cfg, pick(cfg, key, args.point), key, args.destination)
            log(f"Decrypted files written to {args.destination}. Delete them after use.")
            return 0
        return restore(cfg, key, args)
    except FileExistsError as exc:
        print(f"REFUSED: already exists: {exc.filename}", file=sys.stderr)
        return 2
    except Exception as exc:  # operators get one clear line, not a traceback
        print(f"FAILED: {exc if isinstance(exc, rv.RecoveryError) else f'{type(exc).__name__}: {exc}'}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
