"""商用级断连重试单测：分类、Retry-After、传输层重连、ChatAgent 流中断连恢复与可取消等待。"""
from __future__ import annotations

import ssl
import tempfile
import threading
import unittest
from contextlib import contextmanager
from email.utils import formatdate
from pathlib import Path
from unittest import mock

from trina.brain.chat import ChatAgent
from trina.brain.failure import (
    classify_llm_response,
    compute_retry_delay,
    decide_after_failure,
    parse_retry_after,
)
from trina.config import TrinaConfig
from trina.llm.base import LLMBackend, LLMConfig, LLMResponse, LLMStreamEvent
from trina.scope import ModelStreamTransport
from trina.tools.registry import ToolRegistry


class _FlakyBackend(LLMBackend):
    name = "openai"
    supports_native_tools = True

    def __init__(self, responses: list[LLMResponse], *, partial_delta_on_first: str = "") -> None:
        super().__init__(LLMConfig(backend="openai", model="test-model"))
        self._responses = list(responses)
        self._partial_delta_on_first = partial_delta_on_first
        self.calls: list[list[dict]] = []

    def complete(self, system: str, user: str, **kwargs) -> LLMResponse:
        return self.complete_messages([{"role": "system", "content": system}, {"role": "user", "content": user}], **kwargs)

    def complete_messages(self, messages, **kwargs) -> LLMResponse:
        idx = len(self.calls)
        self.calls.append([dict(m) for m in messages])
        on_event = kwargs.get("on_event")
        if idx == 0 and self._partial_delta_on_first and on_event is not None:
            on_event(LLMStreamEvent("start"))
            on_event(LLMStreamEvent("text_delta", delta=self._partial_delta_on_first))
        return self._responses[min(idx, len(self._responses) - 1)]


