"""Read-only financial totals for already authorized BD dashboard projects."""
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modules.commercial.models import ProjectCommercialEstimateRevision
from app.modules.operations.models import ProjectWorkflow
from app.modules.operations.pilot_support import is_non_billable_pilot


def attach_client_dashboard_financials(db: Session, projects: list[dict]) -> None:
    ids = {p['id'] for p in projects}
    if not ids:
        return
    revisions = {}
    for row in db.scalars(select(ProjectCommercialEstimateRevision).where(
        ProjectCommercialEstimateRevision.project_id.in_(ids),
        ProjectCommercialEstimateRevision.status == 'APPROVED',
    ).order_by(ProjectCommercialEstimateRevision.revision_no)).all():
        revisions[row.project_id] = row
    workflows = {w.project_id: w for w in db.scalars(select(ProjectWorkflow).where(
        ProjectWorkflow.project_id.in_(ids))).all()}
    for p in projects:
        pid = p['id']
        revision = revisions.get(pid)
        workflow = workflows.get(pid)
        value = Decimal('0')
        free = is_non_billable_pilot(db, pid)
        if not free:
            if revision is not None:
                value = revision.estimated_inr
            elif workflow is not None and workflow.approved_at is not None and workflow.commercial_value is not None:
                value = workflow.commercial_value if (workflow.currency or 'INR').upper() == 'INR' else None
        p['client_dashboard_financials'] = {
            'value_inr': float(value) if value is not None else None,
        }
