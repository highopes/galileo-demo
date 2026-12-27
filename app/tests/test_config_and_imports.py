"""Offline tests for configuration and import-time behavior."""

from __future__ import annotations

import importlib
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.splunk_ao_langgraph_fsi_agent import observability
from src.splunk_ao_langgraph_fsi_agent.config import Settings, get_settings
from src.splunk_ao_langgraph_fsi_agent.prompt_profiles import resolve_supervisor_prompt


VALID_ENV = {
    "APP_MODEL_PROVIDER": "bailian",
    "APP_MODEL_NAME": "qwen3.7-flash",
    "APP_MODEL_BASE_URL": "https://example.invalid/compatible-mode/v1",
    "APP_MODEL_API_KEY": "test-only-key",
    "MODEL_REQUEST_TIMEOUT": "120",
    "MODEL_MAX_RETRIES": "2",
    "PINECONE_API_KEY": "test-only-pinecone-key",
    "PINECONE_INDEX_NAME": "credit-card-information-qwen-demo",
    "PINECONE_NAMESPACE": "bank-docs",
    "PINECONE_TEXT_FIELD": "chunk_text",
}


class SettingsTests(unittest.TestCase):
    def tearDown(self) -> None:
        get_settings.cache_clear()

    def test_valid_settings(self) -> None:
        with patch.dict(os.environ, VALID_ENV, clear=True):
            settings = Settings.from_env()
        self.assertEqual(settings.app_model_provider, "bailian")
        self.assertEqual(settings.app_model_name, "qwen3.7-flash")
        self.assertEqual(settings.pinecone_namespace, "bank-docs")

    def test_unknown_provider_is_rejected(self) -> None:
        invalid = {**VALID_ENV, "APP_MODEL_PROVIDER": "automatic"}
        with patch.dict(os.environ, invalid, clear=True):
            with self.assertRaisesRegex(ValueError, "APP_MODEL_PROVIDER"):
                Settings.from_env()


    def test_model_endpoint_scheme_and_host_rules(self) -> None:
        accepted = [
            "https://example.invalid/v1",
            "http://gateway.ai-gateway.svc.cluster.local/v1",
            "http://gateway.ai-gateway.svc.cluster.local:8080/v1",
        ]
        rejected = [
            "http://example.invalid/v1",
            "http://x.svc.cluster.local.evil.com/v1",
            "http://x.ns.svc.cluster.local@evil.com/v1",
            "http://evil.com/x.ns.svc.cluster.local",
            "http://evil.com\\.ns.svc.cluster.local/v1",
            "http://svc.cluster.local/v1",
            "https:///v1",
        ]
        for url in accepted:
            with self.subTest(url=url), patch.dict(os.environ, {**VALID_ENV, "APP_MODEL_BASE_URL": url}, clear=True):
                self.assertEqual(Settings.from_env().app_model_base_url, url)
        for url in rejected:
            with self.subTest(url=url), patch.dict(os.environ, {**VALID_ENV, "APP_MODEL_BASE_URL": url}, clear=True):
                with self.assertRaisesRegex(ValueError, "APP_MODEL_BASE_URL"):
                    Settings.from_env()


