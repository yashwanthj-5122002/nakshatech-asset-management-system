from decimal import Decimal
from types import SimpleNamespace

from app.modules.bd_employee import manager_router as mr


def _patch(monkeypatch, *, baseline, free_pilot):
    monkeypatch.setattr(mr, "_confirmed_project_amount", lambda revisions, workflow: baseline)
    monkeypatch.setattr(mr, "is_non_billable_pilot", lambda db, project_id: free_pilot)


def test_free_pilot_without_baseline_counts_as_zero(monkeypatch):
    _patch(monkeypatch, baseline=None, free_pilot=True)
    assert mr._project_sales_amount(None, 1, [], SimpleNamespace()) == Decimal("0.00")


def test_regular_or_paid_project_without_baseline_stays_unknown(monkeypatch):
    _patch(monkeypatch, baseline=None, free_pilot=False)
    assert mr._project_sales_amount(None, 1, [], SimpleNamespace()) is None


def test_project_with_baseline_keeps_its_value(monkeypatch):
    _patch(monkeypatch, baseline=Decimal("300.00"), free_pilot=False)
    assert mr._project_sales_amount(None, 1, [], SimpleNamespace()) == Decimal("300.00")
