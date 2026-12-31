"""Loopback-only browser fixture server; always uses a fresh temporary database.

This is a test entry point, never imported by the application. No configured
database, accounts, or credentials are used. Closing the process removes fixtures.
"""
from datetime import date, timedelta
from io import BytesIO
import os
from pathlib import Path
import sys
import tempfile
import uuid

from urllib3 import HTTPResponse

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
temporary = tempfile.TemporaryDirectory(prefix="naksha_browser_")
os.environ.update({
    "DATABASE_URL": f"sqlite+pysqlite:///{Path(temporary.name) / 'browser.db'}",
    "JWT_SECRET": uuid.uuid4().hex + uuid.uuid4().hex,
    "TOTP_ENCRYPTION_KEY": uuid.uuid4().hex + uuid.uuid4().hex,
    "ENVIRONMENT": "development", "APP_ENV": "development",
    "SEED_DEFAULT_USERS": "false", "EMAIL_DELIVERY_MODE": "console",
    "ENABLE_BACKGROUND_WATCHER": "false", "LOCAL_BACKUP_AGENT_ENABLED": "false",
    "SEED_OPERATIONS_TEST_USERS_ENABLED": "false", "ENABLE_TEST_EMPLOYEE_SEED": "false",
    "NAKSHA_COPILOT_ENABLED": "false", "LOCAL_TEST_AUTH_BYPASS": "false",
    "CORS_ORIGINS": "http://127.0.0.1:34110", "API_PREFIX": "/api",
    "TRUSTED_HOSTS": "127.0.0.1,localhost", "ROOT_PATH": "",
})

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from auth_helpers import issue_test_session  # noqa: E402
from app.batch4_main import app  # noqa: E402
from app.core.management_access import FIRST_LOGIN_ACCOUNTS_BY_ROLE  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.models.entities import Asset, User  # noqa: E402
from app.modules.employee_portal.service import ensure_default_branch  # noqa: E402
from app.modules.finance import attachments as finance_attachments  # noqa: E402
from app.modules.finance.models import FinanceProject  # noqa: E402
from app.modules.operations import production_items  # noqa: E402
from test_production_master_excel_allocation_v8_3 import (  # noqa: E402
    MASTER_HEADERS, assign_all, import_master, items_of, packages_of, setup_project, xlsx_bytes,
)

Base.metadata.create_all(engine)


class MemoryStorage:
    """Stands in for MinIO so expense bills can be uploaded and read back."""

    files: dict[str, bytes] = {}

    def bucket_exists(self, _bucket):
        return True

    def put_object(self, _bucket, key, stream, _size, content_type):  # noqa: ARG002
        self.files[key] = stream.read()

    def get_object(self, _bucket, key):
        return HTTPResponse(body=BytesIO(self.files[key]), preload_content=False)

    def remove_object(self, _bucket, key):
        self.files.pop(key, None)


finance_attachments._client = MemoryStorage


@app.post("/__test__/fixture")
def create_browser_fixture(draft: bool = False):
    with SessionLocal() as db:
        ctx = setup_project(db, f"BROWSER{uuid.uuid4().hex[:10]}")
        import_master(db, ctx, xlsx_bytes(MASTER_HEADERS, [["LOT", "CODE", "AREA", "F1", 3000, "m", ""]]))
        package = packages_of(db, ctx)[0]
        item = items_of(db, ctx)[0]
        assign_all(db, ctx, package, [item.id])
        draft_id = None
        if draft:
            draft_item = production_items.add_items(db, actor=ctx["team"]["tl"], role="employee",
                                                    work_package_id=package.id, entries=[{"item_number": "DRAFT"}])[0]
            draft_id = draft_item.id
        actors = {key: {"id": user.id, "token": issue_test_session(db, user)}
                  for key, user in ctx["team"].items()}
        result = {"projectId": ctx["project"].id, "packageId": package.id,
                  "itemId": item.id, "draftId": draft_id, "actors": actors}
        db.commit()
        return result


@app.post("/__test__/ticket-fixture")
def create_ticket_fixture():
    """Accounts that sign in through the real login form, plus one asset for IT tickets."""
    password = uuid.uuid4().hex + "Aa1!"
    suffix = uuid.uuid4().hex[:8]
    with SessionLocal() as db:
        ensure_default_branch(db)
        emails = {}
        for role in ("admin", "it", "software_team", "employee", "finance", "management"):
            # IT, Finance and Software Team may only sign in with their authorized addresses, so those rows are reused.
            authorized = FIRST_LOGIN_ACCOUNTS_BY_ROLE.get(role)
            email = "admin@nakshatech.com" if role == "admin" else (authorized[0].email if authorized else f"ticket.{role}.{suffix}@nakshatech.com")
            user = db.query(User).filter(User.email == email).one_or_none()
            if user is None:
                user = User(email=email, full_name=f"Ticket {role}", role=role, branch="Head Office", email_verified=True)
                db.add(user)
            user.password_hash = hash_password(password)
            # Startup seeds the authorized accounts as "first login pending"; these tests need activated ones.
            user.must_change_password, user.is_active, user.account_status = False, True, "active"
            emails[role] = email
        tag = f"CPU-{suffix}"
        db.add(Asset(asset_code=f"AST-{suffix}", cpu_asset_tag=tag, workstation_no="8405", device_type="desktop"))
        # The seeded project has fixed dates; keep it open for claims whenever the tests run.
        project = db.query(FinanceProject).filter(FinanceProject.project_code == "NT1001-P1").one()
        project.start_date, project.end_date = date.today() - timedelta(days=30), date.today() + timedelta(days=60)
        db.commit()
        project_id = project.id
        # Management signs in with an emailed code, so its tests start from an issued session.
        management_user = db.query(User).filter(User.email == emails["management"]).one()
        management_token = issue_test_session(db, management_user)
        # Petty cash dual approval needs both authorized management approvers active.
        secondary = FIRST_LOGIN_ACCOUNTS_BY_ROLE["management"][1]
        secondary_user = db.query(User).filter(User.email == secondary.email).one_or_none()
        if secondary_user is None:
            secondary_user = User(email=secondary.email, full_name=secondary.full_name, role="management",
                                  branch="Head Office", email_verified=True)
            db.add(secondary_user)
        secondary_user.password_hash = hash_password(password)
        secondary_user.must_change_password, secondary_user.is_active, secondary_user.account_status = False, True, "active"
        management_secondary_token = issue_test_session(db, secondary_user)
        db.commit()
    return {"password": password, "emails": emails, "assetTag": tag, "projectId": project_id,
            "managementToken": management_token, "managementSecondaryEmail": secondary.email,
            "managementSecondaryToken": management_secondary_token}


if __name__ == "__main__":
    import uvicorn
    try:
        uvicorn.run(app, host="127.0.0.1", port=38111)
    finally:
        engine.dispose()
        temporary.cleanup()
