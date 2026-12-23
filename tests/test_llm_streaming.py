"""标准消息、SSE 完整性、缓存前缀及终端增量输出的回归。"""
from __future__ import annotations

import io
from contextlib import nullcontext
import json
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from trina.brain.chat import ChatAgent
from trina.config import LLMConfig, TrinaConfig
from trina.llm import LLMResponse, LLMStreamEvent
from trina.llm.openai_backend import OpenAICompatBackend
from trina.llm.replay_backend import ReplayBackend
from trina.scope import _ModelStreamResponse
from trina.tools.registry import ToolRegistry


def sse(*events):
    return io.BytesIO("".join(
        f"data: {json.dumps(event, ensure_ascii=False) if isinstance(event, dict) else event}\n\n"
        for event in events
    ).encode("utf-8"))


class StreamingTests(unittest.TestCase):
    def test_disconnect_before_response_retries_then_returns_success_or_final_error(self):
        from trina.events import ModelEventStream

        wire = b'data: {"choices":[{"delta":{"content":"OK"},"finish_reason":"stop"}]}\n\ndata: [DONE]\n\n'
        for failures in (2, 3):
            with self.subTest(failures=failures):
                requests = []

                class Handler(BaseHTTPRequestHandler):
                    def log_message(self, *_):
                        pass

                    def do_POST(self):
                        requests.append(self.rfile.read(int(self.headers["Content-Length"])))
                        self.close_connection = True
                        if len(requests) <= failures:
                            return
                        self.send_response(200)
                        self.send_header("Content-Type", "text/event-stream")
                        self.send_header("Content-Length", str(len(wire)))
                        self.end_headers()
                        self.wfile.write(wire)

                with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
                    serving = threading.Thread(target=server.serve_forever, daemon=True)
                    serving.start()
                    try:
                        backend = OpenAICompatBackend(
                            LLMConfig(base_url=f"http://127.0.0.1:{server.server_port}/v1", timeout=3),
                            key_override="",
                        )
                        events = []
                        stream = ModelEventStream(lambda kind, **payload: events.append((kind, payload)))
                        with patch.dict("os.environ", {"no_proxy": "127.0.0.1"}):
                            result = backend.complete_messages([{"role": "user", "content": "hello"}],
                                                               on_event=stream.on_event)
                        stream.finish(result)
                    finally:
                        server.shutdown()
                        serving.join()
                self.assertEqual(len(requests), 3)
                self.assertEqual(len(set(requests)), 1)
                self.assertEqual([(data["attempt"], data["delay"]) for kind, data in events if kind == "model.retry"],
                                 [(1, .25), (2, .75)])
                self.assertEqual(len({data["request_id"] for _, data in events}), 1)
                self.assertEqual(events[-1][0], "model.finished")
                if failures == 2:
                    self.assertTrue(result.ok, result.error)
                    self.assertEqual(result.text, "OK")
                    self.assertNotIn("model.error", [kind for kind, _ in events])
                else:
                    self.assertFalse(result.ok)
                    self.assertIn("自动重连 2 次后仍未收到响应", result.error)
                    self.assertEqual([kind for kind, _ in events].count("model.error"), 1)

    def test_disconnect_after_response_headers_does_not_resend_request(self):
        from http.client import RemoteDisconnected

        class BrokenStream:
            def __iter__(self):
                yield b'data: {"choices":[{"delta":{"content":"partial"}}]}\n'
                yield b"\n"
                raise RemoteDisconnected("stream closed")

        backend = OpenAICompatBackend(LLMConfig(base_url="http://127.0.0.1:9/v1"), key_override="")
        events = []
        with patch.object(backend._stream_transport, "_open_once", return_value=nullcontext(BrokenStream())) as opened:
            result = backend.complete_messages([{"role": "user", "content": "hello"}], on_event=events.append)
        self.assertFalse(result.ok)
        opened.assert_called_once()
        self.assertEqual([event.type for event in events], ["start", "text_delta", "error"])

    def test_interactive_reconnect_uses_configured_count_and_capped_backoff(self):
        from http.client import RemoteDisconnected
        from trina.scope import interactive_model_retries

        for limit in (0, LLMConfig().connection_retries):
            with self.subTest(limit=limit):
                stop, events = threading.Event(), []
                backend = OpenAICompatBackend(LLMConfig(base_url="http://127.0.0.1:9/v1"), key_override="")
                with interactive_model_retries(limit, stop), \
                     patch.object(stop, "wait", return_value=False) as wait, \
                     patch("trina.scope.random.uniform", side_effect=lambda _low, high: high) as jitter, \
                     patch.object(backend._stream_transport, "_open_once",
                                  side_effect=RemoteDisconnected("stream closed")) as opened:
                    result = backend.complete_messages([{"role": "user", "content": "hello"}], on_event=events.append)

                delays = [.5, 1, 2, 4] + [8] * 6 if limit else []
                self.assertEqual(opened.call_count, limit + 1)
                self.assertFalse(result.ok)
                self.assertEqual([call.args[0] for call in wait.call_args_list], delays)
                self.assertEqual([call.args for call in jitter.call_args_list],
                                 [(.75 * delay, delay) for delay in delays])
                self.assertEqual([(event.attempt, event.max_attempts) for event in events if event.type == "retry"],
                                 [(attempt, limit) for attempt in range(1, limit + 1)])

    def _reply_while_connection_is_open(self, status, body, *, api="chat"):
        """模拟网关已回结果但连接保持开启，验证不依赖 EOF。"""
        release, done = threading.Event(), threading.Event()
        results, events = [], []
        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"
            def log_message(self, *_):
                pass

            def do_POST(self):
                self.rfile.read(int(self.headers["Content-Length"]))
                self.send_response(status)
                self.send_header("Content-Type", "text/event-stream" if status == 200 else "application/json")
                self.end_headers()
                self.wfile.write(body)
                self.wfile.flush()
                release.wait(5)
                self.close_connection = True
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        serving = threading.Thread(target=server.serve_forever, daemon=True)
        serving.start()
        backend = OpenAICompatBackend(LLMConfig(api=api, base_url=f"http://127.0.0.1:{server.server_port}/v1", timeout=5),
                                      key_override="private-key")
        def request():
            try:
                results.append(backend.complete_messages([{"role": "user", "content": "你好"}], on_event=events.append))
            finally:
                done.set()
        worker = threading.Thread(target=request)
        try:
            worker.start()
            self.assertTrue(done.wait(2), "收到错误或终止事件后，必须在服务器断开连接前返回")
            self.assertFalse(release.is_set())
        finally:
            release.set()
            worker.join(6)
            server.shutdown()
            server.server_close()
            serving.join(2)
        self.assertEqual(backend.ledger.calls, 1)
        return results[0], events

    def test_http_account_errors_return_without_waiting_for_eof_and_redact_keys(self):
        from trina.brain.failure import classify_llm_response
        for status, code, expected in ((401, "invalid_api_key", "permission_denied"),
                                        (403, "forbidden", "permission_denied"),
                                        (402, "insufficient_balance", "quota_exhausted"),
                                        (429, "insufficient_quota", "quota_exhausted")):
            with self.subTest(status=status):
                wire = json.dumps({"error": {"code": code, "message": "private-key rejected"}}).encode()
                result, events = self._reply_while_connection_is_open(status, wire)
                self.assertFalse(result.ok)
                self.assertIn(f"HTTP {status}", result.error)
                self.assertIn(code, result.error)
                self.assertNotIn("private-key", result.error)
                self.assertEqual(classify_llm_response(result), expected)
                self.assertEqual(events[-1].type, "error")

    def test_http_error_with_stalled_body_still_reports_received_status(self):
        result, _ = self._reply_while_connection_is_open(403, b"")
        self.assertFalse(result.ok)
        self.assertIn("HTTP 403", result.error)

    def test_stream_errors_keep_error_code_and_arrive_before_eof(self):
        for data in ({"error": {"code": "insufficient_quota", "message": "account limit"}},
                     {"error": "余额不足"}, {"type": "error", "code": "insufficient_quota", "message": "account limit"}):
            with self.subTest(data=data):
                wire = f"event: error\ndata: {json.dumps(data, ensure_ascii=False)}\n\n".encode()
                result, events = self._reply_while_connection_is_open(200, wire)
                self.assertFalse(result.ok)
                self.assertEqual(events[-1].type, "error")
                from trina.brain.failure import classify_llm_response
                self.assertEqual(classify_llm_response(result), "quota_exhausted")

    def test_stream_terminal_events_finish_without_waiting_for_eof(self):
        cases = {
            "chat": b'data: {"choices":[{"delta":{"content":"OK"},"finish_reason":"stop"}]}\n\ndata: [DONE]\n\n',
            "anthropic": b'data: {"type":"content_block_delta","delta":{"type":"text_delta","text":"OK"}}\n\ndata: {"type":"message_stop"}\n\n',
            "responses": b'data: {"type":"response.output_text.delta","delta":"OK"}\n\ndata: {"type":"response.completed","response":{}}\n\n',
        }
        for api, wire in cases.items():
            with self.subTest(api=api):
                result, events = self._reply_while_connection_is_open(200, wire, api=api)
                self.assertTrue(result.ok, result.error)
                self.assertEqual(result.text, "OK")
                self.assertEqual(events[-1].type, "done")

    def test_real_http_delivers_delta_before_server_completes_response(self):
        release, first_delta = threading.Event(), threading.Event()
        requests, results = [], []
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_POST(self):
                requests.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                self.wfile.write(b'data: {"choices":[{"delta":{"content":"early"}}]}\n\n')
                self.wfile.flush()
                release.wait(3)
                self.wfile.write(b'data: {"choices":[{"delta":{},"finish_reason":"stop"}]}\n\ndata: [DONE]\n\n')
                self.wfile.flush()
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        serving = threading.Thread(target=server.serve_forever, daemon=True)
        serving.start()
        backend = OpenAICompatBackend(LLMConfig(base_url=f"http://127.0.0.1:{server.server_port}/v1", timeout=5), key_override="")
        def receive(event):
            if event.type == "text_delta":
                first_delta.set()
        worker = threading.Thread(target=lambda: results.append(backend.complete_messages(
            [{"role": "user", "content": "hello"}], on_event=receive)))
        try:
            worker.start()
            self.assertTrue(first_delta.wait(2), "必须在服务器发送终止事件前收到正文")
            self.assertTrue(worker.is_alive())
            self.assertEqual(results, [])
        finally:
            release.set()
            worker.join(5)
            server.shutdown()
            server.server_close()
            serving.join(2)
        self.assertTrue(results[0].ok, results[0].error)
        self.assertEqual(results[0].text, "early")
        self.assertEqual(requests[0]["messages"], [{"role": "user", "content": "hello"}])

    def test_chat_preserves_roles_streams_before_terminal_and_tallies_once(self):
        backend = OpenAICompatBackend(LLMConfig(base_url="https://service.example/v1"), key_override="test")
        messages = [
            {"role": "system", "content": "stable"}, {"role": "user", "content": "first"},
            {"role": "assistant", "content": "answer"}, {"role": "user", "content": "second"},
        ]
        events = []
        body = sse(
            {"choices": [{"delta": {"reasoning_content": "private"}}]},
            {"choices": [{"delta": {"content": "你"}}]},
            {"choices": [{"delta": {"content": "好"}, "finish_reason": "stop"}]},
            {"choices": [], "usage": {"prompt_tokens": 100, "completion_tokens": 2,
                                        "prompt_tokens_details": {"cached_tokens": 60}}}, "[DONE]",
        )
        with patch.object(backend._stream_transport, "open", return_value=nullcontext(_ModelStreamResponse(body, pooled=False))) as send:
            result = backend.complete_messages(messages, on_event=events.append)
        payload = json.loads(send.call_args.args[0].data)
        self.assertEqual(payload["messages"], messages)
        self.assertTrue(payload["stream"])
        self.assertEqual([item.type for item in events], ["start", "thinking_delta", "text_delta", "text_delta", "done"])
        self.assertEqual(result.text, "你好")
        self.assertEqual(result.usage.cache_read_tokens, 60)
        self.assertEqual(backend.ledger.calls, 1)

    def test_native_api_dialects_keep_conversation_structured(self):
        messages = [{"role": "system", "content": "stable"}, {"role": "user", "content": "one"},
                    {"role": "assistant", "content": "two"}, {"role": "user", "content": "three"}]
        cases = [
            ("anthropic", [
                {"type": "message_start", "message": {"usage": {"input_tokens": 10}}},
                {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "OK"}},
                {"type": "message_delta", "usage": {"output_tokens": 2}}, {"type": "message_stop"},
            ]),
            ("responses", [
                {"type": "response.output_text.delta", "delta": "OK"},
                {"type": "response.completed", "response": {"usage": {"input_tokens": 10, "output_tokens": 2}}},
            ]),
        ]
        for api, rows in cases:
            with self.subTest(api=api):
                backend = OpenAICompatBackend(LLMConfig(base_url="https://service.example/v1", api=api), key_override="test")
                with patch.object(backend._stream_transport, "open", return_value=nullcontext(_ModelStreamResponse(sse(*rows), pooled=False))) as send:
                    result = backend.complete_messages(messages)
                payload = json.loads(send.call_args.args[0].data)
                self.assertEqual(payload["messages" if api == "anthropic" else "input"], messages[1:])
                self.assertEqual(payload["system" if api == "anthropic" else "instructions"], "stable")
                self.assertTrue(result.ok, result.error)
                self.assertEqual((result.text, result.usage.input_tokens, result.usage.output_tokens), ("OK", 10, 2))

    def test_clean_eof_keeps_complete_chat_output_without_done_event(self):
        backend = OpenAICompatBackend(LLMConfig(base_url="https://service.example/v1"), key_override="test")
        events = []
        body = sse({"choices": [{"delta": {"content": "完整回答"}}]})
        with patch.object(backend._stream_transport, "open",
                          return_value=nullcontext(_ModelStreamResponse(body, pooled=False))):
            result = backend.complete_messages([{"role": "user", "content": "test"}], on_event=events.append)
        self.assertTrue(result.ok, result.error)
        self.assertEqual(result.text, "完整回答")
        self.assertEqual(result.finish_reason, "eof")
        self.assertEqual([event.type for event in events], ["start", "text_delta", "done"])

    def test_sse_tracks_only_completed_calls_before_each_text_block(self):
        backend = OpenAICompatBackend(LLMConfig(base_url="https://service.example/v1"), key_override="test")
        events = []
        parts = [{"content": "先看文件"}, {"tool_calls": [
            {"index": 0, "id": "call_1", "function": {"name": "read", "arguments": '{"path":'}}]},
            {"tool_calls": [{"index": 0, "function": {"arguments": '"a.py"}'}}]},
            {"content": "再看测试"}]
        body = sse(*({"choices": [{"delta": part}]} for part in parts), "[DONE]")
        with patch.object(backend._stream_transport, "open",
                          return_value=nullcontext(_ModelStreamResponse(body, pooled=False))):
            result = backend.complete_messages([{"role": "user", "content": "test"}], on_event=events.append)
        self.assertTrue(result.ok, result.error)
        self.assertEqual(result.text, "先看文件再看测试")
        self.assertEqual([e.after_tools for e in events if e.type == "text_delta"], [0, 1])

    def test_ready_calls_wait_for_missing_or_incomplete_predecessors(self):
        backend = OpenAICompatBackend(LLMConfig(base_url="https://service.example/v1"), key_override="test")
        events = []
        chunks = [
            [{"index": index, "id": f"read-{index}", "function": {"name": "read", "arguments": "{}"}}
             for index in (1, 2)],
            [{"index": 0, "id": "write", "function": {"name": "write", "arguments": '{"path":'}}],
            [{"index": 0, "function": {"arguments": '"a.py"}'}}],
        ]
        body = sse(*({"choices": [{"delta": {"tool_calls": chunk}}]} for chunk in chunks), "[DONE]")
        with patch.object(backend._stream_transport, "open",
                          return_value=nullcontext(_ModelStreamResponse(body, pooled=False))):
            result = backend.complete_messages([{"role": "user", "content": "test"}], on_event=events.append)
        self.assertTrue(result.ok, result.error)
        self.assertEqual([e.tool_call.id for e in events if e.type == "tool_call_ready"], ["write", "read-1"])

    def test_clean_eof_rejects_incomplete_tool_arguments(self):
        backend = OpenAICompatBackend(LLMConfig(base_url="https://service.example/v1"), key_override="test")
        body = sse({"choices": [{"delta": {"tool_calls": [{
            "index": 0, "id": "call_1", "function": {"name": "shell", "arguments": '{"command":'},
        }]}}]})
        with patch.object(backend._stream_transport, "open",
                          return_value=nullcontext(_ModelStreamResponse(body, pooled=False))):
            result = backend.complete_messages([{"role": "user", "content": "test"}])
        self.assertFalse(result.ok)
        self.assertIn("工具调用参数不完整", result.error)

    def test_explicit_responses_incomplete_never_succeeds(self):
        backend = OpenAICompatBackend(LLMConfig(
            base_url="https://service.example/v1", api="responses"), key_override="test")
        events = []
        body = sse(
            {"type": "response.output_text.delta", "delta": "partial"},
            {"type": "response.incomplete", "response": {
                "incomplete_details": {"reason": "max_output_tokens"}}},
        )
        with patch.object(backend._stream_transport, "open",
                          return_value=nullcontext(_ModelStreamResponse(body, pooled=False))):
            result = backend.complete_messages([{"role": "user", "content": "test"}], on_event=events.append)
        self.assertFalse(result.ok)
        self.assertEqual(result.text, "")
        self.assertEqual(events[-1].type, "error")

    def test_chat_history_is_append_only_and_protocol_is_not_streamed(self):
        with tempfile.TemporaryDirectory() as directory:
            config = TrinaConfig().with_overrides(run__workspace=directory, audit__dir=str(Path(directory) / "logs"))
            backend = ReplayBackend(LLMConfig(backend="replay"))
            replies = iter(["第一轮回答", "第二轮回答", '{"final": {"summary": "完成"}}'])
            requests, visible = [], []
            def complete(messages, *, on_event=None):
                requests.append([dict(item) for item in messages])
                result = LLMResponse(text=next(replies))
                for part in (result.text[:1], result.text[1:]):
                    on_event(LLMStreamEvent("text_delta", delta=part))
                return result
            backend.complete_messages = complete
            chat = ChatAgent(config, registry=ToolRegistry([]), backend=backend,
                             on_stream=lambda text, final: visible.append((text, final)))
            self.assertEqual(chat.ask("first"), "第一轮回答")
            self.assertEqual(chat.ask("second"), "第二轮回答")
            self.assertEqual(requests[1][:len(requests[0])], requests[0])
            self.assertEqual(requests[1][len(requests[0])], {"role": "assistant", "content": "第一轮回答"})
            self.assertTrue(any(not final and text for text, final in visible))
            visible.clear()
            self.assertEqual(chat.ask("finish"), "完成")
            self.assertEqual(visible, [("完成", True)])
            self.assertTrue(chat.last_reply_streamed)

    def test_terminal_replaces_one_stream_card_and_keeps_draft(self):
        from prompt_toolkit.application.current import create_app_session
        from prompt_toolkit.input import create_pipe_input
        from prompt_toolkit.output import DummyOutput
        from trina.console_ui import EnhancedConsoleInput
        with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
            editor = EnhancedConsoleInput(status=lambda: "ready", running=lambda: True, dynamic_values=lambda *_: (), plain=True)
            editor.buffer.text = "未发送补充"
            editor.update_stream("first")
            editor.write("another event")
            editor.update_stream("first second", final=True)
            self.assertEqual(len(editor._chunks), 2)
            self.assertEqual(editor.buffer.text, "未发送补充")
            self.assertNotIn("[Trina] 输出", "".join(editor._chunks))
            self.assertEqual("".join(editor._chunks).count("first second"), 1)
            self.assertIn("first second", "".join(editor._chunks))

    def test_protocol_after_prose_is_held_before_it_can_reach_the_ui(self):
        from trina.brain.chat import _VisibleStream
        self.assertEqual(_VisibleStream.public_note("[进展] 已读完代码。"), "[进展] 已读完代码。")
        self.assertEqual(_VisibleStream.public_note('[{"action":"read","params":{}}]'), "")
        for protocol in ('{"action": "scan"}', '< | DSML | invoke name="scan">'):
            with self.subTest(protocol=protocol):
                self.assertEqual(_VisibleStream.public_note("检查一下。\n" + protocol), "检查一下。")
                self.assertEqual(_VisibleStream.public_note(protocol), "")
                visible = []
                stream = _VisibleStream(lambda text, final: visible.append((text, final)))
                for char in "检查一下。\n" + protocol:
                    stream.on_event(LLMStreamEvent("text_delta", delta=char))
                self.assertTrue(visible)
                self.assertFalse(any('{' in text or '<' in text for text, _ in visible))
                stream.cancel()
                self.assertEqual(visible[-1], ("", True))

    def test_malformed_sse_and_length_finish_are_errors(self):
        for body in (
            io.BytesIO(b'data: not-json\n\ndata: [DONE]\n\n'),
            sse({"choices": [{"delta": {"content": "partial"}, "finish_reason": "length"}]}),
        ):
            backend = OpenAICompatBackend(LLMConfig(base_url="https://service.example/v1"), key_override="test")
            with patch.object(backend._stream_transport, "open", return_value=nullcontext(_ModelStreamResponse(body, pooled=False))):
                result = backend.complete_messages([{"role": "user", "content": "test"}])
            self.assertFalse(result.ok)
            self.assertEqual(result.text, "")


if __name__ == "__main__":
    unittest.main()
