"""Complete, encrypted ERP recovery points (PostgreSQL + MinIO).

This file deliberately imports nothing from ``app``: the backup worker runs it
in its own container (or cron process), so backups continue while the ERP
backend is stopped or broken. The backend imports it only to *read* the vault.

Vault layout::

    <vault>/points/RP_20261216T100000Z/
        database.dump.enc    pg_dump custom format, encrypted
        documents.tar.enc    every MinIO object plus index.json, encrypted
        manifest.json        sizes, SHA-256, row counts, HMAC (no secrets)
    <vault>/worker-status.json

A point appears under its final name only after it has been decrypted and read
back in full. Restores only ever write to a new or empty database and to new or
empty buckets.
"""
from __future__ import annotations

from base64 import b64decode, b64encode
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import hmac
from io import BytesIO
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import tarfile
import tempfile
import threading
from zoneinfo import ZoneInfo

MAGIC = b"NKRECOV1"
CHUNK = 1024 * 1024
TAG = 16
POINT_RE = re.compile(r"^RP_\d{8}T\d{6}Z$")
DB_NAME_RE = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")
DATABASE_FILE = "database.dump.enc"
DOCUMENTS_FILE = "documents.tar.enc"
MANIFEST_FILE = "manifest.json"
DOWNLOADABLE = (DATABASE_FILE, DOCUMENTS_FILE, MANIFEST_FILE)
STATUS_FILE = "worker-status.json"
ADVISORY_LOCK = 7_203_194_551
# However wrong the system clock is, retention never reduces the vault below this.
MINIMUM_POINTS = 24


class RecoveryError(RuntimeError):
    pass


class AlreadyRunning(RecoveryError):
    pass


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _flag(name: str, default: bool) -> bool:
    value = os.environ.get(name, "").strip().lower()
    return default if not value else value in {"1", "true", "yes", "on"}


def _number(name: str, default: int) -> int:
    value = int(os.environ.get(name, "").strip() or default)
    if value < 1:
        raise RecoveryError(f"{name} must be at least 1")
    return value


@dataclass
class Config:
    database_url: str
    vault: Path
    key_file: Path
    minio_endpoint: str = ""
    minio_user: str = ""
    minio_password: str = ""
    minio_secure: bool = False
    minio_buckets: str = "*"
    documents_enabled: bool = True
    pg_dump: str = "pg_dump"
    pg_restore: str = "pg_restore"
    interval_minutes: int = 60
    hourly_hours: int = 48
    daily_days: int = 365
    monthly_months: int = 12
    min_free_gb: int = 5
    timeout_seconds: int = 3000
    tz: str = "Asia/Kolkata"

    @classmethod
    def from_env(cls) -> "Config":
        env = os.environ.get
        return cls(
            database_url=env("DATABASE_URL", ""),
            vault=Path(env("RECOVERY_VAULT_ROOT") or Path.home() / "nakshatech_recovery_vault"),
            key_file=Path(env("RECOVERY_KEY_FILE") or Path.home() / ".nakshatech" / "recovery.key"),
            minio_endpoint=env("MINIO_ENDPOINT", ""),
            minio_user=env("MINIO_ROOT_USER", ""),
            minio_password=env("MINIO_ROOT_PASSWORD", ""),
            minio_secure=_flag("MINIO_SECURE", False),
            minio_buckets=env("RECOVERY_MINIO_BUCKETS", "").strip() or "*",
            documents_enabled=_flag("RECOVERY_DOCUMENTS_ENABLED", True),
            pg_dump=env("PG_DUMP_BIN") or "pg_dump",
            pg_restore=env("PG_RESTORE_BIN") or "pg_restore",
            interval_minutes=_number("RECOVERY_INTERVAL_MINUTES", 60),
            hourly_hours=_number("RECOVERY_HOURLY_RETENTION_HOURS", 48),
            daily_days=_number("RECOVERY_DAILY_RETENTION_DAYS", 365),
            monthly_months=_number("RECOVERY_MONTHLY_RETENTION_MONTHS", 12),
            min_free_gb=_number("RECOVERY_MIN_FREE_GB", 5),
            timeout_seconds=_number("RECOVERY_COMMAND_TIMEOUT_SECONDS", 3000),
            tz=env("BACKUP_TIMEZONE") or "Asia/Kolkata",
        )

    @property
    def points_dir(self) -> Path:
        return self.vault / "points"


