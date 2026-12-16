"""Temporary restored copy -> one readable workbook. Secrets and binary files are left out."""
import datetime as dt, re, sys
import psycopg
from psycopg import sql
from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

SECRET = re.compile(r"passw|secret|token|otp|_hash$|credential|recovery_code|api_key|private_key|session_id|jti", re.I)
SKIP_TABLES = {"spatial_ref_sys"}
HEAD, FILL = Font(bold=True, color="FFFFFF"), PatternFill("solid", fgColor="082A52")


def clean(v):
    if v is None or isinstance(v, (bool, int, float)): return v
    if isinstance(v, dt.datetime): return v.astimezone(dt.timezone.utc).replace(tzinfo=None) if v.tzinfo else v
    if isinstance(v, (dt.date, dt.time)): return v
    if type(v).__name__ == "Decimal": return float(v)
    s = ILLEGAL_CHARACTERS_RE.sub("", str(v))[:32000]
    return "'" + s if s[:1] in "=+-@" else s


wb = Workbook(); index = wb.active; index.title = "INDEX"
index.append(["Table (click to open)", "Rows", "Left out for safety"])
used, hidden_all, total = {"index"}, 0, 0
with psycopg.connect(sys.argv[1]) as c:
    tables = [r[0] for r in c.execute("select table_name from information_schema.tables where table_schema='public' and table_type='BASE TABLE' order by 1")]
    empty = []
    for t in tables:
        if t in SKIP_TABLES: continue
        n = c.execute(sql.SQL("select count(*) from {}").format(sql.Identifier(t))).fetchone()[0]
        if not n: empty.append(t); continue
        cols = c.execute("select column_name, data_type from information_schema.columns where table_schema='public' and table_name=%s order by ordinal_position", (t,)).fetchall()
        show = [a for a, d in cols if d != "bytea" and not SECRET.search(a)]
        left = [a for a, _ in cols if a not in show]; hidden_all += len(left)
        name = t[:31]; i = 1
        while name.lower() in used: i += 1; name = f"{t[:28]}_{i}"
        used.add(name.lower())
        if not show: continue
        ws = wb.create_sheet(name); ws.append(show)
        rows = c.execute(sql.SQL("select {} from {} order by 1").format(sql.SQL(",").join(map(sql.Identifier, show)), sql.Identifier(t))).fetchall()
        for r in rows: ws.append([clean(v) for v in r])
        for k, h in enumerate(show, 1):
            ws.cell(1, k).font, ws.cell(1, k).fill = HEAD, FILL
            ws.column_dimensions[get_column_letter(k)].width = min(45, max([len(h)] + [len(str(r[k - 1] or "")) for r in rows[:50]]) + 2)
        ws.freeze_panes = "A2"; ws.auto_filter.ref = ws.dimensions
        assert ws.max_row == n + 1, (t, ws.max_row, n)
        index.append([t, n, ", ".join(left)]); cell = index.cell(index.max_row, 1)
        cell.hyperlink = f"#'{name}'!A1"; cell.font = Font(color="0563C1", underline="single"); total += n
for k, w in enumerate((48, 10, 60), 1):
    index.cell(1, k).font, index.cell(1, k).fill = HEAD, FILL; index.column_dimensions[get_column_letter(k)].width = w
index.freeze_panes = "A2"
index.append([]); index.append([f"Tables with no rows ({len(empty)}): " + ", ".join(empty)])
wb.save(sys.argv[2]); print("sheets", len(wb.sheetnames) - 1, "rows", total, "columns left out", hidden_all, "empty tables", len(empty))
