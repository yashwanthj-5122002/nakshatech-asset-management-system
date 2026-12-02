"""HR read model shared by the employee profile and its exports."""
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from pydantic import AwareDatetime, BaseModel, Field, StrictBool
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.entities import User, utc_now
from .models import AbsenceExplanation, AttendanceCorrection, AttendanceDay, HRHoliday, HRWorkerProfile, LeaveRequest
from .policy import PAID_KINDS, active_policy, compute_balance, leave_chargeable_days

IST = ZoneInfo("Asia/Kolkata")
DAY = timedelta(days=1)


def utc_json(value):
    return value.replace(tzinfo=timezone.utc).isoformat() if value is not None else None


def leave_json(row: LeaveRequest):
    return {"id": row.id, "user_id": row.user_id, "leave_type": row.leave_type,
            "from_date": row.from_date.isoformat(), "to_date": row.to_date.isoformat(),
            "requested_calendar_days": row.requested_calendar_days, "reason": row.reason,
            "status": row.status, "decision_note": row.decision_note,
            "duration": row.duration, "half_day_session": row.half_day_session,
            "office_time": row.office_time, "cancellation_status": row.cancellation_status,
            "cancellation_reason": row.cancellation_reason, "cancellation_note": row.cancellation_note}


def employee_leave_rows(db: Session, user_id: int, start: date | None = None, end: date | None = None):
    query = select(LeaveRequest).where(LeaveRequest.user_id == user_id)
    if start is not None and end is not None:
        query = query.where(LeaveRequest.from_date <= end, LeaveRequest.to_date >= start)
    return db.scalars(query.order_by(LeaveRequest.from_date.desc(), LeaveRequest.id.desc())).all()


def effective_punch(raw: AttendanceDay | None, correction: AttendanceCorrection | None):
    check_in, check_out = (raw.check_in_utc, raw.check_out_utc) if raw else (None, None)
    return (
        correction.corrected_in if correction and correction.override_in else check_in,
        correction.corrected_out if correction and correction.override_out else check_out,
    )


def register_status(check_in, check_out, on_leave):
    if on_leave:
        return "on_approved_leave"
    if check_in and check_out:
        return "checked_out"
    if check_in:
        return "checked_in"
    if check_out:
        return "missing_check_in"
    return "no_punch_recorded"


def revision_token(raw, correction):
    payload = (
        correction.revision if correction else 0,
        utc_json(raw.check_in_utc) if raw else None,
        utc_json(raw.check_out_utc) if raw else None,
    )
    return sha256(repr(payload).encode()).hexdigest()


def punches_for_day(db: Session, user_id: int, day: date):
    raw = db.scalar(select(AttendanceDay).where(AttendanceDay.user_id == user_id, AttendanceDay.work_date == day))
    latest = db.scalar(select(AttendanceCorrection).where(
        AttendanceCorrection.user_id == user_id, AttendanceCorrection.work_date == day,
    ).order_by(AttendanceCorrection.revision.desc()).limit(1))
    return raw, latest


class CorrectionInput(BaseModel):
    expected_version: str = Field(pattern=r"^[a-f0-9]{64}$")
    check_in: AwareDatetime | None
    check_out: AwareDatetime | None
    reason: str = Field(max_length=1000)
    confirmed: StrictBool


def get_employee(db: Session, user_id: int, *, lock: bool = False) -> User:
    query = select(User).where(User.id == user_id)
    user = db.scalar(query.with_for_update() if lock else query)
    if user is None:
        raise HTTPException(404, "Employee not found")
    return user