# --- Keys and encryption ----------------------------------------------------

def generate_key(path: Path) -> str:
    """Create a key file; an existing key is never replaced."""
    path.parent.mkdir(parents=True, exist_ok=True)
    key = secrets.token_bytes(32)
    descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(descriptor, "w") as handle:
        handle.write(b64encode(key).decode() + "\n")
    return key_id(key)


def load_key(path: Path) -> bytes:
    try:
        key = b64decode(path.read_text().strip(), validate=True)
    except FileNotFoundError as exc:
        raise RecoveryError(f"Encryption key not found at {path}. Run the keygen command first.") from exc
    except ValueError as exc:
        raise RecoveryError("Encryption key file is not valid base64") from exc
    if len(key) != 32:
        raise RecoveryError("Encryption key must be exactly 32 bytes")
    return key


def key_id(key: bytes) -> str:
    return sha256(b"nakshatech-key-id" + key).hexdigest()[:16]


def _derive(key: bytes, salt: bytes, purpose: str) -> bytes:
    from cryptography.hazmat.primitives.hashes import SHA256
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF

    return HKDF(algorithm=SHA256(), length=32, salt=salt, info=purpose.encode()).derive(key)


class EncryptedWriter:
    """Chunked AES-256-GCM (STREAM construction): detects edits, reordering and truncation."""

    def __init__(self, raw, key: bytes, purpose: str):
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM

        salt, self._prefix = secrets.token_bytes(16), secrets.token_bytes(7)
        self._header = MAGIC + salt + self._prefix
        self._cipher = AESGCM(_derive(key, salt, purpose))
        self._raw, self._buffer, self._counter = raw, bytearray(), 0
        raw.write(self._header)

    def _emit(self, data: bytes, last: bool) -> None:
        nonce = self._prefix + self._counter.to_bytes(4, "big") + bytes([last])
        self._raw.write(self._cipher.encrypt(nonce, data, self._header))
        self._counter += 1

    def write(self, data) -> int:
        self._buffer += data
        while len(self._buffer) > CHUNK:
            self._emit(bytes(self._buffer[:CHUNK]), False)
            del self._buffer[:CHUNK]
        return len(data)

    def finish(self) -> None:
        self._emit(bytes(self._buffer), True)
        self._buffer.clear()


class EncryptedReader:
    def __init__(self, raw, key: bytes, purpose: str):
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM

        self._header = raw.read(len(MAGIC) + 23)
        if len(self._header) != len(MAGIC) + 23 or not self._header.startswith(MAGIC):
            raise RecoveryError("Not a NakshaTech recovery archive")
        salt, self._prefix = self._header[len(MAGIC):-7], self._header[-7:]
        self._cipher = AESGCM(_derive(key, salt, purpose))
        self._raw, self._buffer, self._counter, self._done = raw, b"", 0, False
        self._next = raw.read(CHUNK + TAG)

    def _fill(self) -> None:
        from cryptography.exceptions import InvalidTag

        current, self._next = self._next, self._raw.read(CHUNK + TAG)
        self._done = not self._next
        nonce = self._prefix + self._counter.to_bytes(4, "big") + bytes([self._done])
        try:
            self._buffer += self._cipher.decrypt(nonce, current, self._header)
        except InvalidTag as exc:
            raise RecoveryError("Archive is damaged, incomplete, or was encrypted with another key") from exc
        self._counter += 1

    def read(self, size: int = -1) -> bytes:
        while not self._done and (size < 0 or len(self._buffer) < size):
            self._fill()
        if size < 0:
            size = len(self._buffer)
        result, self._buffer = self._buffer[:size], self._buffer[size:]
        return result


def file_sha256(path: Path) -> str:
    digest = sha256()
    with path.open("rb") as handle:
        while block := handle.read(CHUNK):
            digest.update(block)
    return digest.hexdigest()


def write_json(path: Path, value: dict) -> None:
    temporary = path.with_name(path.name + ".tmp")
    with temporary.open("w", encoding="utf-8") as handle:
        json.dump(value, handle, indent=2, ensure_ascii=False)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temporary, path)


