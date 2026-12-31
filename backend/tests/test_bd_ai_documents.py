"""BD AI document upload, validation and content extraction tests."""

from __future__ import annotations

import io
import os
import sys
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

os.environ.setdefault(
    "TOTP_ENCRYPTION_KEY",
    "bd-ai-documents-totp-secret-32-char",
)

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import select  # noqa: E402

from app.core.database import SessionLocal  # noqa: E402
from auth_helpers import issue_test_session  # noqa: E402
from app.main import app  # noqa: E402
from app.models.entities import User  # noqa: E402
from app.modules.bd_ai import workspace_router  # noqa: E402
from app.modules.bd_ai.extraction import (  # noqa: E402
    DocumentValidationError,
    extract_document,
    validate_document_bytes,
)
from app.modules.bd_ai.workspace_models import (  # noqa: E402
    BDAIDocument,
    BDAIWorkspace,
)


pytestmark = pytest.mark.usefixtures("isolated_application_database")


# --------------------------------------------------
# Fixtures and helpers
# --------------------------------------------------

def _make_user(db, email: str, role: str) -> User:
    row = User(
        email=email,
        full_name=email.split("@", 1)[0],
        password_hash="test-only",
        role=role,
        branch="Head Office",
        email_verified=True,
        account_status="active",
        is_active=True,
    )
    db.add(row)
    db.flush()
    return row


def _auth(user: User) -> dict[str, str]:
    with SessionLocal() as db:
        token = issue_test_session(db, user)
        db.commit()
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture()
def bd_users():
    with SessionLocal() as db:
        employee = _make_user(
            db, "bd.docs.employee@nakshatech.com", "bd_employee"
        )
        other = _make_user(
            db, "bd.docs.other@nakshatech.com", "bd_employee"
        )
        db.commit()
        yield SimpleNamespace(employee=employee, other=other)


@pytest.fixture()
def workspace(bd_users):
    with SessionLocal() as db:
        workspace = BDAIWorkspace(
            title="Document workspace",
            client_name="Acme Infra",
            project_reference="ACM-DOC-01",
            requirements_text=(
                "Client requires LOD2 building models from existing "
                "classified LiDAR data for the city area."
            ),
            owner_user_id=bd_users.employee.id,
            ai_consent=True,
            current_version=0,
        )
        db.add(workspace)
        db.commit()
        return workspace.id


@pytest.fixture()
def store_patch(monkeypatch):
    monkeypatch.setattr(
        workspace_router,
        "store_workspace_document",
        lambda workspace_id, *, filename, data, mime_type: (
            f"bd-ai-workspaces/{workspace_id}/test-{abs(hash(filename))}"
        ),
    )
    monkeypatch.setattr(
        workspace_router,
        "delete_workspace_document_object",
        lambda storage_key: None,
    )


# --------------------------------------------------
# 7-10. Extraction unit tests
# --------------------------------------------------

def _pdf_with_text() -> bytes:
    from reportlab.pdfgen import canvas

    buffer = io.BytesIO()
    drawing = canvas.Canvas(buffer)
    drawing.drawString(72, 720, "Tender for LOD2 building extraction")
    drawing.drawString(72, 700, "Project location: Pune, Maharashtra")
    drawing.drawString(72, 680, "Deliverable: LOD2 CityGML models")
    drawing.showPage()
    drawing.save()
    return buffer.getvalue()


def _scanned_pdf() -> bytes:
    from reportlab.pdfgen import canvas

    buffer = io.BytesIO()
    drawing = canvas.Canvas(buffer)
    drawing.rect(50, 50, 500, 700, stroke=1, fill=0)
    drawing.showPage()
    drawing.save()
    return buffer.getvalue()


def _docx_bytes() -> bytes:
    document_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document '
        'xmlns:w="http://schemas.openxmlformats.org/'
        'wordprocessingml/2006/main">'
        "<w:body>"
        '<w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr>'
        "<w:r><w:t>Project Scope</w:t></w:r></w:p>"
        "<w:p><w:r><w:t>Client requires LOD2 models with 20 cm "
        "accuracy.</w:t></w:r></w:p>"
        "<w:tbl>"
        "<w:tr><w:tc><w:p><w:r><w:t>Deliverable</w:t></w:r></w:p>"
        "</w:tc><w:tc><w:p><w:r><w:t>LOD2 Model</w:t></w:r></w:p>"
        "</w:tc></w:tr>"
        "<w:tr><w:tc><w:p><w:r><w:t>Format</w:t></w:r></w:p></w:tc>"
        "<w:tc><w:p><w:r><w:t>CityGML</w:t></w:r></w:p></w:tc>"
        "</w:tr>"
        "</w:tbl>"
        "</w:body></w:document>"
    )

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("word/document.xml", document_xml)
    return buffer.getvalue()


