
"""Document validation and content extraction for BD AI workspaces.

Supported formats: PDF (pypdf), DOCX (stdlib OOXML parsing), XLSX (openpyxl),
CSV and TXT. Scanned PDFs without extractable text are reported as
``needs_ocr`` instead of being silently ignored; OCR is only attempted when a
provider is available on the server.
"""

from __future__ import annotations

import csv
import io
import re
import zipfile
from dataclasses import dataclass, field
from xml.etree import ElementTree

from app.core.config import settings  # noqa: F401  (keeps module import order stable)


MAX_DOCUMENT_BYTES = 15 * 1024 * 1024
MAX_EXTRACTED_CHARS = 400_000
MAX_SHEET_ROWS = 5000
MAX_SHEET_COLS = 60
MAX_DOCX_UNCOMPRESSED_BYTES = 200 * 1024 * 1024
MAX_TABLE_PREVIEW_CELLS = 400

ALLOWED_EXTENSIONS = (".pdf", ".docx", ".xlsx", ".csv", ".txt")

EXTENSION_MIME_TYPES = {
    ".pdf": "application/pdf",
    ".docx": (
        "application/vnd.openxmlformats-officedocument"
        ".wordprocessingml.document"
    ),
    ".xlsx": (
        "application/vnd.openxmlformats-officedocument"
        ".spreadsheetml.sheet"
    ),
    ".csv": "text/csv",
    ".txt": "text/plain",
}

BOQ_PATTERN = re.compile(
    r"\b(?:boq|b\.o\.q|bill\s+of\s+quantit(?:y|ies)?"
    r"|quantit(?:y|ies)\s+schedule"
    r"|schedule\s+of\s+quantit(?:y|ies)?)\b",
    re.IGNORECASE,
)

_WORD_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


class DocumentValidationError(ValueError):
    """Raised when an upload fails type/size/access validation."""

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


@dataclass
class ExtractionResult:
    status: str  # processed | needs_ocr | failed
    text: str = ""
    structure: dict = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    error: str | None = None
    mime_type: str = ""


def extension_for(filename: str) -> str:
    name = (filename or "").strip()
    if not name or "." not in name:
        raise DocumentValidationError(
            "Upload failed: the file name must include an extension "
            "(.pdf, .docx, .xlsx, .csv or .txt)."
        )

    extension = "." + name.rsplit(".", 1)[-1].lower()

    if extension not in ALLOWED_EXTENSIONS:
        raise DocumentValidationError(
            "Upload failed: only PDF, DOCX, XLSX, CSV and TXT files "
            "are supported."
        )

    return extension


def validate_document_bytes(filename: str, data: bytes) -> str:
    """Validate type, size and basic content signature. Returns extension."""

    extension = extension_for(filename)

    if not data:
        raise DocumentValidationError("Upload failed: the file is empty.")

    if len(data) > MAX_DOCUMENT_BYTES:
        raise DocumentValidationError(
            "Upload failed: files must be "
            f"{MAX_DOCUMENT_BYTES // (1024 * 1024)} MB or smaller."
        )

    if extension == ".pdf" and not data.startswith(b"%PDF-"):
        raise DocumentValidationError(
            "Upload failed: the file content is not a valid PDF."
        )

    if extension in (".docx", ".xlsx") and not data.startswith(b"PK"):
        raise DocumentValidationError(
            "Upload failed: the file content is not a valid "
            f"{extension[1:].upper()} document."
        )

    if extension in (".csv", ".txt"):
        bom = data[:2]
        if bom not in (b"\xff\xfe", b"\xfe\xff") and b"\x00" in data[:4096]:
            raise DocumentValidationError(
                "Upload failed: the file does not appear to be "
                "plain text."
            )

    return extension


def _truncate(result: ExtractionResult) -> ExtractionResult:
    if len(result.text) > MAX_EXTRACTED_CHARS:
        result.text = result.text[:MAX_EXTRACTED_CHARS]
        result.warnings.append(
            "Extracted text was truncated at "
            f"{MAX_EXTRACTED_CHARS} characters."
        )
    return result


