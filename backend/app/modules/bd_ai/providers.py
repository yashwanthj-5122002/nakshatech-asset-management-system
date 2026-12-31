
import asyncio
import json
import logging
import os
import re
import time

from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

import httpx
from fastapi import HTTPException

from app.core.config import settings
from app.modules.bd_ai.schemas import BDAIAnalysis


logger = logging.getLogger(__name__)

GROQ_MODEL = "openai/gpt-oss-120b"

_cooldowns = {}

# Temporary overload ("model is experiencing high demand") is retried on
# the same provider after short waits before failing over / cooling down.
TRANSIENT_STATUSES = frozenset({500, 502, 503, 504})
TRANSIENT_RETRY_DELAYS = (2.0, 5.0)
TRANSIENT_COOLDOWN_SECONDS = 10

_last_provider = ContextVar(
    "bd_ai_last_provider",
    default=None,
)


@dataclass(frozen=True)
class Provider:
    name: str
    model: str
    api_key: str = field(repr=False)


def configured_providers():
    providers = []

    gemini_key = settings.gemini_api_key.strip()
    gemini_model = settings.gemini_model.strip()

    if gemini_key and re.fullmatch(
        r"[A-Za-z0-9._-]+", gemini_model
    ):
        providers.append(
            Provider("gemini", gemini_model, gemini_key)
        )

    groq_key = os.getenv("GROQ_API_KEY", "").strip()

    if groq_key:
        providers.append(
            Provider("groq", GROQ_MODEL, groq_key)
        )

    return providers


def provider_status():
    return [
        {
            "provider": provider.name,
            "model": provider.model,
        }
        for provider in configured_providers()
    ]


def last_provider():
    return _last_provider.get() or {
        "provider": "unknown",
        "model": "unknown",
    }


def retry_delay(response):
    default = 60 if response.status_code == 429 else 20

    value = response.headers.get("Retry-After")

    if not value:
        return default

    try:
        return max(1, float(value))
    except ValueError:
        try:
            reset = parsedate_to_datetime(value)

            return max(
                1,
                (
                    reset - datetime.now(timezone.utc)
                ).total_seconds(),
            )
        except (ValueError, TypeError, OverflowError):
            return default


def build_request(provider, prompt, instruction, schema, max_output_tokens=None):
    if provider.name == "gemini":
        url = (
            "https://generativelanguage.googleapis.com/"
            f"v1beta/models/{provider.model}:generateContent"
        )

        headers = {
            "Content-Type": "application/json",
            "x-goog-api-key": provider.api_key,
        }

        payload = {
            "systemInstruction": {
                "parts": [{"text": instruction}]
            },
            "contents": [
                {
                    "role": "user",
                    "parts": [{"text": prompt}],
                }
            ],
            "generationConfig": {
                "responseMimeType": "application/json",
                "responseJsonSchema": schema,
                "temperature": 0.2,
                "maxOutputTokens": int(max_output_tokens or 3000),
            },
        }

    elif provider.name == "groq":
        url = "https://api.groq.com/openai/v1/chat/completions"

        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {provider.api_key}",
        }

        payload = {
            "model": provider.model,
            "messages": [
                {
                    "role": "system",
                    "content": instruction,
                },
                {
                    "role": "user",
                    "content": prompt,
                },
            ],
            "temperature": 0.2,
            "max_completion_tokens": int(max_output_tokens or 4096),
            "reasoning_effort": "low",
            "include_reasoning": False,
            "response_format": {
                "type": "json_schema",
                "json_schema": {
                    "name": "bd_ai_analysis",
                    "strict": True,
                    "schema": schema,
                },
            },
        }

    else:
        raise ValueError("Unsupported AI provider")

    return url, headers, payload


def extract_response_json(provider, response) -> dict:
    """Run provider safety checks and decode the JSON payload.

    Raises ``HTTPException`` for blocked/out-of-scope responses and
    ``ValueError`` for malformed payloads. The ``in_scope`` marker is
    consumed here so every consumer shares the same scope decision.
    """

    data = response.json()

    if provider.name == "gemini":
        feedback = data.get("promptFeedback") or {}

        if feedback.get("blockReason"):
            raise HTTPException(
                status_code=422,
                detail="AI request was blocked.",
            )

        candidate = data["candidates"][0]
        reason = candidate.get("finishReason")

        if reason in {
            "SAFETY", "BLOCKLIST",
            "PROHIBITED_CONTENT", "SPII",
            "RECITATION",
        }:
            raise HTTPException(
                status_code=422,
                detail="AI request was blocked.",
            )

        if reason not in (None, "STOP"):
            raise ValueError("Incomplete Gemini response")

        parts = candidate.get("content", {}).get("parts", [])

        raw = "".join(
            part.get("text", "")
            for part in parts
            if isinstance(part, dict)
            and not part.get("thought")
        )

    else:
        choice = data["choices"][0]
        message = choice["message"]

        if (
            message.get("refusal")
            or choice.get("finish_reason") == "content_filter"
        ):
            raise HTTPException(
                status_code=422,
                detail="AI request was blocked.",
            )

        if choice.get("finish_reason") not in (None, "stop"):
            raise ValueError("Incomplete Groq response")

        raw = message["content"]

    parsed = json.loads(raw)

    if not isinstance(parsed, dict):
        raise ValueError("Expected JSON object")

    in_scope = parsed.pop("in_scope", None)

    if in_scope is False:
        raise HTTPException(
            status_code=422,
            detail=(
                "BD AI is exclusively designed for client "
                "requirements and technical project analysis."
            ),
        )

    if in_scope is not True:
        raise ValueError("Missing scope decision")

    return parsed


