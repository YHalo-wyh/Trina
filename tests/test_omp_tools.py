"""OMP 基础工具（workspace_find）、思考旁显秒数与列表悬挂缩进单测。"""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from trina.config import TrinaConfig
from trina.console_state import ConsoleContext
from trina.markdown_view import render_markdown_fragments, wrap_fragments
from trina.scope import ScopeGuard
from trina.terminal import render_thinking
from trina.tools import build_registry
from trina.tools.workspace import WorkspaceFind


class TestOmpToolsAndOutput(unittest.TestCase):
    def test_thinking_elapsed_and_no_stopwatch_emoji(self) -> None:
        text = str(render_thinking("分析入口", final=False, elapsed=3.2, color=False))
        self.assertIn("思考中 · 3s", text)
        self.assertNotIn("⏱", text)
        rail = "".join(t for _, t in ConsoleContext("运行中", "deepseek-chat", "C:/demo", "demo", duration_seconds=3).rail(100))
        self.assertNotIn("⏱", rail)
        self.assertNotIn("📁", rail)
        self.assertIn("3s", rail)

    def test_markdown_list_hanging_indent(self) -> None:
        md = "- 第一条非常长的测试说明用来触发自动折行检查续行是否正确悬挂对齐到文字起点"
        frags = render_markdown_fragments(md, color=False)
        wrapped = "".join(t for _, t in wrap_fragments(frags, 24)).splitlines()
        self.assertGreaterEqual(len(wrapped), 2)
        self.assertTrue(wrapped[0].startswith("• "))
        self.assertTrue(wrapped[1].startswith("  "), f"列表续行应悬挂缩进 2 格，实际: {wrapped[1]!r}")

    def test_workspace_find_ignores_noise_dirs_and_is_readonly(self) -> None:
        registry = build_registry()
        tool = registry.get("workspace_find")
        self.assertIsNotNone(tool)
        self.assertTrue(tool.spec.read_only)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "src").mkdir()
            (root / "src" / "app.py").write_text("print(1)", encoding="utf-8")
            (root / ".git").mkdir()
            (root / ".git" / "config").write_text("ignored", encoding="utf-8")
            (root / "node_modules").mkdir()
            (root / "node_modules" / "pkg.py").write_text("ignored", encoding="utf-8")
            cfg = TrinaConfig.load().with_overrides(run__workspace=str(root), audit__dir=str(root / "audit"))
            ctx = SimpleNamespace(
                config=cfg,
                guard=ScopeGuard(cfg.scope),
                workspace=root,
            )
            res = WorkspaceFind().run(ctx, path=str(root), pattern="*.py")
            self.assertTrue(res.ok)
            paths = [row["path"] for row in res.data["files"]]
            self.assertEqual(paths, ["src/app.py"])


if __name__ == "__main__":
    unittest.main()
