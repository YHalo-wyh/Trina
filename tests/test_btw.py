"""旁问的输入保真、流式传输与主会话隔离。"""
from __future__ import annotations

from contextlib import nullcontext
import io
import json
import threading
import unittest
from unittest.mock import patch

from prompt_toolkit.application.current import create_app_session
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput

from trina.config import LLMConfig, TrinaConfig
from trina.console_ui import EnhancedConsoleInput
from trina.events import EventBus
from trina.interactive import Console
from trina.llm import LLMResponse, LLMStreamEvent, LLMUsage
from trina.llm.base import ToolCall
from trina.llm.openai_backend import OpenAICompatBackend
from trina.scope import _ModelStreamResponse


class BtwTests(unittest.TestCase):
    def console(self, backend):
        self.output = []
        console = Console(TrinaConfig(), output=self.output.append, backend=backend, autostart_lab=False)
        self.addCleanup(console._cleanup)
        console._goal_text = ""
        return console

    def test_sse_only_provider_receives_raw_question_without_600_token_cap(self):
        backend = OpenAICompatBackend(LLMConfig(base_url="https://service.example/v1", model="demo",
                                                max_tokens=4096), key_override="")
        console = self.console(backend)
        body = io.BytesIO(b'data: {"choices":[{"delta":{"content":"answer-42"},"finish_reason":"stop"}]}\n\n'
                          b'data: [DONE]\n\n')
        question = "what's wrong with " + r'C:\src\a.py' + '\n    print("a  b")'
        with patch.object(backend, "_request_json", side_effect=AssertionError("expected SSE")), \
                patch.object(backend._stream_transport, "open",
                             return_value=nullcontext(_ModelStreamResponse(body, pooled=False))) as send:
            console.handle("/btw " + question)
        self.assertEqual(send.call_count, 1)
        payload = json.loads(send.call_args.args[0].data)
        self.assertEqual(payload["messages"][-1]["content"], question)
        self.assertTrue(payload["stream"])
        self.assertEqual(payload["max_tokens"], 4096)
        self.assertNotIn("tools", payload)
        self.assertEqual("".join(self.output).count("answer-42"), 1)
        self.assertIsNone(console.chat)

    def test_followup_sees_public_messages_only_and_new_session_forgets(self):
        prompts = []

        class StreamOnly:
            def complete_messages(self, messages, *, on_event):
                prompts.append(messages[-1]["content"])
                return LLMResponse(text="side-reply")

        console = self.console(StreamOnly())
        bus = EventBus(":memory:", "btw")
        bus.subscribe(console._on_runtime_event)
        bus.publish("user.message", text="main-question")
        bus.publish("model.thinking_delta", delta="private-marker")
        bus.publish("assistant.message", text="main-public", final=True)
        bus.publish("tool.finished", call_id="code", tool="read", data={"text": "tool-marker"})
        bus.publish("assistant.message", text="worker-marker", worker_id="another", final=True)
        seq = bus.last_seq
        console.handle("/btw 是什么意思？")
        console.handle("/btw 举个例子")
        self.assertIn("main-question", prompts[0])
        self.assertIn("main-public", prompts[0])
        for marker in ("private-marker", "tool-marker", "worker-marker"):
            self.assertNotIn(marker, prompts[0])
        self.assertIn("side-reply", prompts[1])
        self.assertEqual(bus.last_seq, seq)
        console.handle("/new")
        console.handle("/btw 新问题")
        self.assertEqual(prompts[-1], "新问题")

    def test_while_busy_preview_does_not_steal_main_stream_or_input(self):
        entered, release, done = threading.Event(), threading.Event(), threading.Event()

        class StreamOnly:
            def complete_messages(self, messages, *, on_event):
                on_event(LLMStreamEvent("thinking_delta", delta="private-marker"))
                on_event(LLMStreamEvent("text_delta", delta="side-preview"))
                entered.set()
                release.wait(3)
                return LLMResponse(text="side-answer", usage=LLMUsage(input_tokens=31, input_reported=True))

        console = self.console(StreamOnly())
        with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
            editor = EnhancedConsoleInput(status=lambda: "ready", running=lambda: True, dynamic_values=lambda *_: ())
            console._enhanced_input = editor
            console.output = editor.write
            editor.update_stream("main-draft")
            editor.buffer.text = "unsent"
            console.view.model_started()
            console.view.context_tokens = 700
            preview = editor.update_btw
            def watch(text):
                preview(text)
                if not text:
                    done.set()
            editor.update_btw = watch
            with patch.object(console.session, "thread", threading.current_thread()):
                try:
                    console.handle("/btw status?")
                    self.assertTrue(entered.wait(2))
                    self.assertEqual(editor._btw_preview, "side-preview")
                    self.assertTrue(console.session.steers.empty())
                    self.assertEqual(editor.buffer.text, "unsent")
                finally:
                    release.set()
                self.assertTrue(done.wait(2))
            self.assertEqual(console.view.context_tokens, 700)
            self.assertEqual(console.view.pending, 1)
            self.assertEqual(console.view.usage.input_tokens, 31)
            self.assertEqual(console.view.activity()[0], "waiting")
            editor.update_stream("main-complete", final=True)
            output = "".join(editor._chunk_text(chunk, 80) for chunk in editor._chunks)
            self.assertEqual(output.count("side-answer"), 1)
            self.assertIn("main-complete", output)
            self.assertNotIn("private-marker", output)
            self.assertFalse(editor._btw_preview)

    def test_escape_detaches_only_side_question_and_late_reply_is_discarded(self):
        entered, release = threading.Event(), threading.Event()
        workers = []

        class Slow:
            def complete_messages(self, messages, *, on_event):
                workers.append(threading.current_thread())
                entered.set()
                release.wait(3)
                return LLMResponse(text="late-answer")

        console = self.console(Slow())
        with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
            console._enhanced_input = EnhancedConsoleInput(status=lambda: "", running=lambda: True,
                                                          dynamic_values=lambda *_: ())
            try:
                console.handle("/btw question")
                self.assertTrue(entered.wait(2))
                self.assertTrue(console._cancel_console_wait())
                self.assertFalse(console.session.stop_event.is_set())
                self.assertFalse(console._enhanced_input._btw_preview)
            finally:
                release.set()
            workers[0].join(2)
        self.assertNotIn("late-answer", "".join(self.output))
        self.assertIsNone(console._btw_context.previous)

    def test_failed_or_tool_only_reply_clears_request_for_retry(self):
        replies = iter([LLMResponse(ok=False, error="offline"), LLMResponse(tool_calls=[ToolCall("1", "read", "{}")]),
                        LLMResponse(text="works-again")])

        class Backend:
            def complete_messages(self, messages, *, on_event):
                return next(replies)

        console = self.console(Backend())
        for _ in range(3):
            console.handle("/btw retry")
            self.assertIsNone(console._btw_stop)
        self.assertIn("offline", self.output[0])
        self.assertIn("不执行工具", self.output[1])
        self.assertIn("works-again", self.output[-1])