def save_correction(db: Session, user_id: int, day: date, payload: CorrectionInput, actor: User,
                    today: date) -> AttendanceCorrection:
    user = get_employee(db, user_id, lock=True)
    profile = db.get(HRWorkerProfile, user.id)
    joining = profile.joining_date if profile else user.joining_date
    if day.year < 2020 or day > today or (joining and day < joining):
        raise HTTPException(422, "Attendance date is outside the employee's elapsed service dates")
    reason = payload.reason.strip()
    if not payload.confirmed or sum(char.isalnum() for char in reason) < 8:
        raise HTTPException(422, "Confirm the correction and provide a meaningful reason (at least eight letters or digits)")
    raw, latest = punches_for_day(db, user.id, day)
    if payload.expected_version != revision_token(raw, latest):
        raise HTTPException(409, "Attendance changed since it was opened. Refresh and review the latest punches.")
    start, end = payload.check_in, payload.check_out
    if start and start.astimezone(IST).date() != day:
        raise HTTPException(422, "Check-in must be on the attendance date in IST")
    if end and end.astimezone(IST).date() not in (day, day + DAY):
        raise HTTPException(422, "Check-out must be on the attendance date or the following day in IST")
    if start and end and not timedelta(0) < end - start <= DAY:
        raise HTTPException(422, "Check-out must follow check-in by no more than 24 hours")
    start, end = (value.astimezone(timezone.utc).replace(tzinfo=None) if value else None for value in (start, end))
    if any(value and value > utc_now() for value in (start, end)):
        raise HTTPException(422, "Punches cannot be in the future")
    previous_in, previous_out = effective_punch(raw, latest)
    if (start, end) == (previous_in, previous_out):
        raise HTTPException(422, "Change at least one punch before saving")
    row = AttendanceCorrection(
        user_id=user.id, work_date=day, revision=latest.revision + 1 if latest else 1,
        original_in=raw.check_in_utc if raw else None, original_out=raw.check_out_utc if raw else None,
        previous_in=previous_in, previous_out=previous_out, corrected_in=start, corrected_out=end,
        override_in=start != previous_in or bool(latest and latest.override_in),
        override_out=end != previous_out or bool(latest and latest.override_out),
        reason=reason, corrected_by=actor.id, corrected_by_name=actor.full_name,
    )
    db.add(row)
    return row


def audit_json(row):
    return {
        "date": row.work_date.isoformat(), "revision": row.revision,
        **{field: utc_json(getattr(row, field)) for field in (
            "original_in", "original_out", "previous_in", "previous_out", "corrected_in", "corrected_out")},
        "reason": row.reason, "corrected_by": row.corrected_by_name,
        "corrected_at": utc_json(row.corrected_at),
    }


def dates_between(start: date, end: date):
    return (start + timedelta(days=offset) for offset in range((end - start).days + 1))


