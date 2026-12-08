"""Single-worksheet Excel productivity report for a fully delivered project.

Produces ONE workbook with exactly ONE worksheet named ``Project Report``
holding SECTION A–E. Uses the existing openpyxl conventions of the ERP
(header styling, safe text escaping, numeric hour cells, ``[h]:mm`` durations).

Reporting rules enforced here (they come from ``projection_service``):

* only FINAL assigned employees' valid hours for each file + role;
* Rework hours are inside Production and never a separate role;
* Team Lead hours are excluded from reportable productivity;
* multi-day work is the sum of valid sessions, not a start→end difference;
* missing projections show ``Not Provided`` — never a fabricated zero.
"""

from __future__ import annotations

from datetime import date, datetime
from io import BytesIO
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.core.departments import department_label
from app.models.entities import User
from app.modules.finance.models import FinanceProject
from app.modules.operations.models import OrthoProjectProfile, ProjectWorkflow
from app.modules.operations import projection_service as svc

SHEET_NAME = "Project Report"
NOT_PROVIDED = "Not Provided"

_SECTION_FILL = PatternFill("solid", fgColor="174B82")
_HEADER_FILL = PatternFill("solid", fgColor="DDEBF3")
_LABEL_FILL = PatternFill("solid", fgColor="F4F7F9")
_TITLE_FONT = Font(bold=True, size=14, color="FFFFFF")
_SECTION_FONT = Font(bold=True, size=11, color="FFFFFF")
_HEADER_FONT = Font(bold=True, size=10, color="1F3B4D")
_LABEL_FONT = Font(bold=True, size=10, color="1F3B4D")
_BODY_FONT = Font(size=10)
_THIN = Side(style="thin", color="B7C9D3")
_BORDER = Border(left=_THIN, right=_THIN, top=_THIN, bottom=_THIN)
_HOURS_FMT = "0.00"
_DURATION_FMT = "[h]:mm"
_DATE_FMT = "yyyy-mm-dd"
_DATETIME_FMT = "yyyy-mm-dd hh:mm"

_INJECTION_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def _safe(value: Any) -> Any:
    """Prevent spreadsheet formula injection from user-controlled text."""
    if isinstance(value, str) and value.startswith(_INJECTION_PREFIXES):
        return "'" + value
    return value


def _hours(value: float | None) -> str | float:
    if value is None:
        return NOT_PROVIDED
    return round(float(value), 2)


def _date_str(value: date | str | None) -> str:
    if value is None:
        return NOT_PROVIDED
    if isinstance(value, date) and not isinstance(value, datetime):
        return value.isoformat()
    return str(value)


def _project_type(db: Session, project_id: int) -> str:
    try:
        with db.begin_nested():
            from app.modules.management_clients.models import ManagementProjectClassification
            row = db.scalar(select(ManagementProjectClassification).where(
                ManagementProjectClassification.project_id == project_id))
            if row is not None:
                if row.project_type == "pilot":
                    return "Paid Pilot" if row.pilot_payment_type == "paid" else "Free Pilot"
                return "Regular"
    except Exception:
        import logging
        logging.getLogger(__name__).exception("Project classification lookup failed")
    try:
        # BD non-billable pilot registry (raw table; absent on some installs).
        with db.begin_nested():
            found = db.execute(text(
                "SELECT 1 FROM ops_pilot_projects WHERE project_id = :pid LIMIT 1"
            ), {"pid": project_id}).first()
            if found is not None:
                return "Free Pilot"
    except Exception:
        import logging
        logging.getLogger(__name__).exception("Project classification lookup failed")
    return "Regular"


def _write_section_heading(ws, row: int, title: str, last_col: int = 9) -> int:
    ws.merge_cells(start_row=row, start_column=1, end_row=row, end_column=last_col)
    cell = ws.cell(row=row, column=1, value=_safe(title))
    cell.fill = _SECTION_FILL
    cell.font = _SECTION_FONT
    cell.alignment = Alignment(horizontal="left", vertical="center")
    ws.row_dimensions[row].height = 20
    return row + 1


def _write_header(ws, row: int, headers: list[str]) -> int:
    for col, header in enumerate(headers, start=1):
        cell = ws.cell(row=row, column=col, value=_safe(header))
        cell.fill = _HEADER_FILL
        cell.font = _HEADER_FONT
        cell.border = _BORDER
        cell.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
    ws.row_dimensions[row].height = 30
    return row + 1


