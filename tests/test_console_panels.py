"""编程命令、全屏阅读、真实按键和鼠标回归。"""
from __future__ import annotations

import asyncio
import io
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from prompt_toolkit.application.current import create_app_session
from prompt_toolkit.data_structures import Size
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.mouse_events import MouseEventType
from prompt_toolkit.output.vt100 import Vt100_Output

from trina.config import TrinaConfig
from trina.console_panels import show_page
from trina.console_ui import ChoiceSpec, EnhancedConsoleInput, select_option
from trina.interactive import Console
from trina.tools import build_registry


class ConsolePanelTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        config = TrinaConfig().with_overrides(run__workspace=str(self.root / "runs"),
                                              audit__dir=str(self.root / "logs"))
        self.lines = []
        self.console = Console(config, registry=build_registry(["workspace"]), output=self.lines.append,
                               plain=True, autostart_lab=False)
        self.addCleanup(self.console._cleanup)
        self.stream = io.StringIO()
        self.output = Vt100_Output(self.stream, lambda: Size(rows=14, columns=48), enable_cpr=False)

    def test_status_stays_local_and_only_describes_coding(self):
        self.console._last_state = SimpleNamespace(phase="old", target="unrelated-address", counters={})
        self.console._goal_text = "修复分页"
        self.console.handle("")
        self.assertEqual(self.lines, [])
        self.console.handle("/status")
        self.assertIsNone(self.console.chat)
        status = "\n".join(self.lines)
        for label in ("编程状态", "工作区", "Git 分支", "模型", "修复分页"):
            self.assertIn(label, status)
        for removed in ("/board", "unrelated-address", "阶段", "扫描", "Flag", "审批模式"):
            self.assertNotIn(removed, status)

    def test_tools_detail_never_executes_and_run_uses_existing_handler(self):
        with patch.object(self.console, "_cmd_tool") as invoke:
            self.console.handle("/tools read")
            self.assertIn("工具 · read", "\n".join(self.lines))
            self.console.handle("/tools read --param path=a")
            invoke.assert_not_called()
            for command in ("/tools run read --param path=a", "/tool read --param path=a"):
                self.console.handle(command)
                invoke.assert_called_once_with(["read", "--param", "path=a"])
                invoke.reset_mock()
        with patch.object(self.console, "_delegate") as delegate:
            self.console.handle("/tools --json")
            delegate.assert_called_once_with(["tools", "--json"])

    def test_tool_draft_only_fills_an_empty_input_and_never_executes(self):
        with create_pipe_input() as pipe, create_app_session(input=pipe, output=self.output):
            editor = EnhancedConsoleInput(status=lambda: "就绪", running=lambda: False, plain=True,
                                          dynamic_values=self.console._completion_values)
            with patch.object(self.console, "_enhanced_input", editor), \
                    patch("trina.console_panels.show_page", return_value="draft"), \
                    patch.object(self.console, "_cmd_tool") as invoke, \
                    patch.object(editor, "show_notification") as notice, \
                    patch.object(editor.app, "loop") as loop:
                loop.call_soon_threadsafe.side_effect = lambda fn: fn()
                self.console.handle("/tools read")
                self.assertEqual(editor.buffer.text, "/tools run read --param path=")
                editor.buffer.text = "保留原始输入"
                self.console.handle("/tools read")
                self.assertEqual(editor.buffer.text, "保留原始输入")
                notice.assert_called_once()
                invoke.assert_not_called()

    def test_mouse_opens_display_commands_but_never_starts_mutations(self):
        with create_pipe_input() as pipe, create_app_session(input=pipe, output=self.output):
            editor = EnhancedConsoleInput(status=lambda: "", running=lambda: False,
                                          dynamic_values=lambda *_: [], plain=True)
            click = SimpleNamespace(event_type=MouseEventType.MOUSE_UP)
            with patch.object(editor, "_submit_input") as submit:
                for prefix, expected in (("/stat", "/status"), ("/ski", "/skills"), ("/too", "/tools"),
                                         ("/sand", "/sandbox")):
                    editor.buffer.reset()
                    editor.buffer.insert_text(prefix)
                    button = next(f[2] for f in editor._menu() if len(f) == 3)
                    button(click)
                    submit.assert_called_once()
                    submit.reset_mock()
                    self.assertEqual(editor.buffer.text, expected)
                editor.buffer.reset()
                editor.buffer.insert_text("/new")
                next(f[2] for f in editor._menu() if len(f) == 3)(click)
                submit.assert_not_called()
            for prefix in ("/schedu", "/pla", "/skil", "/diff"):
                editor.buffer.reset()
                editor.buffer.insert_text(prefix)
                self.assertFalse(editor._complete_before_submit())
                self.assertFalse(editor.buffer.text.endswith(" "))
            for prefix in ("/boost", "/btw"):
                editor.buffer.reset()
                editor.buffer.insert_text(prefix)
                self.assertTrue(editor._complete_before_submit())
                self.assertEqual(editor.buffer.text, prefix + " ")

    def test_keyboard_navigation_and_terminal_restore(self):
        with create_pipe_input() as pipe, create_app_session(input=pipe, output=self.output):
            pipe.send_text("\x1b[6~\x1b[B\x1b[C\r")
            result = show_page("编程状态", sections=[("文档", "中文\n" * 100)],
                               actions=[("a", "刷新"), ("b", "看改动")])
        self.assertEqual(result, "b")
        screen = self.stream.getvalue()
        for value in ("\x1b[?1049h", "\x1b[?1049l", "编程状态", "Esc"):
            self.assertIn(value, screen)

    def test_mouse_can_select_and_open_a_row_and_scroll_a_document(self):
        with create_pipe_input() as pipe, create_app_session(input=pipe, output=self.output):
            # 第 1 行边框，第 2 行标题，第 3 行搜索，第 5 行第二项。
            pipe.send_text("\x1b[<0;7;5M\x1b[<0;7;5m\x03")
            self.assertEqual(select_option("选择", [ChoiceSpec("one"), ChoiceSpec("two")]), "two")
        with create_pipe_input() as pipe, create_app_session(input=pipe, output=self.output):
            pipe.send_text("\x1b[<65;7;6M\x1b[<0;6;12M\x1b[<0;6;12m\x03")
            self.assertEqual(show_page("页面", sections=[("", "内容\n" * 60)], actions=[("open", "查看")]), "open")

    def test_enter_opens_status_and_returns_from_nested_usage_to_the_same_editor(self):
        from trina import console_ui

        with create_pipe_input() as pipe, create_app_session(input=pipe, output=self.output):
            editor = EnhancedConsoleInput(status=lambda: "就绪", running=lambda: False, plain=True,
                                          dynamic_values=self.console._completion_values)
            original = console_ui._panel_app
            pages = []
            errors = []

            def panel(body, title, *args, **kwargs):
                app = original(body, title, *args, **kwargs)

                def rendered(_):
                    app.after_render -= rendered
                    pages.append(title)
                    if len(pages) == 1:
                        # 从「刷新」到「用量」，兼容非 Git 目录。
                        count = 4 if self.console._branch else 3
                        pipe.send_text("\x1b[C" * count + "\r")
                    else:
                        pipe.send_text("\x1b")

                app.after_render += rendered
                return app

            async def exercise():
                pipe.send_text("/sta\r")
                for _ in range(400):
                    if len(pages) >= 3 and not editor._dispatching:
                        pipe.send_text("/quit\r")
                        return
                    await asyncio.sleep(.01)
                errors.append("嵌套页面没有返回")
                pipe.send_text("\x03")
                if editor.app.is_running:
                    editor.app.exit()

            def start(_):
                editor.app.after_render -= start
                editor.app.create_background_task(exercise())

            editor.app.after_render += start
            with patch.object(self.console, "_enhanced_input", editor), \
                    patch.object(console_ui, "_panel_app", side_effect=panel):
                editor.run(self.console.handle)
            self.assertEqual(errors, [], (pages, self.lines))
            self.assertEqual(pages, ["编程状态", "会话用量", "编程状态"])
            self.assertEqual(editor.buffer.text, "")

    def test_setup_cancel_context_returns_through_shared_loop_without_saving(self):
        """在主循环中打开设置和字段，连续取消后还能执行下一条命令。"""
        from trina import console_ui

        profile = self.root / "providers.json"
        sequence = [
            ("设置", "\r"), ("模型设置", "context\r"),
            ("上下文窗口", "custom\r"), ("自定义窗口", "900K\x1b"),
            ("上下文窗口", "custom\r"), ("自定义窗口", "\x03"),
            ("上下文窗口", "custom\r"), ("自定义窗口", "\x04"),
            ("上下文窗口", "\x1b"), ("模型设置", "\x1b"), ("设置", "\x1b"),
            ("编程状态", "\x1b"),
        ]
        pages, errors = [], []
        with create_pipe_input() as pipe, create_app_session(input=pipe, output=self.output):
            editor = EnhancedConsoleInput(status=lambda: "就绪", running=lambda: False, plain=True,
                                          dynamic_values=self.console._completion_values)
            factory = console_ui._panel_app

            def panel(body, title, *args, **kwargs):
                app = factory(body, title, *args, **kwargs)

                def ready(_):
                    app.after_render -= ready
                    index = len(pages)
                    pages.append(title.split("（")[0])
                    if app.loop is not editor.app.loop:
                        errors.append("子页未复用编辑器事件循环")
                    keys = sequence[index][1] if index < len(sequence) else "\x1b"
                    app.loop.call_later(.01, pipe.send_text, keys)

                app.after_render += ready
                return app

            async def exercise():
                loop = asyncio.get_running_loop()
                previous = loop.get_exception_handler()
                loop.set_exception_handler(lambda _, ctx: errors.append(str(ctx.get("exception"))))
                try:
                    for command, count in (("/setup", len(sequence) - 1), ("/status", len(sequence))):
                        pipe.send_text(command + "\r")
                        for _ in range(500):
                            await asyncio.sleep(.01)
                            if len(pages) >= count and not editor._dispatching:
                                break
                        else:
                            errors.append(f"{command} 未正常返回")
                            editor.app.exit()
                            return
                    pipe.send_text("/quit\r")
                finally:
                    loop.set_exception_handler(previous)

            editor.app.pre_run_callables.append(lambda: editor.app.create_background_task(exercise()))
            with patch.dict("os.environ", {"TRINA_HOME": str(self.root), "TRINA_PROVIDERS_FILE": str(profile)}), \
                    patch.object(self.console, "_custom_output", False), \
                    patch.object(self.console, "_enhanced_input", editor), \
                    patch("trina.interactive.enhanced_input_available", return_value=True), \
                    patch("trina.model_ui.enhanced_input_available", return_value=True), \
                    patch.object(console_ui, "_panel_app", side_effect=panel):
                editor.run(self.console.handle)
        self.assertEqual(errors, [], (pages, self.lines))
        self.assertEqual(pages, [title for title, _ in sequence])
        self.assertEqual(self.console.config.llm.context_window, 0)
        self.assertFalse(profile.exists())

    def test_settings_tabs_mouse_search_and_return_position(self):
        from trina.console_ui import SettingsCursor, SettingsRow, select_settings

        changed = []
        rows = [SettingsRow("model", "供应商", "模型"), SettingsRow("context", "上下文", "模型"),
                SettingsRow("theme", "配色", "界面"), SettingsRow("icons", "图标", "界面"),
                SettingsRow("notify", "提醒", "通知", cycle=lambda: changed.append(1) or "开启")]
        state = SettingsCursor()

        def choose(keys):
            with create_pipe_input() as pipe, create_app_session(input=pipe, output=self.output):
                pipe.send_text(keys)
                return select_settings("设置", rows, cursor=state, plain=True)

        self.assertEqual(choose("\x1b[C\x1b[B\r"), "icons")
        self.assertEqual((state.group, state.index), ("界面", 1))
        self.assertEqual(choose("\r"), "icons")
        self.assertEqual(choose("context\r"), "context")
        self.assertEqual(state.query, "context")
        self.assertIsNone(choose("\x03\x03"))
        self.assertEqual(state.query, "")
        # 第三行为分类，点击通知，再点击第一项开关，最后返回。
        self.assertIsNone(choose("\x1b[<0;17;3M\x1b[<0;17;3m\x1b[<0;7;5M\x1b[<0;7;5m\x03"))
        self.assertEqual(state.group, "通知")
        self.assertEqual(changed, [1])

    def test_setup_supports_theme_aliases_and_failed_writes_leave_config_unchanged(self):
        from trina.ui_preferences import read_preferences

        with patch.dict("os.environ", {"TRINA_HOME": str(self.root)}):
            self.console.handle("/setup theme contrast")
            self.assertEqual(self.console.config.ui.output_palette, "high_contrast")
            self.assertEqual(read_preferences(self.root)["ui.output_palette"], "high_contrast")
            with patch("trina.ui_preferences.save_preference", side_effect=OSError("unwritable")):
                self.console.handle("/setup theme light")
            self.assertIn("无法保存设置", "\n".join(self.lines))
            self.console.handle("/setup theme invalid")
            self.assertEqual(self.console.config.ui.output_palette, "high_contrast")
            self.assertEqual(read_preferences(self.root)["ui.output_palette"], "high_contrast")

    def test_display_commands_use_fullscreen_even_without_data(self):
        commands = ["/usage", "/context", "/history", "/tasks", "/jobs", "/queue",
                    "/goal", "/schedule", "/plan", "/status", "/team status", "/help diff"]
        with patch.object(self.console, "_enhanced_input", object()), \
                patch("trina.console_panels.show_page", return_value=None) as page:
            for command in commands:
                with self.subTest(command=command):
                    self.console.handle(command)
                    self.assertEqual(page.call_count, 1, self.lines)
                    page.reset_mock()
            page.side_effect = ["tasks", None, None]
            self.console.handle("/status")
            self.assertEqual([c.args[0] for c in page.call_args_list], ["编程状态", "任务清单", "编程状态"])

    def test_skill_picker_reads_reference_and_returns_to_directory(self):
        folder = self.root / "review"
        (folder / "references").mkdir(parents=True)
        (folder / "SKILL.md").write_text("---\nname: review\ndescription: review files\n---\nmain", "utf-8")
        (folder / "references" / "guide.md").write_text("test details", "utf-8")
        with patch.dict("os.environ", {"TRINA_SKILL_DIRS": str(folder)}), \
                patch.object(self.console, "_enhanced_input", object()), \
                patch("trina.console_ui.select_option", side_effect=["review", "references/guide.md", None]), \
                patch("trina.console_panels.show_page", side_effect=["docs", None]) as page:
            self.console.handle("/skills")
            self.assertEqual(page.call_count, 2)
            self.assertEqual(page.call_args.kwargs["sections"][0][1], "test details")
            refs = self.console._completion_values("skills", ["review"])
            self.assertEqual([c.value for c in refs], ["references/guide.md"])