def employee_report(db: Session, employee: User, start: date, end: date, today: date):
    profile = db.get(HRWorkerProfile, employee.id)
    joining = profile.joining_date if profile else employee.joining_date
    elapsed_end = min(end, today)
    service_start = max(start, joining) if joining else start
    years = range(start.year, end.year + 1)
    schedules = {year: set(map(int, policy.working_weekdays.split(","))) if (policy := active_policy(db, year)) else None
                 for year in years}
    holidays = defaultdict(list)
    for holiday in db.scalars(select(HRHoliday).where(HRHoliday.hr_verified.is_(True),
            HRHoliday.holiday_date.between(start, end)).order_by(HRHoliday.name)):
        holidays[holiday.holiday_date].append(holiday.name)
    holiday_dates = set(holidays)
    punches = {row.work_date: row for row in db.scalars(select(AttendanceDay).where(
        AttendanceDay.user_id == employee.id, AttendanceDay.work_date.between(start, elapsed_end)))}
    explanations = {row.work_date: row for row in db.scalars(select(AbsenceExplanation).where(
        AbsenceExplanation.user_id == employee.id, AbsenceExplanation.work_date.between(start, elapsed_end)))}
    corrections = list(db.scalars(select(AttendanceCorrection).where(
        AttendanceCorrection.user_id == employee.id, AttendanceCorrection.work_date.between(start, end),
    ).order_by(AttendanceCorrection.work_date.desc(), AttendanceCorrection.revision.desc())))
    latest = {}
    for row in corrections:
        latest.setdefault(row.work_date, row)
    leave_rows = employee_leave_rows(db, employee.id, start, end)
    leave_by_day = defaultdict(list)
    leave_history = []
    leave_counts = Counter()
    distribution = defaultdict(float)
    unpaid_by_year = defaultdict(float)
    half_days = 0
    for row in leave_rows:
        cancelled = row.status == "cancelled" or row.cancellation_status == "approved"
        status = "cancelled" if cancelled else row.status
        leave_counts[status] += 1
        left, right = max(service_start, row.from_date), min(end, row.to_date)
        chargeable = 0.0
        unknown_days = False
        for year in range(left.year, right.year + 1) if left <= right else ():
            year_start, year_end = max(left, date(year, 1, 1)), min(right, date(year, 12, 31))
            weekdays = schedules[year]
            if weekdays is None:
                unknown_days = True
                continue
            days = leave_chargeable_days(row, year_start, year_end, weekdays, holiday_dates)
            chargeable += days
            if status == "approved":
                distribution[row.leave_type] += days
                if row.leave_type == "unpaid":
                    unpaid_by_year[year] += days
        if status == "approved":
            for day in dates_between(left, min(right, elapsed_end)):
                leave_by_day[day].append({"type": row.leave_type, "duration": row.duration, "session": row.half_day_session})
            half_days += int(row.duration == "half_day" and chargeable == 0.5)
        leave_history.append(dict(leave_json(row), applied_at=utc_json(row.created_at), effective_status=status,
                                  chargeable_days=None if unknown_days else chargeable))

    attendance = []
    stats = Counter()
    schedule_unknown = False
    for day in dates_between(start, elapsed_end):
        raw, correction = punches.get(day), latest.get(day)
        reason = explanations.get(day)
        if day < service_start and not (raw or correction or reason):
            continue
        check_in, check_out = effective_punch(raw, correction)
        seconds = (check_out - check_in).total_seconds() if check_in and check_out else None
        valid = (
            seconds is not None and 0 < seconds <= 86400
            and check_in.replace(tzinfo=timezone.utc).astimezone(IST).date() == day
            and check_out.replace(tzinfo=timezone.utc).astimezone(IST).date() in (day, day + DAY)
        )
        weekdays = schedules[day.year]
        scheduled = False if day < service_start or day in holidays else None if weekdays is None else day.weekday() in weekdays
        schedule_unknown |= scheduled is None
        approved = leave_by_day.get(day, [])
        stats["scheduled"] += scheduled is True
        stats["recorded"] += bool(check_in or check_out)
        stats["completed"] += valid
        stats["total_seconds"] += seconds if valid else 0
        missing = bool(check_in) != bool(check_out) or (
            scheduled is True and day < today and not (check_in or check_out or any(x["duration"] == "full_day" for x in approved)))
        stats["missing"] += missing
        status = register_status(check_in, check_out, approved)
        if seconds is not None and not valid:
            status = "invalid_punch_pair"
        elif status == "no_punch_recorded" and scheduled is False:
            status = "holiday" if day in holidays else "non_working_day"
        attendance.append({
            "date": day.isoformat(), "weekday": day.strftime("%A"), "status": status,
            "check_in": utc_json(check_in), "check_out": utc_json(check_out),
            "duration_seconds": seconds if valid else None, "missing_punch": missing,
            "invalid_punch": seconds is not None and not valid, "scheduled": scheduled,
            "approved_leave": approved, "holidays": holidays.get(day, []),
            "explanation": reason.reason if reason else None,
            "explanation_status": reason.status if reason else None,
            "hr_note": reason.hr_note if reason else None, "corrected": correction is not None,
            "version": revision_token(raw, correction), "can_correct": day >= service_start,
        })
    balances = [dict(compute_balance(db, employee, year, today),
                     unpaid_in_report_period=None if schedules[year] is None else unpaid_by_year[year])
                for year in years]
    current_raw, current_correction = punches_for_day(db, employee.id, today)
    current_leave = db.scalar(select(LeaveRequest.id).where(LeaveRequest.user_id == employee.id,
        LeaveRequest.from_date <= today, LeaveRequest.to_date >= today, LeaveRequest.status == "approved",
        LeaveRequest.cancellation_status.is_distinct_from("approved")).limit(1))
    leave_unknown = any(value is None for value in schedules.values())
    return {
        "employee": {"user_id": employee.id, "name": employee.full_name, "employee_id": employee.employee_id,
                     "department": employee.department, "category": profile.employment_category if profile else None,
                     "verified_joining_date": profile.joining_date.isoformat() if profile else None,
                     "current_status": register_status(*effective_punch(current_raw, current_correction), current_leave)},
        "period": {"from": start.isoformat(), "to": end.isoformat(), "as_of": today.isoformat()},
        "summary": {
            "scheduled": None if schedule_unknown else stats["scheduled"],
            "recorded": stats["recorded"], "completed": stats["completed"], "missing": stats["missing"],
            "total_seconds": stats["total_seconds"],
            "average_seconds": stats["total_seconds"] / stats["completed"] if stats["completed"] else None,
            "approved_leave": None if leave_unknown else sum(distribution.values()),
            "half_days": None if leave_unknown else half_days,
            "paid_consumed": None if leave_unknown else sum(distribution[kind] for kind in PAID_KINDS),
            "unpaid_consumed": None if leave_unknown else distribution["unpaid"],
        },
        "attendance": attendance[::-1], "leave_history": leave_history,
        "leave_counts": {status: leave_counts[status] for status in ("approved", "pending", "rejected", "cancelled")},
        "leave_distribution": {kind: None if leave_unknown else distribution[kind] for kind in (*sorted(PAID_KINDS), "unpaid")},
        "balances": balances, "audit": [audit_json(row) for row in corrections],
    }