def _decode_text(data: bytes) -> tuple[str, str]:
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return data.decode("utf-16", errors="replace"), "utf-16"

    try:
        return data.decode("utf-8-sig"), "utf-8"
    except UnicodeDecodeError:
        pass

    if b"\x00" in data[:4096]:
        try:
            return data.decode("utf-16"), "utf-16"
        except UnicodeDecodeError:
            pass

    return data.decode("cp1252", errors="replace"), "cp1252"


def extract_txt(data: bytes) -> ExtractionResult:
    text, encoding = _decode_text(data)
    return _truncate(
        ExtractionResult(
            status="processed",
            text=text,
            structure={"encoding": encoding, "characters": len(text)},
            mime_type=EXTENSION_MIME_TYPES[".txt"],
        )
    )


def extract_csv(data: bytes) -> ExtractionResult:
    text, encoding = _decode_text(data)
    reader = csv.reader(io.StringIO(text))

    rows: list[list[str]] = []
    truncated = False

    for row in reader:
        if len(rows) >= MAX_SHEET_ROWS:
            truncated = True
            break
        rows.append([cell[:1000] for cell in row[:MAX_SHEET_COLS]])

    if not rows:
        return ExtractionResult(
            status="processed",
            text="",
            structure={
                "encoding": encoding,
                "rows": 0,
                "columns": [],
            },
            warnings=["The CSV file contains no rows."],
            mime_type=EXTENSION_MIME_TYPES[".csv"],
        )

    header = rows[0]
    lines = ["[CSV columns] " + " | ".join(header)]

    for index, row in enumerate(rows[1:], start=2):
        lines.append(f"R{index}: " + " | ".join(row))

    warnings = []
    if truncated:
        warnings.append(
            f"Only the first {MAX_SHEET_ROWS} rows were extracted."
        )

    return _truncate(
        ExtractionResult(
            status="processed",
            text="\n".join(lines),
            structure={
                "encoding": encoding,
                "rows": len(rows),
                "columns": header,
                "truncated": truncated,
            },
            warnings=warnings,
            mime_type=EXTENSION_MIME_TYPES[".csv"],
        )
    )


def extract_docx(data: bytes) -> ExtractionResult:
    warnings: list[str] = []

    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            names = archive.namelist()

            if "word/document.xml" not in names:
                raise ValueError("word/document.xml is missing")

            total_size = sum(
                entry.file_size for entry in archive.infolist()
            )
            if total_size > MAX_DOCX_UNCOMPRESSED_BYTES:
                raise ValueError("document is too large to unpack")

            xml_bytes = archive.read("word/document.xml")
    except (zipfile.BadZipFile, RuntimeError, ValueError, OSError) as exc:
        return ExtractionResult(
            status="failed",
            error=f"The DOCX file could not be read: {exc}",
            mime_type=EXTENSION_MIME_TYPES[".docx"],
        )

    try:
        root = ElementTree.fromstring(xml_bytes)
    except ElementTree.ParseError as exc:
        return ExtractionResult(
            status="failed",
            error=f"The DOCX file contains invalid XML: {exc}",
            mime_type=EXTENSION_MIME_TYPES[".docx"],
        )

    body = root.find(f"{_WORD_NS}body")
    lines: list[str] = []
    headings: list[str] = []
    tables: list[dict] = []
    paragraph_count = 0

    def paragraph_text(paragraph) -> str:
        return "".join(
            node.text or "" for node in paragraph.iter(f"{_WORD_NS}t")
        ).strip()

    if body is not None:
        for child in body:
            if child.tag == f"{_WORD_NS}p":
                text = paragraph_text(child)
                if not text:
                    continue

                paragraph_count += 1
                style = ""
                props = child.find(f"{_WORD_NS}pPr")
                if props is not None:
                    style_node = props.find(f"{_WORD_NS}pStyle")
                    if style_node is not None:
                        style = (
                            style_node.get(f"{_WORD_NS}val") or ""
                        ).lower()

                if style.startswith("heading") or style == "title":
                    headings.append(text)
                    lines.append(f"## {text}")
                else:
                    lines.append(text)

            elif child.tag == f"{_WORD_NS}tbl":
                rows: list[list[str]] = []
                for row in child.findall(f"{_WORD_NS}tr"):
                    cells = []
                    for cell in row.findall(f"{_WORD_NS}tc"):
                        cells.append(
                            " ".join(
                                paragraph_text(paragraph)
                                for paragraph in cell.findall(
                                    f"{_WORD_NS}p"
                                )
                            ).strip()
                        )
                    rows.append(cells)

                if not rows:
                    continue

                columns = max(len(row) for row in rows)
                tables.append(
                    {
                        "rows": len(rows),
                        "columns": columns,
                        "header": rows[0][:20],
                    }
                )

                lines.append(
                    f"[Table] " + " | ".join(rows[0][:20])
                )
                for row in rows[1:]:
                    lines.append(" | ".join(row[:20]))

    if not lines:
        warnings.append(
            "The DOCX file contains no extractable paragraphs or tables."
        )

    return _truncate(
        ExtractionResult(
            status="processed",
            text="\n".join(lines),
            structure={
                "paragraphs": paragraph_count,
                "headings": headings[:50],
                "table_count": len(tables),
                "tables": tables[:50],
            },
            warnings=warnings,
            mime_type=EXTENSION_MIME_TYPES[".docx"],
        )
    )


