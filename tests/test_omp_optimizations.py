"""对标 OMP 的 P0/P1 优化回归测试。"""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from trina.audit import AuditLog
from trina.brain.chat import ChatAgent, _observation_budget
from trina.config import LLMConfig, TrinaConfig
from trina.interactive import Console
from trina.llm import LLMResponse
from trina.llm.base import ToolCall
from trina.llm.cache import CachePolicy
from trina.llm.replay_backend import ReplayBackend
from trina.sandbox import SandboxSession
from trina.scope import ScopeGuard
from trina.state import RunState
from trina.tools import build_registry
from trina.tools.external import ExternalRun
from trina.tools.http import HttpClient
from trina.tools.registry import ToolContext, ToolResult


class P0OptimizationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.config = TrinaConfig().with_overrides(
            run__workspace=str(self.root / "runs"),
            audit__dir=str(self.root / "logs"),
            llm__backend="replay",
        )

    def _ctx(self, cfg: TrinaConfig | None = None) -> ToolContext:
        active = cfg or self.config
        registry = build_registry()
        guard = ScopeGuard(active.scope)
        ctx = ToolContext(
            config=active, guard=guard, audit=AuditLog.open(active.audit_dir, "p0"),
            state=RunState("p0", "", "code"), http=HttpClient(guard),
            workspace=active.workspace_dir / "p0", tools=registry,
        )
        self.addCleanup(ctx.extra["kernel_sessions"].close_all)
        self.addCleanup(ctx.extra["background_jobs"].close)
        return ctx

    def test_observation_budget_dedupes_fields_and_keeps_large_lists(self):
        self.assertGreaterEqual(_observation_budget("workspace_read"), 16_000)
        self.assertGreaterEqual(_observation_budget("workspace_read_many"), 24_000)
        # 视图级去重：matches/text 不重复，output/stdout 不重复，原 data 不被修改
        search_res = ToolResult(
            summary="命中 30 处",
            data={
                "matches": [{"path": f"f{i}.py", "line": i, "text": f"line {i}"} for i in range(30)],
                "text": "\n".join(f"f{i}.py:{i}:1: line {i}" for i in range(30)),
            },
        )
        obs = search_res.to_observation(max_chars=16_000)
        self.assertIn("f29.py:29:1: line 29", obs)
        self.assertNotIn('"matches":', obs)
        self.assertEqual(len(search_res.data["matches"]), 30)

        git_res = ToolResult(summary="diff", data={"output": "diff --git a/x b/x", "stdout": "diff --git a/x b/x"})
        git_obs = git_res.to_observation(max_chars=16_000)
        self.assertEqual(git_obs.count("diff --git a/x b/x"), 1)

        # 大列表不再硬砍 12 项
        find_res = ToolResult(
            summary="找到 40 个文件",
            data={"files": [{"path": f"src/mod_{i:02d}.py", "bytes": 100} for i in range(40)]},
        )
        find_obs = find_res.to_observation(max_chars=16_000)
        self.assertIn("src/mod_39.py", find_obs)
        self.assertFalse(find_res.truncated)

    def test_code_route_omits_empty_pentest_state_delta_on_pure_reads(self):
        registry = build_registry(["workspace"])
        backend = ReplayBackend(self.config.llm)
        captured: list[list[dict]] = []
        replies = iter([
            LLMResponse(tool_calls=[ToolCall("r1", "read", '{"path":"demo.py","root":"run"}')]),
            LLMResponse(text="已完成阅读"),
        ])

        def respond(messages, **kwargs):
            captured.append([dict(row) for row in messages])
            return next(replies)

        backend.complete_messages = respond
        chat = ChatAgent(self.config.with_overrides(llm__tool_protocol="native"),
                         registry=registry, backend=backend)
        self.addCleanup(chat.close)
        (chat.workspace / "demo.py").write_text("x = 1\n" * 100, encoding="utf-8")

        reply = chat.ask("阅读 demo.py 代码并解释")
        self.assertEqual(reply, "已完成阅读")
        # 第二轮请求在 tool 回执后不再强插空 State Delta 的 user 消息，且长文件观察不被 1800/4000 截断
        self.assertEqual(captured[1][-1]["role"], "tool")
        self.assertIn("100  x = 1", captured[1][-1]["content"])
        self.assertNotIn("State Checkpoint / Delta", captured[0][-1]["content"])

    def test_anthropic_cache_adds_sliding_tail_breakpoint(self):
        cfg = LLMConfig(base_url="https://api.anthropic.com/v1", api="anthropic", model="claude-sonnet-4-5")
        messages = [
            {"role": "system", "content": "sys"},
            {"role": "user", "content": "contract", "cache_scope": "stable"},
            {"role": "user", "content": "turn 1"},
            {"role": "assistant", "content": "reply 1"},
            {"role": "user", "content": "turn 2"},
        ]
        policy = CachePolicy.for_request(cfg, messages)
        payload = {
            "model": cfg.model,
            "system": "sys",
            "messages": [{"role": m["role"], "content": m["content"]} for m in messages[1:]],
        }
        applied = policy.apply(payload, messages, "anthropic")
        # 前缀 contract + 尾部 turn 2 均有断点
        self.assertIsInstance(applied["messages"][0]["content"], list)
        self.assertIn("cache_control", applied["messages"][0]["content"][0])
        self.assertIsInstance(applied["messages"][-1]["content"], list)
        self.assertIn("cache_control", applied["messages"][-1]["content"][-1])

    def test_bash_and_eval_respect_sandbox_and_scrub_env(self):
        copy_dir = self.root / "sandbox" / "project"
        copy_dir.mkdir(parents=True)
        sandbox = SandboxSession("bwrap", copy_dir)
        cfg = sandbox.bind(self.config)
        ctx = self._ctx(cfg)

        with patch.object(SandboxSession, "execute", return_value=ExternalRun(ok=True, code=0, stdout="ok\n")) as exe:
            res = ctx.tools.execute("bash", {"command": "echo hi"}, ctx)
        self.assertTrue(res.ok, res.error)
        exe.assert_called_once()
        self.assertEqual(res.data["sandbox"], "bwrap")
        self.assertTrue(res.data["evidence_id"].startswith("cmd-"))

        # 沙箱下禁止启动宿主机持久 eval 内核
        eval_res = ctx.tools.execute("eval", {"language": "python", "code": "print(1)"}, ctx)
        self.assertFalse(eval_res.ok)
        self.assertIn("沙箱", eval_res.error)

        # 非沙箱内核启动不泄露宿主 API Key
        normal_ctx = self._ctx(self.config)
        with patch.dict(os.environ, {"TRINA_LLM_API_KEY": "sk-secret-do-not-leak"}):
            res_env = normal_ctx.tools.execute(
                "eval", {"language": "python", "code": "import os; print(os.environ.get('TRINA_LLM_API_KEY', 'MISSING'))"},
                normal_ctx,
            )
        self.assertTrue(res_env.ok, res_env.error)
        self.assertEqual(res_env.data["stdout"].strip(), "MISSING")

    def test_bare_natural_language_is_not_hijacked_and_bang_runs_shell(self):
        output: list[str] = []
        console = Console(self.config, output=output.append, plain=True, autostart_lab=False)
        self.addCleanup(console._cleanup)
        sent: list[str] = []
        with patch.object(console, "_start_chat_turn", side_effect=sent.append), \
             patch.object(console, "_cmd_new") as new_cmd:
            for phrase in ("clear the cache", "help me debug this", "plan a refactor", "diff two files", "status of server"):
                console.handle(phrase)
            new_cmd.assert_not_called()
            self.assertEqual(len(sent), 5)

        with patch("trina.tools.external.run_external", return_value=ExternalRun(ok=True, code=0, stdout="hello-bang\n")) as run_ext:
            console.handle("!echo hello-bang")
            run_ext.assert_called_once()
        self.assertTrue(any("hello-bang" in line for line in output))

    def test_atomic_write_and_edit_preserve_lf_and_crlf(self):
        ctx = self._ctx()
        lf_file = ctx.workspace / "lf.py"
        crlf_file = ctx.workspace / "crlf.py"
        lf_file.write_bytes(b"a = 1\nb = 2\n")
        crlf_file.write_bytes(b"a = 1\r\nb = 2\r\n")

        r1 = ctx.tools.execute("edit", {"path": "lf.py", "old": "a = 1\nb = 2", "new": "a = 10\nb = 2", "root": "run"}, ctx)
        self.assertTrue(r1.ok, r1.error)
        self.assertEqual(lf_file.read_bytes(), b"a = 10\nb = 2\n")

        # 传入 LF 也能匹配 CRLF 文件并保持原 CRLF 行尾
        r2 = ctx.tools.execute("edit", {"path": "crlf.py", "old": "a = 1\nb = 2", "new": "a = 20\nb = 2", "root": "run"}, ctx)
        self.assertTrue(r2.ok, r2.error)
        self.assertEqual(crlf_file.read_bytes(), b"a = 20\r\nb = 2\r\n")


