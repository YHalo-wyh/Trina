"""编程团队协议测试，只使用脚本响应，不请求在线模型。"""
from __future__ import annotations

import json
import unittest
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import Mock, patch

from trina.config import TrinaConfig
from trina.llm import LLMResponse
from trina.llm.base import ToolCall
from trina.team_agent import decompose, work
from trina.tools.registry import ToolResult
from trina.tools.team import registry


def batch(*calls: tuple[str, str, dict]) -> LLMResponse:
    return LLMResponse(tool_calls=[ToolCall(tag, name, json.dumps(args)) for tag, name, args in calls])


class Model:
    name = "script"
    supports_native_tools = True

    def __init__(self, *responses):
        self.responses = iter(responses)
        self.requests = []
        self.ledger = Mock()
        self.ledger.to_dict.return_value = {}

    def complete_messages(self, messages, *, tools=None):
        self.requests.append((deepcopy(messages), deepcopy(tools)))
        return next(self.responses)


class TeamProtocolTests(unittest.TestCase):
    def setUp(self):
        self.ctx = SimpleNamespace(config=TrinaConfig(), extra={})
        self.session = Mock()
        self.session.repo.ctx = self.ctx
        self.session.context.return_value = {}
        self.session.board.message.return_value = []
        self.session.reads = set()
        self.session.claim = dict(id="one", role="write", owner="worker", goal="修改模块",
                                  files=["one.py"], base="a", feedback="", result={})
        self.tools = registry("write", True)
        self.run_tool = Mock(return_value=ToolResult(data={"text": "a" * 6000}))
        self.tools.execute = self.run_tool
        self.done = batch(("end", "finish", {"summary": "已完成", "partial": False}))

    def run_worker(self, model):
        with patch("trina.team_agent.registry", return_value=self.tools):
            return work(model, self.session, shared=True)

    def test_native_ids_arguments_and_long_results(self):
        first = batch(("a", "read", {"params": {"path": "one.py"}}),
                      ("b", "edit", {"path": "one.py", "old": "x", "new": "y", "_depends_on": [1]}))
        first.reasoning = "test-sentinel"
        model = Model(first, self.done)
        self.assertEqual(self.run_worker(model)["summary"], "已完成")
        messages, schemas = model.requests[1]
        names = {s["function"]["name"] for s in schemas}
        self.assertTrue({"read", "write", "finish"} <= names)
        self.assertFalse({"shell", "bash"} & names)
        self.assertNotIn('"params"', messages[0]["content"])
        self.assertEqual(messages[2]["tool_calls"], [x.to_dict() for x in first.tool_calls])
        self.assertEqual(messages[2]["reasoning_content"], first.reasoning)
        self.assertEqual([(m["role"], m["tool_call_id"]) for m in messages[3:]], [("tool", "a"), ("tool", "b")])
        self.assertEqual(len(json.loads(messages[3]["content"])["data"]["text"]), 6000)
        args = self.run_tool.call_args_list
        self.assertEqual(args[0].args[1], {"path": "one.py"})
        self.assertEqual(args[1].args[1], {"path": "one.py", "old": "x", "new": "y"})

    def test_invalid_batch_dependency_and_mixed_finish(self):
        for invalid in (batch(("a", "read", {"path": "one.py", "_depends_on": [2]}),
                              ("b", "write", {"_depends_on": [1]})),
                        batch(("a", "write", {}), ("b", "finish", {"summary": "过早"}))):
            with self.subTest(calls=invalid.tool_calls):
                model = Model(invalid, self.done)
                self.run_worker(model)
                self.run_tool.assert_not_called()
                history = model.requests[-1][0]
                self.assertEqual([m["tool_call_id"] for m in history if m["role"] == "tool"], ["a", "b"])

    def test_duplicate_id_and_malformed_text_never_execute(self):
        model = Model(batch(("a", "write", {}), ("a", "write", {})),
                      LLMResponse(text='{"tool":"write","params":{}}'), self.done)
        self.run_worker(model)
        self.run_tool.assert_not_called()
        self.assertEqual(len(model.requests), 3)

    def test_consecutive_errors_reset_after_valid_action(self):
        bad = LLMResponse(text='<DSML>{"tool":"write"}</DSML>')
        read = batch(("a", "read", {"path": "one.py"}))
        self.run_worker(Model(bad, bad, read, bad, bad, self.done))
        self.run_tool.assert_called_once()
        with self.assertRaisesRegex(ValueError, "连续响应格式错误"):
            self.run_worker(Model(bad, LLMResponse(text="{}{}"), bad))

    def test_transport_retry_does_not_repeat_write(self):
        model = Model(batch(("a", "write", {"path": "one.py", "content": "ok"})),
                      LLMResponse(ok=False, error="HTTP 524"), self.done)
        self.run_worker(model)
        self.run_tool.assert_called_once()
        self.assertEqual(model.requests[1], model.requests[2])
        with self.assertRaisesRegex(ValueError, "403"):
            self.run_worker(Model(LLMResponse(ok=False, error="HTTP 403")))

    def test_auto_falls_back_before_first_tool_only(self):
        denied = LLMResponse(ok=False, error="PROTOCOL_UNSUPPORTED")
        model = Model(denied, LLMResponse(text='{"tool":"read","params":{"path":"one.py"}}'),
                      LLMResponse(text='{"summary":"OK"}'))
        self.assertEqual(self.run_worker(model)["summary"], "OK")
        self.assertTrue(model.requests[0][1])
        self.assertIsNone(model.requests[1][1])
        self.assertIn('"params"', model.requests[1][0][0]["content"])
        with self.assertRaisesRegex(ValueError, "PROTOCOL_UNSUPPORTED"):
            self.run_worker(Model(batch(("r", "read", {"path": "one.py"})), denied))
        self.ctx.config.llm.tool_protocol = "native"
        with self.assertRaisesRegex(ValueError, "PROTOCOL_UNSUPPORTED"):
            self.run_worker(Model(denied))

    def test_json_mode_never_executes_native_calls(self):
        self.ctx.config.llm.tool_protocol = "json"
        model = Model(batch(("a", "write", {"path": "one.py", "content": "no"})),
                      LLMResponse(text='{"tool":"read","params":{"path":"one.py"}}'),
                      LLMResponse(text='{"summary":"done"}'))
        self.run_worker(model)
        self.assertTrue(all(defs is None for _, defs in model.requests))
        self.run_tool.assert_called_once_with("read", {"path": "one.py"}, self.ctx)

    def test_malformed_and_partial_calls_cannot_approve_work(self):
        invalid = LLMResponse(tool_calls=[ToolCall("bad", "write", '{"path":')])
        partial = batch(("end", "finish", {"summary": "部分完成", "partial": True}))
        with self.assertRaisesRegex(ValueError, "未完整交付"):
            self.run_worker(Model(invalid, partial))
        self.run_tool.assert_not_called()

    def test_review_needs_approval_and_explore_needs_reads(self):
        self.session.claim["role"] = "review"
        self.tools = registry("review", True)
        model = Model(self.done)
        with self.assertRaisesRegex(ValueError, "独立审查"):
            self.run_worker(model)
        self.assertEqual({s["function"]["name"] for s in model.requests[0][1]}, {"read", "task", "finish"})
        self.session.claim["role"] = "explore"
        with self.assertRaisesRegex(ValueError, "只读调研必须"):
            self.run_worker(Model(self.done))

    def test_alternating_stalls_and_step_budget(self):
        seq = [batch((str(i), "read", {"path": str(i % 2)})) for i in range(7)]
        with self.assertRaisesRegex(ValueError, "没有进展"):
            self.run_worker(Model(*seq))
        self.ctx.config.llm.max_steps = 1
        with self.assertRaisesRegex(ValueError, "步数预算"):
            self.run_worker(Model(*seq))

    def test_plan_empty_or_invalid_before_valid(self):
        spec = {"id": "one", "goal": "修改模块", "files": ["one.py"]}
        model = Model(LLMResponse(ok=False, error="模型未返回正式输出"), LLMResponse(text='{"tasks":[{}]}'),
                      LLMResponse(text=json.dumps({"tasks": [spec]})))
        self.assertEqual(decompose(model, "目标", [], writable=True), [spec])
        self.assertTrue(all(tools is None for _, tools in model.requests))
        with self.assertRaisesRegex(ValueError, "--check"):
            decompose(Model(LLMResponse(text='{"tasks":[]}')), "修改", [], writable=False)
