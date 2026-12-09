"""Free-pilot detection shared by the completion, lifecycle and workflow modules.

A free pilot has no invoice path: it skips billing and goes straight to
financial closure. Tables are created by optional pilot migrations, so every
query reflects table existence first and fails open (non-pilot) when absent.
"""
from __future__ import annotations

from sqlalchemy import inspect, text
from sqlalchemy.orm import Session


def is_non_billable_pilot(db: Session, project_id: int) -> bool:
    # Bind to the session connection so uncommitted test/transaction rows are visible.
    inspector = inspect(db.connection())
    if inspector.has_table("ops_pilot_projects"):
        row = db.execute(
            text("SELECT 1 FROM ops_pilot_projects WHERE project_id = :pid"),
            {"pid": project_id},
        ).first()
        if row:
            return True
    if inspector.has_table("management_project_classifications"):
        row = db.execute(
            text(
                "SELECT 1 FROM management_project_classifications "
                "WHERE project_id = :pid AND project_type = 'pilot' AND pilot_payment_type = 'free'"
            ),
            {"pid": project_id},
        ).first()
        return bool(row)
    return False
