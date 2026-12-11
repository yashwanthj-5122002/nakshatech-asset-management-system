"""Client negative-feedback rework assigns its files at allocation time.

The Team Lead must never click a "Select Client-Rejected Files" step: the
linked original files appear as assigned work the moment the rework package
is allocated.
"""
from datetime import date
from decimal import Decimal

from sqlalchemy import select

from app.core.database import SessionLocal
from app.modules.operations import production_items, workflow_service
from app.modules.operations.bd_feedback_auto_files import initialize_bd_feedback_rework_files
from app.modules.operations.lifecycle_models import ProjectReworkCycle
from app.modules.operations.lifecycle_schemas import FeedbackClassification, ManualFeedbackResponseCreate
from app.modules.operations.lifecycle_service import (
    FEEDBACK_NOT_SENT, classify_feedback_response, is_client_feedback_rework,
    record_manual_feedback_response,
)
from app.modules.operations.models import WorkPackageItem
from app.modules.operations.schemas import (
    WorkflowDeliveryRequest, WorkflowReworkAllocation, WorkflowReworkTeamConfirm, WorkflowWorkAllocation,
)
from test_production_master_excel_allocation_v8_3 import run_production, run_review, setup_project


def test_client_feedback_rework_files_assigned_without_manual_selection():
    with SessionLocal() as db:
        ctx = setup_project(db, "FBRW")
        team = ctx["team"]
        roles = dict(production_user_id=team["prod"].id, qc_user_id=team["qc"].id, qa_user_id=team["qa"].id)

        original = workflow_service.allocate_work(
            db, actor=team["tl"], project_id=ctx["project"].id,
            payload=WorkflowWorkAllocation(
                package_code="FBRW-1", area_name="FBRW-1", quantity=Decimal("999.905"),
                quantity_unit="m", target_date=date.today(), instructions="Original work", **roles,
            ),
        )
        source_item = production_items.add_items(
            db, actor=team["tl"], role="employee", work_package_id=original.id,
            entries=[dict(item_number="FBRW-1", item_name="FBRW-1", planned_quantity=Decimal("999.905"),
                          planned_unit="m", **roles)],
        )[0]
        run_production(db, ctx, source_item, quantity=str(source_item.planned_quantity))
        run_review(db, ctx, source_item, "qc", "passed")
        run_review(db, ctx, source_item, "qa", "passed")
        production_items.mark_ready_for_delivery(db, actor=team["tl"], role="employee", work_package_id=original.id)
        workflow_service.mark_delivered(
            db, actor=team["tl"], work_package_id=original.id,
            payload=WorkflowDeliveryRequest(remarks="Original delivered"),
        )

        # BD records the client correction; classification opens the CORRECTION_REWORK cycle.
        ctx["workflow"].status = FEEDBACK_NOT_SENT
        db.flush()
        response = record_manual_feedback_response(
            db, actor=ctx["bd"], project_id=ctx["project"].id,
            payload=ManualFeedbackResponseCreate(
                response_type="correction", comments="Client rejects the delivered output",
                correction_description="Redo the survey file",
            ),
        )
        classify_feedback_response(
            db, actor=ctx["bd"], response_id=response.id,
            payload=FeedbackClassification(classification="correction", remarks="Correction required"),
        )
        cycle = db.scalar(select(ProjectReworkCycle).where(
            ProjectReworkCycle.source_feedback_response_id == response.id
        ))
        assert is_client_feedback_rework(cycle)

        workflow_service.confirm_rework_team(
            db, actor=ctx["pm"], cycle_id=cycle.id,
            payload=WorkflowReworkTeamConfirm(mode="reuse"),
        )
        package = workflow_service.allocate_rework_work(
            db, actor=team["tl"], cycle_id=cycle.id,
            payload=WorkflowReworkAllocation(
                rework_of_package_id=original.id, package_code=original.package_code,
                area_name=original.package_name, quantity=Decimal("999.905"), quantity_unit="m",
                target_date=date.today(), instructions="Client correction", **roles,
            ),
        )

        rows = list(db.scalars(select(WorkPackageItem).where(
            WorkPackageItem.work_package_id == package.id
        ).order_by(WorkPackageItem.id)).all())
        # Assigned files exist immediately: no selection step, same file identity as the original.
        assert [row.item_number for row in rows] == ["FBRW-1"]
        assert [row.planned_quantity for row in rows] == [Decimal("999.905")]
        assert {row.planned_unit for row in rows} == {"m"}
        assert rows[0].qc_user_id == team["qc"].id and rows[0].qa_user_id == team["qa"].id

        # Re-running setup is a no-op, and only the confirmed Team Lead may trigger it.
        assert initialize_bd_feedback_rework_files(db, actor=team["tl"], package=package) == []
        try:
            initialize_bd_feedback_rework_files(db, actor=team["prod"], package=package)
        except PermissionError:
            pass
        else:
            raise AssertionError("A non-Team-Lead must not initialize rework files")

        dashboard = workflow_service.ortho_dashboard(db, actor=team["tl"], role="employee")
        project = next(p for p in dashboard["projects"] if p["project_id"] == ctx["project"].id)
        feedback = next(p for p in project["packages"] if p.get("client_feedback_rework"))
        assert feedback["has_items"] is True
        assert len(feedback["items"]) == 1
        db.rollback()
