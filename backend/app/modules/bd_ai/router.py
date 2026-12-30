
import hashlib


from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from app.api.dependencies import CurrentAuth, get_current_auth
from app.core.config import settings
from app.core.database import get_db
from app.models.entities import User
from app.modules.employee_portal.service import record_audit
from app.modules.bd_ai.guardrails import (
    validate_bd_ai_request,
    enforce_bd_ai_rate_limit,
    daily_limit_for,
)
from app.modules.bd_ai.schemas import (
    BDAIAnalysis,
    BDAIContext,
    BDAIRefineRequest,
)
from app.modules.bd_ai.service import generate_analysis
from app.modules.bd_ai.providers import (
    provider_status,
    last_provider,
)
from app.modules.bd_ai import submission_models  # noqa: F401
from app.modules.bd_ai import workspace_models  # noqa: F401




router = APIRouter(
    prefix="/bd-ai",
    tags=["BD AI"],
)

AUTHORIZED_MANAGEMENT_EMAILS = {
    "vinod@nakshatech.com",
    "chethan@nakshatech.com",
}



def require_bd_ai_user(
    auth: CurrentAuth = Depends(get_current_auth),
) -> User:
    user = auth.user

    role = str(user.role or "").strip().lower()
    email = str(user.email or "").strip().lower()

    if (
        not user.is_active
        or user.account_status != "active"
        or auth.effective_role != role
    ):
        raise HTTPException(
            status_code=403,
            detail="BD AI access denied.",
        )

    if role in {"bd", "bd_employee"}:
        return user

    if (
        role == "management"
        and email in AUTHORIZED_MANAGEMENT_EMAILS
    ):
        return user

    raise HTTPException(
        status_code=403,
        detail="BD AI access denied.",
    )

@router.get("/status")
def bd_ai_status(
    user: User = Depends(require_bd_ai_user),
):
    providers = provider_status()
    return {
        "configured": bool(providers),
        "model": providers[0]["model"] if providers else settings.gemini_model,
        "providers": providers,
        "requests_per_hour": settings.naksha_copilot_requests_per_hour,
        "requests_per_day": daily_limit_for(user),
    }
async def _run_analysis(
    *,
    context: BDAIContext,
    stage: str,
    request: Request,
    db: Session,
    user: User,
    previous: BDAIAnalysis | None = None,
    answers=None,
) -> BDAIAnalysis:

    fingerprint = hashlib.sha256(
        context.requirements.encode("utf-8")
    ).hexdigest()

    try:
        validate_bd_ai_request(
            context,
            previous=previous,
            answers=answers,
        )

        enforce_bd_ai_rate_limit(user)

        result = await generate_analysis(
            context,
            previous=previous,
            answers=answers,
        )

    except HTTPException as exc:
        record_audit(
            db,
            request=request,
            user=user,
            event_type="bd_ai_analysis",
            result="failed",
            module="bd_ai",
            target_type="requirement_draft",
            target_id="unsaved",
            details={
                "stage": stage,
                "input_sha256": fingerprint,
                "error_status": exc.status_code,
            },
        )
        db.commit()
        raise

    record_audit(
        db,
        request=request,
        user=user,
        event_type="bd_ai_analysis",
        result="success",
        module="bd_ai",
        target_type="requirement_draft",
        target_id="unsaved",
        details={
            "stage": stage,
            "input_sha256": fingerprint,
            **last_provider(),
        },
    )

    db.commit()
    return result


@router.post(
    "/summarize",
    response_model=BDAIAnalysis,
)
async def summarize_requirements(
    payload: BDAIContext,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_bd_ai_user),
):
    return await _run_analysis(
        context=payload,
        stage="summarize",
        request=request,
        db=db,
        user=user,
    )


@router.post(
    "/refine",
    response_model=BDAIAnalysis,
)
async def refine_requirements(
    payload: BDAIRefineRequest,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_bd_ai_user),
):
    return await _run_analysis(
        context=payload.context,
        previous=payload.previous,
        answers=payload.answers,
        stage="refine",
        request=request,
        db=db,
        user=user,
    )
# BD AI Phase 2 - Technical Requirement Handover
from app.modules.bd_ai.submission_router import (
    router as submission_router,
)
router.include_router(submission_router)

# BD AI Phase 3 - Interactive project requirement workspaces
from app.modules.bd_ai.workspace_router import (
    router as workspace_router,
)
router.include_router(workspace_router)