def _xlsx_bytes() -> bytes:
    from openpyxl import Workbook

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "BOQ"
    sheet.append(["Item", "Description", "Quantity", "Unit"])
    sheet.append(
        ["1", "Bill of Quantities - earthwork", 1200, "cum"]
    )
    sheet.append(["2", "Tower foundation", 45, "nos"])

    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def test_pdf_extraction_includes_page_references():
    result = extract_document("tender.pdf", _pdf_with_text())

    assert result.status == "processed"
    assert "[Page 1]" in result.text
    assert "LOD2 building extraction" in result.text
    assert result.structure["pages"] == 1
    assert result.structure["pages_with_text"] == 1
    assert result.warnings == []


def test_scanned_pdf_is_reported_for_ocr_and_not_ignored():
    result = extract_document("scan.pdf", _scanned_pdf())

    assert result.status == "needs_ocr"
    assert result.error is not None
    assert "OCR" in result.error
    assert result.structure["ocr_required_pages"] == [1]
    assert result.structure["pages_with_text"] == 0


def test_corrupt_pdf_reports_failure_not_silence():
    result = extract_document("broken.pdf", b"%PDF-1.4 garbage")

    assert result.status == "failed"
    assert result.error


def test_docx_extraction_covers_paragraphs_headings_and_tables():
    result = extract_document("scope.docx", _docx_bytes())

    assert result.status == "processed"
    assert "Project Scope" in result.structure["headings"]
    assert result.structure["paragraphs"] >= 2
    assert result.structure["table_count"] == 1
    assert result.structure["tables"][0]["header"] == [
        "Deliverable",
        "LOD2 Model",
    ]
    assert "20 cm accuracy" in result.text
    assert "CityGML" in result.text


def test_xlsx_extraction_identifies_boq_references():
    result = extract_document("boq.xlsx", _xlsx_bytes())

    assert result.status == "processed"
    assert result.structure["sheets"][0]["name"] == "BOQ"
    assert result.structure["sheets"][0]["rows"] == 3
    assert result.structure["sheets"][0]["columns"] == [
        "Item",
        "Description",
        "Quantity",
        "Unit",
    ]

    boq = result.structure["boq_references"]
    assert boq, "BOQ cells must be identified"
    assert all(hit["sheet"] == "BOQ" for hit in boq)
    assert any(
        hit["value"].lower().startswith("bill of quantities")
        for hit in boq
    )
    assert "[BOQ references detected]" in result.text


def test_csv_extraction_returns_structured_rows():
    data = "Name,Quantity,Unit\nTower,45,nos\nSlab,120,sqm\n".encode(
        "utf-8"
    )
    result = extract_document("schedule.csv", data)

    assert result.status == "processed"
    assert result.structure["columns"] == [
        "Name",
        "Quantity",
        "Unit",
    ]
    assert result.structure["rows"] == 3
    assert "R2: Tower | 45 | nos" in result.text


def test_txt_extraction_handles_encodings():
    utf8 = extract_document(
        "notes.txt", "Client requires LOD2 models.".encode("utf-8")
    )
    assert utf8.status == "processed"
    assert utf8.structure["encoding"] == "utf-8"
    assert "LOD2 models" in utf8.text

    utf16 = extract_document(
        "notes.txt", "Client requires LOD2 models.".encode("utf-16")
    )
    assert utf16.status == "processed"
    assert utf16.structure["encoding"] == "utf-16"
    assert "LOD2 models" in utf16.text


# --------------------------------------------------
# 12. Invalid document rejection
# --------------------------------------------------

def test_invalid_documents_are_rejected():
    with pytest.raises(DocumentValidationError):
        validate_document_bytes("malware.exe", b"MZ\x90\x00")

    with pytest.raises(DocumentValidationError):
        validate_document_bytes("tender.pdf", b"not really a pdf")

    with pytest.raises(DocumentValidationError):
        validate_document_bytes("noextension", b"plain data")

    with pytest.raises(DocumentValidationError):
        validate_document_bytes("empty.pdf", b"")

    with pytest.raises(DocumentValidationError):
        validate_document_bytes("binary.txt", b"A\x00B\x00C\x00")


