"""Reporting, authorized corrections and additive PostgreSQL upgrade coverage."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime
from io import BytesIO
import os
from threading import Barrier
from uuid import uuid4

from fastapi import HTTPException
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from pypdf import PdfReader
import pytest
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.orm import Session

from app.core.database import SessionLocal
from app.core.security import create_access_token
from app.main import app
from app.models.entities import User
from app.modules.hrms import router
from app.modules.hrms.attendance_profile import CorrectionInput, punches_for_day, revision_token, save_correction
from app.modules.hrms.models import AttendanceCorrection, AttendanceDay, HRHoliday, HRLeavePolicy, HRWorkerProfile, LeaveRequest

DAY = date(2026, 6, 2)
TODAY = date(2026, 6, 18)


def add_user(db, name, role):
    user = User(email=f"{name}@example.test", full_name=name, role=role, password_hash="test-only",
                employee_id=f"D-{name}", department="Survey")
    db.add(user)
    db.flush()
    return user


@pytest.fixture
def actors(monkeypatch):
    monkeypatch.setattr(router, "today_ist", lambda: TODAY)
    with SessionLocal() as db:
        values = {name: add_user(db, name, role) for name, role in (
            ("Employee", "employee"), ("Different", "employee"), ("HR", "hr"))}
        result = {name: (user.id, {"Authorization": f"Bearer {create_access_token(user.email, user.role)}"})
                  for name, user in values.items()}
        db.commit()
    return result


def url(uid, start="2026-06-01", end="2026-06-30", suffix=""):
    return f"/api/hrms/hr/employees/{uid}/attendance-profile{suffix}?from_date={start}&to_date={end}"


def punch(uid, day, start, end=None):
    return AttendanceDay(user_id=uid, work_date=day, check_in_utc=start, check_out_utc=end)


def leave(uid, start, end, kind="paid", **metadata):
    return LeaveRequest(user_id=uid, from_date=start, to_date=end, leave_type=kind,
                        requested_calendar_days=(end - start).days + 1, reason="Fixture reason",
                        status=metadata.pop("status", "approved"), **metadata)


def test_reports_clip_periods_and_use_actual_punches(actors):
    uid, _ = actors["Employee"]
    _, hr = actors["HR"]
    with SessionLocal() as db:
        db.add_all([
            HRLeavePolicy(year=2025, working_weekdays="0,1,2,3,4", months_seven_to_twelve_extra_days=2),
            HRWorkerProfile(user_id=uid, employment_category="staff", joining_date=date(2024, 1, 1)),
            HRHoliday(holiday_date=date(2026, 6, 5), name="Verified day", hr_verified=True),
            HRHoliday(holiday_date=date(2026, 6, 8), name="Unverified day", hr_verified=False),
            punch(uid, DAY, datetime(2026, 6, 2, 4), datetime(2026, 6, 2, 12, 30)),
            punch(uid, date(2026, 6, 3), datetime(2026, 6, 3, 17), datetime(2026, 6, 4, 0, 30)),
            punch(uid, date(2026, 6, 8), datetime(2026, 6, 8, 4)),
            punch(uid, date(2026, 6, 9), datetime(2026, 6, 9, 4), datetime(2026, 6, 9, 3)),
            punch(uid, date(2026, 6, 21), datetime(2026, 6, 21, 4), datetime(2026, 6, 21, 12)),
            punch(actors["Different"][0], DAY, datetime(2026, 6, 2, 4), datetime(2026, 6, 2, 12)),
            leave(uid, date(2026, 5, 29), date(2026, 6, 1), "earned"),
            leave(uid, date(2026, 6, 4), date(2026, 6, 4), "casual", duration="half_day", half_day_session="morning"),
            leave(uid, date(2026, 6, 5), date(2026, 6, 5)),
            leave(uid, date(2026, 6, 10), date(2026, 6, 10), cancellation_status="approved"),
            leave(uid, date(2026, 6, 11), date(2026, 6, 11), status="pending"),
            leave(uid, date(2026, 6, 12), date(2026, 6, 12), "unpaid"),
            leave(uid, date(2025, 12, 31), date(2026, 1, 2), "sick"),
        ])
        db.commit()
    client = TestClient(app)
    response = client.get(url(uid), headers=hr)
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["summary"] == {
        "scheduled": 13, "recorded": 4, "completed": 2, "missing": 7,
        "total_seconds": 57600, "average_seconds": 28800, "approved_leave": 2.5,
        "half_days": 1, "paid_consumed": 1.5, "unpaid_consumed": 1,
    }
    by_day = {row["date"]: row for row in result["attendance"]}
    assert by_day["2026-06-05"]["status"] == "on_approved_leave"
    assert by_day["2026-06-05"]["holidays"] == ["Verified day"]
    assert by_day["2026-06-06"]["status"] == "non_working_day"
    assert by_day["2026-06-08"]["missing_punch"]
    assert by_day["2026-06-09"]["invalid_punch"]
    assert "2026-06-21" not in by_day
    assert result["leave_counts"] == {"approved": 4, "pending": 1, "rejected": 0, "cancelled": 1}
    assert result["balances"][0]["balances"][0]["entitled"] == 15
    assert client.get(url(uid, "2026-01-01", "2026-12-31"), headers=hr).json()["leave_distribution"]["sick"] == 2
    spanning = client.get(url(uid, "2025-12-31", "2026-01-01"), headers=hr).json()
    assert spanning["summary"]["paid_consumed"] == 2
    assert [balance["year"] for balance in spanning["balances"]] == [2025, 2026]
    assert client.get(url(uid, "2026-06-30", "2026-06-01"), headers=hr).status_code == 422


def test_unconfigured_and_private_exports(actors):
    uid, employee = actors["Employee"]
    other, _ = actors["Different"]
    _, hr = actors["HR"]
    client = TestClient(app)
    assert client.get(url(other), headers=employee).status_code == 403
    assert client.get(url(uid)).status_code == 401
    result = client.get(url(uid), headers=hr).json()
    assert result["summary"]["scheduled"] is None
    assert not result["balances"][0]["configured"]
    assert result["employee"]["verified_joining_date"] is None
    assert client.get(url(uid, suffix="/export/pdf"), headers=employee).status_code == 403
    assert client.get(url(uid, suffix="/export/xlsx"), headers=employee).status_code == 403
    excel = client.get(url(uid, suffix="/export/xlsx"), headers=hr)
    assert excel.status_code == 200 and "attachment" in excel.headers["Content-Disposition"]
    workbook = load_workbook(BytesIO(excel.content))
    assert workbook.sheetnames == ["Employee Summary", "Daily Attendance", "Leave History", "Leave Balance", "Attendance Correction Audit"]
    assert dict(workbook["Employee Summary"].values)["Days with recorded attendance"] == 0
    pdf = client.get(url(uid, suffix="/export/pdf"), headers=hr)
    assert pdf.status_code == 200
    pages = PdfReader(BytesIO(pdf.content)).pages
    assert "NAKSHATECH" in pages[0].extract_text() and "Page 1" in pages[0].extract_text()
    assert "2026-06-30" in pages[0].extract_text()
    with SessionLocal() as db:
        db.add(HRLeavePolicy(year=2026, working_weekdays="0,1,2,3,4", months_seven_to_twelve_extra_days=2))
        db.commit()
    without_classification = client.get(url(uid), headers=hr).json()
    assert without_classification["summary"]["scheduled"] == 14
    assert not without_classification["balances"][0]["configured"]
    assert "verify" in without_classification["balances"][0]["notice"]


def test_correction_retains_raw_and_rejects_stale_retries(actors):
    uid, employee = actors["Employee"]
    _, hr = actors["HR"]
    with SessionLocal() as db:
        db.add(punch(uid, DAY, datetime(2026, 6, 2, 4)))
        db.commit()
    client = TestClient(app)
    endpoint = f"/api/hrms/hr/employees/{uid}/attendance/{DAY}/corrections"
    original = next(row for row in client.get(url(uid), headers=hr).json()["attendance"] if row["date"] == str(DAY))
    payload = {"expected_version": original["version"], "reason": "Verified with employee and supervisor",
               "confirmed": True, "check_in": original["check_in"], "check_out": "2026-06-02T18:30:00+05:30"}
    assert client.post(endpoint, headers=employee, json=payload).status_code == 403
    assert client.post(endpoint, headers=hr, json=dict(payload, reason="   ")).status_code == 422
    assert client.post(endpoint, headers=hr, json=dict(payload, confirmed=False)).status_code == 422
    assert client.post(endpoint, headers=hr, json=dict(payload, check_out="2026-06-02T01:00:00+05:30")).status_code == 422
    assert client.post(endpoint, headers=hr, json=payload).status_code == 201
    assert client.post(endpoint, headers=hr, json=payload).status_code == 409
    assert client.delete(endpoint, headers=hr).status_code == 405
    assert client.put(endpoint, headers=hr, json=payload).status_code == 405
    result = client.get(url(uid), headers=hr).json()
    assert result["summary"]["total_seconds"] == 32400
    assert result["audit"][0]["original_out"] is None
    assert result["audit"][0]["previous_out"] is None
    assert result["audit"][0]["corrected_by"] == "HR"
    assert client.get("/api/hrms/me/attendance?month=2026-06", headers=employee).json()["punches"][0]["check_out_utc"] is None
    overview = client.get(f"/api/hrms/hr/overview?day={DAY}", headers=hr).json()
    assert next(row for row in overview["employees"] if row["user_id"] == uid)["status"] == "checked_out"
    days = {row["date"]: row for row in result["attendance"]}
    missing_day = "2026-06-03"
    missing_endpoint = f"/api/hrms/hr/employees/{uid}/attendance/{missing_day}/corrections"
    assert client.post(missing_endpoint, headers=hr, json=dict(payload,
        expected_version=days[missing_day]["version"], check_in=None, check_out="2026-06-03T18:00:00+05:30")).status_code == 201
    result = client.get(url(uid), headers=hr).json()
    days = {row["date"]: row for row in result["attendance"]}
    assert days[missing_day]["status"] == "missing_check_in"
    assert days[missing_day]["duration_seconds"] is None
    assert client.post(endpoint, headers=hr, json=dict(payload, expected_version=days[str(DAY)]["version"],
        check_out="2026-06-02T18:00:00+05:30")).status_code == 201
    corrections = [row for row in client.get(url(uid), headers=hr).json()["audit"] if row["date"] == str(DAY)]
    assert [row["revision"] for row in corrections] == [2, 1]
    assert corrections[0]["previous_out"] == corrections[1]["corrected_out"]
    assert corrections[0]["original_out"] is None
    workbook = load_workbook(BytesIO(client.get(url(uid, suffix="/export/xlsx"), headers=hr).content))
    assert dict(workbook["Employee Summary"].values)["Total recorded working hours"] == "8 h 30 min"
    assert workbook["Attendance Correction Audit"].max_row == 4
    pdf = PdfReader(BytesIO(client.get(url(uid, suffix="/export/pdf"), headers=hr).content))
    pdf_text = "\n".join(page.extract_text() for page in pdf.pages)
    assert "8 h 30 min" in pdf_text and "Attendance Correction Audit" in pdf_text


def test_postgres_additive_upgrade_and_concurrent_corrections():
    postgres_url = os.getenv("TEST_POSTGRES_URL")
    if not postgres_url:
        pytest.skip("TEST_POSTGRES_URL is required for PostgreSQL correction concurrency")
    schema = f"attendance_test_{uuid4().hex}"
    admin = create_engine(postgres_url)
    engine = create_engine(postgres_url, connect_args={"options": f"-csearch_path={schema}"})
    try:
        with admin.begin() as db:
            db.execute(text(f'CREATE SCHEMA "{schema}"'))
        User.__table__.create(engine)
        AttendanceDay.__table__.create(engine)
        HRWorkerProfile.__table__.create(engine)
        with Session(engine) as db:
            employee = add_user(db, "Employee", "employee")
            hr = add_user(db, "HR", "hr")
            uid, hr_id = employee.id, hr.id
            db.add(punch(uid, DAY, datetime(2026, 6, 2, 4)))
            db.commit()
        AttendanceCorrection.__table__.create(engine, checkfirst=True)
        AttendanceCorrection.__table__.create(engine, checkfirst=True)
        with Session(engine) as db:
            raw, latest = punches_for_day(db, uid, DAY)
            assert raw.check_in_utc == datetime(2026, 6, 2, 4)
            token = revision_token(raw, latest)
        barrier = Barrier(2)

        def correct(hour):
            payload = CorrectionInput(expected_version=token, reason="Verified original punch",
                confirmed=True, check_in="2026-06-02T04:00:00Z", check_out=f"2026-06-02T{hour}:00:00Z")
            with Session(engine) as db:
                actor = db.get(User, hr_id)
                barrier.wait(timeout=10)
                try:
                    save_correction(db, uid, DAY, payload, actor, TODAY)
                    db.commit()
                    return 201
                except HTTPException as exc:
                    return exc.status_code

        with ThreadPoolExecutor(2) as pool:
            assert sorted(pool.map(correct, (12, 13))) == [201, 409]
        with Session(engine) as db:
            assert db.scalar(select(func.count()).select_from(AttendanceCorrection)) == 1
            assert db.scalar(select(AttendanceDay)).check_out_utc is None
    finally:
        engine.dispose()
        with admin.begin() as db:
            db.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
        admin.dispose()