def _write_pair(ws, row: int, label: str, value: Any, *, number_format: str | None = None) -> int:
    ws.merge_cells(start_row=row, start_column=1, end_row=row, end_column=2)
    ws.merge_cells(start_row=row, start_column=3, end_row=row, end_column=6)
    label_cell = ws.cell(row=row, column=1, value=_safe(label))
    label_cell.font = _LABEL_FONT
    label_cell.fill = _LABEL_FILL
    label_cell.border = _BORDER
    label_cell.alignment = Alignment(horizontal="left", vertical="center")
    value_cell = ws.cell(row=row, column=3, value=_safe(value))
    value_cell.font = _BODY_FONT
    value_cell.border = _BORDER
    value_cell.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
    if number_format and isinstance(value, (int, float)):
        value_cell.number_format = number_format
    for col in (2, 4, 5, 6):
        ws.cell(row=row, column=col).border = _BORDER
    return row + 1


def _write_row(ws, row: int, values: list[Any], formats: dict[int, str] | None = None) -> int:
    for col, value in enumerate(values, start=1):
        cell = ws.cell(row=row, column=col, value=_safe(value))
        cell.font = _BODY_FONT
        cell.border = _BORDER
        cell.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
        if formats and col in formats and isinstance(value, (int, float)):
            cell.number_format = formats[col]
    return row + 1


