"""Excel and PDF exports for the Projections module.

Exports reuse the existing openpyxl/reportlab dependencies and only include the
data the requesting role may see: financial columns are omitted for roles
without financial projection access, and every report respects the dashboard
filters. Values are never fabricated; unavailable numbers print as "Not Provided".
"""

from __future__ import annotations

from datetime import date, datetime
from io import BytesIO
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
from sqlalchemy.orm import Session

from app.models.entities import User
from app.modules.projections import analytics
from app.modules.projections import service as core
from app.modules.projections.calculations import REVIEW_STATUS_LABELS, STAGE_LABELS

NOT_PROVIDED = "Not Provided"
REPORT_TITLES = {
    "business": "Business Projection Report",
    "upcoming": "Upcoming Project Report",
    "project": "Project Projection Report",
    "financial": "Financial Projection Report",
    "revenue": "Revenue Forecast Report",
    "payments": "Payment Forecast Report",
    "manpower": "Manpower Forecast Report",
    "department": "Department-wise Projection Report",
    "comparison": "Projected vs Actual Report",
    "completed": "Completed Project Report",
    "management": "Management Summary Report",
}
FINANCIAL_REPORTS = {"financial", "revenue", "payments"}

_SECTION_FILL = PatternFill("solid", fgColor="174B82")
_HEADER_FILL = PatternFill("solid", fgColor="DDEBF3")
_TITLE_FONT = Font(bold=True, size=14, color="FFFFFF")
_HEADER_FONT = Font(bold=True, size=10, color="1F3B4D")
_BODY_FONT = Font(size=10)
_THIN = Side(style="thin", color="B7C9D3")
_BORDER = Border(left=_THIN, right=_THIN, top=_THIN, bottom=_THIN)
_INJECTION_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def _safe(value: Any) -> Any:
    if isinstance(value, str) and value.startswith(_INJECTION_PREFIXES):
        return "'" + value
    return value


def _show(value: Any) -> Any:
    if value is None or value == "":
        return NOT_PROVIDED
    return value


def _title(ws, text: str, columns: int) -> int:
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=max(columns, 1))
    cell = ws.cell(row=1, column=1, value=_safe(text))
    cell.fill = _SECTION_FILL
    cell.font = _TITLE_FONT
    cell.alignment = Alignment(horizontal="left", vertical="center")
    ws.row_dimensions[1].height = 24
    return 2


def _header(ws, row: int, headers: list[str]) -> int:
    for index, header in enumerate(headers, start=1):
        cell = ws.cell(row=row, column=index, value=_safe(header))
        cell.fill = _HEADER_FILL
        cell.font = _HEADER_FONT
        cell.border = _BORDER
        cell.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
    return row + 1


def _rows(ws, row: int, data: list[list[Any]]) -> int:
    for values in data:
        for index, value in enumerate(values, start=1):
            cell = ws.cell(row=row, column=index, value=_safe(value))
            cell.font = _BODY_FONT
            cell.border = _BORDER
            cell.alignment = Alignment(horizontal="left", vertical="top", wrap_text=True)
        row += 1
    return row


def _autosize(ws, headers: list[str]) -> None:
    for index, header in enumerate(headers, start=1):
        ws.column_dimensions[get_column_letter(index)].width = max(14, min(38, len(header) + 6))


def _workbook(title: str) -> tuple[Workbook, Any]:
    wb = Workbook()
    ws = wb.active
    ws.title = "Report"
    ws.sheet_view.showGridLines = False
    return wb, ws


def _business_rows(db: Session, user: User, role: str, filters, *, include_closed: bool) -> list[dict[str, Any]]:
    financial = analytics._payload_financial(role)
    rows = analytics._pipeline_rows(db, user, role, filters, include_closed=include_closed)
    if not include_closed:
        rows = [row for row in rows if row.status in analytics.PIPELINE_ACTIVE]
    return [core.projection_payload(db, row, financial=financial) for row in rows]