class GatewayHeaderTests(unittest.TestCase):
    """APP_MODEL_GATEWAY_HEADERS adds the chat and agent identity to the real HTTP requests."""

    def tearDown(self) -> None:
        get_settings.cache_clear()

    def identity_headers(self, environment: dict[str, str]) -> dict[str, dict[str, str]]:
        """Run every agent's own model against a stub transport; return its identity headers."""
        from src.splunk_ao_langgraph_fsi_agent.agents import supervisor_agent
        from src.splunk_ao_langgraph_fsi_agent.llm import create_chat_model

        models = {}

        def remember(component_name, *args, **kwargs):
            models[component_name] = create_chat_model(component_name, *args, **kwargs)
            return models[component_name]

        module = "src.splunk_ao_langgraph_fsi_agent.agents."
        get_settings.cache_clear()
        with (
            patch.dict(os.environ, {**VALID_ENV, "AO_INSTRUMENTATION": "none", **environment}, clear=True),
            patch(module + "supervisor_agent.create_chat_model", remember),
            patch(module + "credit_score_agent.create_chat_model", remember),
            patch(module + "credit_card_information_agent.create_chat_model", remember),
        ):
            supervisor_agent.create_supervisor_agent("improved", "chat-1")
        seen = {}
        for name, model in models.items():
            with patch("httpx.Client.send", side_effect=RuntimeError("stop")) as send:
                with self.assertRaises(Exception):
                    model.bind(timeout=1).with_config(max_retries=0).invoke("hello")
            headers = send.call_args.args[0].headers
            seen[name] = {key: headers[key] for key in ("x-session-id", "x-agent-id") if key in headers}
        return seen

    def test_no_identity_header_by_default(self) -> None:
        for environment in ({}, {"APP_MODEL_GATEWAY_HEADERS": "false"}):
            with self.subTest(environment=environment):
                self.assertEqual(set(map(str, self.identity_headers(environment).values())), {"{}"})

    def test_every_agent_sends_its_name_and_the_chat(self) -> None:
        self.assertEqual(
            self.identity_headers({"APP_MODEL_GATEWAY_HEADERS": "true"}),
            {
                "Supervisor": {"x-session-id": "chat-1", "x-agent-id": "brahe-bank-supervisor-agent"},
                "Credit Card Agent": {"x-session-id": "chat-1", "x-agent-id": "credit-card-agent"},
                "Credit Score Agent": {"x-session-id": "chat-1", "x-agent-id": "credit-score-agent"},
            },
        )

    def test_other_values_are_rejected(self) -> None:
        with patch.dict(os.environ, {**VALID_ENV, "APP_MODEL_GATEWAY_HEADERS": "yes"}, clear=True):
            with self.assertRaisesRegex(ValueError, "APP_MODEL_GATEWAY_HEADERS"):
                Settings.from_env()


class InstrumentationSwitchTests(unittest.TestCase):
    AO_ENV = {
        "SPLUNK_AO_CONSOLE_URL": "https://console.example.invalid",
        "SPLUNK_AO_API_URL": "https://api.example.invalid:8088",
        "SPLUNK_AO_API_KEY": "test-only-ao-key",
        "SPLUNK_AO_PROJECT": "test-project",
        "SPLUNK_AO_AGENT_STREAM": "test-stream",
    }

    def run_python(self, code: str, environment: dict[str, str]) -> subprocess.CompletedProcess[str]:
        base = {name: os.environ[name] for name in ("PATH", "HOME") if name in os.environ}
        return subprocess.run(
            [sys.executable, "-c", code],
            cwd=Path(__file__).resolve().parents[1],
            env={**base, "PYTHONDONTWRITEBYTECODE": "1", **environment},
            capture_output=True,
            text=True,
            timeout=180,
        )

    def test_none_never_loads_the_sdk(self) -> None:
        code = (
            "import sys, app\n"
            "from src.splunk_ao_langgraph_fsi_agent.observability import start_session\n"
            "assert start_session('custom', 'id') == []\n"
            "print(sorted({m.split('.')[0] for m in sys.modules} & {'splunk_ao', 'galileo_core'}))"
        )
        result = self.run_python(code, {**VALID_ENV, "AO_INSTRUMENTATION": "none"})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.splitlines()[-1], "[]")

    def test_unset_is_direct_and_other_values_stop_the_app(self) -> None:
        code = "import sys, app; print('splunk_ao' in sys.modules)"
        result = self.run_python(code, VALID_ENV)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.splitlines()[-1], "True")
        for value in ("gateway", ""):
            with self.subTest(value=value):
                result = self.run_python(code, {**VALID_ENV, "AO_INSTRUMENTATION": value})
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("AO_INSTRUMENTATION must be", result.stderr)

    def test_otlp_endpoint_override(self) -> None:
        code = (
            "from src.splunk_ao_langgraph_fsi_agent.observability import configure\n"
            "configure()\n"
            "from splunk_ao.deployment import StandaloneConfig\n"
            "from splunk_ao.exporter.config import RoutingAttrs\n"
            "from splunk_ao.exporter.standalone import build_standalone_exporter\n"
            "routing = RoutingAttrs(project_name='p', agent_stream_name='s')\n"
            "seen = {}\n"
            "build_standalone_exporter(StandaloneConfig.from_env(), routing,"
            " _exporter_factory=lambda **kwargs: seen.update(kwargs))\n"
            "print(seen['endpoint'])\n"
            "print(seen['headers'].get('Splunk-AO-API-Key'))"
        )
        override = "https://ingest.example.invalid:8081/otel/v1/traces"
        for environment, expected in (
            (self.AO_ENV, "https://api.example.invalid:8088/otel/v1/traces"),
            ({**self.AO_ENV, "AO_OTLP_ENDPOINT": override}, override),
        ):
            with self.subTest(expected=expected):
                result = self.run_python(code, environment)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout.splitlines()[-2:], [expected, "test-only-ao-key"])

    def test_ao_failure_does_not_stop_the_chat(self) -> None:
        from splunk_ao import splunk_ao_context

        with patch.dict(os.environ, {"AO_INSTRUMENTATION": "direct"}):
            with patch.object(splunk_ao_context, "start_session", side_effect=RuntimeError("AO is down")):
                self.assertEqual(observability.start_session("custom", "id"), [])


