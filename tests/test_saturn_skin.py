"""Saturn 皮肤：字形布局、无色输出与主题接线。"""
from __future__ import annotations

import re
import unittest

from trina import saturn_skin as skin
from trina.config import UIConfig
from trina.console_state import ConsoleContext
from trina.output_styles import PALETTES, output_style
from trina.terminal import render_home
from trina.ui_theme import THEME_LABELS, ascii_mode, theme_name, ui_style

SGR = re.compile(r"\x1b\[[0-9;]*m")


def plain(value: str) -> str:
    return SGR.sub("", value)


class WordmarkTests(unittest.TestCase):
    def test_rows_are_equal_width(self):
        lines = skin.wordmark_lines()
        self.assertEqual(len(lines), 5)
        self.assertEqual(len({skin.cells(line) for line in lines}), 1)

    def test_color_only_adds_foreground(self):
        colored = skin.render_wordmark(colored=True)
        self.assertIn("\x1b[38;2;", "\n".join(colored))
        self.assertEqual([plain(line) for line in colored], skin.render_wordmark())


class PlanetTests(unittest.TestCase):
    def test_planet_is_ten_rows_by_thirty_cells(self):
        lines = skin.render_planet()
        self.assertEqual(len(lines), 10)
        self.assertTrue(all(skin.cells(line) == 30 for line in lines))

    def test_frame_changes_shape_not_width(self):
        first, later = skin.render_planet(0), skin.render_planet(6)
        self.assertNotEqual(first, later)
        self.assertEqual([skin.cells(line) for line in first], [skin.cells(line) for line in later])

    def test_color_preserves_characters(self):
        self.assertEqual([plain(line) for line in skin.render_planet(0, colored=True)],
                         skin.render_planet())


class LayoutTests(unittest.TestCase):
    def test_logo_fits_every_width(self):
        for width in (16, 22, 39, 40, 72, 73, 80, 120):
            with self.subTest(width=width):
                lines = skin.render_logo(width)
                self.assertTrue(lines)
                self.assertLessEqual(max(skin.cells(line) for line in lines), width)

    def test_wide_logo_has_wordmark_and_tagline(self):
        text = "\n".join(skin.render_logo(120))
        self.assertIn("|_   _|", text)
        self.assertIn("Autonomous Pentest Kernel", text)

    def test_composer_lines_are_exact_width(self):
        for width in (20, 40, 80):
            with self.subTest(width=width):
                for line in (skin.composer_top("Trina", width),
                             skin.composer_row("输入任务或 / 命令...", width),
                             skin.composer_bottom(width)):
                    self.assertEqual(skin.cells(line), width)

    def test_composer_color_keeps_layout(self):
        for width in (20, 40, 80):
            with self.subTest(width=width):
                colored = (skin.composer_top("Trina", width, colored=True),
                           skin.composer_row("abc", width, colored=True),
                           skin.composer_bottom(width, colored=True))
                self.assertEqual([skin.cells(line) for line in colored], [width, width, width])
                self.assertEqual(plain(colored[1]), skin.composer_row("abc", width))

    def test_dock_drops_right_side_when_narrow(self):
        left, right = "trina · 就绪", "CTX ═══●──── 41%"
        self.assertEqual(skin.cells(skin.dock(left, right, 60)), 60)
        narrow = skin.dock(left, right, 18)
        self.assertNotIn("CTX", narrow)
        self.assertLessEqual(skin.cells(narrow), 18)

    def test_gauge_is_an_orbit_track(self):
        self.assertEqual(skin.gauge(-1.0), "●" + "─" * 7)
        self.assertEqual(skin.gauge(2.0), "═" * 7 + "◉")
        self.assertEqual(skin.gauge(0.5), "════●───")
        self.assertEqual(len(skin.gauge(0.3, 5)), 5)
        self.assertEqual(len(skin.gauge(0.92)), 8)

    def test_satellite_tree_marks_root_and_focus(self):
        rows = skin.satellite_rows(
            [("main", "idle", "main"), ("reviewer", "thinking", "worker")], selected=1)
        self.assertTrue(rows[0].startswith(skin.ROOT_GLYPH))
        self.assertIn(skin.FOCUS_GLYPH + skin.TREE_GLYPH, rows[1])
        self.assertIn(skin.SPINNER_FRAMES[0], rows[1])


class ThemeWiringTests(unittest.TestCase):
    def test_theme_name_and_labels(self):
        self.assertEqual(theme_name("saturn"), "saturn")
        self.assertEqual(theme_name("amber"), "saturn")
        self.assertIn("saturn", THEME_LABELS)
        self.assertFalse(ascii_mode("saturn"))

    def test_style_and_output_palette_expose_saturn(self):
        self.assertIn("saturn", PALETTES)
        self.assertTrue(output_style("heading", "saturn"))
        self.assertIn("prompt", ui_style("saturn"))

    def test_config_accepts_saturn(self):
        UIConfig(output_palette="saturn").validate()

    def test_home_uses_saturn_logo(self):
        home = render_home(width=80, palette="saturn")
        self.assertIn("Autonomous Pentest Kernel", home)
        self.assertLessEqual(max(skin.cells(line) for line in home.splitlines()), 80)
        self.assertNotEqual(home, render_home(width=80))

    def test_footer_and_rail_switch_skin(self):
        options = dict(status="就绪", model="qwen3", directory="D:/proj", task="任务",
                       context_tokens=41_000, context_window=100_000)
        saturn = ConsoleContext(skin="saturn", **options)
        footer = "".join(text for _, text in saturn.footer(120))
        rail = "".join(text for _, text in saturn.rail(120))
        self.assertIn(skin.ROOT_GLYPH, footer)
        self.assertIn("CTX", rail)
        self.assertIn("●", rail)
        default = ConsoleContext(**options)
        self.assertNotIn("═", "".join(text for _, text in default.rail(120)))


if __name__ == "__main__":
    unittest.main()