# --- Manifests --------------------------------------------------------------

def _signature(manifest: dict, key: bytes) -> str:
    body = {name: value for name, value in manifest.items() if name != "hmac_sha256"}
    encoded = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    return hmac.new(_derive(key, b"manifest", "manifest-hmac"), encoded, sha256).hexdigest()


def read_manifest(directory: Path, key: bytes | None = None) -> dict:
    try:
        manifest = json.loads((directory / MANIFEST_FILE).read_text(encoding="utf-8"))
        created = datetime.fromisoformat(manifest["created_at"])
        valid = manifest["id"] == directory.name and created.tzinfo is not None and manifest["files"]
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise RecoveryError(f"{directory.name}: manifest is missing or unreadable") from exc
    if not valid:
        raise RecoveryError(f"{directory.name}: manifest does not match this recovery point")
    if key is not None and not hmac.compare_digest(_signature(manifest, key), str(manifest.get("hmac_sha256", ""))):
        raise RecoveryError(f"{directory.name}: manifest was modified or belongs to another key")
    return manifest


def list_points(vault: Path, key: bytes | None = None) -> tuple[list[dict], list[str]]:
    """Return (manifests newest first, problems). Unreadable points are reported, never hidden."""
    manifests, problems = [], []
    directory = vault / "points"
    for path in sorted(directory.iterdir(), reverse=True) if directory.is_dir() else []:
        if not POINT_RE.match(path.name):
            continue
        try:
            manifest = read_manifest(path, key)
            for name, details in manifest["files"].items():
                file = path / name
                if name not in DOWNLOADABLE or not file.is_file() or file.stat().st_size != details["bytes"]:
                    raise RecoveryError(f"{path.name}: {name} is missing or has the wrong size")
            manifests.append(manifest)
        except RecoveryError as exc:
            problems.append(str(exc))
    return manifests, problems


# --- PostgreSQL -------------------------------------------------------------

def connection_info(url: str) -> dict:
    from psycopg.conninfo import conninfo_to_dict

    if not re.match(r"^postgres(ql)?(\+\w+)?://", url):
        raise RecoveryError("DATABASE_URL must point to PostgreSQL")
    return conninfo_to_dict(re.sub(r"^postgres(ql)?(\+\w+)?://", "postgresql://", url))


def pg_environment(info: dict) -> dict:
    """Pass credentials by environment so they never appear in a process listing."""
    environment = os.environ.copy()
    for name, variable in {
        "host": "PGHOST", "port": "PGPORT", "user": "PGUSER", "password": "PGPASSWORD",
        "dbname": "PGDATABASE", "sslmode": "PGSSLMODE",
    }.items():
        if info.get(name):
            environment[variable] = str(info[name])
    environment.setdefault("PGCONNECT_TIMEOUT", "15")
    return environment


_TABLES = r"""
    SELECT n.nspname, c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
    WHERE c.relkind = 'r' AND n.nspname NOT LIKE 'pg\_%' AND n.nspname <> 'information_schema'
      AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.classid = 'pg_class'::regclass
                      AND d.objid = c.oid AND d.deptype = 'e')
    ORDER BY 1, 2
"""


def table_counts(connection) -> dict[str, int]:
    from psycopg import sql

    return {
        f"{schema}.{table}": connection.execute(
            sql.SQL("SELECT count(*) FROM {}").format(sql.Identifier(schema, table))
        ).fetchone()[0]
        for schema, table in connection.execute(_TABLES).fetchall()
    }


def document_references(connection) -> dict[str, str | None]:
    """Every storage_key in the database, with its recorded SHA-256 when there is one."""
    from psycopg import sql

    columns: dict[tuple[str, str], set[str]] = {}
    for schema, table, column in connection.execute(
        "SELECT c.table_schema, c.table_name, c.column_name FROM information_schema.columns c "
        "JOIN information_schema.tables t USING (table_schema, table_name) "
        "WHERE t.table_type = 'BASE TABLE' AND c.column_name IN ('storage_key', 'content_sha256')"
    ).fetchall():
        columns.setdefault((schema, table), set()).add(column)
    references: dict[str, str | None] = {}
    for (schema, table), names in columns.items():
        if "storage_key" not in names:
            continue
        checksum = sql.Identifier("content_sha256") if "content_sha256" in names else sql.SQL("NULL")
        for storage_key, digest in connection.execute(
            sql.SQL("SELECT storage_key, {} FROM {} WHERE storage_key <> ''").format(
                checksum, sql.Identifier(schema, table))
        ).fetchall():
            references[storage_key] = digest or references.get(storage_key)
    return references