class ImportSideEffectTests(unittest.TestCase):
    def test_agent_modules_do_not_open_network_connections(self) -> None:
        module_names = [
            "src.splunk_ao_langgraph_fsi_agent.agents.credit_score_agent",
            "src.splunk_ao_langgraph_fsi_agent.agents.credit_card_information_agent",
            "src.splunk_ao_langgraph_fsi_agent.agents.supervisor_agent",
        ]
        for name in module_names:
            sys.modules.pop(name, None)
        with patch("socket.create_connection", side_effect=AssertionError("network attempted during import")):
            for name in module_names:
                importlib.import_module(name)


class SupervisorPromptProfileTests(unittest.TestCase):
    def test_baseline_remains_deliberately_incomplete(self) -> None:
        with patch.dict(os.environ, {"SUPERVISOR_PROMPT_PROFILE": "baseline"}, clear=True):
            profile, prompt = resolve_supervisor_prompt()
        self.assertEqual(profile, "baseline")
        self.assertIn("credit card information agent", prompt)
        self.assertNotIn("credit score agent", prompt)
        self.assertIn("Because credit-score handling is not documented", prompt)
        self.assertIn("make exactly one handoff", prompt)

    def test_improved_documents_the_credit_score_capability(self) -> None:
        with patch.dict(os.environ, {"SUPERVISOR_PROMPT_PROFILE": "improved"}, clear=True):
            profile, prompt = resolve_supervisor_prompt()
        self.assertEqual(profile, "improved")
        self.assertIn("credit score agent. Use this to get the users credit score.", prompt)

    def test_custom_prompt_can_be_loaded_from_a_file(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            prompt_file = Path(directory) / "prompt.txt"
            prompt_file.write_text("Route test requests to the test agent.", encoding="utf-8")
            environment = {
                "SUPERVISOR_PROMPT_PROFILE": "custom",
                "SUPERVISOR_PROMPT_CUSTOM_FILE": str(prompt_file),
            }
            with patch.dict(os.environ, environment, clear=True):
                profile, prompt = resolve_supervisor_prompt()
        self.assertEqual(profile, "custom")
        self.assertEqual(prompt, "Route test requests to the test agent.")

    def test_unknown_prompt_profile_is_rejected(self) -> None:
        with patch.dict(os.environ, {"SUPERVISOR_PROMPT_PROFILE": "unknown"}, clear=True):
            with self.assertRaisesRegex(ValueError, "Unsupported SUPERVISOR_PROMPT_PROFILE"):
                resolve_supervisor_prompt()


if __name__ == "__main__":
    unittest.main()
