"""Approved additional scope reuses linked-original bulk allocation without changing correction rules."""
from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.core.database import SessionLocal
from app.modules.operations import production_items, workflow_router, workflow_service
from app.modules.operations.models import OrthoWorkPackage, WorkPackageItem
from app.modules.operations.schemas import (
    WorkflowDeliveryRequest, WorkflowReworkAllocation, WorkflowReworkTeamConfirm, WorkflowWorkAllocation,
)
from test_approved_change_request_execution import _request
from test_production_master_excel_allocation_v8_3 import setup_project, run_production, run_review


def test_additional_scope_bulk_linked_originals(monkeypatch):
    with SessionLocal() as db:
        ctx = setup_project(db, "ASBULK")
        team = ctx["team"]
        roles = dict(production_user_id=team["prod"].id, qc_user_id=team["qc"].id,
                     qa_user_id=team["qa"].id)
        originals = []
        for n, quantity in enumerate(("999.905", "585.832"), 1):
            code = f"ASBULK-{n}"
            original = workflow_service.allocate_work(db, actor=team["tl"], project_id=ctx["project"].id,
                payload=WorkflowWorkAllocation(package_code=code, area_name=code, quantity=Decimal(quantity),
                    quantity_unit="m", target_date=date.today(), instructions="Original work", **roles))
            item = production_items.add_items(db, actor=team["tl"], role="employee", work_package_id=original.id,
                entries=[dict(item_number=code, item_name=code, planned_quantity=Decimal(quantity),
                              planned_unit="m", **roles)])[0]
            originals.append((original, item))
        for original, item in originals:
            run_production(db, ctx, item, quantity=str(item.planned_quantity))
            run_review(db, ctx, item, "qc", "passed")
            run_review(db, ctx, item, "qa", "passed")
            production_items.mark_ready_for_delivery(db, actor=team["tl"], role="employee", work_package_id=original.id)
            workflow_service.mark_delivered(db, actor=team["tl"], work_package_id=original.id,
                                            payload=WorkflowDeliveryRequest(remarks="Original delivered"))
        _, cycle = _request(db, ctx)
        workflow_service.confirm_rework_team(db, actor=ctx["pm"], cycle_id=cycle.id,
                                             payload=WorkflowReworkTeamConfirm(mode="reuse"))
        context = workflow_service._rework_context(db, project=ctx["project"], actor=team["tl"],
            status_key="rework_production", viewer_is_pm=False, all_packages=[p for p, _ in originals])
        assert context["bulk_file_allocation"] is True
        assert context["client_feedback_rework"] is False
        assert all(p["bd_bulk_ineligible_reason"] is None for p in context["original_packages"])
        payload = [WorkflowReworkAllocation(rework_of_package_id=p.id, package_code=p.package_code,
            area_name=p.package_name, quantity=p.area, quantity_unit=p.area_unit, target_date=date.today(),
            instructions="Approved extra work", **roles) for p, _ in originals]
        # Exercise the actual route. Keep this test transaction isolated; audit is not under test.
        monkeypatch.setattr(db, "commit", db.flush)
        monkeypatch.setattr(workflow_router, "_audit", lambda *args, **kwargs: None)
        auth = SimpleNamespace(effective_role="employee", user=team["tl"])
        result = workflow_router.workflow_allocate_bd_rework_bulk(cycle.id, payload, None, db, auth)
        assert result["allocated_count"] == 2
        packages = list(db.scalars(select(OrthoWorkPackage).where(OrthoWorkPackage.rework_cycle_id == cycle.id)).all())
        assert {p.rework_of_package_id for p in packages} == {p.id for p, _ in originals}
        rows = list(db.scalars(select(WorkPackageItem).where(WorkPackageItem.work_package_id.in_([p.id for p in packages]))).all())
        assert len(rows) == 2
        assert {r.qc_user_id for r in rows} == {team["qc"].id}
        assert {r.qa_user_id for r in rows} == {team["qa"].id}
        assert {r.planned_quantity for r in rows} == {Decimal("999.905"), Decimal("585.832")}
        assert all(p.current_stage == "delivered" for p, _ in originals)
        with pytest.raises(HTTPException) as exc:
            workflow_router.workflow_allocate_bd_rework_bulk(cycle.id, payload, None, db, auth)
        assert exc.value.status_code == 422
        assert "already allocated" in str(exc.value.detail)
        db.rollback()
