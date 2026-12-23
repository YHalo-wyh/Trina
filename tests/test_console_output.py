"""工具卡、正文流和本地只读记录的终端回归。"""
from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from prompt_toolkit.application.current import create_app_session
from prompt_toolkit.data_structures import Point
from prompt_toolkit.formatted_text import fragment_list_to_text
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.mouse_events import MouseButton, MouseEvent, MouseEventType
from prompt_toolkit.output import DummyOutput

from trina.brain.chat import _VisibleStream
from trina.command_output import command_excerpt, read_command_record
from trina.console_ui import EnhancedConsoleInput
from trina.event_view import EventTranscript
from trina.events import EventBus
from trina.llm import LLMStreamEvent
from trina.tools.registry import ToolResult


class ConsoleOutputTests(unittest.TestCase):
    def setUp(self):
        from contextlib import ExitStack
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.pipe = stack.enter_context(create_pipe_input())
        stack.enter_context(create_app_session(input=self.pipe, output=DummyOutput()))
        self.ui = EnhancedConsoleInput(status=lambda: "", running=lambda: True,
                                       dynamic_values=lambda *_: (), plain=True)
        self.ui.buffer.text = "草稿"
        self.bus = EventBus(":memory:", "demo")
        self.addCleanup(self.bus.close)
        self.view = EventTranscript(self.ui.write, editor=self.ui)
        self.bus.subscribe(self.view.consume)

    def screen(self):
        control = self.ui.transcript_control
        control.create_content(90, 140)
        return "\n".join(fragment_list_to_text(row) for row in control.rows)

    def finish(self, key, count=30, status="completed"):
        self.bus.publish("tool.finished", call_id=key, tool="terminal_exec", status=status,
                         data={"stdout": "\n".join(f"{key}-{i:02d}" for i in range(count))})

    def test_toggle_rerenders_each_card_at_constant_width(self):
        for key in "abc":
            self.finish(key)
        self.assertNotIn("-15", self.screen())
        self.ui.toggle_all_tools()
        screen = self.screen()
        for key in "abc":
            self.assertIn(key + "-15", screen)
        self.ui.toggle_all_tools()
        self.assertNotIn("-15", self.screen())

    def test_bash_keeps_command_when_silent_and_across_view_modes(self):
        self.ui.tool_activity = "concise"
        command = "git status --short"
        self.bus.publish("tool.requested", call_id="status", tool="bash", params={"command": command})
        self.assertIn(command, self.screen())
        self.bus.publish("tool.started", call_id="status", tool="bash",
                         params={"command": command, "cwd": "project", "timeout": 120, "pty": True})
        self.assertIn(command, self.screen())
        self.bus.publish("tool.finished", call_id="status", tool="bash", status="completed",
                         command="/bin/bash -lc " + command, duration=.1, summary="bash 完成，退出码 0",
                         data={"stdout": "", "stderr": "", "exit_code": 0})
        self.assertEqual(len(self.ui._chunks), 1)
        self.assertIn(command, self.screen())
        self.assertNotIn("bash 完成", self.screen())
        card = self.ui._chunks[0].tool_card
        self.assertIn("git status", card.at_width(24))
        self.assertIn(command, card.log_text()[1])
        self.ui.toggle_all_tools()
        expanded = self.screen()
        self.assertEqual(expanded.count(command), 1)
        self.assertLess(expanded.index(command), expanded.index("─── Output"))
        self.assertNotIn("-lc", expanded)
        self.assertNotIn('"timeout"', expanded)
        self.assertIn("exit 0", expanded)
        self.assertIn("（无输出）", expanded)

    def test_bash_replay_shows_original_multiline_command_above_output(self):
        command = "printf '%s' '一 二' | cat\nprintf done"
        self.bus.publish("tool.started", call_id="pipe", tool="bash", params={"command": command})
        self.bus.publish("tool.output", call_id="pipe", stream="stdout", delta="部分输出")
        self.assertIn("部分输出", self.screen())
        self.bus.publish("tool.finished", call_id="pipe", tool="bash", status="failed",
                         command="/bin/bash -lc " + command, error="退出码 1",
                         data={"stdout": "部分输出", "stderr": "操作失败", "exit_code": 1})
        plain = []
        replay = EventTranscript(plain.append)
        for event in self.bus.replay():
            replay.consume(event)
        for card in (self.screen(), plain[0]):
            self.assertIn("printf '%s' '一 二' | cat", card)
            self.assertLess(card.index("printf done"), card.index("─── Output"))
            self.assertLess(card.index("─── Output"), card.index("部分输出"))
            self.assertIn("操作失败", card)
            self.assertNotIn("-lc", card)

    @patch("trina.transcript.copy_to_terminal")
    def test_mouse_and_keys_keep_the_same_target(self, copy):
        self.finish("long")
        self.finish("short", 1)
        self.screen()
        self.ui.select_tool_row(0)
        self.assertIn("long-15", self.screen())
        self.assertIn("点击标题收起", self.screen())
        self.ui._tool_action(copy=True)
        self.assertIn("long-15", copy.call_args.args[0])
        control = self.ui.transcript_control
        for kind in (MouseEventType.MOUSE_DOWN, MouseEventType.MOUSE_UP):
            control.mouse_handler(MouseEvent(Point(x=1, y=control.starts[1]), kind, MouseButton.LEFT, frozenset()))
        self.ui._tool_action(copy=True)
        self.assertIn("short-00", copy.call_args.args[0])
        self.assertEqual(self.ui.buffer.text, "草稿")

    def test_ctrl_o_hint_tracks_global_state_and_new_cards(self):
        self.ui.tool_activity = "concise"
        self.ui.buffer.text = ""
        self.finish("one")
        self.assertIn("Ctrl+O 展开", self.screen())
        self.assertIn("Ctrl+O 全部展开", fragment_list_to_text(self.ui._input_hint()))
        self.ui.toggle_all_tools()
        self.finish("two")
        expanded = self.screen()
        self.assertEqual(expanded.count("Ctrl+O 收起"), 2)
        self.assertIn("two-15", expanded)
        self.assertIn("Ctrl+O 全部收起", fragment_list_to_text(self.ui._input_hint()))
        self.ui.toggle_all_tools()
        self.assertNotIn("-15", self.screen())
        self.assertEqual(self.screen().count("Ctrl+O 展开"), 2)

    def test_ctrl_shortcuts_preserve_input_and_switch_display(self):
        from trina.console_ui import command_help_sections
        self.finish("build")
        self.screen()
        with patch.object(self.ui, "_open_tool_log") as open_log:
            self.pipe.send_text("\x18\x18\x0c\x14\r")
            self.assertEqual(self.ui.app.run(), "草稿")
            self.assertEqual(self.ui.tool_activity, "concise")
            self.assertFalse(self.ui.app.mouse_support())
            open_log.assert_called_once_with()
        help_text = dict(command_help_sections())["常用快捷键"]
        for key in ("Ctrl+X", "Ctrl+L", "Ctrl+O", "Ctrl+Y", "Ctrl+T", "Ctrl+G"):
            self.assertIn(key, help_text)

    @patch("trina.transcript.copy_to_terminal")
    def test_log_reader_ctrl_y_copies_retained_log(self, copy):
        from trina.console_panels import show_tool_log
        self.pipe.send_text("\x19\x03")
        show_tool_log("build", "first\nlast", plain=True, theme="dark")
        self.assertEqual(copy.call_args.args[0], "first\nlast")

    def test_hidden_mode_keeps_attention_and_restores_cards(self):
        self.finish("one")
        self.finish("two")
        self.finish("failure", 1, "failed")
        self.bus.publish("tool.approval_requested", call_id="pending", tool="read")
        self.ui.cycle_tool_activity()
        hidden = self.screen()
        self.assertNotIn("one-00", hidden)
        self.assertIn("failure-00", hidden)
        self.assertIn("待审批", hidden)
        self.assertEqual(self.ui.transcript_control.starts[:3], [0, 0, 0])
        self.assertFalse(self.ui.toggle_all_tools())
        self.assertEqual(hidden, self.screen())
        self.ui.cycle_tool_activity()
        self.assertIn("one-00", self.screen())
        self.assertEqual(self.ui.transcript_control.starts[:3], [0, 1, 2])
        self.ui.toggle_all_tools()
        self.assertIn("two-15", self.screen())
        self.ui.cycle_tool_activity()
        self.assertNotIn("two-15", self.screen())

    def test_record_view_includes_middle_and_does_not_repeat_tool(self):
        self.finish("build", 600)
        self.assertNotIn("build-300", self.screen())
        self.assertIn("build-300", self.ui._chunks[0].tool_card.log_text()[1])
        self.assertEqual(self.bus.last_seq, 1)

    def test_model_keeps_diagnostic_and_tail(self):
        data = "first\n" + "ok\n" * 3000 + "ERROR at source.py\n" + "ok\n" * 3000 + "FAILED last"
        excerpt = command_excerpt(data, 12000)
        self.assertLessEqual(len(excerpt), 12000)
        result = ToolResult(ok=False, data={"evidence_id": "cmd-test", "stdout": excerpt, "stderr": "more" * 2000})
        obs = result.to_observation(max_chars=1800)
        for part in ("first", "ERROR at source.py", "FAILED last", "输出已截断"):
            self.assertIn(part, obs)
        self.assertTrue(result.truncated)
        self.assertLessEqual(len(obs), 1800)

    def test_only_verified_command_record_is_loaded_on_demand(self):
        with tempfile.TemporaryDirectory() as tmp:
            key = "cmd-" + "a" * 32
            raw = json.dumps({"stdout": "before\x1b[31m middle", "stderr": "after"}).encode()
            digest = hashlib.sha256(raw).hexdigest()
            path = Path(tmp) / (key + ".json")
            path.write_bytes(raw)
            calls = []

            def load(run, evidence, checksum):
                calls.append(run)
                return read_command_record(Path(tmp), evidence, checksum)
            self.view.record_loader = load
            self.bus.publish("tool.finished", call_id="build", tool="terminal_exec", status="completed",
                             artifact_ref="../other.json", truncated=True, data={"evidence_id": key, "stdout": "tail"},
                             metadata={"command_output": {"sha256": digest}})
            self.screen()
            self.assertFalse(calls)
            card = self.ui._chunks[0].tool_card
            self.assertIn("before middle", card.log_text()[1])
            self.assertEqual(calls, ["demo"])
            path.write_text("{}", encoding="utf-8")
            self.assertIn("仅显示保留部分", card.log_text()[1])
            with self.assertRaises(ValueError):
                read_command_record(Path(tmp), "../" + key, digest)

    def test_stream_keeps_markdown_and_defers_protocol_prefix(self):
        seen = []
        stream = _VisibleStream(lambda value, _: seen.append(value))
        for text in ("[进", "展] 查阅", "完成"):
            stream.on_event(LLMStreamEvent("text_delta", delta=text))
        self.assertEqual(seen, ["[进展] 查阅", "[进展] 查阅完成"])
        self.assertEqual(_VisibleStream.public_note('[{"action":"read"}]'), "")
        self.assertIn("[链接]", _VisibleStream.public_note("[链接](file.md)"))
        text = "**第一段**\n\n" + "内容\n\n" * 600 + "```py\nprint('one')\n\nprint('two')\n"
        self.ui.update_stream(text)
        first = self.screen()
        self.assertIn("第一段", first)
        self.assertNotIn("**", first)
        self.assertNotIn("```", first)
        self.assertIn("print('two')", first)
        row = self.ui.transcript_control.rows[0]
        self.ui.update_stream(text + "```\n\n**最后**")
        self.assertIn("最后", self.screen())
        self.assertIs(row, self.ui.transcript_control.rows[0])
