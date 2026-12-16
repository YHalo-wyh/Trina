"""本地 HTML 预览的按需装配、输入限制和审计。"""

from __future__ import annotations

import json
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from trina.audit import AuditLog
from trina.config import ConfigError, TrinaConfig
from trina.scope import ScopeGuard
from trina.state import RunState
from trina.tools import build_registry
from trina.tools.external import ExternalRun, run_external
from trina.tools.http import HttpClient
from trina.tools.registry import ToolContext


class BrowserToolTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.config = TrinaConfig.load()
        self.config.scope.trust_mode = "full"
        self.config.browser.command_timeout = 2
        self.audit = AuditLog.open(self.root / "logs", run_id="browser-test", resume=False)
        self.guard = ScopeGuard(self.config.scope, audit=self.audit)
        self.state = RunState(run_id="browser-test", target=".")
        self.ctx = ToolContext(
            config=self.config,
            guard=self.guard,
            audit=self.audit,
            state=self.state,
            http=HttpClient(self.guard),
            workspace=self.root / "run",
            deadline=time.monotonic() + 30,
        )
        self.registry = build_registry(["browser"])
        self.addCleanup(self.ctx.extra["background_jobs"].close)
        self.project = self.root / "project"
        self.project.mkdir()
        (self.project / "index.html").write_text("<h1>你好</h1>", encoding="utf8")
        for mock in (patch("trina.tools.browser._available", return_value=(True, "")),
                     patch("trina.tools.browser._playwright", return_value=self.root / "playwright"),
                     patch("trina.tools.browser.Path.cwd", return_value=self.project)):
            mock.start()
            self.addCleanup(mock.stop)

    def call(self, **params):
        return self.registry.execute("browser", {"action": "snapshot", "path": "index.html", **params}, self.ctx)

    def test_registered_actions_are_closed_and_stateless(self):
        self.assertEqual(self.registry.names(), ["browser"])
        spec = self.registry.get("browser").spec
        self.assertEqual(spec.params["action"].enum, ["snapshot", "screenshot", "preview"])
        self.assertNotIn("browser_sessions", self.ctx.extra)
        self.assertNotIn("binary_sessions", self.ctx.extra)
        with patch("trina.tools.browser.run_external") as run:
            for extra in ({"action": "open"}, {"url": "https://example.invalid"}, {"code": "return 1"},
                          {"session_id": "x"}, {"height": 10}, {"width": 3000}):
                self.assertFalse(self.call(**extra).ok, extra)
            run.assert_not_called()

    def test_restricted_and_disabled_reject_before_launch(self):
        with patch("trina.tools.browser.run_external") as run:
            self.config.scope.trust_mode = "restricted"
            result = self.call()
            self.assertTrue(result.denied)
            self.assertEqual(result.error, "RESTRICTED_UNSUPPORTED")
            self.config.scope.trust_mode = "full"
            self.config.browser.enabled = False
            self.assertTrue(self.call().denied)
            run.assert_not_called()

    def test_paths_and_size_are_checked_before_launch(self):
        (self.root / "outside.html").write_text("outside", encoding="utf8")
        (self.project / "invalid.html").write_bytes(b"\xff")
        (self.project / "big.html").write_bytes(b"x" * (1024 * 1024 + 1))
        (self.project / "text.py").write_text("text", encoding="utf8")
        with patch("trina.tools.browser.run_external") as run:
            for path in ("", "../outside.html", str(self.project / "index.html"), "invalid.html",
                         "big.html", "text.py", "https://example.invalid", "file:///index.html"):
                self.assertFalse(self.call(path=path).ok, path)
            run.assert_not_called()

    def test_preview_rejects_missing_image_and_broken_responses(self):
        with patch("trina.tools.browser.run_external") as run:
            for response in ("", "[]", '{"width":1280,"height":800,"text":"ok"}'):
                run.return_value = ExternalRun(ok=True, stdout=response)
                self.assertFalse(self.call(action="preview").ok)
            run.return_value = ExternalRun(ok=False, error="timeout", timed_out=True)
            self.assertFalse(self.call().ok)

    def test_snapshot_uses_fixed_driver_and_bounded_payload(self):
        payload = {"width": 400, "height": 800, "title": "test", "text": "你好"}
        with patch("trina.tools.browser.run_external", return_value=ExternalRun(ok=True, stdout=json.dumps(payload))) as run:
            result = self.call(width=400)
        self.assertTrue(result.ok, result.error)
        self.assertEqual(result.data, payload)
        argv = run.call_args.args[0]
        self.assertEqual(argv[0], "node")
        self.assertEqual(Path(argv[1]).name, "preview.cjs")
        self.assertTrue(Path(argv[1]).is_file())
        self.assertNotIn("index.html", " ".join(argv))
        args = run.call_args.kwargs
        self.assertFalse(args["stream_output"])
        self.assertNotIn("NODE_OPTIONS", args["env"])
        self.assertEqual(json.loads(args["input_data"])["html"], "<h1>你好</h1>")
        self.assertTrue(self.audit.verify()[0])

    def test_chat_mounts_preview_only_for_the_current_turn(self):
        from trina.brain.chat import ChatAgent
        from trina.llm import LLMResponse
        from trina.llm.base import ToolCall
        from trina.llm.replay_backend import ReplayBackend

        config = self.config.with_overrides(run__workspace=str(self.root / "runs"),
                                            audit__dir=str(self.root / "chat-logs"),
                                            llm__backend="replay", llm__tool_protocol="native")
        backend = ReplayBackend(config.llm)
        backend.complete_messages = lambda *a, **kw: LLMResponse(
            tool_calls=[ToolCall("end", "finish", '{"summary":"ok"}')])
        registry = build_registry(["browser", "workspace"])
        chat = ChatAgent(config, registry=registry, backend=backend)
        self.addCleanup(chat.close)
        for question, expected in [("阅读代码", False), ("预览 index.html", True), ("解释函数", False)]:
            chat.ask(question)
            names = [s["function"]["name"] for s in chat.ctx.extra["_chat_tool_payload"]]
            self.assertEqual(names.count("browser"), int(expected))
            self.assertEqual(names[-1], "finish")
            self.assertEqual("browser" in chat.ctx.extra["tool_allowlist"], expected)
            self.assertNotIn("### browser ", chat._messages[1]["content"])
        self.assertTrue(registry.execute("browser", {"action": "snapshot", "path": "index.html"}, chat.ctx).denied)
        chat.ask("前端截图")
        run_id = chat.run_id
        chat.close()
        resumed = ChatAgent.resume(config, run_id, registry=registry, backend=backend)
        self.addCleanup(resumed.close)
        self.assertNotIn("browser", resumed.ctx.extra["tool_allowlist"])
        resumed.ask("预览 index.html")
        self.assertIn("browser", resumed.ctx.extra["tool_allowlist"])

    def test_json_preview_is_dynamic_and_respects_configuration(self):
        from trina.brain.chat import ChatAgent
        from trina.llm import LLMResponse
        from trina.llm.replay_backend import ReplayBackend

        config = self.config.with_overrides(run__workspace=str(self.root / "runs"),
                                            audit__dir=str(self.root / "chat-logs"),
                                            llm__backend="replay", llm__tool_protocol="json")
        backend = ReplayBackend(config.llm)
        messages = []

        def respond(rows, **kwargs):
            messages.append(rows[-1]["content"])
            return LLMResponse(text="已完成")

        backend.complete_messages = respond
        chat = ChatAgent(config, registry=build_registry(["browser", "workspace"]), backend=backend)
        self.addCleanup(chat.close)
        chat.ask("检查页面布局")
        self.assertIn("### browser ", messages[-1])
        self.assertIn("browser", chat.ctx.extra["tool_allowlist"])
        self.assertNotIn("### browser ", chat._messages[1]["content"])
        config.browser.enabled = False
        chat.ask("检查页面布局")
        self.assertNotIn("### browser ", messages[-1])
        self.assertNotIn("browser", chat.ctx.extra["tool_allowlist"])

    def test_browser_config_validation(self):
        self.config.browser.max_sessions = 0
        with self.assertRaises(ConfigError):
            self.config.validate()

    def test_run_external_forwards_managed_detach_to_scope(self):
        self.ctx.extra["_tool_call_id"] = "detach-test"
        completed = subprocess.CompletedProcess(["fixture"], 0, "ok", "")
        with patch("trina.tools.external.which", return_value="fixture"), \
             patch("trina.scope.execute_streamed", return_value=completed) as execute:
            result = run_external(
                ["fixture"], self.ctx, tool="browser:open", target=".",
                allow_detached_children=True, stream_output=False,
            )
        self.assertTrue(result.ok)
        self.assertTrue(execute.call_args.kwargs["allow_detached_children"])


if __name__ == "__main__":
    unittest.main()