class P1OptimizationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.project = self.root / "project"
        self.project.mkdir(parents=True)
        self.config = TrinaConfig().with_overrides(
            run__workspace=str(self.root / "runs"),
            audit__dir=str(self.root / "logs"),
            llm__backend="replay",
        )

    def _ctx(self, cfg: TrinaConfig | None = None, *, runtime_root: Path | None = None) -> ToolContext:
        active = cfg or self.config
        if runtime_root is not None:
            active = active.with_overrides()
            active.path = runtime_root / "trina.yaml"
        registry = build_registry()
        guard = ScopeGuard(active.scope)
        ctx = ToolContext(
            config=active, guard=guard, audit=AuditLog.open(active.audit_dir, "p1"),
            state=RunState("p1", "", "code"), http=HttpClient(guard),
            workspace=active.workspace_dir / "p1", tools=registry,
        )
        self.addCleanup(ctx.extra["kernel_sessions"].close_all)
        self.addCleanup(ctx.extra["background_jobs"].close)
        return ctx

    def test_p1_large_file_streaming_read_anchors_and_long_line_clip(self):
        import re

        ctx = self._ctx(runtime_root=self.project)
        big_file = ctx.workspace / "big.log"
        long_line = "L" * 3500
        # 构造超过 1.1 MiB 的大文件，验证流式读取不受 1MiB 限制且单行会被截断
        lines = [long_line, "alpha = 1", "beta = 2"] + [f"row {i:05d} " + ("x" * 100) for i in range(11_500)]
        big_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
        self.assertGreater(big_file.stat().st_size, 1_100_000)

        res = ctx.tools.execute(
            "read", {"path": "big.log", "start_line": 1, "line_count": 4, "anchors": True, "root": "run"}, ctx
        )
        self.assertTrue(res.ok, res.error)
        self.assertEqual(res.data["returned_lines"], 4)
        self.assertEqual(res.data["next_line"], 5)
        self.assertTrue(res.data["truncated"])
        self.assertIn("已截断", res.data["text"])
        text_lines = res.data["text"].splitlines()
        self.assertRegex(text_lines[1].strip(), r"^2#[0-9a-f]{2}\|alpha = 1$")

    def test_p1_edit_multi_hunk_diff_and_edit_many_same_file_atomic(self):
        ctx = self._ctx(runtime_root=self.project)
        f1 = ctx.workspace / "mod.py"
        f2 = ctx.workspace / "other.py"
        f1.write_text("def a():\n    return 1\n\ndef b():\n    return 2\n", encoding="utf-8")
        f2.write_text("VALUE = 10\n", encoding="utf-8")

        r1 = ctx.tools.execute("edit", {
            "path": "mod.py", "root": "run",
            "edits": [
                {"old": "return 1", "new": "return 10"},
                {"old": "return 2", "new": "return 20"},
            ],
        }, ctx)
        self.assertTrue(r1.ok, r1.error)
        self.assertEqual(r1.data["replacements"], 2)
        self.assertIn("-    return 1", r1.data["diff"])
        self.assertIn("+    return 20", r1.data["diff"])
        self.assertIn("return 10", f1.read_text(encoding="utf-8"))
        self.assertIn("return 20", f1.read_text(encoding="utf-8"))

        # workspace_edit_many 同一文件多处修改 + 另一文件修改原子提交
        r2 = ctx.tools.execute("workspace_edit_many", {
            "edits": [
                {"path": "mod.py", "old": "return 10", "new": "return 100", "root": "run"},
                {"path": "mod.py", "old": "return 20", "new": "return 200", "root": "run"},
                {"path": "other.py", "old": "VALUE = 10", "new": "VALUE = 99", "root": "run"},
            ],
        }, ctx)
        self.assertTrue(r2.ok, r2.error)
        self.assertEqual(r2.data["count"], 2)
        self.assertIn("+VALUE = 99", r2.data["diff"])
        self.assertIn("return 200", f1.read_text(encoding="utf-8"))

        # 任一 hunk 失配时全部不落地
        before_f1 = f1.read_text(encoding="utf-8")
        r3 = ctx.tools.execute("workspace_edit_many", {
            "edits": [
                {"path": "mod.py", "old": "return 100", "new": "return 999", "root": "run"},
                {"path": "mod.py", "old": "NOT_FOUND", "new": "X", "root": "run"},
            ],
        }, ctx)
        self.assertFalse(r3.ok)
        self.assertEqual(f1.read_text(encoding="utf-8"), before_f1)

    def _chdir(self, target: Path) -> None:
        previous = Path.cwd()
        os.chdir(target)
        self.addCleanup(os.chdir, previous)

    def test_p1_search_context_lines_files_only_and_find_gitignore(self):
        import shutil

        (self.project / ".git").mkdir()
        (self.project / ".gitignore").write_text("ignored.py\n", encoding="utf-8")
        (self.project / "a.py").write_text("line1\nNEEDLE_HERE\nline3\nNEEDLE_HERE\nline5\n", encoding="utf-8")
        (self.project / "b.py").write_text("intro\nNEEDLE_HERE\noutro\n", encoding="utf-8")
        (self.project / "ignored.py").write_text("NEEDLE_HERE\n", encoding="utf-8")
        self._chdir(self.project)
        ctx = self._ctx(runtime_root=self.project)

        # Python 降级路径验证 context_lines 与 files_only
        with patch("trina.tools.search.shutil.which", return_value=None):
            res_ctx = ctx.tools.execute("workspace_search", {
                "query": "NEEDLE_HERE", "path": ".", "context_lines": 1,
            }, ctx)
            self.assertTrue(res_ctx.ok, res_ctx.error)
            self.assertEqual(res_ctx.data["engine"], "python")
            first = res_ctx.data["matches"][0]
            self.assertIn("before", first)
            self.assertIn("after", first)

            res_files = ctx.tools.execute("workspace_search", {
                "query": "NEEDLE_HERE", "path": ".", "files_only": True,
            }, ctx)
            self.assertTrue(res_files.ok, res_files.error)
            self.assertIn("a.py", res_files.data["files"])
            self.assertIn("b.py", res_files.data["files"])
            self.assertEqual(len(res_files.data["files"]), len(set(res_files.data["files"])))

        # 若系统安装了 rg，再验证 rg 路径与 .gitignore 忽略
        if shutil.which("rg"):
            res_find = ctx.tools.execute("workspace_find", {"path": ".", "pattern": "*.py"}, ctx)
            self.assertTrue(res_find.ok, res_find.error)
            found_paths = [row["path"] for row in res_find.data["files"]]
            self.assertIn("a.py", found_paths)
            self.assertNotIn("ignored.py", found_paths)

            res_rg_files = ctx.tools.execute("workspace_search", {
                "query": "NEEDLE_HERE", "path": ".", "files_only": True,
            }, ctx)
            self.assertTrue(res_rg_files.ok, res_rg_files.error)
            self.assertEqual(res_rg_files.data["engine"], "ripgrep")
            self.assertNotIn("ignored.py", res_rg_files.data["files"])

    def test_p1_anthropic_and_responses_native_tools_multimodal_and_store(self):
        import json
        from trina.chat_store import ChatStore
        from trina.llm import image_content_block
        from trina.llm.openai_backend import (
            OpenAICompatBackend,
            _accumulate_tool_call,
            _decode_stream_event,
            _split_system,
            _to_anthropic_messages,
            _to_anthropic_tools,
            _to_responses_input,
            _to_responses_tools,
        )

        # 1x1 最小合法 PNG
        png_bytes = (
            b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
            b"\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\nIDATx\x9cc\x00\x01"
            b"\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
        )
        img_path = self.root / "shot.png"
        img_path.write_bytes(png_bytes)
        img_block = image_content_block(img_path)
        self.assertEqual(img_block["type"], "image")
        self.assertEqual(img_block["media_type"], "image/png")

        tools = [{
            "type": "function",
            "function": {
                "name": "read",
                "description": "读取文件",
                "parameters": {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]},
            },
        }]
        msgs = [
            {"role": "system", "content": "sys"},
            {"role": "user", "content": [{"type": "text", "text": "看图"}, img_block]},
            {"role": "assistant", "content": "读取中", "tool_calls": [
                {"id": "call_1", "type": "function", "function": {"name": "read", "arguments": '{"path":"a.py"}'}},
                {"id": "call_2", "type": "function", "function": {"name": "read", "arguments": '{"path":"b.py"}'}},
            ]},
            {"role": "tool", "tool_call_id": "call_1", "content": "file a"},
            {"role": "tool", "tool_call_id": "call_2", "content": "file b"},
        ]

        _, conversation = _split_system(msgs)
        # Anthropic 翻译与流式解析
        anth = OpenAICompatBackend(LLMConfig(api="anthropic", model="claude-sonnet-4-5"))
        self.assertTrue(anth.supports_native_tools)
        self.assertEqual(_to_anthropic_tools(tools)[0]["input_schema"]["required"], ["path"])
        anth_msgs = _to_anthropic_messages(conversation)
        self.assertEqual(anth_msgs[0]["content"][1]["type"], "image")
        # 相邻两个 tool 消息应合并入同一 user 的 tool_result 列表
        self.assertEqual(anth_msgs[-1]["role"], "user")
        self.assertEqual(len(anth_msgs[-1]["content"]), 2)
        self.assertEqual(anth_msgs[-1]["content"][0]["type"], "tool_result")
        self.assertEqual(anth_msgs[-1]["content"][1]["tool_use_id"], "call_2")

        anth_slots: dict = {}
        for event in (
            {"type": "content_block_start", "index": 0, "content_block": {"type": "tool_use", "id": "tu_1", "name": "read"}},
            {"type": "content_block_delta", "index": 0, "delta": {"type": "input_json_delta", "partial_json": '{"path":"a.py"}'}},
        ):
            _, _, _, _, tool_deltas = _decode_stream_event("anthropic", event["type"], event)
            for chunk in tool_deltas:
                _accumulate_tool_call(anth_slots, chunk)
        self.assertEqual(anth_slots[0]["id"], "tu_1")
        self.assertEqual(anth_slots[0]["name"], "read")
        self.assertEqual(anth_slots[0]["arguments"], '{"path":"a.py"}')

        # Responses 翻译与流式解析
        resp_be = OpenAICompatBackend(LLMConfig(api="responses", model="gpt-5"))
        self.assertTrue(resp_be.supports_native_tools)
        self.assertEqual(_to_responses_tools(tools)[0]["name"], "read")
        resp_items = _to_responses_input(conversation)
        self.assertEqual(resp_items[0]["content"][1]["type"], "input_image")
        self.assertTrue(any(item.get("type") == "function_call" and item.get("call_id") == "call_1" for item in resp_items))
        self.assertTrue(any(item.get("type") == "function_call_output" and item.get("call_id") == "call_2" for item in resp_items))

        resp_slots: dict = {}
        for event in (
            {"type": "response.output_item.added", "output_index": 0, "item": {"type": "function_call", "call_id": "fc_1", "name": "read"}},
            {"type": "response.function_call_arguments.delta", "output_index": 0, "delta": '{"path":"b.py"}'},
        ):
            _, _, _, _, tool_deltas = _decode_stream_event("responses", event["type"], event)
            for chunk in tool_deltas:
                _accumulate_tool_call(resp_slots, chunk)
        self.assertEqual(resp_slots[0]["id"], "fc_1")
        self.assertEqual(resp_slots[0]["name"], "read")
        self.assertEqual(resp_slots[0]["arguments"], '{"path":"b.py"}')

        # ChatStore 保存与恢复多模态消息列表
        store = ChatStore(self.root / "chat_db", project=self.project)
        store.save({
            "version": 1, "run_id": "sess-mm", "project": store.project,
            "title": "多模态会话", "turns": 1,
            "messages": msgs,
            "history": [{"role": "user", "content": [{"type": "text", "text": "看图"}, img_block]}],
        })
        loaded = store.load("sess-mm")
        self.assertIsNotNone(loaded)
        self.assertIsInstance(loaded["messages"][1]["content"], list)
        self.assertEqual(loaded["messages"][1]["content"][1]["type"], "image")

    def test_p1_project_instructions_discovery_and_contract_injection(self):
        from trina.brain.prompts import contract_tool_names
        from trina.context import discover_project_instructions, project_context_block

        (self.project / ".git").mkdir()
        (self.project / "AGENTS.md").write_text("外层项目约定：请使用中文注释。", encoding="utf-8")
        sub = self.project / "pkg"
        sub.mkdir()
        (sub / "CLAUDE.md").write_text("子目录约定：优先写单元测试。", encoding="utf-8")

        items = discover_project_instructions(sub)
        self.assertEqual([name for name, _ in items], ["AGENTS.md", "pkg/CLAUDE.md"])

        # sandbox_root 阻止向上扫描外层父目录
        sandbox_items = discover_project_instructions(sub, sandbox_root=sub)
        self.assertEqual([name for name, _ in sandbox_items], ["CLAUDE.md"])
        self.assertIn("<project_context>", project_context_block(sub))

        # ChatAgent 初始化合同应包含项目约定，且位于 # 可用工具 之前，不破坏工具名解析
        self._chdir(self.project)
        cfg = self.config.with_overrides(llm__tool_protocol="native")
        cfg.path = self.project / "trina.yaml"
        chat = ChatAgent(cfg, registry=build_registry(["workspace"]), backend=ReplayBackend(cfg.llm))
        self.addCleanup(chat.close)
        chat.current_request = "检查项目结构"
        chat._initialize_messages()
        contract = chat._messages[1]["content"]
        self.assertIn("<project_context>", contract)
        self.assertIn("外层项目约定", contract)
        self.assertLess(contract.index("<project_context>"), contract.index("# 可用工具"))
        self.assertIn("read", contract_tool_names(contract))

    def test_p1_two_stage_compaction_prune_and_semantic_summary(self):
        from trina.conversation import ConversationContext

        cfg = self.config.with_overrides(
            llm__context_window=7000,
            llm__max_tokens=1000,
            llm__compaction_threshold=0.55,
            llm__context_keep_messages=2,
        )
        ctx = self._ctx(cfg)
        conv = ConversationContext(ctx)
        conv.remember_user("修复登录模块")
        big_tool = ("行内容 " * 700) + "\n原始证据: runs/p1/evidence/ev-001.json"
        messages = [
            {"role": "system", "content": "sys"},
            {"role": "user", "content": "stable contract", "cache_scope": "stable"},
            {"role": "user", "content": "第一步读取"},
            {"role": "assistant", "content": "", "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "read", "arguments": "{}"}}]},
            {"role": "tool", "tool_call_id": "c1", "content": big_tool},
            {"role": "assistant", "content": "已读取"},
            {"role": "user", "content": "继续下一步"},
        ]

        # 阶段 1：优先剪枝旧大体积 tool 输出并保留原始证据引用
        conv.prepare(messages, [])
        self.assertGreaterEqual(conv.stats.get("pruned_tool_outputs", 0), 1)
        self.assertEqual(len(messages), 7)
        self.assertIn("已剪枝旧工具输出", messages[4]["content"])
        self.assertIn("原始证据: runs/p1/evidence/ev-001.json", messages[4]["content"])

        # 阶段 2：强制压缩调用语义摘要并写入 Context Checkpoint
        ctx.extra["compaction_summarizer"] = lambda transcript: "1) 目标：修复登录\n2) 已读文件：auth.py"
        conv.prepare(messages, [], force=True)
        self.assertTrue(any("semantic_summary" in str(m.get("content", "")) for m in messages))
        self.assertTrue(any("已读文件：auth.py" in str(m.get("content", "")) for m in messages))

        # 摘要器异常时必须安全降级不阻断压缩
        messages.extend([
            {"role": "assistant", "content": "处理中 " * 200},
            {"role": "user", "content": "最后一步"},
        ])
        def broken(_text):
            raise RuntimeError("boom")
        ctx.extra["compaction_summarizer"] = broken
        conv.prepare(messages, [], force=True)
        self.assertGreaterEqual(conv.epoch, 3)

    def test_p1_team_check_tool_and_plan_readonly_explore(self):
        from trina.plan_review import PlanReview
        from trina.tools.team import Session, TeamCheck, registry as team_registry

        # 1. team 注册表权限边界：仅 write + allow_check=True 拥有 check
        write_with_check = team_registry("write", shared=False, allow_check=True)
        write_no_check = team_registry("write", shared=False, allow_check=False)
        explore_reg = team_registry("explore", shared=False, allow_check=True)
        review_reg = team_registry("review", shared=False, allow_check=True)
        self.assertIsNotNone(write_with_check.get("check"))
        self.assertIsNone(write_no_check.get("check"))
        self.assertIsNone(explore_reg.get("check"))
        self.assertIsNone(review_reg.get("check"))

        # TeamCheck.run 经 run_external 执行预设 check 命令
        ctx = self._ctx(runtime_root=self.project)
        fake_repo = type("Repo", (), {"tree": self.project})()
        ctx.extra["team_session"] = Session(
            board=None, claim={"role": "write", "files": ["a.py"]}, repo=fake_repo, files=["a.py"],
            check=("python", "-m", "unittest"),
        )
        with patch("trina.tools.external.run_external", return_value=ExternalRun(ok=True, code=0, stdout="OK\n")) as run_ext:
            check_res = TeamCheck().run(ctx)
        self.assertTrue(check_res.ok, check_res.error)
        run_ext.assert_called_once()
        self.assertEqual(run_ext.call_args.args[0], ["python", "-m", "unittest"])
        self.assertIn("OK", check_res.data["output"])

        # 非 write 角色禁止调用 check
        ctx.extra["team_session"] = Session(
            board=None, claim={"role": "explore", "files": []}, repo=fake_repo, files=["a.py"],
            check=("python", "-m", "unittest"),
        )
        with self.assertRaises(ValueError):
            TeamCheck().run(ctx)

        # 2. PlanReview.request 支持只读工具探索真实文件后再输出验收标准
        self._chdir(self.project)
        (self.project / "app.py").write_text("def greet():\n    return 'hello'\n", encoding="utf-8")
        seen_tools: list[list[str]] = []
        replies = iter([
            LLMResponse(tool_calls=[ToolCall("p1", "read", '{"path":"app.py"}')]),
            LLMResponse(text='{"criteria":["greet 返回问候语","补充单元测试"]}'),
        ])

        class ExploreBackend:
            supports_native_tools = True

            def complete_messages(self, messages, **kwargs):
                if kwargs.get("tools"):
                    seen_tools.append([t["function"]["name"] for t in kwargs["tools"]])
                return next(replies)

        review = PlanReview("完善 greet 函数").request(ExploreBackend(), ctx=ctx, registry=ctx.tools)
        self.assertEqual(review.criteria, ("greet 返回问候语", "补充单元测试"))
        self.assertTrue(seen_tools)
        self.assertIn("read", seen_tools[0])
        self.assertNotIn("write", seen_tools[0])
        self.assertNotIn("bash", seen_tools[0])

    def test_p2_team_four_way_parallel_writes_and_project_goal_passthrough(self):
        from trina.team_board import TeamBoard
        from trina.tools.profile import visible_tool_names

        board = TeamBoard(self.root / "board.sqlite3", "team-par4")
        tasks = [
            {"id": f"m{i}", "goal": f"只实现 mod_{i}.py", "kind": "write", "files": [f"mod_{i}.py"]}
            for i in range(1, 5)
        ] + [
            {"id": "overlap", "goal": "重叠文件", "kind": "write", "files": ["MOD_1.py"]},
            {"id": "hub", "goal": "集成层", "kind": "write", "files": ["hub.py"], "needs": ["m1", "m2", "m3", "m4"]},
        ]
        full_goal = "原始完整规格：ts_ms 必须是 int，严禁改写。"
        board.create(tasks, "base123", check=["python3", "-m", "unittest"], workers=4, goal=full_goal)

        # 4 个文件无重叠写任务应可一次性全部并行认领；重叠文件被拦截
        claims, _ = board.claim_batch(4)
        self.assertEqual({c["id"] for c in claims}, {"m1", "m2", "m3", "m4"})
        self.assertIsNone(board.claim())

        # 每个 Worker 都能拿到无失真的 project_goal
        ctx_m1 = board.context(claims[0])
        self.assertEqual(ctx_m1.get("project_goal"), full_goal)

        # 提交 2 个后，验收角色仍保持 review=1 串行集成保护
        board.submit(claims[0], {"summary": "m1 ok", "patch_sha256": "d1"})
        board.submit(claims[1], {"summary": "m2 ok", "patch_sha256": "d2"})
        rev_claims, _ = board.claim_batch(4)
        self.assertEqual(sum(1 for c in rev_claims if c["role"] == "review"), 1)

        # 完整注册表 code 路由收敛到单一 bash 命令入口；极简注册表自动保留 terminal_exec
        full_code = visible_tool_names(build_registry(), "code")
        self.assertIn("bash", full_code)
        self.assertNotIn("terminal_exec", full_code)
        minimal_code = visible_tool_names(build_registry(["workspace"]), "code")
        self.assertIn("terminal_exec", minimal_code)


if __name__ == "__main__":
    unittest.main()