def _run_pipe(command: list[str], environment: dict, timeout: int, *, source=None, sink=None) -> None:
    """Stream ``source`` into, or ``sink`` from, a PostgreSQL client program."""
    with tempfile.TemporaryFile() as errors:
        try:
            process = subprocess.Popen(
                command, env=environment, stderr=errors,
                stdin=subprocess.PIPE if source else subprocess.DEVNULL,
                stdout=subprocess.PIPE if sink else subprocess.DEVNULL,
            )
        except OSError as exc:
            raise RecoveryError(f"{command[0]} could not start: {exc}") from exc
        expired = threading.Event()
        timer = threading.Timer(timeout, lambda: (expired.set(), process.kill()))
        timer.start()
        try:
            if sink:
                while block := process.stdout.read(CHUNK):
                    sink.write(block)
            if source:
                try:
                    while block := source.read(CHUNK):
                        process.stdin.write(block)
                    process.stdin.close()
                except BrokenPipeError:
                    pass  # the exit code and stderr below explain why it stopped
            code = process.wait()
        except BaseException:
            process.kill()
            process.wait()
            raise
        finally:
            timer.cancel()
            for pipe in (process.stdin, process.stdout):
                try:
                    if pipe:
                        pipe.close()
                except OSError:
                    pass
        if expired.is_set():
            raise RecoveryError(f"{command[0]} exceeded {timeout} seconds")
        if code:
            errors.seek(0)
            detail = errors.read().decode("utf-8", "replace").strip()[-1500:]
            raise RecoveryError(f"{command[0]} failed: {detail or f'exit code {code}'}")


# --- MinIO ------------------------------------------------------------------

def minio_client(endpoint: str, user: str, password: str, secure: bool):
    from minio import Minio

    return Minio(endpoint, access_key=user, secret_key=password, secure=secure)


def _client(cfg: Config):
    return minio_client(cfg.minio_endpoint, cfg.minio_user, cfg.minio_password, cfg.minio_secure)


def _objects(cfg: Config, client) -> Iterable[tuple[str, str]]:
    if cfg.minio_buckets == "*":
        buckets = [bucket.name for bucket in client.list_buckets()]
    else:
        # A named bucket is created by the ERP on first upload, so it may not exist yet.
        wanted = [name.strip() for name in cfg.minio_buckets.split(",") if name.strip()]
        buckets = [name for name in wanted if client.bucket_exists(name)]
    for bucket in buckets:
        for item in client.list_objects(bucket, recursive=True):
            if not item.is_dir:
                yield bucket, item.object_name


class _HashingReader:
    def __init__(self, raw):
        self._raw, self.digest, self.size = raw, sha256(), 0

    def read(self, size: int = -1) -> bytes:
        data = self._raw.read(size)
        self.digest.update(data)
        self.size += len(data)
        return data


def _archive_documents(cfg: Config, client, sink) -> list[dict]:
    from minio.error import S3Error

    index = []
    with tarfile.open(fileobj=sink, mode="w|") as archive:
        for bucket, name in _objects(cfg, client):
            try:
                response = client.get_object(bucket, name)
            except S3Error as exc:
                if exc.code == "NoSuchKey":  # deleted since the listing; the reference check decides if it matters
                    continue
                raise
            try:
                # Numbered members: object names never become file-system paths.
                member = tarfile.TarInfo(f"objects/{len(index):08d}")
                member.size = int(response.headers["Content-Length"])
                reader = _HashingReader(response)
                archive.addfile(member, reader)
                index.append({
                    "member": member.name, "bucket": bucket, "key": name, "size": reader.size,
                    "sha256": reader.digest.hexdigest(),
                    "content_type": response.headers.get("Content-Type") or "application/octet-stream",
                    "metadata": {k[11:]: v for k, v in response.headers.items() if k.lower().startswith("x-amz-meta-")},
                })
            finally:
                response.close()
                response.release_conn()
        encoded = json.dumps(index, ensure_ascii=False).encode()
        member = tarfile.TarInfo("index.json")
        member.size = len(encoded)
        archive.addfile(member, BytesIO(encoded))
    return index


