"""Regression coverage for approved additional scope using the shared file engine."""
from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.core.database import SessionLocal
from app.modules.operations import assignment_review, production_items
from app.modules.operations.bd_feedback_auto_files import initialize_approved_change_request_file
from app.modules.operations.lifecycle_models import ProjectReworkCycle
from app.modules.operations.lifecycle_schemas import (
    ChangeRequestDecision, FeedbackClassification, ManualFeedbackResponseCreate,
)
from app.modules.operations.lifecycle_service import (
    FEEDBACK_NOT_SENT, classify_feedback_response, decide_change_request,
    is_approved_change_request_execution, is_client_feedback_rework,
    record_manual_feedback_response, sync_rework_cycle_with_packages,
)
from app.modules.operations.models import WorkPackageItem
from app.modules.operations.schemas import (
    WorkflowDeliveryRequest, WorkflowReworkAllocation, WorkflowReworkTeamConfirm,
)
from app.modules.operations.workflow_service import (
    _guard_legacy_bd_feedback_rework, allocate_rework_work, confirm_rework_team,
    mark_delivered, ortho_dashboard,
)
from test_production_file_tracking_v8_2 import make_user
from test_production_master_excel_allocation_v8_3 import setup_project, run_production


def _request(db, ctx, decision="approved"):
    ctx["workflow"].status = FEEDBACK_NOT_SENT
    db.flush()
    response = record_manual_feedback_response(
        db, actor=ctx["bd"], project_id=ctx["project"].id,
        payload=ManualFeedbackResponseCreate(
            response_type="additional_scope", comments="Client requests more work",
            correction_description="Two additional files",
        ),
    )
    request = classify_feedback_response(
        db, actor=ctx["bd"], response_id=response.id,
        payload=FeedbackClassification(
            classification="additional_scope", commercial_impact=Decimal("1000"),
            remarks="New work",
        ),
    )
    decide_change_request(
        db, actor=ctx["bd"], change_request_id=request.id,
        payload=ChangeRequestDecision(decision=decision, comments="Decision recorded",
                                      commercial_impact=Decimal("1000")),
    )
    db.flush()
    cycle = db.scalar(select(ProjectReworkCycle).where(
        ProjectReworkCycle.source_change_request_id == request.id
    ))
    return request, cycle


def _allocate(db, ctx, cycle, code, qty, reviewer):
    team = ctx["team"]
    return allocate_rework_work(
        db, actor=team["tl"], cycle_id=cycle.id,
        payload=WorkflowReworkAllocation(
            package_code=code, area_name=code, quantity=Decimal(qty), quantity_unit="m",
            target_date=date.today(), instructions="Additional work",
            production_user_id=team["prod"].id, qc_user_id=reviewer.id,
            qa_user_id=team["qa"].id,
        ),
    )


def _review(db, ctx, cycle, actor, stage, action, ids, reason=None):
    result = assignment_review.cld_source_review(
        db, actor=actor, role="employee", project_id=ctx["project"].id,
        stage=stage, action=action, item_ids=ids, rework_cycle_id=cycle.id,
        reason=reason,
    )
    sync_rework_cycle_with_packages(db, actor=actor, cycle_id=cycle.id)
    return result