# --------------------------------------------------
# API tests: upload, status, access denial
# --------------------------------------------------

def _upload(client, workspace_id, filename, data, auth):
    return client.post(
        f"/api/bd-ai/workspaces/{workspace_id}/documents",
        files={"file": (filename, data, "application/octet-stream")},
        headers=auth,
    )


def test_document_upload_persists_extraction(
    monkeypatch, store_patch, bd_users, workspace
):
    auth = _auth(bd_users.employee)

    with TestClient(app) as client:
        response = _upload(
            client, workspace, "tender.pdf", _pdf_with_text(), auth
        )

        assert response.status_code == 201, response.text
        body = response.json()
        assert body["filename"] == "tender.pdf"
        assert body["status"] == "processed"
        assert body["extraction"]["status"] == "processed"
        assert body["extraction"]["char_count"] > 0
        assert body["extraction"]["structure"]["pages"] == 1

        detail = client.get(
            f"/api/bd-ai/workspaces/{workspace}/documents/{body['id']}",
            headers=auth,
        )
        assert detail.status_code == 200
        assert "LOD2 building extraction" in (
            detail.json()["extraction"]["text"]
        )

    with SessionLocal() as db:
        document = db.scalar(select(BDAIDocument))
        assert document is not None
        assert document.status == "processed"


def test_scanned_document_upload_shows_ocr_status(
    monkeypatch, store_patch, bd_users, workspace
):
    auth = _auth(bd_users.employee)

    with TestClient(app) as client:
        response = _upload(
            client, workspace, "scan.pdf", _scanned_pdf(), auth
        )

        assert response.status_code == 201, response.text
        body = response.json()
        assert body["status"] == "needs_ocr"
        assert "OCR" in body["error"]
        assert body["extraction"]["status"] == "needs_ocr"


def test_invalid_document_upload_is_rejected_and_not_stored(
    monkeypatch, store_patch, bd_users, workspace
):
    auth = _auth(bd_users.employee)

    with TestClient(app) as client:
        response = _upload(
            client, workspace, "malware.exe", b"MZ\x90\x00", auth
        )

        assert response.status_code == 422

        response = _upload(
            client, workspace, "fake.pdf", b"garbage", auth
        )
        assert response.status_code == 422

        listing = client.get(
            f"/api/bd-ai/workspaces/{workspace}",
            headers=auth,
        )
        assert listing.json()["documents"] == []

    with SessionLocal() as db:
        assert db.scalar(select(BDAIDocument)) is None


def test_unauthorised_document_access_is_denied(
    monkeypatch, store_patch, bd_users, workspace
):
    owner_auth = _auth(bd_users.employee)
    other_auth = _auth(bd_users.other)

    with TestClient(app) as client:
        uploaded = _upload(
            client, workspace, "tender.pdf", _pdf_with_text(), owner_auth
        )
        assert uploaded.status_code == 201
        document_id = uploaded.json()["id"]

        # Another BD employee cannot see the workspace or its documents.
        denied = client.get(
            f"/api/bd-ai/workspaces/{workspace}/documents/{document_id}",
            headers=other_auth,
        )
        assert denied.status_code == 404

        content = client.get(
            f"/api/bd-ai/workspaces/{workspace}/documents/"
            f"{document_id}/content",
            headers=other_auth,
        )
        assert content.status_code == 404

        deleted = client.delete(
            f"/api/bd-ai/workspaces/{workspace}/documents/{document_id}",
            headers=other_auth,
        )
        assert deleted.status_code == 404

    with SessionLocal() as db:
        assert db.scalar(select(BDAIDocument)) is not None


def test_owner_can_delete_document(
    monkeypatch, store_patch, bd_users, workspace
):
    auth = _auth(bd_users.employee)

    with TestClient(app) as client:
        uploaded = _upload(
            client, workspace, "tender.pdf", _pdf_with_text(), auth
        )
        document_id = uploaded.json()["id"]

        deleted = client.delete(
            f"/api/bd-ai/workspaces/{workspace}/documents/{document_id}",
            headers=auth,
        )
        assert deleted.status_code == 200

    with SessionLocal() as db:
        assert db.scalar(select(BDAIDocument)) is None