def _read_documents(source, on_object=None) -> list[dict]:
    """Read a document archive to the end, checking every object against its index."""
    seen: dict[str, tuple[int, str]] = {}
    index = None
    with tarfile.open(fileobj=source, mode="r|") as archive:
        for member in archive:
            handle = archive.extractfile(member)
            if member.name == "index.json":
                index = json.load(handle)
                continue
            reader = _HashingReader(handle)
            if on_object:
                on_object(member, reader)
            while reader.read(CHUNK):
                pass
            seen[member.name] = (reader.size, reader.digest.hexdigest())
    while source.read(CHUNK):
        pass
    if index is None or {i["member"]: (i["size"], i["sha256"]) for i in index} != seen:
        raise RecoveryError("Document archive does not match its index")
    return index


def check_documents(references: dict[str, str | None], index: list[dict]) -> dict:
    stored = {item["key"]: item["sha256"] for item in index}
    missing = sorted(set(references) - set(stored))
    mismatched = sorted(k for k, digest in references.items()
                        if digest and k in stored and digest.lower() != stored[k])
    return {
        "status": "incomplete" if missing or mismatched else "consistent",
        "referenced_documents": len(references),
        "missing_documents": len(missing),
        "checksum_mismatches": len(mismatched),
        "unreferenced_documents": len(set(stored) - set(references)),
        "missing_examples": missing[:10],
        "mismatch_examples": mismatched[:10],
    }


# --- Creating and verifying -------------------------------------------------

def _encrypt_to(path: Path, key: bytes, point: str, producer):
    with path.open("wb") as raw:
        writer = EncryptedWriter(raw, key, f"{point}/{path.name}")
        result = producer(writer)
        writer.finish()
        raw.flush()
        os.fsync(raw.fileno())
    return result


def open_encrypted(directory: Path, name: str, key: bytes, raw) -> EncryptedReader:
    return EncryptedReader(raw, key, f"{directory.name.removeprefix('.partial-')}/{name}")


def verify_contents(cfg: Config, directory: Path, key: bytes) -> None:
    """Decrypt everything: pg_restore parses the whole dump, every document is re-hashed."""
    with (directory / DATABASE_FILE).open("rb") as raw:
        _run_pipe([cfg.pg_restore, "--file", os.devnull], os.environ.copy(), cfg.timeout_seconds,
                  source=open_encrypted(directory, DATABASE_FILE, key, raw))
    if (directory / DOCUMENTS_FILE).exists():
        with (directory / DOCUMENTS_FILE).open("rb") as raw:
            _read_documents(open_encrypted(directory, DOCUMENTS_FILE, key, raw))


def verify_point(cfg: Config, point: str, key: bytes) -> dict:
    directory = cfg.points_dir / point
    if not POINT_RE.match(point) or not directory.is_dir():
        raise RecoveryError(f"Recovery point not found: {point}")
    manifest = read_manifest(directory, key)
    for name, details in manifest["files"].items():
        if not (directory / name).is_file() or file_sha256(directory / name) != details["sha256"]:
            raise RecoveryError(f"{point}: {name} is missing or failed its SHA-256 check")
    verify_contents(cfg, directory, key)
    return manifest


def _check_free_space(cfg: Config, previous: list[dict]) -> None:
    needed = cfg.min_free_gb * 1024 ** 3
    if previous:
        needed += 2 * sum(item["bytes"] for item in previous[0]["files"].values())
    free = shutil.disk_usage(cfg.vault).free
    if free < needed:
        raise RecoveryError(
            f"Backup disk is too full: {free / 1024 ** 3:.1f} GB free, {needed / 1024 ** 3:.1f} GB required")


