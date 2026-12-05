"""Private employee-profile exports using the same report payload as the dashboard."""
from datetime import datetime
from io import BytesIO
from xml.sax.saxutils import escape

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.platypus import LongTable, PageBreak, Paragraph, SimpleDocTemplate, Spacer, TableStyle

from .attendance_profile import IST


def title(value):
    return value.replace("_", " ").title() if value else "—"


def stamp(value):
    return datetime.fromisoformat(value).astimezone(IST).strftime("%d %b %Y %H:%M:%S") if value else "—"


def duration(seconds):
    if seconds is None:
        return "—"
    hours, minutes = divmod(int(seconds // 60), 60)
    return f"{hours} h {minutes:02} min"


def report_tables(report):
    employee, period, summary = (report[key] for key in ("employee", "period", "summary"))
    metrics = [
        ("Employee", employee["name"]), ("Employee ID", employee["employee_id"] or employee["user_id"]),
        ("Department", employee["department"] or "Unassigned Department"), ("Employment category", title(employee["category"])),
        ("Verified joining date", employee["verified_joining_date"]), ("Current status", title(employee["current_status"])),
        ("From (IST)", period["from"]), ("To (IST)", period["to"]), ("Generated (IST)", period["as_of"]),
        ("Scheduled working days", summary["scheduled"]), ("Days with recorded attendance", summary["recorded"]),
        ("Completed attendance days", summary["completed"]), ("Approved chargeable leave days", summary["approved_leave"]),
        ("Approved half-day leaves", summary["half_days"]), ("Paid leave consumed", summary["paid_consumed"]),
        ("Unpaid leave consumed", summary["unpaid_consumed"]), ("Missing punch days", summary["missing"]),
        ("Total recorded working hours", duration(summary["total_seconds"])),
        ("Average daily recorded hours", duration(summary["average_seconds"])),
    ]
    metrics += [(f"Approved {title(kind)} leave days", amount) for kind, amount in report["leave_distribution"].items()]
    metrics += [(f"{title(kind)} applications", count) for kind, count in report["leave_counts"].items()]
    attendance = []
    for day in report["attendance"]:
        indicators = [*day["holidays"], *(f'{title(item["type"])} ({title(item["duration"])}'
                      + (f', {title(item["session"])})' if item["session"] else ")") for item in day["approved_leave"])]
        if day["missing_punch"]:
            indicators.append("Missing punch")
        if day["corrected"]:
            indicators.append("Corrected")
        attendance.append((day["date"], day["weekday"], stamp(day["check_in"]), stamp(day["check_out"]),
                           duration(day["duration_seconds"]), title(day["status"]), ", ".join(indicators),
                           day["explanation"], title(day["explanation_status"]), day["hr_note"]))
    leave = [
        (stamp(row["applied_at"]), title(row["leave_type"]), row["from_date"], row["to_date"], title(row["duration"]),
         title(row["half_day_session"]), row["chargeable_days"], row["reason"], title(row["status"]),
         title(row["cancellation_status"]), row["decision_note"])
        for row in report["leave_history"]
    ]
    balances = []
    for balance in report["balances"]:
        pool = next((item for item in balance["balances"] if item["leave_type"] == "paid"), {})
        metrics.append((f'Remaining paid leave · {balance["year"]}', pool.get("remaining_provisional")))
        balances.append((balance["year"], balance.get("policy_effective_year"), title(employee["category"]),
                         title(balance["employment_stage"]), balance.get("period_start"), balance.get("period_end"),
                         pool.get("entitled"), pool.get("approved_chargeable_days"), pool.get("pending_chargeable_days"),
                         pool.get("remaining_provisional"), balance["unpaid_in_report_period"], balance["notice"]))
    audit = [(row["date"], row["revision"], stamp(row["original_in"]), stamp(row["original_out"]),
              stamp(row["previous_in"]), stamp(row["previous_out"]), stamp(row["corrected_in"]),
              stamp(row["corrected_out"]), row["reason"], row["corrected_by"], stamp(row["corrected_at"]))
             for row in report["audit"]]
    return [
        ("Employee Summary", ("Metric", "Value"), metrics),
        ("Daily Attendance", ("Date", "Weekday", "Check-in IST", "Check-out IST", "Recorded hours", "Status",
                              "Indicators", "Explanation", "HR decision", "HR note"), attendance),
        ("Leave History", ("Applied IST", "Type", "From", "To", "Duration", "Half-day session",
                           "Period chargeable days", "Reason", "Approval", "Cancellation", "HR note"), leave),
        ("Leave Balance", ("Balance year", "Policy year", "Category", "Service stage", "Allowance from", "Allowance to",
                           "Paid entitlement", "Paid approved", "Paid pending days", "Available paid",
                           "Period unpaid", "Policy notice"), balances),
        ("Attendance Correction Audit", ("Attendance date", "Revision", "Original in IST", "Original out IST",
                                        "Previous in IST", "Previous out IST", "Corrected in IST", "Corrected out IST",
                                        "Reason", "Corrected by", "Corrected at IST"), audit),
    ]


def build_excel(report):
    workbook = Workbook()
    workbook.remove(workbook.active)
    for name, headers, rows in report_tables(report):
        sheet = workbook.create_sheet(name)
        sheet.append(headers)
        sheet.freeze_panes = "A2"
        for row in rows:
            sheet.append(["—" if value is None else value for value in row])
            # Literal strings prevent employee-entered values becoming spreadsheet formulas.
            for cell in sheet[sheet.max_row]:
                if isinstance(cell.value, str):
                    cell.data_type = "s"
                cell.alignment = Alignment(vertical="top", wrap_text=True)
        sheet.auto_filter.ref = sheet.dimensions
        for cell in sheet[1]:
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = PatternFill("solid", fgColor="0B3155")
        for index, header in enumerate(headers, 1):
            sheet.column_dimensions[get_column_letter(index)].width = min(44, max(
                16, len(header) + 2, *(len(str(row[index - 1])) + 2 for row in rows),
            ))
    output = BytesIO()
    workbook.save(output)
    return output.getvalue()


def build_pdf(report):
    output = BytesIO()
    document = SimpleDocTemplate(output, pagesize=landscape(A4), leftMargin=24, rightMargin=24,
                                 topMargin=44, bottomMargin=32, title="NakshaTech Employee Attendance and Leave")
    styles = getSampleStyleSheet()
    cell_style = ParagraphStyle("Report cell", fontName="Helvetica", fontSize=7.5, leading=9.5, alignment=TA_LEFT)
    head_style = ParagraphStyle("Report heading", parent=cell_style, fontName="Helvetica-Bold", textColor=colors.white)
    story = []

    def paragraph(value, style):
        text = escape(str(value if value is not None else "—")).replace("\n", "<br/>")
        return Paragraph(text, style)

    for index, (name, headers, rows) in enumerate(report_tables(report)):
        if index:
            story.append(PageBreak())
        story.extend([Paragraph(name, styles["Heading2"]), Spacer(1, 5)])
        if not rows:
            story.append(Paragraph("No records in this reporting period.", styles["Normal"]))
            continue
        data = [[paragraph(header, head_style) for header in headers]]
        data.extend([[paragraph(value, cell_style) for value in row] for row in rows])
        weights = [2.2 if header in {"Reason", "Explanation", "HR note", "Policy notice", "Indicators", "Value"} else 1
                   for header in headers]
        widths = [document.width * weight / sum(weights) for weight in weights]
        table = LongTable(data, colWidths=widths, repeatRows=1, splitInRow=1)
        table.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#0B3155")),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F1F8FC")]),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("LINEBELOW", (0, 0), (-1, -1), 0.25, colors.HexColor("#CADCE8")),
        ]))
        story.append(table)

    def page(canvas, doc):
        width, height = doc.pagesize
        canvas.setFillColor(colors.HexColor("#0B3155"))
        canvas.rect(0, height - 33, width, 33, fill=1, stroke=0)
        canvas.setFillColor(colors.white)
        canvas.setFont("Helvetica-Bold", 11)
        canvas.drawString(24, height - 21, "NAKSHATECH  |  EMPLOYEE ATTENDANCE & LEAVE")
        canvas.setFillColor(colors.HexColor("#0B3155"))
        canvas.setFont("Helvetica", 8)
        canvas.drawString(24, 17, f'Generated {report["period"]["as_of"]} IST')
        canvas.drawRightString(width - 24, 17, f"Page {doc.page}")

    document.build(story, onFirstPage=page, onLaterPages=page)
    return output.getvalue()