def build_project_report_workbook(db: Session, project_id: int) -> tuple[bytes, str]:
    """Build the single-sheet Project Report workbook for one project."""
    project = db.get(FinanceProject, project_id)
    if project is None:
        raise ValueError("Project not found")
    workflow = db.get(ProjectWorkflow, project_id)
    profile = db.get(OrthoProjectProfile, project_id)

    original = svc.original_projection(db, project_id)
    latest = svc.latest_projection(db, project_id)
    history = svc.projection_history(db, project_id)
    hours = svc.hours_summary(db, project_id)
    file_rows = svc.file_work_rows(db, project_id)
    productivity_rows = svc.employee_productivity_rows(db, project_id)
    delivery = svc.delivery_state(db, project_id)
    delivered_files = svc.delivered_file_count(db, project_id)

    client_code = None
    if project.client is not None:
        client_code = getattr(project.client, "client_code", None)
    pm_name = None
    if project.master_profile is not None and project.master_profile.project_manager_id is not None:
        pm = db.get(User, project.master_profile.project_manager_id)
        pm_name = pm.full_name if pm is not None else None

    dept = workflow.performing_department_code if workflow is not None else None
    role_seconds = hours["role_seconds"]
    production_hours = role_seconds.get("production", 0) / 3600.0
    qc_hours = role_seconds.get("qc", 0) / 3600.0
    qa_hours = role_seconds.get("qa", 0) / 3600.0
    reportable_hours = hours["reportable_seconds"] / 3600.0
    original_hours = float(original.estimated_total_hours) if original is not None else None
    latest_hours = float(latest.estimated_total_hours) if latest is not None else None
    expected_completion = (
        latest.expected_completion_date if latest is not None else None
    )
    variance = None
    if latest_hours is not None:
        variance = reportable_hours - latest_hours
    average_per_delivered = (reportable_hours / delivered_files) if delivered_files else None

    wb = Workbook()
    ws = wb.active
    ws.title = SHEET_NAME
    ws.sheet_view.showGridLines = False

    widths = {1: 14, 2: 36, 3: 26, 4: 15, 5: 14, 6: 21, 7: 21, 8: 18, 9: 16}
    for col, width in widths.items():
        ws.column_dimensions[get_column_letter(col)].width = width

    row = 1
    # ------------------------------------------------------------------ title
    ws.merge_cells(start_row=row, start_column=1, end_row=row, end_column=9)
    title = ws.cell(row=row, column=1, value=_safe(f"Project Report — {project.project_name} ({project.project_code})"))
    title.fill = _SECTION_FILL
    title.font = _TITLE_FONT
    title.alignment = Alignment(horizontal="left", vertical="center")
    ws.row_dimensions[row].height = 26
    row += 1
    ws.merge_cells(start_row=row, start_column=1, end_row=row, end_column=9)
    generated = ws.cell(row=row, column=1,
                        value=_safe(f"Generated {datetime.utcnow().strftime('%Y-%m-%d %H:%M')} UTC · "
                                    f"Single-sheet report · Sections A–E"))
    generated.font = Font(size=9, italic=True, color="516477")
    row += 2

    # ------------------------------------------------- SECTION A — PROJECT INFO
    row = _write_section_heading(ws, row, "SECTION A — PROJECT INFORMATION")
    section_a = [
        ("Project name", project.project_name, None),
        ("Project ID", project.project_code, None),
        ("Client ID", client_code or NOT_PROVIDED, None),
        ("Department", department_label(dept) if dept else NOT_PROVIDED, None),
        ("Project type", _project_type(db, project_id), None),
        ("Project Manager", pm_name or NOT_PROVIDED, None),
        ("Project start date", _date_str(svc.project_start_date(db, project_id)), None),
        ("Expected completion date", _date_str(expected_completion.isoformat() if expected_completion else None), None),
        ("Actual delivery date", _date_str(delivery["delivery_date"]), None),
        ("Original projected hours", _hours(original_hours), _HOURS_FMT),
        ("Latest projected hours", _hours(latest_hours), _HOURS_FMT),
        ("Actual reportable hours", round(reportable_hours, 2), _HOURS_FMT),
    ]
    for label, value, fmt in section_a:
        row = _write_pair(ws, row, label, value, number_format=fmt)
    row += 1

    # --------------------------------------- SECTION B — FILE-WISE WORK DETAILS
    row = _write_section_heading(ws, row, "SECTION B — FILE-WISE WORK DETAILS")
    header_row = row
    row = _write_header(ws, row, [
        "Serial No.", "Project Filename / Area-Code", "Employee Name", "Employee ID",
        "Role", "Work Start Date & Time", "Work Completion Date & Time",
        "Actual Working Duration", "Total Working Hours",
    ])
    first_data_row = row
    if file_rows:
        for index, entry in enumerate(file_rows, start=1):
            row = _write_row(ws, row, [
                index,
                entry["filename"] or NOT_PROVIDED,
                entry["employee_name"],
                entry["employee_id"] or NOT_PROVIDED,
                (entry["role"] or "").title(),
                entry["started_at"],
                entry["ended_at"],
                round(entry["seconds"] / 86400.0, 10),   # Excel day fraction, [h]:mm
                round(entry["hours"], 4),
            ], formats={6: _DATETIME_FMT, 7: _DATETIME_FMT, 8: _DURATION_FMT, 9: _HOURS_FMT})
    else:
        row = _write_row(ws, row, [
            1, NOT_PROVIDED, NOT_PROVIDED, NOT_PROVIDED, NOT_PROVIDED,
            NOT_PROVIDED, NOT_PROVIDED, NOT_PROVIDED, NOT_PROVIDED,
        ])
    last_data_row = row - 1
    if file_rows:
        ws.auto_filter.ref = f"A{header_row}:I{last_data_row}"
    row += 1

    # ------------------------------ SECTION C — EMPLOYEE PRODUCTIVITY SUMMARY
    row = _write_section_heading(ws, row, "SECTION C — EMPLOYEE PRODUCTIVITY SUMMARY")
    row = _write_header(ws, row, [
        "Employee Name", "Role", "Unique Files Completed", "Total Working Hours",
        "Average Working Hours per File", "Employee ID", "", "", "",
    ])
    if productivity_rows:
        for entry in productivity_rows:
            row = _write_row(ws, row, [
                entry["employee_name"],
                (entry["role"] or "").title(),
                entry["unique_files"],
                round(entry["hours"], 4),
                round(entry["average_hours_per_file"], 4) if entry["average_hours_per_file"] is not None else NOT_PROVIDED,
                entry["employee_id"] or NOT_PROVIDED,
                None, None, None,
            ], formats={4: _HOURS_FMT, 5: _HOURS_FMT})
    else:
        row = _write_row(ws, row, [
            NOT_PROVIDED, NOT_PROVIDED, NOT_PROVIDED, NOT_PROVIDED, NOT_PROVIDED,
            NOT_PROVIDED, None, None, None,
        ])
    row += 1

    # --------------------------------------- SECTION D — FINAL PROJECT SUMMARY
    row = _write_section_heading(ws, row, "SECTION D — FINAL PROJECT SUMMARY")
    section_d = [
        ("Total unique delivered files", delivered_files, None),
        ("Total Production hours (including Rework)", round(production_hours, 2), _HOURS_FMT),
        ("Total QC hours", round(qc_hours, 2), _HOURS_FMT),
        ("Total QA hours", round(qa_hours, 2), _HOURS_FMT),
        ("Total reportable working hours", round(reportable_hours, 2), _HOURS_FMT),
        ("Average working hours per delivered file",
         round(average_per_delivered, 2) if average_per_delivered is not None else NOT_PROVIDED,
         _HOURS_FMT if average_per_delivered is not None else None),
        ("Original projection", _hours(original_hours), _HOURS_FMT),
        ("Latest projection", _hours(latest_hours), _HOURS_FMT),
        ("Comparable actual hours", round(reportable_hours, 2), _HOURS_FMT),
        ("Projection variance (actual − latest projection)",
         round(variance, 2) if variance is not None else NOT_PROVIDED,
         _HOURS_FMT if variance is not None else None),
        ("Actual delivery date", _date_str(delivery["delivery_date"]), None),
        ("Total actual project effort (all recorded hours, incl. excluded)",
         round(hours["actual_total_seconds"] / 3600.0, 2), _HOURS_FMT),
        ("Team Lead hours excluded from reportable productivity",
         round(hours["excluded_team_lead_seconds"] / 3600.0, 2), _HOURS_FMT),
        ("Previous-assignee hours excluded after file reassignment",
         round(hours["excluded_reassigned_seconds"] / 3600.0, 2), _HOURS_FMT),
    ]
    for label, value, fmt in section_d:
        row = _write_pair(ws, row, label, value, number_format=fmt)
    row += 1

    # ------------------------- SECTION E — PROJECTION REVISION HISTORY
    row = _write_section_heading(ws, row, "SECTION E — PROJECTION REVISION HISTORY")
    row = _write_header(ws, row, [
        "Version", "Estimation Mode", "Recorded At", "Previous Hours",
        "Revised Hours", "Previous Expected Completion", "Revised Expected Completion",
        "Revision Remarks", "Recorded By",
    ])
    if history:
        user_ids = {h["created_by_id"] for h in (svc.projection_payload(r) for r in history)}
        users = {u.id: u for u in db.scalars(select(User).where(User.id.in_(user_ids))).all()} if user_ids else {}
        for entry in (svc.projection_payload(r) for r in history):
            recorded_by = users.get(entry["created_by_id"])
            row = _write_row(ws, row, [
                entry["version"],
                "Role-wise Hours" if entry["estimation_mode"] == "role_wise" else "Total Project Hours",
                entry["created_at"] or entry["modified_at"] or NOT_PROVIDED,
                _hours(entry["previous_estimated_hours"]),
                _hours(entry["estimated_total_hours"]),
                _date_str(entry["previous_expected_completion_date"]),
                _date_str(entry["expected_completion_date"]),
                entry["revision_reason"] or (NOT_PROVIDED if entry["is_original"] else "—"),
                recorded_by.full_name if recorded_by is not None else NOT_PROVIDED,
            ], formats={4: _HOURS_FMT, 5: _HOURS_FMT})
    else:
        row = _write_row(ws, row, [
            NOT_PROVIDED, NOT_PROVIDED, NOT_PROVIDED, NOT_PROVIDED, NOT_PROVIDED,
            NOT_PROVIDED, NOT_PROVIDED, NOT_PROVIDED, NOT_PROVIDED,
        ])

    # Professional touch: freeze under the title, sensible print setup.
    ws.freeze_panes = "A3"
    ws.page_setup.orientation = "landscape"
    ws.page_setup.fitToWidth = 1
    from openpyxl.worksheet.properties import PageSetupProperties
    ws.sheet_properties.pageSetUpPr = PageSetupProperties(fitToPage=True)

    buffer = BytesIO()
    wb.save(buffer)
    filename = f"Project_Report_{project.project_code}.xlsx"
    return buffer.getvalue(), filename
