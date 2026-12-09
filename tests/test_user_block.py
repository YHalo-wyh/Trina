"""用户输入块的底色遮罩：宽度、换行、无色回退与主题取色。"""
from __future__ import annotations

import re
import unittest

from trina.console_state import _cells
from trina.markdown_view import _style_ansi
from trina.terminal import render_user_block

SGR = re.compile(r"\x1b\[[0-9;]*m")


class UserBlockTests(unittest.TestCase):
    message = "你好，帮我看一下这个仓库的结构和最近几次提交，顺便给一份依赖清单。"

    def test_plain_output_has_no_escape_and_two_space_indent(self):
        text = render_user_block(self.message, width=40)
        self.assertNotIn("\x1b[", text)
        for line in text.splitlines():
            self.assertTrue(line.startswith("  "), line)

    def test_colored_lines_fill_the_width_with_a_background(self):
        text = render_user_block(self.message, width=40, color=True)
        self.assertIn("\x1b[48;2;", text)
        self.assertNotIn("你 ", text.splitlines()[0])
        for line in text.splitlines():
            self.assertTrue(line.endswith("\x1b[0m"), line[-8:])
            self.assertEqual(_cells(SGR.sub("", line)), 40)

    def test_long_message_wraps_within_width(self):
        text = render_user_block("很长的一句话" * 20, width=24, color=True)
        self.assertGreater(len(text.splitlines()), 1)
        for line in text.splitlines():
            self.assertEqual(_cells(SGR.sub("", line)), 24)

    def test_background_follows_palette(self):
        dark = render_user_block("测试", width=20, color=True)
        saturn = render_user_block("测试", width=20, color=True, palette="saturn")
        self.assertIn("48;2;51;40;60", dark)
        self.assertIn("48;2;30;41;59", saturn)

    def test_mono_palette_has_no_background(self):
        text = render_user_block("hi", width=10, color=True, palette="mono")
        self.assertTrue(text.startswith("  hi"), text)

    def test_label_is_absent(self):
        self.assertNotIn("你", render_user_block("只显示正文", width=30, color=True)
                         .split("只显示正文")[0])


class StyleTests(unittest.TestCase):
    def test_background_hex_becomes_truecolor(self):
        self.assertEqual(_style_ansi("bg:#33283c"), "\x1b[48;2;51;40;60m")

    def test_foreground_and_background_combine(self):
        self.assertEqual(_style_ansi("bg:#000000 #ffffff"), "\x1b[48;2;0;0;0;38;2;255;255;255m")


if __name__ == "__main__":
    unittest.main()
