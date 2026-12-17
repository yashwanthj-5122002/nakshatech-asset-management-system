"""Recovery vault tests that need no PostgreSQL or MinIO server."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from io import BytesIO
import json
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from app.api.dependencies import get_current_auth, get_current_user
from app.core.config import settings
from app.core.database import SessionLocal
from app.modules.backup import recovery as rv
from app.modules.backup import service
from app.modules.backup.router import router as backup_router
from app.modules.local_backup.router import router as agent_router

KEY = bytes(range(32))
NOW = datetime(2026, 12, 16, 10, 30, tzinfo=timezone.utc)
TOKEN = "unit-test-agent-token-abcdefghijklmnopqrstuvwxyz"


def encrypt(data: bytes, purpose: str = "p") -> bytes:
    raw = BytesIO()
    writer = rv.EncryptedWriter(raw, KEY, purpose)
    writer.write(data)
    writer.finish()
    return raw.getvalue()


def decrypt(data: bytes, key: bytes = KEY, purpose: str = "p") -> bytes:
    return rv.EncryptedReader(BytesIO(data), key, purpose).read()


def make_point(vault, created: datetime, payload: bytes = b"data") -> str:
    point = created.strftime("RP_%Y%m%dT%H%M%SZ")
    directory = vault / "points" / point
    directory.mkdir(parents=True)
    (directory / rv.DATABASE_FILE).write_bytes(payload)
    manifest = {
        "id": point, "created_at": created.isoformat(), "duration_seconds": 1.0, "trigger": "scheduled",
        "database": {"tables": 2, "rows": 5}, "documents": {"objects": 0, "bytes": 0},
        "consistency": {"status": "consistent"},
        "files": {rv.DATABASE_FILE: {"bytes": len(payload), "sha256": rv.file_sha256(directory / rv.DATABASE_FILE)}},
    }
    manifest["hmac_sha256"] = rv._signature(manifest, KEY)
    rv.write_json(directory / rv.MANIFEST_FILE, manifest)
    return point


def config(vault) -> rv.Config:
    return rv.Config("", vault, vault / "missing.key")


@pytest.mark.parametrize("length", [0, 1, rv.CHUNK - 1, rv.CHUNK, rv.CHUNK + 1, 2 * rv.CHUNK])
def test_encryption_round_trip(length):
    data = (b"NakshaTech" * (length // 10 + 1))[:length]
    sealed = encrypt(data)
    assert decrypt(sealed) == data
    assert b"NakshaTechNakshaTech" not in sealed


def test_encryption_rejects_tampering_truncation_reordering_wrong_key_and_swapped_files():
    sealed = encrypt(b"x" * (2 * rv.CHUNK + 10))
    header, block = len(rv.MAGIC) + 23, rv.CHUNK + rv.TAG
    flipped = bytearray(sealed)
    flipped[header + 5] ^= 1
    first, second = sealed[header:header + block], sealed[header + block:header + 2 * block]
    for bad in (bytes(flipped), sealed[:-1], sealed[:header + block], sealed[:header],
                sealed[:header] + second + first + sealed[header + 2 * block:]):
        with pytest.raises(rv.RecoveryError):
            decrypt(bad)
    with pytest.raises(rv.RecoveryError):
        decrypt(sealed, key=b"z" * 32)
    with pytest.raises(rv.RecoveryError):
        decrypt(sealed, purpose="another-point")


def test_key_is_never_replaced(tmp_path):
    path = tmp_path / "keys" / "recovery.key"
    rv.generate_key(path)
    original = path.read_text()
    with pytest.raises(FileExistsError):
        rv.generate_key(path)
    assert path.read_text() == original and len(rv.load_key(path)) == 32


def test_retention_keeps_hourly_daily_and_monthly_points(tmp_path):
    cfg = config(tmp_path)
    points = [{"id": str(i), "created_at": (NOW - timedelta(hours=i)).isoformat()} for i in range(24 * 500)]
    tiers = rv.retention_tiers(points, NOW, cfg)
    assert sum("hourly" in t for t in tiers.values()) == 49  # both ends of the 48-hour window
    assert sum("daily" in t for t in tiers.values()) == 366  # today plus 365 earlier days
    assert sum("monthly" in t for t in tiers.values()) == 13  # this month plus 12 earlier months
    assert len(tiers) < 49 + 366 + 13
    # Applying the policy to the survivors removes nothing more.
    survivors = [p for p in points if p["id"] in tiers]
    assert rv.retention_tiers(survivors, NOW, cfg).keys() == tiers.keys()


def test_wrong_clock_cannot_empty_the_vault(tmp_path):
    for hour in range(30):
        make_point(tmp_path, NOW - timedelta(hours=hour))
    removed = rv.prune(config(tmp_path), KEY, NOW + timedelta(days=3650))
    assert len(removed) == 6
    assert len(rv.list_points(tmp_path)[0]) == rv.MINIMUM_POINTS


def test_prune_never_deletes_points_it_cannot_authenticate(tmp_path):
    for hour in range(30):
        make_point(tmp_path, NOW - timedelta(hours=hour))
    assert rv.prune(config(tmp_path), b"q" * 32, NOW + timedelta(days=3650)) == []
    assert len(rv.list_points(tmp_path)[0]) == 30


def test_schedule_runs_once_per_hour_and_catches_up():
    at = lambda **change: [{"created_at": (NOW.replace(**change)).isoformat()}]  # noqa: E731
    assert rv.is_due([], NOW, 60)
    assert not rv.is_due(at(minute=0), NOW, 60)
    assert rv.is_due(at(hour=9, minute=59), NOW, 60)
    assert rv.is_due(at(day=10), NOW, 60)


def test_manifest_tampering_and_missing_files_are_reported(tmp_path):
    good, edited, broken = (make_point(tmp_path, NOW - timedelta(hours=h)) for h in range(3))
    path = tmp_path / "points" / edited / rv.MANIFEST_FILE
    manifest = json.loads(path.read_text())
    manifest["database"]["rows"] = 999
    path.write_text(json.dumps(manifest))
    (tmp_path / "points" / broken / rv.DATABASE_FILE).unlink()
    points, problems = rv.list_points(tmp_path, KEY)
    assert [p["id"] for p in points] == [good]
    assert len(problems) == 2


def test_document_consistency_detects_missing_and_changed_files():
    index = [{"key": "a", "sha256": "1" * 64}, {"key": "b", "sha256": "2" * 64}, {"key": "spare", "sha256": "3" * 64}]
    assert rv.check_documents({"a": "1" * 64, "b": None}, index)["status"] == "consistent"
    result = rv.check_documents({"a": "9" * 64, "gone": None}, index)
    assert (result["status"], result["missing_documents"], result["checksum_mismatches"]) == ("incomplete", 1, 1)


def test_health_states():
    status = {"mode": "loop", "heartbeat_at": NOW.isoformat()}
    fresh = [{"created_at": NOW.isoformat(), "consistency": {"status": "consistent"}}]
    stale = [{"created_at": (NOW - timedelta(hours=5)).isoformat(), "consistency": {"status": "consistent"}}]
    assert rv.assess_health([], [], {}, NOW, 60)[0] == "not_configured"
    assert rv.assess_health(fresh, [], status, NOW, 60) == ("healthy", [])
    assert rv.assess_health(stale, [], status, NOW, 60)[0] == "critical"
    assert rv.assess_health(fresh, ["bad"], status, NOW, 60)[0] == "critical"
    assert rv.assess_health(fresh, [], {}, NOW, 60)[0] == "warning"


def test_credentials_are_not_on_the_command_line(monkeypatch, tmp_path):
    seen = {}

    def run(command, env, **_):
        seen.update(command=command, env=env)
        return SimpleNamespace(returncode=1, stderr="boom", stdout="")

    monkeypatch.setattr(settings, "database_url", "postgresql+psycopg://u:p%40ss@db:5432/erp")
    monkeypatch.setattr(service.shutil, "which", lambda _: "/usr/bin/pg_dump")
    monkeypatch.setattr(service.subprocess, "run", run)
    assert service._database_dump(tmp_path / "x.dump")[0] is None
    assert not any("p@ss" in part or "p%40ss" in part for part in seen["command"])
    assert (seen["env"]["PGPASSWORD"], seen["env"]["PGDATABASE"]) == ("p@ss", "erp")


def test_failed_dump_is_recorded_as_failed_backup(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "backup_root", str(tmp_path))
    monkeypatch.setattr(settings, "backup_database_enabled", True)
    monkeypatch.setattr(service, "_database_dump", lambda _: (None, "pg_dump failed: boom"))
    with SessionLocal() as db:
        run = service.create_backup(db, "daily", "all", None, "pytest")
        assert run.status == "failed"
        assert run.excel_filename and "boom" in run.message


@pytest.fixture
def api(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "recovery_vault_root", str(tmp_path))
    monkeypatch.setattr(settings, "recovery_transfer_enabled", True)
    monkeypatch.setattr(settings, "local_backup_agent_enabled", True)
    monkeypatch.setattr(settings, "local_backup_agent_token", TOKEN)
    app = FastAPI()
    app.include_router(backup_router, prefix="/backups")
    app.include_router(agent_router)
    user = SimpleNamespace(role="admin", email="t@example.com")
    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_current_auth] = lambda: SimpleNamespace(user=user, effective_role=user.role)
    return SimpleNamespace(client=TestClient(app), user=user, vault=tmp_path)


def test_recovery_overview_reports_the_vault_by_role(api):
    point = make_point(api.vault, rv.utcnow())
    rv.write_json(api.vault / rv.STATUS_FILE, {
        "mode": "loop", "state": "failed", "heartbeat_at": rv.utcnow().isoformat(), "last_error": "secret-host",
        "failures": [{"at": rv.utcnow().isoformat(), "error": "secret-host"}]})
    api.user.role = "it"
    response = api.client.get("/backups/recovery")
    assert response.status_code == 200

    body = response.json()
    assert body["points"][0]["id"] == point
    assert body["health"] == "warning"
    assert body["vault_path"] is None
    assert body["failures"] == []
    assert "secret-host" not in response.text

    for role in ("admin", "management", "software_team", "drone", "employee", "hr", "finance", "bd", "bd_employee", "ortho", "lidar", "survey", "civil", "laser_scanning", "mobile_mapping", "bim"):
        api.user.role = role
        assert api.client.get("/backups/recovery").status_code == 403, role


def test_archive_transfer_requires_token_switch_and_known_names(api, monkeypatch):
    point = make_point(api.vault, NOW, b"sealed")
    (api.vault / "points" / point / "recovery.key").write_text("never")
    headers = {"X-Naksha-Backup-Token": TOKEN}
    base = "/local-backup/recovery-points"
    assert api.client.get(base).status_code == 401
    assert api.client.get(base, headers=headers).json()["points"][0]["id"] == point
    assert api.client.get(f"{base}/{point}/{rv.DATABASE_FILE}", headers=headers).content == b"sealed"
    assert api.client.get(f"{base}/{point}/{rv.DATABASE_FILE}").status_code == 401
    for path in (f"{point}/recovery.key", f"%2e%2e/{rv.STATUS_FILE}", f"{point}/..%2f..%2f{rv.STATUS_FILE}"):
        assert api.client.get(f"{base}/{path}", headers=headers).status_code == 404
    monkeypatch.setattr(settings, "recovery_transfer_enabled", False)
    assert api.client.get(base, headers=headers).status_code == 503
