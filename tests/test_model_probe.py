"""Saturn 风格六维模型能力体检单测。"""
from __future__ import annotations

import unittest

from trina.llm.base import LLMResponse, LLMStreamEvent, ToolCall
from trina.model_probe import probe_provider_model


class _StubBackend:
    def __init__(
        self,
        *,
        conn=(True, "连接正常"),
        catalog=("gpt-test", "gpt-mini"),
        stream_resp: LLMResponse | None = None,
        tool_resp: LLMResponse | None = None,
        emit_thinking: bool = False,
    ) -> None:
        self._conn = conn
        self._catalog = list(catalog)
        self._stream_resp = stream_resp or LLMResponse(ok=True, text="OK")
        self._tool_resp = tool_resp or LLMResponse(
            ok=True,
            tool_calls=[ToolCall(id="call_1", name="trina_probe_ping", arguments='{"echo":"ok"}')],
        )
        self._emit_thinking = emit_thinking

    def check_connectivity(self):
        return self._conn

    def list_remote_models(self):
        return self._catalog

    def complete_messages(self, messages, *, on_event=None, tools=None, max_tokens=None):
        del messages, max_tokens
        if tools:
            return self._tool_resp
        if on_event is not None:
            on_event(LLMStreamEvent("start"))
            if self._emit_thinking:
                on_event(LLMStreamEvent("thinking_delta", delta="thinking..."))
            if self._stream_resp.ok:
                on_event(LLMStreamEvent("text_delta", delta="OK"))
        return self._stream_resp


class TestModelProbe(unittest.TestCase):
    def test_full_pass_probe_reports_ttft_tools_and_reasoning(self) -> None:
        backend = _StubBackend(emit_thinking=True)
        report = probe_provider_model(
            backend,
            provider_id="deepseek",
            base_url="https://api.deepseek.com/v1",
            model="deepseek-reasoner",
            context_window=128000,
        )
        self.assertTrue(report.ok)
        self.assertTrue(report.connectivity_ok)
        self.assertEqual(report.catalog_count, 2)
        self.assertIsNotNone(report.ttft_ms)
        self.assertTrue(report.native_tools_supported)
        self.assertTrue(report.reasoning_detected)
        text = report.format_report()
        self.assertIn("连通与鉴权", text)
        self.assertIn("SSE 与延迟", text)
        self.assertIn("支持原生 Tool Calling", text)
        self.assertIn("reasoning_content", text)
        self.assertIn("模型验证通过", report.format_brief())

    def test_probe_warns_when_native_tools_unsupported(self) -> None:
        backend = _StubBackend(
            tool_resp=LLMResponse(ok=False, error="HTTP 400: does not support tools"),
        )
        report = probe_provider_model(backend, provider_id="relay", model="relay-chat")
        self.assertTrue(report.ok)
        self.assertFalse(report.native_tools_supported)
        self.assertTrue(any("tool_protocol=json" in tip for tip in report.suggestions))
        self.assertIn("Tools ⚠", report.format_brief())

    def test_probe_diagnoses_401_and_missing_v1_404(self) -> None:
        r401 = probe_provider_model(
            _StubBackend(conn=(False, "HTTP 401"), stream_resp=LLMResponse(ok=False, error="HTTP 401 unauthorized")),
            base_url="https://api.example.com/v1",
            model="m1",
        )
        self.assertFalse(r401.ok)
        self.assertTrue(any("API Key" in tip for tip in r401.suggestions))

        r404 = probe_provider_model(
            _StubBackend(conn=(False, "HTTP 404"), stream_resp=LLMResponse(ok=False, error="HTTP 404 not found")),
            base_url="https://relay.example.com",
            model="m2",
        )
        self.assertFalse(r404.ok)
        self.assertTrue(any("/v1" in tip for tip in r404.suggestions))


if __name__ == "__main__":
    unittest.main()