def create_point(cfg: Config, key: bytes, trigger: str = "manual") -> dict:
    import psycopg

    info = connection_info(cfg.database_url)
    cfg.points_dir.mkdir(parents=True, exist_ok=True)
    # A PostgreSQL advisory lock stops two workers overlapping and vanishes if one crashes.
    with psycopg.connect(**info, autocommit=True, connect_timeout=15) as guard:
        if not guard.execute("SELECT pg_try_advisory_lock(%s)", (ADVISORY_LOCK,)).fetchone()[0]:
            raise AlreadyRunning("Another recovery backup is already running")
        for leftover in cfg.points_dir.glob(".partial-RP_*"):
            shutil.rmtree(leftover, ignore_errors=True)
        _check_free_space(cfg, list_points(cfg.vault, key)[0])
        manifest, raced = _build_point(cfg, key, info, trigger)
        if raced:
            # A document was deleted between the snapshot and the copy: take one clean retry.
            shutil.rmtree(cfg.points_dir / f".partial-{manifest['id']}")
            manifest, _ = _build_point(cfg, key, info, trigger)
        os.rename(cfg.points_dir / f".partial-{manifest['id']}", cfg.points_dir / manifest["id"])
    return manifest


def _build_point(cfg: Config, key: bytes, info: dict, trigger: str) -> tuple[dict, bool]:
    import psycopg

    started = utcnow()
    point = started.strftime("RP_%Y%m%dT%H%M%SZ")
    if (cfg.points_dir / point).exists():
        raise RecoveryError(f"Recovery point already exists: {point}")
    directory = cfg.points_dir / f".partial-{point}"
    directory.mkdir()
    try:
        client = _client(cfg) if cfg.documents_enabled else None
        existing = {name for _, name in _objects(cfg, client)} if client else set()
        with psycopg.connect(**info, autocommit=True, connect_timeout=15) as database:
            # Dump, row counts and document references all see the same instant.
            database.execute("BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY")
            snapshot, server, snapshot_at = database.execute(
                "SELECT pg_export_snapshot(), current_setting('server_version'), now()").fetchone()
            counts = table_counts(database)
            references = document_references(database)
            _encrypt_to(directory / DATABASE_FILE, key, point, lambda sink: _run_pipe(
                [cfg.pg_dump, "--format=custom", "--no-owner", "--no-privileges", "--no-password",
                 "--lock-wait-timeout=30000", f"--snapshot={snapshot}"],
                pg_environment(info), cfg.timeout_seconds, sink=sink))
            database.execute("ROLLBACK")

        raced = False
        if client:
            # Copied after the snapshot. Uploads are stored before their row is committed, so
            # anything the snapshot refers to is already in MinIO.
            index = _encrypt_to(directory / DOCUMENTS_FILE, key, point,
                                lambda sink: _archive_documents(cfg, client, sink))
            consistency = check_documents(references, index)
            copied = {item["key"] for item in index}
            raced = any(name in existing and name not in copied for name in references)
            documents = {"objects": len(index), "bytes": sum(item["size"] for item in index)}
        else:
            consistency = {"status": "documents_not_included", "referenced_documents": len(references)}
            documents = None

        verify_contents(cfg, directory, key)
        files = {
            name: {"bytes": (directory / name).stat().st_size, "sha256": file_sha256(directory / name)}
            for name in (DATABASE_FILE, DOCUMENTS_FILE) if (directory / name).exists()
        }
        finished = utcnow()
        manifest = {
            "format": 1, "id": point, "created_at": started.isoformat(),
            "snapshot_at": snapshot_at.astimezone(timezone.utc).isoformat(),
            "completed_at": finished.isoformat(),
            "duration_seconds": round((finished - started).total_seconds(), 1),
            "trigger": trigger, "status": "verified", "encryption": "AES-256-GCM", "key_id": key_id(key),
            "database": {"name": info.get("dbname"), "server_version": server,
                         "tables": len(counts), "rows": sum(counts.values()), "row_counts": counts},
            "documents": documents, "consistency": consistency, "files": files,
        }
        manifest["hmac_sha256"] = _signature(manifest, key)
        write_json(directory / MANIFEST_FILE, manifest)
        return manifest, raced
    except BaseException:
        shutil.rmtree(directory, ignore_errors=True)
        raise


# --- Schedule and retention -------------------------------------------------

def is_due(points: list[dict], now: datetime, interval_minutes: int) -> bool:
    """One point per clock slot, so a missed slot is caught up as soon as the worker is back."""
    if not points:
        return True
    seconds = interval_minutes * 60
    newest = datetime.fromisoformat(points[0]["created_at"])
    return int(newest.timestamp()) // seconds != int(now.timestamp()) // seconds