def test_approved_scope_file_execution_and_assignment_isolation():
    with SessionLocal() as db:
        ctx = setup_project(db, "ASCOPE")
        team = ctx["team"]
        request, cycle = _request(db, ctx)
        assert request.status == "approved"
        assert is_approved_change_request_execution(cycle)
        assert not is_client_feedback_rework(cycle)
        qc2 = make_user(db, "qc2.ascope@nakshatech.com", "employee", "LiDAR")
        confirm_rework_team(
            db, actor=ctx["pm"], cycle_id=cycle.id,
            payload=WorkflowReworkTeamConfirm(
                mode="adjust", team_leader_user_id=team["tl"].id,
                production_user_ids=[team["prod"].id],
                qc_user_ids=[team["qc"].id, qc2.id], qa_user_ids=[team["qa"].id],
            ),
        )
        p1 = _allocate(db, ctx, cycle, "FUNIVIA000001", "999.905", team["qc"])
        p2 = _allocate(db, ctx, cycle, "FUNIVIA000002", "585.832", qc2)
        rows = list(db.scalars(select(WorkPackageItem).where(
            WorkPackageItem.work_package_id.in_([p1.id, p2.id])
        ).order_by(WorkPackageItem.id)).all())
        assert len(rows) == 2
        assert [row.item_number for row in rows] == ["FUNIVIA000001", "FUNIVIA000002"]
        assert [row.planned_quantity for row in rows] == [Decimal("999.905"), Decimal("585.832")]
        assert initialize_approved_change_request_file(db, actor=team["tl"], package=p1) == []
        with pytest.raises(PermissionError):
            initialize_approved_change_request_file(db, actor=team["prod"], package=p1)
        with pytest.raises(ValueError, match="file-level"):
            _guard_legacy_bd_feedback_rework(db, p1)

        for who, row in [(team["qc"], rows[0]), (qc2, rows[1])]:
            dashboard = ortho_dashboard(db, actor=who, role="employee")
            project = next(p for p in dashboard["projects"] if p["project_id"] == ctx["project"].id)
            assert project["bd_review_cycle_id"] == cycle.id
            assigned = [i["work_package_item_id"] for p in project["packages"]
                        if p.get("approved_change_request_execution") for i in p.get("items", [])]
            assert assigned == [row.id]
            assert not project.get("rework")

        with pytest.raises(PermissionError):
            _review(db, ctx, cycle, team["qc"], "qc", "start", [r.id for r in rows])
        with pytest.raises(ValueError):
            _review(db, ctx, cycle, team["qc"], "qc", "start", [rows[0].id])
        with pytest.raises(PermissionError):
            production_items.start_activity(db, actor=team["qc"], role="employee",
                                            work_package_item_id=rows[0].id, stage="production")
        for row in rows:
            run_production(db, ctx, row, quantity=str(row.planned_quantity))
        sync_rework_cycle_with_packages(db, actor=team["prod"], cycle_id=cycle.id)
        assert cycle.status == "REWORK_QC"
        with pytest.raises(ValueError):
            _review(db, ctx, cycle, team["qa"], "qa", "start", [r.id for r in rows])
        for who, row in [(team["qc"], rows[0]), (qc2, rows[1])]:
            assert _review(db, ctx, cycle, who, "qc", "start", [row.id])["count"] == 1
            assert _review(db, ctx, cycle, who, "qc", "complete", [row.id])["count"] == 1
        assert cycle.status == "REWORK_QA"
        # A QC reviewer may return only their assigned file; the same cycle
        # goes back to Production and the original file identity stays intact.
        assert _review(db, ctx, cycle, team["qc"], "qc", "rework", [rows[0].id],
                       reason="Correct additional survey output")["count"] == 1
        assert cycle.status == "REWORK_PRODUCTION"
        run_production(db, ctx, rows[0], quantity=str(rows[0].planned_quantity))
        sync_rework_cycle_with_packages(db, actor=team["prod"], cycle_id=cycle.id)
        assert cycle.status == "REWORK_QC"
        assert _review(db, ctx, cycle, team["qc"], "qc", "start", [rows[0].id])["count"] == 1
        assert _review(db, ctx, cycle, team["qc"], "qc", "complete", [rows[0].id])["count"] == 1
        assert cycle.status == "REWORK_QA"
        ids = [r.id for r in rows]
        assert _review(db, ctx, cycle, team["qa"], "qa", "start", ids)["count"] == 2
        assert _review(db, ctx, cycle, team["qa"], "qa", "complete", ids)["count"] == 2
        assert cycle.status == "REWORK_QA"
        for package in (p1, p2):
            production_items.mark_ready_for_delivery(db, actor=team["tl"], role="employee",
                                                    work_package_id=package.id)
            mark_delivered(db, actor=team["tl"], work_package_id=package.id,
                           payload=WorkflowDeliveryRequest(remarks="Delivered"))
        assert cycle.status == "REWORK_DELIVERED"
        assert request.commercial_impact == Decimal("1000")
        db.rollback()


def test_rejected_scope_does_not_open_execution_cycle():
    with SessionLocal() as db:
        ctx = setup_project(db, "ASREJECT")
        request, cycle = _request(db, ctx, decision="rejected")
        assert request.status == "rejected"
        assert cycle is None
        assert ctx["workflow"].status == FEEDBACK_NOT_SENT
        db.rollback()


def test_default_and_correction_cycle_markers_stay_distinct():
    assert not is_approved_change_request_execution(None)
    correction = ProjectReworkCycle(cycle_type="CORRECTION_REWORK", source_feedback_response_id=1)
    assert is_client_feedback_rework(correction)
    assert not is_approved_change_request_execution(correction)
    invalid = ProjectReworkCycle(cycle_type="APPROVED_CHANGE_REQUEST", source_feedback_response_id=1)
    assert not is_approved_change_request_execution(invalid)



def test_existing_started_additional_scope_is_not_converted(monkeypatch):
    from app.modules.operations import workflow_service

    with SessionLocal() as db:
        ctx = setup_project(db, "ASLEGACY")
        team = ctx["team"]
        _, cycle = _request(db, ctx)
        confirm_rework_team(db, actor=ctx["pm"], cycle_id=cycle.id,
                            payload=WorkflowReworkTeamConfirm(mode="reuse"))
        # Simulate a package allocated on the previous code version.
        with monkeypatch.context() as patch:
            patch.setattr(workflow_service, "initialize_approved_change_request_file",
                          lambda *args, **kwargs: [])
            package = _allocate(db, ctx, cycle, "OLD001", "100", team["qc"])
        package.current_stage = "production"
        db.flush()
        with pytest.raises(ValueError, match="Existing legacy"):
            initialize_approved_change_request_file(db, actor=team["tl"], package=package)
        _guard_legacy_bd_feedback_rework(db, package)
        assert db.scalar(select(WorkPackageItem.id).where(
            WorkPackageItem.work_package_id == package.id)) is None
        db.rollback()
