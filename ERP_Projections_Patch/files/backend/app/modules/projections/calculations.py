"""Decimal-safe projection calculations and shared projections vocabulary.

Every monetary value is computed with ``Decimal`` and quantized to two decimal
places. Missing estimates are returned as ``None`` (never as a verified zero),
and a zero project value gives a ``None`` margin instead of a division error.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

TWO = Decimal("0.01")
HUNDRED = Decimal("100")

# ---------------------------------------------------------------------------
# Vocabulary
# ---------------------------------------------------------------------------

OPPORTUNITY_STAGES: tuple[tuple[str, str], ...] = (
    ("new_opportunity", "New opportunity"),
    ("enquiry_received", "Enquiry received"),
    ("requirement_discussion", "Requirement discussion"),
    ("proposal_preparation", "Proposal preparation"),
    ("quotation_submitted", "Quotation submitted"),
    ("technical_discussion", "Technical discussion"),
    ("pilot_requested", "Pilot requested"),
    ("pilot_in_progress", "Pilot in progress"),
    ("negotiation", "Negotiation"),
    ("awaiting_work_order", "Awaiting work order"),
    ("confirmed", "Confirmed / won"),
    ("on_hold", "On hold"),
    ("lost", "Lost"),
    ("cancelled", "Cancelled"),
)
STAGE_CODES: tuple[str, ...] = tuple(code for code, _ in OPPORTUNITY_STAGES)
STAGE_LABELS: dict[str, str] = dict(OPPORTUNITY_STAGES)

# Proposed defaults only; Management can change them in Projection Configuration.
DEFAULT_STAGE_PROBABILITIES: dict[str, float] = {
    "new_opportunity": 10,
    "enquiry_received": 20,
    "requirement_discussion": 30,
    "proposal_preparation": 35,
    "quotation_submitted": 50,
    "technical_discussion": 55,
    "pilot_requested": 60,
    "pilot_in_progress": 65,
    "pilot_successful": 70,
    "negotiation": 80,
    "awaiting_work_order": 90,
    "confirmed": 100,
    "on_hold": 30,
    "lost": 0,
    "cancelled": 0,
}

# Existing BD stages mapped onto the projections stages. No new BD status is written.
BD_STAGE_MAP: dict[str, str] = {
    "opportunity": "new_opportunity",
    "enquiry": "enquiry_received",
    "requirement": "requirement_discussion",
    "proposal": "proposal_preparation",
    "quotation": "quotation_submitted",
    "technical_discussion": "technical_discussion",
    "sample_requested": "pilot_requested",
    "technical_sample": "pilot_in_progress",
    "pilot": "pilot_in_progress",
    "client_review": "negotiation",
    "revision": "negotiation",
    "negotiation": "negotiation",
    "accepted": "awaiting_work_order",
    "project_linked": "confirmed",
}

PROJECT_TYPES: tuple[str, ...] = ("regular", "free_pilot", "paid_pilot")

REVIEW_STATUSES: tuple[str, ...] = (
    "draft",
    "submitted",
    "pm_estimation",
    "finance_estimation",
    "bd_review",
    "management_review",
    "approved",
    "correction_requested",
    "on_hold",
    "lost",
    "cancelled",
    "confirmed",
)

PIPELINE_STATUSES: tuple[str, ...] = (
    "draft",
    "submitted",
    "pm_estimation",
    "finance_estimation",
    "bd_review",
    "management_review",
    "approved",
    "correction_requested",
    "on_hold",
)
CLOSED_NEGATIVE_STATUSES: tuple[str, ...] = ("lost", "cancelled")

REVIEW_STATUS_LABELS: dict[str, str] = {
    "draft": "Draft",
    "submitted": "Submitted",
    "pm_estimation": "Project Manager estimation",
    "finance_estimation": "Finance estimation",
    "bd_review": "BD Manager review",
    "management_review": "Management review",
    "approved": "Approved projection",
    "correction_requested": "Correction requested",
    "on_hold": "On hold",
    "lost": "Lost",
    "cancelled": "Cancelled",
    "confirmed": "Confirmed / project linked",
}

# Action -> (allowed source statuses, target status)
WORKFLOW_TRANSITIONS: dict[str, tuple[set[str], str]] = {
    "submit": ({"draft", "correction_requested", "on_hold"}, "submitted"),
    "start_pm_estimation": ({"submitted", "pm_estimation"}, "pm_estimation"),
    "pm_estimation_complete": ({"pm_estimation"}, "finance_estimation"),
    "finance_estimation_complete": ({"finance_estimation"}, "bd_review"),
    "bd_review_approve": ({"bd_review"}, "management_review"),
    "management_approve": ({"management_review"}, "approved"),
    "request_correction": (
        {"submitted", "pm_estimation", "finance_estimation", "bd_review", "management_review", "approved"},
        "correction_requested",
    ),
    "place_on_hold": (
        {"submitted", "pm_estimation", "finance_estimation", "bd_review", "management_review", "approved"},
        "on_hold",
    ),
    "mark_lost": (set(PIPELINE_STATUSES), "lost"),
    "mark_cancelled": (set(PIPELINE_STATUSES), "cancelled"),
}

DEFAULT_RISK_THRESHOLDS: dict[str, float] = {
    # A forecast completion later than planned by more than this percentage is "at risk".
    "schedule_warning_percent": 5.0,
    # Later than planned by this percentage (or already past the planned date) is "delayed".
    "schedule_delay_percent": 15.0,
    # Cost at completion above the approved baseline by this percentage is a cost overrun.
    "cost_overrun_percent": 5.0,
    # Forecast margin below this percentage raises a margin alert.
    "minimum_profit_margin_percent": 15.0,
    # Days before the expected work order date to notify.
    "work_order_warning_days": 14,
    # Significant winning-probability change that must be recorded and notified.
    "probability_change_points": 20.0,
}

DEFAULT_NOTIFICATION_SETTINGS: dict[str, bool] = {
    "submitted": True,
    "correction_requested": True,
    "approved": True,
    "probability_change": True,
    "work_order_approaching": True,
    "manpower_shortage": True,
    "project_delayed": True,
    "cost_overrun": True,
    "payment_upcoming": True,
    "payment_overdue": True,
}


# ---------------------------------------------------------------------------
# Numeric helpers
# ---------------------------------------------------------------------------

def to_decimal(value: object) -> Decimal | None:
    """Convert to Decimal; ``None``/blank/invalid values stay ``None``."""
    if value is None:
        return None
    if isinstance(value, Decimal):
        return value
    if isinstance(value, bool):
        return None
    try:
        text = str(value).strip()
        if text == "":
            return None
        return Decimal(text)
    except (InvalidOperation, ValueError, TypeError):
        return None


def money(value: object) -> Decimal | None:
    parsed = to_decimal(value)
    return None if parsed is None else parsed.quantize(TWO, rounding=ROUND_HALF_UP)


def percent(value: object) -> Decimal | None:
    parsed = to_decimal(value)
    if parsed is None:
        return None
    return parsed.quantize(TWO, rounding=ROUND_HALF_UP)


def as_number(value: Decimal | None) -> float | None:
    return None if value is None else float(value)


def clamp_probability(value: object) -> Decimal | None:
    parsed = percent(value)
    if parsed is None:
        return None
    if parsed < 0:
        return Decimal("0.00")
    if parsed > HUNDRED:
        return Decimal("100.00")
    return parsed


# ---------------------------------------------------------------------------
# Cost aggregation
# ---------------------------------------------------------------------------

COST_COMPONENT_FIELDS: tuple[str, ...] = (
    "manpower_cost",
    "survey_cost",
    "equipment_cost",
    "software_cost",
    "travel_logistics_cost",
    "subcontracting_cost",
    "other_cost",
)


def cost_breakdown(source: object) -> dict[str, Decimal | None]:
    """Component costs of a business projection or a plain mapping."""
    result: dict[str, Decimal | None] = {}
    for field in COST_COMPONENT_FIELDS:
        raw = source.get(field) if isinstance(source, dict) else getattr(source, field, None)
        result[field] = money(raw)
    return result


def execution_cost(source: object) -> tuple[Decimal | None, str]:
    """Return (cost, source). An explicit total wins to prevent double counting."""
    explicit_raw = source.get("estimated_execution_cost") if isinstance(source, dict) else getattr(
        source, "estimated_execution_cost", None
    )
    explicit = money(explicit_raw)
    if explicit is not None:
        return explicit, "explicit_total"
    components = cost_breakdown(source)
    present = [value for value in components.values() if value is not None]
    if not present:
        return None, "not_provided"
    return money(sum(present, Decimal("0.00"))), "components"


# ---------------------------------------------------------------------------
# Financial summary
# ---------------------------------------------------------------------------

def financial_summary(
    *,
    expected_value: object,
    execution_cost_value: Decimal | None,
    winning_probability: object,
) -> dict[str, object]:
    """Expected profit, margin and probability-weighted values.

    Weighted profit assumes the execution cost is incurred only when the
    project is won; already-incurred bidding or pilot costs belong in the
    component breakdown (for example ``other_cost``), not in this formula.
    """
    value = money(expected_value)
    probability = clamp_probability(winning_probability)
    profit: Decimal | None = None
    margin: Decimal | None = None
    if value is not None and execution_cost_value is not None:
        profit = money(value - execution_cost_value)
        if value != 0:
            margin = percent(profit / value * HUNDRED)

    weighted_revenue: Decimal | None = None
    weighted_profit: Decimal | None = None
    if value is not None and probability is not None:
        weighted_revenue = money(value * probability / HUNDRED)
        if profit is not None:
            weighted_profit = money(profit * probability / HUNDRED)

    return {
        "expected_value": value,
        "currency_value": value,
        "estimated_execution_cost": execution_cost_value,
        "expected_profit": profit,
        "expected_profit_margin": margin,
        "winning_probability": probability,
        "weighted_revenue": weighted_revenue,
        "weighted_profit": weighted_profit,
        # Explicit flags so the UI never prints a confident 0 for missing data.
        "cost_available": execution_cost_value is not None,
        "value_available": value is not None,
    }


def forecast_cost_metrics(
    *,
    confirmed_revenue: object,
    baseline_cost: object,
    actual_cost: object,
    remaining_cost: object,
    baseline_profit: object,
) -> dict[str, Decimal | None]:
    """Cost-at-completion and variance formulas for a confirmed project."""
    revenue = money(confirmed_revenue)
    baseline = money(baseline_cost)
    actual = money(actual_cost)
    remaining = money(remaining_cost)
    cost_at_completion = None
    if actual is not None or remaining is not None:
        cost_at_completion = money((actual or Decimal("0.00")) + (remaining or Decimal("0.00")))

    final_profit = None
    final_margin = None
    if revenue is not None and cost_at_completion is not None:
        final_profit = money(revenue - cost_at_completion)
        if revenue != 0:
            final_margin = percent(final_profit / revenue * HUNDRED)

    cost_variance = None
    if cost_at_completion is not None and baseline is not None:
        cost_variance = money(cost_at_completion - baseline)

    profit_variance = None
    if final_profit is not None:
        base_profit = money(baseline_profit)
        if base_profit is None and revenue is not None and baseline is not None:
            base_profit = money(revenue - baseline)
        if base_profit is not None:
            profit_variance = money(final_profit - base_profit)

    return {
        "confirmed_revenue": revenue,
        "baseline_cost": baseline,
        "actual_cost": actual,
        "estimated_remaining_cost": remaining,
        "cost_at_completion": cost_at_completion,
        "final_profit": final_profit,
        "final_profit_margin": final_margin,
        "cost_variance": cost_variance,
        "profit_variance": profit_variance,
    }


def duration_days(start, end) -> int | None:
    if start is None or end is None:
        return None
    delta = (end - start).days
    return delta if delta >= 0 else None


def risk_indicators(
    *,
    planned_end,
    forecast_end,
    planned_days: int | None,
    planned_cost: Decimal | None,
    cost_at_completion: Decimal | None,
    margin: Decimal | None,
    manpower_shortage: int | None,
    data_complete: bool,
    completed: bool,
    today=None,
    thresholds: dict | None = None,
) -> list[dict[str, str]]:
    """Project health indicators with a human reason. Multiple can apply.

    A detected risk never changes the operational project status; it is a
    reporting signal only.
    """
    limits = {**DEFAULT_RISK_THRESHOLDS, **(thresholds or {})}
    today = today or date.today()
    flags: list[dict[str, str]] = []
    if completed:
        return [{"code": "completed", "label": "Completed", "reason": "Project is operationally complete."}]
    if not data_complete:
        flags.append({
            "code": "awaiting_information",
            "label": "Awaiting information",
            "reason": "Planned cost, hours or delivery data is incomplete.",
        })
    if planned_cost is not None and cost_at_completion is not None and planned_cost > 0:
        over = (cost_at_completion - planned_cost) / planned_cost * HUNDRED
        if over > Decimal(str(limits["cost_overrun_percent"])):
            flags.append({
                "code": "cost_overrun",
                "label": "Cost overrun",
                "reason": f"Cost at completion is {over:.2f}% above the approved baseline cost.",
            })
    if planned_end is not None and forecast_end is not None:
        slip_days = (forecast_end - planned_end).days
        base_days = max(1, int(planned_days or 0) or max(1, slip_days))
        slip_percent = slip_days / base_days * 100.0
        if slip_days > 0:
            if slip_percent >= float(limits["schedule_delay_percent"]):
                flags.append({
                    "code": "delayed",
                    "label": "Delayed",
                    "reason": f"Forecast completion is {slip_days} day(s) after the planned date.",
                })
            elif slip_percent > float(limits["schedule_warning_percent"]):
                flags.append({
                    "code": "at_risk",
                    "label": "At risk",
                    "reason": f"Forecast completion is {slip_days} day(s) after the planned date.",
                })
    if planned_end is not None and planned_end < today and not completed:
        if not any(flag["code"] == "delayed" for flag in flags):
            flags.append({
                "code": "delayed",
                "label": "Delayed",
                "reason": "Planned completion date has passed without operational completion.",
            })
    if manpower_shortage is not None and manpower_shortage > 0:
        flags.append({
            "code": "manpower_shortage",
            "label": "Manpower shortage",
            "reason": f"{manpower_shortage} employee(s) short in the performing department.",
        })
    if margin is not None and margin < Decimal(str(limits["minimum_profit_margin_percent"])):
        flags.append({
            "code": "low_margin",
            "label": "Low profit margin",
            "reason": f"Forecast profit margin is {margin:.2f}%, below the configured threshold.",
        })
    return flags