def retention_tiers(points: list[dict], now: datetime, cfg: Config) -> dict[str, list[str]]:
    """Map point id to the reasons it is kept. Points missing from the result may be pruned."""
    zone = ZoneInfo(cfg.tz)
    tiers: dict[str, list[str]] = {}
    ordered = sorted(points, key=lambda item: item["created_at"], reverse=True)
    today = now.astimezone(zone).date()
    days, months = set(), set()
    for position, item in enumerate(ordered):
        created = datetime.fromisoformat(item["created_at"])
        local = created.astimezone(zone).date()
        keep = []
        if now - created <= timedelta(hours=cfg.hourly_hours):
            keep.append("hourly")
        if local not in days and (today - local).days <= cfg.daily_days:
            keep.append("daily")
        month = (local.year, local.month)
        if month not in months and (today.year - local.year) * 12 + today.month - local.month <= cfg.monthly_months:
            keep.append("monthly")
        days.add(local)
        months.add(month)
        if not keep and position < MINIMUM_POINTS:
            keep.append("minimum")
        if keep:
            tiers[item["id"]] = keep
    return tiers


def prune(cfg: Config, key: bytes, now: datetime | None = None) -> list[str]:
    """Delete expired points. Damaged or foreign points are left for a person to inspect."""
    points, _ = list_points(cfg.vault, key)
    keep = retention_tiers(points, now or utcnow(), cfg)
    removed = []
    for item in points:
        if item["id"] in keep:
            continue
        doomed = cfg.points_dir / f".partial-{item['id']}"
        os.rename(cfg.points_dir / item["id"], doomed)
        shutil.rmtree(doomed, ignore_errors=True)
        removed.append(item["id"])
    return removed


# --- Restoring --------------------------------------------------------------

def restore_dump(cfg: Config, server_url: str, database: str, source, *, into_empty: bool = False) -> dict[str, int]:
    """Load a custom-format dump into a NEW database, or an existing one proven empty."""
    import psycopg
    from psycopg import sql

    if not DB_NAME_RE.match(database):
        raise RecoveryError("Database name may use only lower-case letters, digits and underscores")
    info = connection_info(server_url)
    target = {**info, "dbname": database}
    if into_empty:
        with psycopg.connect(**target, autocommit=True) as connection:
            if connection.execute(_TABLES).fetchall():
                raise RecoveryError(f"Refused: database {database} already contains tables")
    else:
        with psycopg.connect(**{**info, "dbname": "postgres"}, autocommit=True) as connection:
            if connection.execute("SELECT 1 FROM pg_database WHERE datname = %s", (database,)).fetchone():
                raise RecoveryError(f"Refused: database {database} already exists")
            connection.execute(sql.SQL("CREATE DATABASE {} TEMPLATE template0").format(sql.Identifier(database)))
    _run_pipe([cfg.pg_restore, "--exit-on-error", "--no-owner", "--no-privileges", "--no-password",
               "--dbname", database], pg_environment(target), cfg.timeout_seconds, source=source)
    with psycopg.connect(**target, autocommit=True) as connection:
        return table_counts(connection)


def restore_database(cfg: Config, point: str, key: bytes, server_url: str, database: str,
                     *, into_empty: bool = False) -> dict:
    manifest = verify_point(cfg, point, key)
    directory = cfg.points_dir / point
    with (directory / DATABASE_FILE).open("rb") as raw:
        counts = restore_dump(cfg, server_url, database, open_encrypted(directory, DATABASE_FILE, key, raw),
                              into_empty=into_empty)
    expected = manifest["database"]["row_counts"]
    if counts != expected:
        wrong = sorted(k for k in expected.keys() | counts.keys() if expected.get(k) != counts.get(k))
        raise RecoveryError(f"Restored rows differ from the backup in: {', '.join(wrong[:10])}")
    return {"database": database, "tables": len(counts), "rows": sum(counts.values())}


