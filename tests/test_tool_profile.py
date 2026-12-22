"""CTF 工具按题型裁剪和执行白名单测试。"""
from __future__ import annotations

import unittest

from trina.tools import build_registry
from trina.tools.profile import CTF_PRUNED_TOOLS, visible_tool_names
from trina.tools.schema import tool_schemas


class ToolProfileTests(unittest.TestCase):
    def test_code_extensions_follow_current_turn_without_changing_prefix(self):
        import tempfile
        from pathlib import Path
        from trina.brain.chat import ChatAgent
        from trina.config import TrinaConfig
        from trina.llm import LLMResponse
        from trina.llm.base import ToolCall
        from trina.llm.replay_backend import ReplayBackend
        from trina.tools.profile import CODE_OPTIONAL

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        registry = build_registry()
        core = visible_tool_names(registry, "code")
        self.assertEqual(len(core), 11)
        self.assertTrue({"bash", "list_skills", "read_skill"} <= core)
        self.assertNotIn("terminal_exec", core)
        self.assertIn("terminal_exec", visible_tool_names(build_registry(["workspace"]), "code"))
        self.assertFalse(core.intersection(CODE_OPTIONAL))
        for protocol in ("json", "native"):
            config = TrinaConfig().with_overrides(run__workspace=str(Path(tmp.name) / "runs"),
                                                  audit__dir=str(Path(tmp.name) / "logs"),
                                                  llm__backend="replay", llm__tool_protocol=protocol)
            backend = ReplayBackend(config.llm)
            observations = []
            def respond(rows, **kwargs):
                observations.append(rows[-1]["content"])
                if protocol == "native":
                    return LLMResponse(tool_calls=[ToolCall("end", "finish", '{"summary":"ok"}')])
                return LLMResponse(text="ok")
            backend.complete_messages = respond
            chat = ChatAgent(config, registry=registry, backend=backend)
            self.addCleanup(chat.close)
            prefix = None
            seen_wire: set[str] = set()
            for question, wanted in [
                ("阅读代码并解释测试", set()), ("查看 git diff", {"workspace_git"}),
                ("查看 Jupyter 内核", {"eval"}), ("继续解释代码", set()),
            ]:
                chat.ask(question)
                self.assertEqual(chat.ctx.extra["tool_allowlist"], core | wanted)
                if protocol == "native":
                    payload = chat.ctx.extra["_chat_tool_payload"]
                    prefix = prefix or payload[:len(core)]
                    self.assertEqual(payload[:len(core)], prefix)
                    # 已挂载过的扩展工具由 FrozenToolSchemas 单调冻结保留在 wire 层，不回退破坏 KV 缓存；
                    # 权限撤回由 tool_allowlist 在执行层拦截。
                    seen_wire.update(wanted)
                    self.assertEqual({s["function"]["name"] for s in payload[len(core):-1]}, seen_wire)
                    self.assertEqual(payload[-1]["function"]["name"], "finish")
                else:
                    for name in CODE_OPTIONAL:
                        self.assertEqual("### " + name + " " in observations[-1], name in wanted)
            self.assertTrue(registry.execute("workspace_git", {"action": "status"}, chat.ctx).denied)
            chat.ask("查看 git diff")
            chat.close()
            resumed = ChatAgent.resume(config, chat.run_id, registry=registry, backend=backend)
            self.addCleanup(resumed.close)
            self.assertNotIn("workspace_git", resumed.ctx.extra["tool_allowlist"])
            resumed.ask("查看 git diff")
            self.assertIn("workspace_git", resumed.ctx.extra["tool_allowlist"])

    def test_general_ctf_profile_does_not_expose_pruned_or_binary_tools(self):
        registry = build_registry()
        visible = visible_tool_names(registry, "general")
        self.assertLess(len(visible), len(registry.names()))
        self.assertTrue(CTF_PRUNED_TOOLS.isdisjoint(visible))
        self.assertIn("terminal_exec", visible)
        self.assertIn("workspace_read", visible)
        self.assertNotIn("binary_open", visible)

    def test_browser_only_binds_for_web_or_preview(self):
        registry = build_registry()
        for route in ("general", "ctf", "binary", "code"):
            self.assertNotIn("browser", visible_tool_names(registry, route))
        self.assertNotIn("rce_exec", visible_tool_names(registry, "binary"))
        self.assertIn("browser", visible_tool_names(registry, "web"))
        self.assertIn("browser", visible_tool_names(registry, "code", browser=True))
        self.assertNotIn("browser", visible_tool_names(registry, "web", browser=False))
        self.assertNotIn("browser", visible_tool_names(build_registry(["browser"])))
        self.assertNotIn("browser", visible_tool_names(registry, "binary", browser=True))

    def test_file_ctf_route_keeps_only_local_analysis_tools(self):
        registry = build_registry()
        visible = visible_tool_names(registry, "ctf")
        self.assertEqual(
            visible,
            {"terminal_exec", "bash", "eval", "workspace_read", "workspace_read_many", "workspace_search", "workspace_write", "workspace_edit", "workspace_edit_many", "todo"},
        )

    def test_schema_export_uses_same_allowlist(self):
        registry = build_registry()
        visible = visible_tool_names(registry, "general")
        schemas = tool_schemas(registry, include=visible)
        names = {item["function"]["name"] for item in schemas}
        self.assertIn("finish", names)
        self.assertTrue({"read", "write", "edit", "bash"} <= names)
        self.assertTrue({"workspace_read", "workspace_write", "terminal_exec"}.isdisjoint(names))
        self.assertNotIn("port_scan", names)
        self.assertNotIn("binary_open", names)

    def test_compact_schema_keeps_protocol_shape_and_reduces_text(self):
        registry = build_registry()
        visible = visible_tool_names(registry, "ctf")
        full = tool_schemas(registry, include=visible)
        compact = tool_schemas(registry, include=visible, compact=True)
        self.assertEqual({item["function"]["name"] for item in full},
                         {item["function"]["name"] for item in compact})
        self.assertLess(len(str(compact)), len(str(full)))
        terminal = next(item for item in compact if item["function"]["name"] == "shell")
        self.assertIn("argv", terminal["function"]["parameters"]["properties"])


if __name__ == "__main__":
    unittest.main()