def build_excel(db: Session, *, user: User, role: str, report_key: str,
                filters, project_id: int | None = None) -> tuple[bytes, str]:
    if report_key not in REPORT_TITLES:
        raise ValueError("Unknown report")
    title = REPORT_TITLES[report_key]
    wb, ws = _workbook(title)

    if report_key in {"business", "upcoming"}:
        rows = _business_rows(db, user, role, filters, include_closed=False)
        headers = ["Opportunity ID", "Name", "Client", "Department", "Stage", "Review status",
                   "Project type", "Expected start", "Expected end", "Winning %", "Required manpower"]
        financial = analytics._payload_financial(role)
        if financial:
            headers += ["Expected value", "Weighted revenue", "Execution cost", "Expected profit", "Margin %"]
        row_index = _title(ws, f"{title} · {filters.horizon}", len(headers))
        row_index = _header(ws, row_index, headers)
        data = []
        for item in rows:
            line = [
                item["opportunity_code"], item["name"], _show(item["client_name"]),
                _show(item["department_label"]), STAGE_LABELS.get(item["stage"], item["stage"]),
                REVIEW_STATUS_LABELS.get(item["status"], item["status"]), item["project_type"],
                _show(item["expected_start_date"]), _show(item["expected_end_date"]),
                _show(item["winning_probability"]), item["required_manpower_total"],
            ]
            if financial:
                line += [item.get("expected_value"), item.get("weighted_revenue"),
                         item.get("execution_cost_total"), item.get("expected_profit"),
                         item.get("expected_profit_margin")]
            data.append(line)
        _rows(ws, row_index, data)
        _autosize(ws, headers)

    elif report_key in {"project", "completed"}:
        listing = analytics.list_projects(
            db, user=user, role=role, filters=filters,
            include_completed=report_key == "completed", page=1, size=200,
        )
        headers = ["Project code", "Project name", "Client", "Department", "Project Manager",
                   "Start", "Planned end", "Forecast end", "Progress %", "Status"]
        if listing["financial_access"]:
            headers += ["Project value", "Invoiced", "Received", "Baseline cost",
                        "Cost at completion", "Forecast profit", "Margin %"]
        row_index = _title(ws, title, len(headers))
        row_index = _header(ws, row_index, headers)
        data = []
        for item in listing["items"]:
            line = [
                item["project_code"], item["project_name"], _show(item["client_name"]),
                _show(item["department_label"]), _show(item["project_manager_name"]),
                _show(item["start_date"]), _show(item["planned_end_date"]),
                _show(item["forecast_end_date"]), _show(item["progress_percent"]),
                _show(item["project_status"]),
            ]
            if listing["financial_access"]:
                line += [item["value"], item["invoiced"], item["received"], item["baseline_cost"],
                         item["cost_at_completion"], item["final_profit"], item["final_profit_margin"]]
            data.append(line)
        _rows(ws, row_index, data)
        _autosize(ws, headers)

    elif report_key in {"financial", "revenue"}:
        data_payload = analytics.financial_forecast(db, user=user, role=role, filters=filters)
        headers = ["Metric", "Amount (INR)"]
        row_index = _title(ws, f"{title} · {data_payload['range']['start']} to {data_payload['range']['end']}", 2)
        row_index = _header(ws, row_index, headers)
        rows = []
        for section in ("revenue", "costs", "profit"):
            for key, value in data_payload[section].items():
                if key == "by_category":
                    for entry in value:
                        rows.append([f"Cost category · {entry['category']}", entry["amount"]])
                else:
                    rows.append([key.replace("_", " ").title(), value])
        _rows(ws, row_index, rows)

        ws2 = wb.create_sheet("Monthly")
        headers2 = ["Month", "Invoicing", "Payments"]
        index2 = _header(ws2, 1, headers2)
        _rows(ws2, index2, [[row["month"], row["invoicing"], row["payments"]]
                            for row in data_payload["monthly"]])
        _autosize(ws2, headers2)

        ws3 = wb.create_sheet("Projects")
        headers3 = ["Project code", "Project name", "Value", "Actual cost", "Cost at completion",
                    "Outstanding", "Final profit", "Margin %"]
        index3 = _header(ws3, 1, headers3)
        _rows(ws3, index3, [
            [row["project_code"], row["project_name"], row["value"], row["actual_cost"],
             row["cost_at_completion"], row["outstanding"], row["final_profit"],
             row["final_profit_margin"]]
            for row in data_payload["projects"]
        ])
        _autosize(ws3, headers3)

    elif report_key == "payments":
        data_payload = analytics.payment_forecast(db, user=user, role=role, filters=filters)
        headers = ["Invoice", "Project", "Invoice date", "Due date", "Amount", "Received",
                   "Outstanding", "Currency", "Overdue"]
        row_index = _title(ws, title, len(headers))
        row_index = _header(ws, row_index, headers)
        _rows(ws, row_index, [
            [row["invoice_number"], _show(row["project_name"]), _show(row["invoice_date"]),
             _show(row["due_date"]), row["amount"], row["received"], row["outstanding"],
             row["currency"], "Yes" if row["overdue"] else "No"]
            for row in data_payload["invoices"]
        ])
        _autosize(ws, headers)

        ws2 = wb.create_sheet("Monthly forecast")
        headers2 = ["Month", "Confirmed receivable", "Probability-weighted inflow"]
        index2 = _header(ws2, 1, headers2)
        _rows(ws2, index2, [[row["month"], row["confirmed_receivable"],
                             row["probability_weighted_inflow"]]
                            for row in data_payload["monthly"]])
        _autosize(ws2, headers2)

    elif report_key in {"manpower", "department"}:
        scenario = filters.scenario
        data_payload = analytics.manpower_forecast(db, scenario=scenario, months=12)
        ws2 = wb.create_sheet("Department summary")
        headers = ["Department", "Total employees", "Allocated", "Available", "Pipeline demand",
                   "Required", "Shortage", "Surplus", "Utilization %"]
        index = _header(ws2, 1, headers)
        _rows(ws2, index, [
            [row["department_label"], row["total_employees"], row["allocated"], row["available"],
             row["pipeline_required"], row["required"], row["shortage"], row["surplus"],
             row["utilization_percent"]]
            for row in data_payload["departments"]
        ])
        _auto = list(headers)
        _autosize(ws2, _auto)
        ws3 = wb.create_sheet("Monthly demand")
        months = data_payload["months_range"]
        headers3 = ["Department"] + months
        index3 = _header(ws3, 1, headers3)
        _rows(ws3, index3, [
            [row["department_label"]] + [row["by_month"].get(month, {}).get("required") for month in months]
            for row in data_payload["departments"]
        ])
        _autosize(ws3, headers3)
        ws.append(["Scenario", scenario])
        ws.append(["Note", data_payload["note"]])

    elif report_key == "comparison":
        if not project_id:
            raise ValueError("Project is required for the projected versus actual report")
        detail = analytics.project_detail(db, user=user, role=role, project_id=project_id)
        headers = ["Parameter", "Original projection", "Latest forecast", "Actual", "Variance"]
        index = _title(ws, f"{title} · {detail['project']['project_name']}", len(headers))
        index = _header(ws, index, headers)
        if not detail["financial_access"]:
            for row in detail["comparison"]:
                if row["unit"] in {"currency", "percent"}:
                    row.update(original=None, latest=None, actual=None, variance=None)
        _rows(ws, index, [
            [row["parameter"], _show(row["original"]), _show(row["latest"]),
             _show(row["actual"]), _show(row["variance"])]
            for row in detail["comparison"]
        ])
        _autosize(ws, headers)

    else:  # management
        data_payload = analytics.dashboard(db, user=user, role=role, filters=filters)
        cards = data_payload["cards"]
        index = _title(ws, f"{title} · {data_payload['range']['label']}", 2)
        index = _header(ws, index, ["KPI", "Value"])
        _rows(ws, index, [[key.replace("_", " ").title(), value] for key, value in cards.items()])

        ws2 = wb.create_sheet("Monthly forecast")
        headers2 = ["Month", "Confirmed revenue", "Weighted pipeline", "Expected cost",
                    "Expected profit", "Pipeline payments"]
        index2 = _header(ws2, 1, headers2)
        _rows(ws2, index2, [
            [row["month"], row["confirmed_revenue"], row["pipeline_weighted_revenue"],
             row["expected_cost"], row["expected_profit"], row["pipeline_payments"]]
            for row in data_payload["charts"]["monthly_revenue_forecast"]
        ])
        _autosize(ws2, headers2)

        ws3 = wb.create_sheet("Upcoming projects")
        headers3 = ["Opportunity", "Client", "Stage", "Expected start", "Winning %", "Weighted revenue"]
        index3 = _header(ws3, 1, headers3)
        _rows(ws3, index3, [
            [row["name"], _show(row["client_name"]), STAGE_LABELS.get(row["stage"], row["stage"]),
             _show(row["expected_start_date"]), _show(row["winning_probability"]),
             row.get("weighted_revenue")]
            for row in data_payload["upcoming_projects"]
        ])
        _autosize(ws3, headers3)
        _autosize(ws, ["KPI", "Value"])

    ws.freeze_panes = "A3"
    ws.page_setup.orientation = "landscape"
    ws.page_setup.fitToWidth = 1
    buffer = BytesIO()
    wb.save(buffer)
    filename = f"{report_key}_projection_report_{date.today().isoformat()}.xlsx"
    return buffer.getvalue(), filename