def restore_documents(cfg: Config, point: str, key: bytes, client, prefix: str) -> dict:
    """Upload documents to ``prefix + bucket``; any target bucket must be absent or empty."""
    verify_point(cfg, point, key)
    directory = cfg.points_dir / point
    if not (directory / DOCUMENTS_FILE).exists():
        raise RecoveryError(f"{point} does not contain documents")
    with (directory / DOCUMENTS_FILE).open("rb") as raw:
        index = _read_documents(open_encrypted(directory, DOCUMENTS_FILE, key, raw))
    targets = sorted({prefix + item["bucket"] for item in index})
    for bucket in targets:
        if client.bucket_exists(bucket) and next(iter(client.list_objects(bucket, recursive=True)), None):
            raise RecoveryError(f"Refused: bucket {bucket} already contains objects")
    for bucket in targets:
        if not client.bucket_exists(bucket):
            client.make_bucket(bucket)
    by_member = {item["member"]: item for item in index}

    def upload(member, reader):
        item = by_member[member.name]
        client.put_object(prefix + item["bucket"], item["key"], reader, member.size,
                          content_type=item["content_type"], metadata=item["metadata"] or None)

    with (directory / DOCUMENTS_FILE).open("rb") as raw:
        _read_documents(open_encrypted(directory, DOCUMENTS_FILE, key, raw), upload)
    for item in index:
        response = client.get_object(prefix + item["bucket"], item["key"])
        try:
            reader = _HashingReader(response)
            while reader.read(CHUNK):
                pass
        finally:
            response.close()
            response.release_conn()
        if reader.digest.hexdigest() != item["sha256"]:
            raise RecoveryError(f"Restored document failed its SHA-256 check: {item['key']}")
    return {"buckets": targets, "objects": len(index), "bytes": sum(item["size"] for item in index)}


def extract_point(cfg: Config, point: str, key: bytes, destination: Path) -> None:
    """Decrypt to plain files for hosts where databases are created by hand."""
    verify_point(cfg, point, key)
    destination.mkdir(parents=True, exist_ok=True)
    if any(destination.iterdir()):
        raise RecoveryError(f"Refused: {destination} is not empty")
    directory = cfg.points_dir / point
    for name in (DATABASE_FILE, DOCUMENTS_FILE):
        if (directory / name).exists():
            with (directory / name).open("rb") as raw, (destination / name.removesuffix(".enc")).open("xb") as out:
                reader = open_encrypted(directory, name, key, raw)
                while block := reader.read(CHUNK):
                    out.write(block)


# --- Status for the Backup Center -------------------------------------------

def read_status(vault: Path) -> dict:
    try:
        value = json.loads((vault / STATUS_FILE).read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def assess_health(points: list[dict], problems: list[str], status: dict, now: datetime,
                  interval_minutes: int) -> tuple[str, list[str]]:
    """Return (healthy | warning | critical | not_configured, reasons)."""
    if not points and not status and not problems:
        return "not_configured", ["The recovery worker has never run."]
    critical, warnings = [], []
    if not points:
        critical.append("No verified recovery point exists.")
    else:
        age = now - datetime.fromisoformat(points[0]["created_at"])
        if age > timedelta(minutes=interval_minutes * 2 + 10):
            critical.append(f"The newest recovery point is {age.total_seconds() / 3600:.1f} hours old.")
        consistency = points[0].get("consistency", {})
        if consistency.get("status") == "incomplete":
            warnings.append(
                f"{consistency.get('missing_documents', 0)} document(s) referenced by the ERP are missing from MinIO "
                f"and {consistency.get('checksum_mismatches', 0)} do not match their recorded checksum.")
        elif consistency.get("status") == "documents_not_included":
            warnings.append("Documents are not included in recovery points.")
    if problems:
        critical.append(f"{len(problems)} recovery point(s) are damaged or incomplete.")
    if status.get("damaged_points"):
        critical.append("Failed integrity re-check: " + ", ".join(sorted(status["damaged_points"])[:5]))
    if status.get("last_error"):
        warnings.append(f"Last attempt failed: {status['last_error']}")
    heartbeat = status.get("heartbeat_at")
    allowed = timedelta(minutes=5 if status.get("mode") == "loop" else interval_minutes * 2 + 10)
    if not heartbeat or now - datetime.fromisoformat(heartbeat) > allowed:
        warnings.append("The backup worker is not reporting.")
    if critical:
        return "critical", critical + warnings
    return ("warning", warnings) if warnings else ("healthy", [])
