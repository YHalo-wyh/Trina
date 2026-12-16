"""Antigravity 风格斜杠命令与极简线框图标单测。"""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from prompt_toolkit.utils import get_cwidth

from trina.config import TrinaConfig
from trina.console_ui import COMMAND_ICONS, COMMAND_SYMBOLS, COMMANDS, command_names
from trina.interactive import Console
from trina.llm.base import LLMBackend, LLMConfig, LLMResponse
from trina.tools.registry import ToolRegistry


class _EchoBackend(LLMBackend):
    name = "openai"
    supports_native_tools = True

    def __init__(self) -> None:
        super().__init__(LLMConfig(backend="openai", model="test-model"))
        self.calls: list[tuple[str, str]] = []

    def complete(self, system: str, user: str, **kwargs) -> LLMResponse:
        self.calls.append((system, user))
        return LLMResponse(ok=True, text="WAL checkpoint 用 PRAGMA wal_checkpoint(TRUNCATE)。")


class TestAgentCommands(unittest.TestCase):
    def test_antigravity_icons_are_strictly_single_width_and_pentest_commands_removed(self) -> None:
        for name, sym in COMMAND_SYMBOLS.items():
            self.assertTrue(sym.isascii() and get_cwidth(sym) == 2, f"前缀 {name}={sym!r} 必须为 2 字符等宽 ASCII 避免字库回退错位")
        # 所有斜杠命令前缀互不重复
        self.assertEqual(len(COMMAND_SYMBOLS), len(set(COMMAND_SYMBOLS.values())), "斜杠命令图标不能重复")
        for cat, (sym, _) in COMMAND_ICONS.items():
            self.assertTrue(sym.isascii() and get_cwidth(sym) == 2, f"分类前缀 {cat}={sym!r} 必须为 2 字符等宽 ASCII")

        names = command_names()
        for removed in ("lab", "ranges", "hypotheses", "graph", "guard", "board", "report", "review", "audit", "play", "run"):
            self.assertNotIn(removed, names)
        for added in ("btw", "grill-me", "team", "role", "boost", "goal", "compact", "schedule", "plan"):
            self.assertIn(added, names)
        self.assertFalse({"subworker", "subagent", "teamwork", "worker"} & {s.name for s in COMMANDS})

    def test_btw_answers_without_polluting_main_chat_history(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = TrinaConfig.load().with_overrides(
                run__workspace=str(Path(tmp) / "runs"),
                audit__dir=str(Path(tmp) / "audit"),
            )
            backend = _EchoBackend()
            out: list[str] = []
            console = Console(cfg, output=out.append, backend=backend, registry=ToolRegistry([]), autostart_lab=False)
            self.addCleanup(console._cleanup)
            console.handle("/btw WAL checkpoint 怎么用")
            self.assertEqual(len(backend.calls), 1)
            self.assertTrue(any("wal_checkpoint" in line for line in out))
            # /btw 不创建也不污染主会话历史
            self.assertIsNone(console.chat)

    def test_team_mode_keeps_commands_separate_from_plain_input(self) -> None:
        cfg = TrinaConfig()
        console = Console(cfg, output=lambda _: None, backend=_EchoBackend(), registry=ToolRegistry([]),
                          autostart_lab=False)
        self.addCleanup(console._cleanup)
        with mock.patch.object(console.team, "launch") as launch:
            console.handle("/team 阅读代码 --review --check python -m unittest")
            self.assertFalse(console.team.enabled)
            self.assertTrue(launch.call_args.kwargs["review"])
            self.assertEqual(launch.call_args.kwargs["check"], ["python", "-m", "unittest"])
            self.assertFalse(console.team.check)
            console.handle("/subagent")
            self.assertTrue(console.team.enabled)
            console.handle(r'/team check "C:\Program Files\Python\python.exe" -m unittest')
            self.assertEqual(console.team.check, [r"C:\Program Files\Python\python.exe", "-m", "unittest"])
            console.handle("了解项目 --check example")
            launch.assert_called_with(cfg, "了解项目 --check example")
            console.handle("/team off")
            self.assertFalse(console.team.enabled)
            self.assertFalse(console.team.check)
            console.handle("/subworker")
            self.assertTrue(console.team.enabled)
            console.handle("/new")
            self.assertFalse(console.team.enabled)

    def test_grill_me_and_boost_route_prompts_team_dispatches_separately(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = TrinaConfig.load().with_overrides(
                run__workspace=str(Path(tmp) / "runs"),
                audit__dir=str(Path(tmp) / "audit"),
            )
            cfg.llm.reasoning_effort = "default"
            out: list[str] = []
            console = Console(cfg, output=out.append, backend=_EchoBackend(), registry=ToolRegistry([]), autostart_lab=False)
            self.addCleanup(console._cleanup)
            captured: list[str] = []
            with mock.patch.object(console, "_handle_chat_input", side_effect=captured.append), \
                    mock.patch.object(console.team, "launch") as launch:
                console.handle("/grill-me 登录模块重构")
                console.handle("/teamwork 拆分前后端并行重构")
                console.handle("/boost 排查内存泄漏根因")
            self.assertEqual(launch.call_args.args[1], "拆分前后端并行重构")
            self.assertEqual(len(captured), 2)
            self.assertIn("/grill-me", captured[0])
            self.assertIn("/boost", captured[1])
            # /boost 执行完毕后思考档位必须自动恢复
            self.assertEqual(cfg.llm.reasoning_effort, "default")


if __name__ == "__main__":
    unittest.main()