def build_pdf(db: Session, *, user: User, role: str, report_key: str,
              filters, project_id: int | None = None) -> tuple[bytes, str]:
    if report_key not in REPORT_TITLES:
        raise ValueError("Unknown report")
    title = REPORT_TITLES[report_key]
    story: list[Any] = []
    styles = getSampleStyleSheet()
    story.append(Paragraph(title, styles["Title"]))
    story.append(Paragraph(
        f"Generated {datetime.utcnow().strftime('%Y-%m-%d %H:%M')} UTC", styles["Normal"]
    ))
    story.append(Spacer(1, 6 * mm))

    def _table(headers: list[str], data: list[list[Any]]) -> None:
        table = Table([headers] + data, repeatRows=1)
        table.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#DDEBF3")),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.HexColor("#1F3B4D")),
            ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
            ("FONTSIZE", (0, 0), (-1, -1), 7),
            ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#B7C9D3")),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ]))
        story.append(table)
        story.append(Spacer(1, 4 * mm))

    if report_key in {"business", "upcoming"}:
        rows = _business_rows(db, user, role, filters, include_closed=False)
        financial = analytics._payload_financial(role)
        headers = ["Opportunity", "Client", "Stage", "Review", "Expected start", "Winning %"]
        if financial:
            headers += ["Value", "Weighted", "Profit"]
        data = []
        for item in rows:
            line = [item["opportunity_code"], _show(item["client_name"]),
                    STAGE_LABELS.get(item["stage"], item["stage"]),
                    REVIEW_STATUS_LABELS.get(item["status"], item["status"]),
                    _show(item["expected_start_date"]), _show(item["winning_probability"])]
            if financial:
                line += [item.get("expected_value"), item.get("weighted_revenue"),
                         item.get("expected_profit")]
            data.append([str(value) for value in line])
        _table(headers, data[:120])

    elif report_key in {"project", "completed"}:
        listing = analytics.list_projects(db, user=user, role=role, filters=filters,
                                          include_completed=report_key == "completed",
                                          page=1, size=120)
        headers = ["Project", "Client", "Manager", "Planned end", "Forecast end", "Progress %"]
        if listing["financial_access"]:
            headers += ["Value", "Cost at completion", "Profit"]
        data = []
        for item in listing["items"]:
            line = [item["project_name"], _show(item["client_name"]),
                    _show(item["project_manager_name"]), _show(item["planned_end_date"]),
                    _show(item["forecast_end_date"]), _show(item["progress_percent"])]
            if listing["financial_access"]:
                line += [item["value"], item["cost_at_completion"], item["final_profit"]]
            data.append([str(value) for value in line])
        _table(headers, data)

    elif report_key in {"financial", "revenue", "payments", "management", "manpower", "department"}:
        if report_key in FINANCIAL_REPORTS:
            if report_key == "payments":
                payload = analytics.payment_forecast(db, user=user, role=role, filters=filters)
                rows = [[row["month"], row["confirmed_receivable"],
                         row["probability_weighted_inflow"]] for row in payload["monthly"]]
                _table(["Month", "Confirmed receivable", "Weighted inflow"],
                       [[str(value) for value in row] for row in rows])
            else:
                payload = analytics.financial_forecast(db, user=user, role=role, filters=filters)
                rows = []
                for section in ("revenue", "costs", "profit"):
                    for key, value in payload[section].items():
                        if key != "by_category":
                            rows.append([key.replace("_", " ").title(), str(value)])
                _table(["Metric", "Amount (INR)"], rows)
        elif report_key == "management":
            payload = analytics.dashboard(db, user=user, role=role, filters=filters)
            _table(["KPI", "Value"], [[key.replace("_", " ").title(), str(value)]
                                      for key, value in payload["cards"].items()])
        else:
            payload = analytics.manpower_forecast(db, scenario=filters.scenario, months=12)
            _table(
                ["Department", "Available", "Required", "Shortage"],
                [[row["department_label"], str(row["available"]), str(row["required"]),
                  str(row["shortage"])] for row in payload["departments"]],
            )

    elif report_key == "comparison":
        if not project_id:
            raise ValueError("Project is required for the projected versus actual report")
        detail = analytics.project_detail(db, user=user, role=role, project_id=project_id)
        _table(
            ["Parameter", "Original", "Latest", "Actual", "Variance"],
            [[row["parameter"], str(_show(row["original"])), str(_show(row["latest"])),
              str(_show(row["actual"])), str(_show(row["variance"]))]
             for row in detail["comparison"]],
        )
    else:
        raise ValueError("Unknown report")

    buffer = BytesIO()
    document = SimpleDocTemplate(
        buffer, pagesize=landscape(A4),
        leftMargin=12 * mm, rightMargin=12 * mm, topMargin=12 * mm, bottomMargin=12 * mm,
    )
    document.build(story)
    filename = f"{report_key}_projection_report_{date.today().isoformat()}.pdf"
    return buffer.getvalue(), filename
