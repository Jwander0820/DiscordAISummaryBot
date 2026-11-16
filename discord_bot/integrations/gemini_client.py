from __future__ import annotations

import asyncio
import logging
import os
from typing import Any, Optional

logger = logging.getLogger("discord_digest_bot")

try:
    from google import genai
    from google.genai import types as genai_types
except ImportError:  # pragma: no cover - depends on deployed optional package
    genai = None
    genai_types = None


GEMINI_API_KEY = os.environ.get("GOOGLE_GENAI_API_KEY")

GEMINI_BUSY_MESSAGE = "SERN 目前忙線中，觀測世界線的人太多了。請稍後再試一次。"
GEMINI_RATE_LIMIT_MESSAGE = "SERN 收到的請求太多了，請稍後再試一次。"
GEMINI_TIMEOUT_MESSAGE = "SERN 的回應超時了，請稍後再試一次。"
GEMINI_ERROR_MESSAGE = "SERN 暫時無法連上 AI 服務，請稍後再試一次。"

# Upper bound for one model request. Long summaries legitimately take a while, so this
# only stops a request that hangs; the history commands hold their channel queue meanwhile.
GEMINI_REQUEST_TIMEOUT_SECONDS = 300.0


class GeminiRequestTimeout(TimeoutError):
    """One Gemini request exceeded ``GEMINI_REQUEST_TIMEOUT_SECONDS``."""

SUMMARY_MODEL_NAMES = (
    "gemini-3.8-flash",
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
)
ROLE_MODEL_NAMES = (
    "gemini-3.5-flash-lite",
    "gemini-3.8-flash",
    "gemini-3.1-flash-lite",
)


def _error_status_code(exc: Exception) -> Optional[int]:
    """Best-effort extraction across google-genai error versions."""
    for value in (
        getattr(exc, "code", None),
        getattr(exc, "status_code", None),
        getattr(getattr(exc, "response", None), "status_code", None),
    ):
        try:
            if value is not None:
                return int(value)
        except (TypeError, ValueError):
            continue
    return None


def gemini_user_message(exc: Exception) -> Optional[str]:
    """Return a safe Discord message when an exception came from Gemini."""
    if isinstance(exc, GeminiRequestTimeout):
        return GEMINI_TIMEOUT_MESSAGE
    status_code = _error_status_code(exc)
    error_text = str(exc).upper()
    error_module = exc.__class__.__module__
    is_gemini_error = error_module.startswith("google.genai") or status_code is not None

    if not is_gemini_error:
        return None
    if status_code == 503 or "UNAVAILABLE" in error_text or "HIGH DEMAND" in error_text:
        return GEMINI_BUSY_MESSAGE
    if status_code == 429 or "RESOURCE_EXHAUSTED" in error_text:
        return GEMINI_RATE_LIMIT_MESSAGE
    if status_code == 504 or "DEADLINE_EXCEEDED" in error_text or "TIMEOUT" in error_text:
        return GEMINI_TIMEOUT_MESSAGE
    return GEMINI_ERROR_MESSAGE


def _is_gemini_busy_error(exc: Exception) -> bool:
    """Return whether a Gemini request can safely move to the next model."""
    status_code = _error_status_code(exc)
    error_text = str(exc).upper()
    error_module = exc.__class__.__module__
    is_gemini_error = error_module.startswith("google.genai") or status_code is not None
    return is_gemini_error and (
        status_code == 503 or "UNAVAILABLE" in error_text or "HIGH DEMAND" in error_text
    )