def validate_response(provider, response):
    try:
        parsed = extract_response_json(provider, response)

        if set(parsed) != set(BDAIAnalysis.model_fields):
            raise ValueError("Unexpected response fields")

        return BDAIAnalysis.model_validate(
            parsed,
            strict=True,
        )

    except (
        ValueError,
        KeyError,
        TypeError,
        IndexError,
        AttributeError,
    ) as exc:
        raise HTTPException(
            status_code=502,
            detail="AI returned an invalid requirement analysis.",
        ) from exc


def validate_structured_response(provider, response, model):
    """Validate a provider payload against an arbitrary analysis model."""

    try:
        parsed = extract_response_json(provider, response)

        if set(parsed) != set(model.model_fields):
            raise ValueError("Unexpected response fields")

        return model.model_validate(
            parsed,
            strict=True,
        )

    except (
        ValueError,
        KeyError,
        TypeError,
        IndexError,
        AttributeError,
    ) as exc:
        raise HTTPException(
            status_code=502,
            detail="AI returned an invalid analysis response.",
        ) from exc


def _reason(status: int) -> str:
    if status == 429:
        return "request limit reached (429)"
    if status in (408, 504):
        return f"timed out ({status})"
    if 500 <= status <= 599:
        return f"overloaded ({status})"
    return f"error ({status})"


async def request_json(
    prompt_data,
    instruction,
    schema,
    *,
    validate,
    max_output_tokens=None,
):
    _last_provider.set(None)

    providers = configured_providers()

    if not providers:
        raise HTTPException(
            status_code=503,
            detail="No BD AI provider is configured.",
        )

    prompt = json.dumps(prompt_data, ensure_ascii=False)
    timeout = float(settings.naksha_copilot_timeout_seconds)
    failure_statuses = []
    failure_reasons = []

    async with httpx.AsyncClient(timeout=timeout) as client:
        for provider in providers:
            cooldown_key = (provider.name, provider.model)

            until, last_status = _cooldowns.get(
                cooldown_key, (0, 503)
            )

            if time.monotonic() < until:
                failure_statuses.append(last_status)
                failure_reasons.append(
                    f"{provider.name}: paused after {_reason(last_status)}"
                )
                continue

            url, headers, payload = build_request(
                provider,
                prompt,
                instruction,
                schema,
                max_output_tokens=max_output_tokens,
            )

            try:
                response = await asyncio.wait_for(
                    client.post(
                        url,
                        headers=headers,
                        json=payload,
                    ),
                    timeout=timeout,
                )

                for attempt, wait in enumerate(TRANSIENT_RETRY_DELAYS, 2):
                    if response.status_code not in TRANSIENT_STATUSES:
                        break

                    logger.warning(
                        "BD AI provider overloaded: provider=%s status=%s; "
                        "retry %s in %.0fs",
                        provider.name,
                        response.status_code,
                        attempt,
                        wait,
                    )
                    await asyncio.sleep(wait)
                    response = await asyncio.wait_for(
                        client.post(
                            url,
                            headers=headers,
                            json=payload,
                        ),
                        timeout=timeout,
                    )

            except (httpx.RequestError, asyncio.TimeoutError):
                _cooldowns[cooldown_key] = (
                    time.monotonic() + 20,
                    503,
                )

                failure_statuses.append(503)
                failure_reasons.append(f"{provider.name}: no response")

                logger.warning(
                    "BD AI provider unavailable: %s",
                    provider.name,
                )
                continue

            status = response.status_code

            if status in (408, 429) or 500 <= status <= 599:
                delay = retry_delay(response)
                if status in TRANSIENT_STATUSES:
                    delay = min(delay, TRANSIENT_COOLDOWN_SECONDS)

                _cooldowns[cooldown_key] = (
                    time.monotonic() + delay,
                    status,
                )

                failure_statuses.append(status)
                failure_reasons.append(f"{provider.name}: {_reason(status)}")

                logger.warning(
                    "BD AI failover: provider=%s status=%s",
                    provider.name,
                    status,
                )

                continue

            # Do not bypass provider security or request errors.
            if not response.is_success:
                raise HTTPException(
                    status_code=(
                        503 if status in (401, 403, 404)
                        else 502
                    ),
                    detail=f"{provider.name} could not process the request.",
                )

            # Invalid, blocked or out-of-scope responses
            # must not trigger another provider.
            result = validate(provider, response)

            _cooldowns.pop(cooldown_key, None)

            _last_provider.set({
                "provider": provider.name,
                "model": provider.model,
            })

            logger.info(
                "BD AI success: provider=%s model=%s",
                provider.name,
                provider.model,
            )

            return result

    if failure_statuses and all(
        status == 429 for status in failure_statuses
    ):
        raise HTTPException(
            status_code=429,
            detail=(
                "All available AI providers reached their request limits "
                f"({'; '.join(failure_reasons)}). Retry in about a minute."
            ),
        )

    raise HTTPException(
        status_code=503,
        detail=(
            "All BD AI providers are temporarily unavailable"
            + (f" ({'; '.join(failure_reasons)})" if failure_reasons else "")
            + ". Retry in a moment."
        ),
    )


async def request_analysis(prompt_data, instruction, schema):
    return await request_json(
        prompt_data,
        instruction,
        schema,
        validate=validate_response,
    )


async def request_structured(
    prompt_data,
    instruction,
    schema,
    model,
    *,
    max_output_tokens=None,
):
    """Request a structured analysis validated against ``model``."""

    return await request_json(
        prompt_data,
        instruction,
        schema,
        validate=(
            lambda provider, response: validate_structured_response(
                provider, response, model
            )
        ),
        max_output_tokens=max_output_tokens,
    )