def extract_xlsx(data: bytes) -> ExtractionResult:
    try:
        from openpyxl import load_workbook
        from openpyxl.utils import get_column_letter
    except ImportError as exc:  # pragma: no cover - dependency is pinned
        return ExtractionResult(
            status="failed",
            error="XLSX extraction is unavailable on this server.",
            mime_type=EXTENSION_MIME_TYPES[".xlsx"],
        )

    try:
        workbook = load_workbook(
            io.BytesIO(data),
            read_only=True,
            data_only=True,
        )
    except Exception as exc:
        return ExtractionResult(
            status="failed",
            error=f"The XLSX file could not be read: {exc}",
            mime_type=EXTENSION_MIME_TYPES[".xlsx"],
        )

    warnings: list[str] = []
    sheets: list[dict] = []
    boq_hits: list[dict] = []
    lines: list[str] = []
    truncated = False

    try:
        for worksheet in workbook.worksheets:
            sheet_rows = 0
            sheet_columns: list[str] = []

            lines.append(f"[Sheet: {worksheet.title}]")

            for row_index, row in enumerate(
                worksheet.iter_rows(values_only=True), start=1
            ):
                if sheet_rows >= MAX_SHEET_ROWS:
                    truncated = True
                    warnings.append(
                        f"Sheet '{worksheet.title}' was truncated at "
                        f"{MAX_SHEET_ROWS} rows."
                    )
                    break

                values = []
                for column_index, value in enumerate(
                    row[:MAX_SHEET_COLS], start=1
                ):
                    if value is None:
                        values.append("")
                        continue

                    text = str(value).strip()
                    values.append(text)

                    if BOQ_PATTERN.search(text):
                        boq_hits.append(
                            {
                                "sheet": worksheet.title,
                                "cell": (
                                    f"{get_column_letter(column_index)}"
                                    f"{row_index}"
                                ),
                                "value": text[:200],
                            }
                        )

                if row_index == 1:
                    sheet_columns = [
                        value for value in values if value
                    ][:MAX_SHEET_COLS]

                if any(values):
                    sheet_rows += 1
                    lines.append(
                        f"R{row_index}: " + " | ".join(values)
                    )

            sheets.append(
                {
                    "name": worksheet.title,
                    "rows": sheet_rows,
                    "columns": sheet_columns,
                }
            )
    finally:
        workbook.close()

    if boq_hits:
        lines.append("[BOQ references detected]")
        for hit in boq_hits[:50]:
            lines.append(
                f"{hit['sheet']}!{hit['cell']}: {hit['value']}"
            )

    if not any(sheet["rows"] for sheet in sheets):
        warnings.append("The XLSX file contains no populated cells.")

    return _truncate(
        ExtractionResult(
            status="processed",
            text="\n".join(lines),
            structure={
                "sheets": sheets,
                "boq_references": boq_hits[:100],
                "truncated": truncated,
            },
            warnings=warnings,
            mime_type=EXTENSION_MIME_TYPES[".xlsx"],
        )
    )


