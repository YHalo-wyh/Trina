"""OMP 风格交互体验单测：真实模型 ID、去主题、大段粘贴胶囊、Ctrl+O 全局展开/折叠与排队弹出。"""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from trina.config import TrinaConfig
from trina.console_ui import PasteStore, command_names
from trina.interactive import Console
from trina.model_names import base_name, display_model
from trina.tools.registry import ToolRegistry
from trina.ui_preferences import PREFERENCES


class TestOmpUx(unittest.TestCase):
    def test_model_display_preserves_exact_provider_id(self) -> None:
        self.assertEqual(base_name("deepseek-flash"), "deepseek-flash")
        self.assertEqual(base_name("deepseek-reasoner"), "deepseek-reasoner")
        self.assertEqual(display_model("deepseek-flash", "max"), "deepseek-flash Max")
        self.assertEqual(display_model("gpt-4o", "default"), "gpt-4o")
        self.assertEqual(display_model("deepseek/deepseek-chat", "high"), "deepseek/deepseek-chat High")

    def test_theme_command_and_preference_removed(self) -> None:
        self.assertNotIn("theme", PREFERENCES)
        self.assertNotIn("theme", command_names())
        self.assertNotIn("colors", command_names())

    def test_paste_store_collapses_large_paste_and_expands_losslessly(self) -> None:
        store = PasteStore(line_threshold=8, char_threshold=400)
        # 短文本原样返回
        self.assertEqual(store.capture("hello\nworld"), "hello\nworld")

        # 超过 8 行的多行文本折叠为胶囊
        big_lines = "\n".join(f"line-{i}" for i in range(20))
        token1 = store.capture(big_lines)
        self.assertEqual(token1, "[Pasted #1 · 20 lines]")

        # 单行超长文本折叠为字符胶囊
        big_single = "A" * 520
        token2 = store.capture(big_single)
        self.assertEqual(token2, "[Pasted #2 · 520 chars]")

        # 混排提交时 100% 无损展开
        combined = f"请分析这两段：\n{token1}\n以及\n{token2}"
        expanded = store.expand(combined)
        self.assertIn("line-0", expanded)
        self.assertIn("line-19", expanded)
        self.assertIn(big_single, expanded)
        self.assertNotIn("[Pasted #", expanded)

    def test_toggle_all_tools_flips_all_tool_cards(self) -> None:
        from prompt_toolkit.application.current import create_app_session
        from prompt_toolkit.input import create_pipe_input
        from prompt_toolkit.output import DummyOutput
        from trina.console_ui import EnhancedConsoleInput
        from trina.terminal import ResponsiveText

        with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
            ui = EnhancedConsoleInput(status=lambda: "就绪", running=lambda: False, dynamic_values=lambda *_: (), plain=True)
            card1 = SimpleNamespace(expanded=False, at_width=lambda w: "tool-1", __str__=lambda self=None: "tool-1")
            card2 = SimpleNamespace(expanded=False, at_width=lambda w: "tool-2", __str__=lambda self=None: "tool-2")
            t1 = ResponsiveText("tool-1", lambda w: "tool-1")
            t1.tool_card = card1
            t2 = ResponsiveText("tool-2", lambda w: "tool-2")
            t2.tool_card = card2
            ui._chunks.extend([t1, t2])
            ui._tool_indices["c1"] = 0
            ui._tool_indices["c2"] = 1

            self.assertTrue(ui.toggle_all_tools())
            self.assertTrue(card1.expanded)
            self.assertTrue(card2.expanded)
            self.assertFalse(ui.toggle_all_tools())
            self.assertFalse(card1.expanded)
            self.assertFalse(card2.expanded)

    def test_followup_queue_and_pop_latest_draft(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = TrinaConfig.load().with_overrides(
                run__workspace=str(Path(tmp) / "runs"),
                audit__dir=str(Path(tmp) / "audit"),
            )
            out: list[str] = []
            console = Console(cfg, output=out.append, registry=ToolRegistry([]), autostart_lab=False)
            self.addCleanup(console._cleanup)
            console._enqueue_draft("普通草稿 A")
            console._enqueue_followup("尾随任务 B")
            # Alt+Up 优先弹出最新 Follow-up，再弹出待发草稿
            self.assertEqual(console._pop_latest_draft(), "尾随任务 B")
            self.assertEqual(console._pop_latest_draft(), "普通草稿 A")
            self.assertIsNone(console._pop_latest_draft())


if __name__ == "__main__":
    unittest.main()
