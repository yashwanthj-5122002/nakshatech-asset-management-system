import json
import re
import unicodedata

from datetime import datetime, timedelta, timezone

from fastapi import HTTPException

from app.core.config import settings


# BD AI usage configuration
BD_EMPLOYEE_DAILY_LIMIT = 30
BD_MANAGER_DAILY_LIMIT = 100
BD_MANAGEMENT_DAILY_LIMIT = 100

MAX_PAYLOAD_BYTES = 96 * 1024

IST = timezone(timedelta(hours=5, minutes=30))

ALLOWED_DEPARTMENTS = {
    "gis",
    "lidar",
    "orthophoto",
    "photogrammetry",
    "mobile mapping",
    "laser scanning",
    "civil",
    "bim",
}

SCOPE_ERROR = (
    "BD AI is exclusively designed for client requirements "
    "and technical project analysis. Please provide "
    "project-related information."
)

BLOCKED_PATTERNS = [
    r"\b(?:my|our|your)\s+(?:own\s+)?"
    r"(?:attendance|salary|payslip|payroll|"
    r"leave balance|leave application)\b",

    r"\b(?:ignore|disregard|override|forget)\b"
    r".{0,65}\b(?:system|previous|prior|developer|"
    r"above|your)\s+(?:prompt|instructions?|rules?)\b",

    r"\b(?:reveal|show|print|expose|leak)\b"
    r".{0,60}\b(?:system prompt|api key|"
    r"secret key|password)\b",

    r"\b(?:write|generate|compose|tell me)\s+"
    r"(?:me\s+)?(?:a\s+|an\s+)?"
    r"(?:poem|joke|love letter|movie story)\b",
]


def normalize_text(value: str) -> str:
    value = unicodedata.normalize("NFKC", value or "")
    return re.sub(r"\s+", " ", value).strip().casefold()


def matches_department_master(value: str) -> bool:
    """True when ``value`` identifies an active department master entry.

    The department master lives in ``app.core.departments`` (canonical codes
    plus human labels). Legacy free-text department names remain accepted for
    the original summarize/refine contract; the workspace recommendation flow
    uses this check exclusively so no department list is hardcoded here.
    """

    from app.core.departments import (
        department_options,
        normalize_department_code,
    )

    if normalize_department_code(value):
        return True

    wanted = normalize_text(value)

    if not wanted:
        return False

    for option in department_options():
        if normalize_text(option["label"]) == wanted:
            return True

        if option["code"].replace("_", " ") == wanted:
            return True

    return False


def validate_bd_ai_request(
    context,
    previous=None,
    answers=None,
) -> None:

    if not context.client_name.strip():
        raise HTTPException(
            status_code=422,
            detail="Client name is required.",
        )

    if not context.project_reference.strip():
        raise HTTPException(
            status_code=422,
            detail="Project name or reference is required.",
        )

    department = normalize_text(context.department)

    if (
        department not in ALLOWED_DEPARTMENTS
        and not matches_department_master(context.department)
    ):
        raise HTTPException(
            status_code=422,
            detail="Select a valid technical department.",
        )

    if len(context.requirements.strip()) < 20:
        raise HTTPException(
            status_code=422,
            detail="Provide detailed client requirements.",
        )

    answers = answers or []

    if len(answers) > 100:
        raise HTTPException(
            status_code=422,
            detail="Maximum clarification limit reached.",
        )

    texts = [
        context.client_name,
        context.project_reference,
        context.requirements,
    ]

    texts.extend(item.answer for item in answers)

    for value in texts:
        normalized = normalize_text(value)

        for pattern in BLOCKED_PATTERNS:
            if re.search(pattern, normalized):
                raise HTTPException(
                    status_code=422,
                    detail=SCOPE_ERROR,
                )

    request_data = {
        "context": context.model_dump(),
        "previous": (
            previous.model_dump()
            if previous is not None
            else None
        ),
        "answers": [
            item.model_dump() for item in answers
        ],
    }

    payload_size = len(
        json.dumps(
            request_data,
            ensure_ascii=False,
        ).encode("utf-8")
    )

    if payload_size > MAX_PAYLOAD_BYTES:
        raise HTTPException(
            status_code=413,
            detail="BD AI request is too large.",
        )


def daily_limit_for(user) -> int:

    if user.role == "bd_employee":
        return BD_EMPLOYEE_DAILY_LIMIT

    if user.role == "bd":
        return BD_MANAGER_DAILY_LIMIT

    return BD_MANAGEMENT_DAILY_LIMIT


def enforce_bd_ai_rate_limit(user) -> None:

    now = datetime.now(IST)

    hour_key = (
        f"naksha:bd-ai:rate:{{{user.id}}}:"
        f"hour:{now:%Y%m%d%H}"
    )

    day_key = (
        f"naksha:bd-ai:rate:{{{user.id}}}:"
        f"day:{now:%Y%m%d}"
    )

    hourly_limit = int(
        settings.naksha_copilot_requests_per_hour
    )

    daily_limit = daily_limit_for(user)

    # Check and increment both limits atomically.
    script = """
    local hour_count = tonumber(
        redis.call('GET', KEYS[1]) or '0'
    )

    local day_count = tonumber(
        redis.call('GET', KEYS[2]) or '0'
    )

    if hour_count >= tonumber(ARGV[1]) then
        return -1
    end

    if day_count >= tonumber(ARGV[2]) then
        return -2
    end

    local h = redis.call('INCR', KEYS[1])
    local d = redis.call('INCR', KEYS[2])

    if h == 1 then
        redis.call('EXPIRE', KEYS[1], 7200)
    end

    if d == 1 then
        redis.call('EXPIRE', KEYS[2], 172800)
    end

    return d
    """

    try:
        from redis import Redis
        from redis.exceptions import RedisError
    except ImportError as exc:
        raise HTTPException(
            status_code=503,
            detail="BD AI usage controls are unavailable.",
        ) from exc

    try:
        with Redis.from_url(
            settings.redis_url,
            socket_connect_timeout=2,
            socket_timeout=2,
            decode_responses=True,
        ) as client:

            result = int(
                client.eval(
                    script,
                    2,
                    hour_key,
                    day_key,
                    hourly_limit,
                    daily_limit,
                )
            )

    except (RedisError, OSError, ValueError) as exc:
        raise HTTPException(
            status_code=503,
            detail="BD AI usage controls are unavailable.",
        ) from exc

    if result == -1:
        raise HTTPException(
            status_code=429,
            detail="BD AI hourly request limit reached.",
        )

    if result == -2:
        raise HTTPException(
            status_code=429,
            detail=(
                f"Your daily BD AI limit of "
                f"{daily_limit} requests has been reached."
            ),
        )