class TestReconnectRetry(unittest.TestCase):
    def test_parse_retry_after_and_backoff_jitter(self) -> None:
        self.assertEqual(parse_retry_after("3"), 3.0)
        self.assertEqual(parse_retry_after("0.1"), 0.5)
        self.assertEqual(parse_retry_after("999"), 60.0)
        self.assertIsNone(parse_retry_after("not-a-date"))

        future_date = formatdate(timeval=1_700_000_010.0, usegmt=True)
        self.assertEqual(parse_retry_after(future_date, now=1_700_000_000.0), 10.0)

        self.assertEqual(compute_retry_delay(1, retry_after=4.5), 4.5)
        for attempt, ceiling in ((1, 1.0), (2, 2.0), (3, 4.0), (6, 30.0)):
            delay = compute_retry_delay(attempt, base=1.0, cap=30.0)
            self.assertGreaterEqual(delay, 0.75 * ceiling)
            self.assertLessEqual(delay, ceiling)

    def test_classify_disconnect_and_non_retryable_errors(self) -> None:
        self.assertEqual(classify_llm_response(LLMResponse(ok=False, error="HTTP 429 rate_limit_exceeded")), "run_failure")
        self.assertEqual(classify_llm_response(LLMResponse(ok=False, error="HTTP 529 overloaded")), "run_failure")
        self.assertEqual(classify_llm_response(LLMResponse(ok=False, error="流式响应结束时工具调用参数不完整")), "run_failure")
        self.assertEqual(classify_llm_response(LLMResponse(ok=False, error="IncompleteRead(0 bytes read)")), "run_failure")
        self.assertEqual(classify_llm_response(LLMResponse(ok=False, error="HTTP 401 unauthorized")), "permission_denied")
        self.assertEqual(classify_llm_response(LLMResponse(ok=False, error="HTTP 404 model_not_found")), "blocked")
        self.assertEqual(classify_llm_response(LLMResponse(ok=False, error="cancelled", finish_reason="retry_cancelled")), "blocked")
        self.assertEqual(decide_after_failure("run_failure", attempt=4), "continue")
        self.assertEqual(decide_after_failure("run_failure", attempt=5), "stop")
        self.assertEqual(decide_after_failure("blocked", attempt=0), "stop")

    def test_transport_retries_connection_reset_and_ssl_eof_but_not_cert_error(self) -> None:
        transport = ModelStreamTransport()
        self.assertTrue(transport._is_transient_disconnect(ConnectionResetError("reset by peer")))
        self.assertTrue(transport._is_transient_disconnect(ssl.SSLEOFError("EOF occurred")))
        self.assertFalse(transport._is_transient_disconnect(ssl.SSLCertVerificationError("bad cert")))

        attempts = {"count": 0}
        pool_cleared = {"count": 0}

        class _FakePool:
            def clear(self):
                pool_cleared["count"] += 1

        transport._pool = _FakePool()

        @contextmanager
        def fake_open_once(request, timeout, timing):
            attempts["count"] += 1
            if attempts["count"] == 1:
                raise ConnectionResetError("connection reset")
            yield "ok-stream"

        retries: list[tuple[int, float, int]] = []
        with mock.patch.object(transport, "_open_once", side_effect=fake_open_once), \
                mock.patch("trina.scope.time.sleep"):
            with transport.open("req", 5.0, {}, on_retry=lambda a, d, l: retries.append((a, d, l))) as resp:
                self.assertEqual(resp, "ok-stream")
        self.assertEqual(attempts["count"], 2)
        self.assertEqual(pool_cleared["count"], 1)
        self.assertEqual(len(retries), 1)

    def test_chat_agent_recovers_from_mid_stream_disconnect_without_duplicate_messages(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = TrinaConfig.load().with_overrides(
                run__workspace=str(Path(tmp) / "runs"),
                audit__dir=str(Path(tmp) / "audit"),
            )
            backend = _FlakyBackend(
                [
                    LLMResponse(ok=False, error="请求失败: IncompleteRead(12 bytes read)"),
                    LLMResponse(ok=False, error="HTTP 429 rate_limit_exceeded", retry_after=1.5),
                    LLMResponse(ok=True, text="恢复后的完整回答。"),
                ],
                partial_delta_on_first="半截断流乱",
            )
            events: list[tuple[str, dict]] = []
            chat = ChatAgent(
                cfg,
                registry=ToolRegistry([]),
                backend=backend,
                on_event=lambda ev: events.append((ev.kind, dict(ev.payload))),
            )
            self.addCleanup(chat.close)
            with mock.patch("trina.brain.chat.time.sleep"), mock.patch.object(chat, "_start_title"):
                reply = chat.ask("帮我总结下")
            self.assertEqual(reply, "恢复后的完整回答。")
            self.assertEqual(len(backend.calls), 3)
            # 重试不重复追加 user 消息，保护 KV Cache
            self.assertEqual(len(backend.calls[0]), len(backend.calls[1]))
            self.assertEqual(len(backend.calls[1]), len(backend.calls[2]))
            retry_events = [p for k, p in events if k == "model.retry"]
            self.assertEqual(len(retry_events), 2)
            self.assertEqual(retry_events[1]["delay"], 1.5)

    def test_chat_agent_stops_immediately_on_401_and_honors_stop_event(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = TrinaConfig.load().with_overrides(
                run__workspace=str(Path(tmp) / "runs"),
                audit__dir=str(Path(tmp) / "audit"),
            )
            backend_401 = _FlakyBackend([LLMResponse(ok=False, error="HTTP 401 unauthorized")])
            chat1 = ChatAgent(cfg, registry=ToolRegistry([]), backend=backend_401)
            self.addCleanup(chat1.close)
            chat1.ask("hi")
            self.assertEqual(len(backend_401.calls), 1)

            stop_event = threading.Event()
            backend_503 = _FlakyBackend([LLMResponse(ok=False, error="HTTP 503 service unavailable")])
            chat2 = ChatAgent(
                cfg,
                registry=ToolRegistry([]),
                backend=backend_503,
                stop_event=stop_event,
                on_event=lambda ev: stop_event.set() if ev.kind == "model.retry" else None,
            )
            self.addCleanup(chat2.close)
            chat2.ask("hi")
            # 收到 model.retry 退避事件时触发 stop_event，立刻退出不再发起第二次请求
            self.assertEqual(len(backend_503.calls), 1)


if __name__ == "__main__":
    unittest.main()