class GeminiAsyncModel:
    """Async Gemini adapter with ordered failover for temporary model overloads."""

    def __init__(
        self,
        client: Any,
        model_name: str,
        fallback_model_names: tuple[str, ...] = (),
    ) -> None:
        self.client = client
        self.model_name = model_name
        self.model_names = tuple(dict.fromkeys((model_name, *fallback_model_names)))

    async def generate_content_async(self, contents: Any, generation_config: Optional[Any] = None) -> Any:
        normalized_contents = _normalize_contents(contents)
        config = _normalize_generation_config(generation_config)

        for index, model_name in enumerate(self.model_names):
            kwargs = {
                "model": model_name,
                "contents": normalized_contents,
            }
            if config is not None:
                kwargs["config"] = config

            try:
                return await asyncio.wait_for(
                    self.client.aio.models.generate_content(**kwargs), GEMINI_REQUEST_TIMEOUT_SECONDS)
            except asyncio.TimeoutError as exc:
                # A hang is not a busy signal; waiting again on every fallback model would triple it.
                raise GeminiRequestTimeout(
                    f"Gemini request exceeded {GEMINI_REQUEST_TIMEOUT_SECONDS:g}s: model={model_name}") from exc
            except Exception as exc:
                has_fallback = index + 1 < len(self.model_names)
                if not has_fallback or not _is_gemini_busy_error(exc):
                    raise

                next_model = self.model_names[index + 1]
                logger.warning(
                    "Gemini model %s is temporarily unavailable; falling back to %s.",
                    model_name,
                    next_model,
                )

        raise RuntimeError("Gemini model failover chain was unexpectedly empty.")


def _normalize_contents(contents: Any) -> Any:
    """Convert the legacy google-generativeai chat shape into a simple GenAI contents string."""
    if isinstance(contents, str):
        return contents
    if not isinstance(contents, list):
        return contents

    blocks = []
    for item in contents:
        if not isinstance(item, dict):
            blocks.append(str(item))
            continue

        role = str(item.get("role") or "user").strip().lower()
        label = "System" if role in {"model", "system"} else "User"
        parts = item.get("parts") or []
        if not isinstance(parts, list):
            parts = [parts]

        texts = []
        for part in parts:
            if isinstance(part, str):
                texts.append(part)
            elif isinstance(part, dict) and "text" in part:
                texts.append(str(part["text"]))
            else:
                texts.append(str(part))
        if texts:
            blocks.append(f"{label}:\n" + "\n".join(texts))

    return "\n\n".join(blocks)


def _normalize_generation_config(generation_config: Optional[Any]) -> Optional[Any]:
    if generation_config is None:
        return None
    if isinstance(generation_config, dict):
        if genai_types is not None and hasattr(genai_types, "GenerateContentConfig"):
            return genai_types.GenerateContentConfig(**generation_config)
        return dict(generation_config)

    temperature = getattr(generation_config, "temperature", None)

    if temperature is None:
        return generation_config

    if genai_types is not None and hasattr(genai_types, "GenerateContentConfig"):
        return genai_types.GenerateContentConfig(temperature=temperature)
    return {"temperature": temperature}


def _create_models() -> tuple[Optional[GeminiAsyncModel], Optional[GeminiAsyncModel]]:
    if not GEMINI_API_KEY:
        logger.warning("WARNING: GOOGLE_GENAI_API_KEY environment variable not set. Summarization will fail.")
        return None, None

    if genai is None:
        logger.error("google-genai package is not installed. Summarization might fail.")
        return None, None

    try:
        client = genai.Client(api_key=GEMINI_API_KEY)
        summary_model = GeminiAsyncModel(
            client,
            SUMMARY_MODEL_NAMES[0],
            SUMMARY_MODEL_NAMES[1:],
        )
        logger.info("Initialized Gemini Models: %s", " -> ".join(summary_model.model_names))

        cloud_role_model = GeminiAsyncModel(
            client,
            ROLE_MODEL_NAMES[0],
            ROLE_MODEL_NAMES[1:],
        )
        logger.info("Initialized Gemini Role Models: %s", " -> ".join(cloud_role_model.model_names))
        return summary_model, cloud_role_model
    except Exception as exc:
        logger.error("Error initializing Gemini model: %s. Summarization might fail.", exc)
        return None, None


gemini_model, role_model = _create_models()
