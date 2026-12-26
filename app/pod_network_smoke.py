"""Run sanitized outbound checks from the deployed application Pod."""

from __future__ import annotations

import json
import os
import socket
import ssl
import sys
import urllib.error
import urllib.request
from urllib.parse import urlparse

from pinecone import Pinecone

from src.splunk_ao_langgraph_fsi_agent.observability import MODE_NONE, instrumentation_mode


def required(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value or value == "ReplaceMe":
        raise RuntimeError(f"{name} is missing")
    return value


def dns_check(label: str, url: str) -> None:
    host = urlparse(url).hostname
    if not host:
        raise RuntimeError(f"{label} URL has no hostname")
    socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    print(f"{label} DNS: PASS")


def https_get(label: str, url: str, headers: dict[str, str] | None = None) -> bytes:
    scheme = (urlparse(url).scheme or "").upper()
    request = urllib.request.Request(url, headers=headers or {}, method="GET")
    try:
        with urllib.request.urlopen(request, timeout=30, context=ssl.create_default_context()) as response:
            print(f"{label} {scheme}: PASS ({response.status})")
            return response.read()
    except urllib.error.HTTPError as exc:
        if label == "Splunk AO console" and exc.code in {401, 403}:
            print(f"{label} HTTPS: PASS ({exc.code}, reachable and access-controlled)")
            return b""
        raise


def check_not_instrumented() -> None:
    """Prove that this environment gives the application no path to Splunk AO."""
    leaked = sorted(
        name for name in os.environ if name.startswith(("SPLUNK_AO_", "GALILEO_")) or name == "AO_OTLP_ENDPOINT"
    )
    if leaked:
        raise RuntimeError(f"AO variables are set although instrumentation is off: {', '.join(leaked)}")
    print("No Splunk AO variables: PASS")

    import app  # noqa: F401

    loaded = sorted(name for name in sys.modules if name.split(".")[0] in {"splunk_ao", "galileo_core"})
    if loaded:
        raise RuntimeError(f"The application loaded the Splunk AO SDK although instrumentation is off: {loaded[0]}")
    print("Splunk AO SDK not loaded: PASS")


def check_internal_ao(otlp_endpoint: str) -> None:
    """Check the in-cluster AO Services. The Console is public and not reachable from here."""
    api_url = required("SPLUNK_AO_API_URL").rstrip("/")
    ingest = urlparse(otlp_endpoint)
    dns_check("Splunk AO API", api_url)
    dns_check("Splunk AO ingest", otlp_endpoint)
    https_get("Splunk AO API", f"{api_url}/healthcheck")
    https_get("Splunk AO ingest", f"{ingest.scheme}://{ingest.netloc}/ingest/healthz")


def main() -> int:
    mode = instrumentation_mode()
    otlp_endpoint = os.environ.get("AO_OTLP_ENDPOINT", "").strip()
    uses_console = mode != MODE_NONE and not otlp_endpoint

    model_base = required("APP_MODEL_BASE_URL").rstrip("/")
    dns_check("Application model", model_base)
    if uses_console:
        console_url = required("SPLUNK_AO_CONSOLE_URL")
        dns_check("Splunk AO console", console_url)
    dns_check("Pinecone control plane", "https://api.pinecone.io")

    payload = https_get(
        "Application model",
        f"{model_base}/models",
        {"Authorization": f"Bearer {required('APP_MODEL_API_KEY')}"},
    )
    models = json.loads(payload).get("data", [])
    configured_model = required("APP_MODEL_NAME")
    if not any(item.get("id") == configured_model for item in models if isinstance(item, dict)):
        raise RuntimeError("Configured application model is not advertised by the endpoint")
    print("Application model identity: PASS")

    result = Pinecone(api_key=required("PINECONE_API_KEY")).Index(required("PINECONE_INDEX_NAME")).search(
        namespace=required("PINECONE_NAMESPACE"),
        query={"inputs": {"text": "Orbit Credit Card cashback"}, "top_k": 1},
        fields=[required("PINECONE_TEXT_FIELD")],
    )
    payload = result.to_dict() if hasattr(result, "to_dict") else result
    if not payload.get("result", {}).get("hits"):
        raise RuntimeError("Pinecone search returned no hits")
    print("Pinecone integrated text search: PASS")

    if uses_console:
        https_get("Splunk AO console", console_url)
        print("ACK outbound network validation: PASS")
        return 0
    if mode == MODE_NONE:
        check_not_instrumented()
    else:
        check_internal_ao(otlp_endpoint)
    print(f"Outbound network validation ({mode}): PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
