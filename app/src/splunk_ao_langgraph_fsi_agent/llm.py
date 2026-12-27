"""OpenAI-compatible model factory shared by every agent."""

from __future__ import annotations

from typing import Any

from langchain_openai import ChatOpenAI

from .config import Settings, get_settings


def create_chat_model(
    component_name: str,
    settings: Settings | None = None,
    *,
    agent_name: str = "",
    session_id: str | None = None,
) -> ChatOpenAI:
    """Create a configured chat model without provider-specific credentials.

    With APP_MODEL_GATEWAY_HEADERS=true, every request tells an AI gateway which chat and
    which agent it belongs to. By default no extra header is sent.
    """
    resolved = settings or get_settings()
    options: dict[str, Any] = {}
    if resolved.model_gateway_headers:
        identity = {"X-Session-ID": session_id, "X-Agent-Id": agent_name}
        options["default_headers"] = {name: value for name, value in identity.items() if value}
    return ChatOpenAI(
        model=resolved.app_model_name,
        base_url=resolved.app_model_base_url,
        api_key=resolved.app_model_api_key,
        timeout=resolved.model_request_timeout_seconds,
        max_retries=resolved.model_max_retries,
        temperature=0,
        name=component_name,
        **options,
    )
