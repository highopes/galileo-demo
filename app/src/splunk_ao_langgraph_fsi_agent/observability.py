"""Optional Splunk AO instrumentation, selected by AO_INSTRUMENTATION.

``none`` never imports the ``splunk_ao`` package. ``direct`` traces with the SDK
and is also the default when the variable is absent, which keeps deployments that
predate the switch unchanged.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from datetime import datetime
from typing import Any, TypeVar
from urllib.parse import urlparse

MODE_NONE = "none"
MODE_DIRECT = "direct"

F = TypeVar("F", bound=Callable[..., Any])


def instrumentation_mode() -> str:
    """Return the configured mode and reject anything other than none or direct."""
    mode = os.getenv("AO_INSTRUMENTATION", MODE_DIRECT).strip().lower()
    if mode not in {MODE_NONE, MODE_DIRECT}:
        raise ValueError(f"AO_INSTRUMENTATION must be 'none' or 'direct', not {mode!r}")
    return mode


def configure() -> str:
    """Validate the configuration at startup and return the active mode."""
    mode = instrumentation_mode()
    if mode == MODE_DIRECT:
        _apply_otlp_endpoint()
    return mode


def _apply_otlp_endpoint() -> None:
    """Send OTLP spans to AO_OTLP_ENDPOINT instead of the SDK's <API URL>/otel/v1/traces.

    splunk-ao 0.4.0 has one URL for management calls and OTLP export, while the
    in-cluster AO serves them from two Services. It passes the endpoint explicitly
    to the exporter, so OTEL_EXPORTER_OTLP_* cannot override it. This relies on an
    SDK internal: re-check it when upgrading splunk-ao.
    """
    endpoint = os.getenv("AO_OTLP_ENDPOINT", "").strip()
    if not endpoint:
        return
    parsed = urlparse(endpoint)
    if parsed.scheme != "https" or not parsed.hostname:
        raise ValueError("AO_OTLP_ENDPOINT must be a valid HTTPS URL")

    from splunk_ao.deployment import StandaloneConfig

    if not isinstance(getattr(StandaloneConfig, "otlp_endpoint", None), property):
        raise RuntimeError("This splunk-ao version does not support the AO_OTLP_ENDPOINT override")
    StandaloneConfig.otlp_endpoint = property(lambda _self: endpoint)  # type: ignore[assignment]


def start_session(prompt_profile: str, external_id: str) -> list[Any]:
    """Start one AO session and return the LangChain callbacks that trace it.

    The callback must be created in the same context as the session. AO failures
    are reported but never stop the chat.
    """
    if instrumentation_mode() == MODE_NONE:
        return []
    try:
        from splunk_ao import splunk_ao_context
        from splunk_ao.handlers.langchain import SplunkAOAsyncCallback

        current_time = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        session_name = f"FSI Agent [{prompt_profile}] - {current_time}"
        splunk_ao_context.start_session(name=session_name, external_id=external_id)
        callback = SplunkAOAsyncCallback()
        print(f"✅ Splunk AO session started: {session_name}")
        return [callback]
    except Exception as e:
        print(f"❌ Failed to start Splunk AO session: {str(e)}")
        return []


def retriever_span(func: F) -> F:
    """Trace a retrieval function as a retriever span, or return it unchanged for none."""
    if instrumentation_mode() == MODE_NONE:
        return func
    from splunk_ao import log

    return log(span_type="retriever")(func)