def extract_pdf(data: bytes) -> ExtractionResult:
    try:
        from pypdf import PdfReader
    except ImportError as exc:  # pragma: no cover - dependency is pinned
        return ExtractionResult(
            status="failed",
            error="PDF extraction is unavailable on this server.",
            mime_type=EXTENSION_MIME_TYPES[".pdf"],
        )

    try:
        reader = PdfReader(io.BytesIO(data))
        pages = list(reader.pages)
    except Exception as exc:
        return ExtractionResult(
            status="failed",
            error=f"The PDF file could not be read: {exc}",
            mime_type=EXTENSION_MIME_TYPES[".pdf"],
        )

    if not pages:
        return ExtractionResult(
            status="failed",
            error="The PDF file contains no pages.",
            mime_type=EXTENSION_MIME_TYPES[".pdf"],
        )

    chunks: list[str] = []
    pages_with_text = 0
    ocr_required_pages: list[int] = []

    for index, page in enumerate(pages, start=1):
        try:
            page_text = (page.extract_text() or "").strip()
        except Exception as exc:
            ocr_required_pages.append(index)
            chunks.append(f"[Page {index}]\n[Unreadable page: {exc}]")
            continue

        if len(page_text) < 10:
            ocr_required_pages.append(index)
            chunks.append(f"[Page {index}]\n[No extractable text]")
            continue

        pages_with_text += 1
        chunks.append(f"[Page {index}]\n{page_text}")

    warnings: list[str] = []
    structure = {
        "pages": len(pages),
        "pages_with_text": pages_with_text,
        "ocr_required_pages": ocr_required_pages,
    }

    if pages_with_text == 0:
        return ExtractionResult(
            status="needs_ocr",
            text="",
            structure=structure,
            warnings=[
                "The PDF contains no extractable text and appears to "
                "be a scanned document."
            ],
            error=(
                "Scanned PDF detected: OCR is not configured on this "
                "server, so the document contents could not be read. "
                "Provide a text-based copy of this document."
            ),
            mime_type=EXTENSION_MIME_TYPES[".pdf"],
        )

    if ocr_required_pages:
        warnings.append(
            "Some pages have no extractable text (possible scanned "
            f"pages): {', '.join(str(p) for p in ocr_required_pages[:20])}."
        )

    return _truncate(
        ExtractionResult(
            status="processed",
            text="\n".join(chunks),
            structure=structure,
            warnings=warnings,
            mime_type=EXTENSION_MIME_TYPES[".pdf"],
        )
    )


def extract_document(filename: str, data: bytes) -> ExtractionResult:
    """Validate and extract a document. Never raises for unreadable content."""

    try:
        extension = validate_document_bytes(filename, data)
    except DocumentValidationError as exc:
        return ExtractionResult(
            status="failed",
            error=exc.message,
        )

    try:
        if extension == ".pdf":
            result = extract_pdf(data)
        elif extension == ".docx":
            result = extract_docx(data)
        elif extension == ".xlsx":
            result = extract_xlsx(data)
        elif extension == ".csv":
            result = extract_csv(data)
        else:
            result = extract_txt(data)
    except Exception as exc:  # pragma: no cover - defensive
        return ExtractionResult(
            status="failed",
            error=f"The document could not be processed: {exc}",
            mime_type=EXTENSION_MIME_TYPES.get(extension, ""),
        )

    if not result.mime_type:
        result.mime_type = EXTENSION_MIME_TYPES.get(extension, "")

    return result
