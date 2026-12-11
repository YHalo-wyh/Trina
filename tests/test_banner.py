"""字符首页的布局、无色输出和终端兼容性。"""
from __future__ import annotations

import builtins
import re
import unittest
from unittest.mock import patch

from trina import __version__
from trina.terminal import render_home, show_home


class BannerTests(unittest.TestCase):
    def test_plain_art_is_a_silhouette_that_fits_available_columns(self):
        for width in (20, 35, 36, 40, 50, 51, 64, 88, 120):
            with self.subTest(width=width):
                text = render_home(width=width)
                self.assertTrue(all(character == "\n" or character.isprintable()
                                    for character in text))
                self.assertNotIn("\x1b[", text)
                if width >= 40:
                    body = "".join(line for line in text.splitlines()[:-1]
                                   if f"v{__version__}" not in line)
                    characters = set(body)
                    # 无色模式靠 ▀▄█ 的覆盖率画轮廓，不再有实心 ▓。
                    self.assertLessEqual(characters, set(" █▀▄▓I╲╱_|/-\\"))
                    self.assertTrue({"▀", "▄"} <= characters)
                self.assertLessEqual(max(map(len, text.splitlines())), width)
                # 版本号贴在字标下方，不再固定在最后一行。
                self.assertIn(f"v{__version__}", text)
        # 宽屏多出右侧字标，高度不变但宽度更大。
        self.assertGreater(max(map(len, render_home(width=88).splitlines())),
                           max(map(len, render_home(width=40).splitlines())))

    def test_color_adds_sgr_without_changing_layout(self):
        sgr = re.compile(r"\x1b\[[0-9;]*m")
        for width in (20, 35, 36, 40, 50, 51, 64, 88, 120):
            with self.subTest(width=width):
                colored = render_home(width=width, color=True)
                plain = render_home(width=width)
                self.assertIn("\x1b[38;2;", colored)
                # 彩色模式用上下双色 ▀ 表达明暗，字符可能不同，但行列必须一致。
                self.assertEqual(len(sgr.sub("", colored).splitlines()), len(plain.splitlines()))
                self.assertEqual([len(line) for line in sgr.sub("", colored).splitlines()],
                                 [len(line) for line in plain.splitlines()])

    def test_terminal_graphics_settings_do_not_change_character_output(self):
        for mode in ("auto", "sixel", "kitty", "iterm"):
            with self.subTest(mode=mode), patch.dict("os.environ", {
                "TRINA_LOGO_MODE": mode, "WT_SESSION": "test",
                "KITTY_WINDOW_ID": "1", "TERM_PROGRAM": "iTerm.app",
            }), patch("trina.terminal.terminal_width", return_value=88):
                output = []
                show_home(output=output.append, color=True)
                self.assertEqual(output, [render_home(width=88, color=True)])

    def test_home_needs_no_image_or_rich_dependency(self):
        original = builtins.__import__

        def without_display_dependencies(name, *args, **kwargs):
            if name.split(".")[0] in {"PIL", "rich"}:
                raise ImportError("simulated missing display dependency")
            return original(name, *args, **kwargs)

        expected = render_home(width=88, color=True)
        with patch("builtins.__import__", side_effect=without_display_dependencies):
            self.assertEqual(render_home(width=88, color=True), expected)

    def test_narrow_terminal_keeps_name_and_version_readable(self):
        self.assertEqual([line.strip() for line in render_home(width=20).splitlines()],
                         ["TRINA", f"v{__version__}"])

    def test_animation_changes_only_colors_and_none_has_stable_text(self):
        from trina.terminal import clean_text
        first = render_home(width=88, color=True, phase=0)
        later = render_home(width=88, color=True, phase=2)
        self.assertNotEqual(first, later)
        self.assertEqual(clean_text(first), clean_text(later))
        self.assertIn(f"v{__version__}", clean_text(later))

    def test_lockup_embeds_version_beside_lotus_base(self):
        wide_lines = render_home(width=88).splitlines()
        self.assertEqual(len(wide_lines), 8)
        self.assertIn("▄", wide_lines[-1])
        self.assertTrue(wide_lines[-1].endswith(f"v{__version__}"))
        narrow_lines = render_home(width=40).splitlines()
        self.assertEqual(len(narrow_lines), 9)
        self.assertEqual(narrow_lines[-1].strip(), f"v{__version__}")


if __name__ == "__main__":
    unittest.main()
