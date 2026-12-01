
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


def build_request(provider, prompt, instruction, schema):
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
                "maxOutputTokens": 3000,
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
            "max_completion_tokens": 4096,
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


def validate_response(provider, response):
    try:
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


async def request_analysis(prompt_data, instruction, schema):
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

    async with httpx.AsyncClient(timeout=timeout) as client:
        for provider in providers:
            cooldown_key = (provider.name, provider.model)

            until, last_status = _cooldowns.get(
                cooldown_key, (0, 503)
            )

            if time.monotonic() < until:
                failure_statuses.append(last_status)
                continue

            url, headers, payload = build_request(
                provider,
                prompt,
                instruction,
                schema,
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

            except (httpx.RequestError, asyncio.TimeoutError):
                _cooldowns[cooldown_key] = (
                    time.monotonic() + 20,
                    503,
                )

                failure_statuses.append(503)

                logger.warning(
                    "BD AI provider unavailable: %s",
                    provider.name,
                )
                continue

            status = response.status_code

            if status in (408, 429) or 500 <= status <= 599:
                delay = retry_delay(response)

                _cooldowns[cooldown_key] = (
                    time.monotonic() + delay,
                    status,
                )

                failure_statuses.append(status)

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
            result = validate_response(provider, response)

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
            detail="All available AI providers reached their request limits.",
        )

    raise HTTPException(
        status_code=503,
        detail="All BD AI providers are temporarily unavailable.",
    )
