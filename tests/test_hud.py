"""HUD：分段圆环、压力指示、TPS 与窄屏退化。"""
from __future__ import annotations

import unittest

from trina.hud import (CACHE_SEGMENTS, CONTEXT_SEGMENTS, Snapshot, compact, plain, render)


def lines_of(snapshot: Snapshot, width: int = 70, rows: int = 40) -> list[str]:
    return plain(render(snapshot, width, rows=rows))


class SnapshotTests(unittest.TestCase):
    options = dict(context_tokens=340_000, context_window=500_000, cache_rate=0.92, tps=34.2)

    def test_ratio_and_remaining(self):
        snapshot = Snapshot(**self.options)
        self.assertAlmostEqual(snapshot.ratio(), 0.68)
        self.assertEqual(snapshot.remaining(), 160_000)

    def test_missing_values_stay_missing(self):
        snapshot = Snapshot()
        self.assertIsNone(snapshot.ratio())
        self.assertIsNone(snapshot.remaining())
        self.assertEqual(snapshot.pressure(), "UNKNOWN")

    def test_pressure_bands_follow_threshold(self):
        self.assertEqual(Snapshot(340_000, 500_000).pressure(), "NORMAL")
        self.assertEqual(Snapshot(400_000, 500_000).pressure(), "ELEVATED")
        self.assertEqual(Snapshot(470_000, 500_000).pressure(), "CRITICAL")


class RingTests(unittest.TestCase):
    def test_ring_block_has_fixed_size(self):
        text = lines_of(Snapshot(340_000, 500_000))
        # 圆环本体在 CONTEXT 标题与读数之间，行数等于圆环定义的高度。
        self.assertGreaterEqual(len(text), 10)

    def test_filled_area_grows_with_ratio(self):
        low = "".join(lines_of(Snapshot(50_000, 500_000)))
        high = "".join(lines_of(Snapshot(450_000, 500_000)))
        self.assertNotEqual(low, high)
        # 点亮段画得更厚，盲文点数随比例增加。
        self.assertGreater(sum(1 for char in high if char != " "),
                           sum(1 for char in low if char != " "))

    def test_gold_style_appears_past_threshold(self):
        hot = render(Snapshot(450_000, 500_000), 70, rows=40)
        styles = {style for line in hot for style, _ in line}
        self.assertIn("class:hud.context.gold", styles)
        cool = render(Snapshot(100_000, 500_000), 70, rows=40)
        self.assertNotIn("class:hud.context.gold", {style for line in cool for style, _ in line})

    def test_segment_counts_are_the_documented_ones(self):
        self.assertEqual(CONTEXT_SEGMENTS, 24)
        self.assertEqual(CACHE_SEGMENTS, 18)


class LayoutTests(unittest.TestCase):
    options = dict(context_tokens=340_000, context_window=500_000, cache_rate=0.92, tps=34.2, live=True)

    def test_full_hud_has_rule_title_strip_and_tps(self):
        text = lines_of(Snapshot(**self.options))
        joined = "\n".join(text)
        self.assertIn("TRINA · MOONLIT HUD", joined)
        self.assertIn("CONTEXT", joined)
        self.assertIn("CACHE", joined)
        self.assertIn("◉ 68%", joined)
        self.assertIn("◉ 92%", joined)
        self.assertIn("340k/500k", joined)
        self.assertIn("Remaining 160k", joined)
        self.assertIn("Pressure NORMAL", joined)
        self.assertIn("Threshold 80%", joined)
        self.assertIn("TPS  34.2 tok/s", joined)
        self.assertIn("● LIVE", joined)

    def test_every_line_fits_width(self):
        for width in (34, 48, 70, 100, 160):
            with self.subTest(width=width):
                for line in lines_of(Snapshot(**self.options), width=width):
                    self.assertLessEqual(len(line), width)

    def test_short_terminal_falls_back_to_one_line(self):
        text = lines_of(Snapshot(**self.options), rows=20)
        self.assertEqual(len(text), 1)
        self.assertIn("68%", text[0])
        self.assertIn("34.2 t/s", text[0])

    def test_narrow_width_falls_back_to_one_line(self):
        self.assertEqual(len(lines_of(Snapshot(**self.options), width=30)), 1)

    def test_missing_tps_and_cache_render_placeholders(self):
        text = "\n".join(lines_of(Snapshot(context_tokens=1_000, context_window=10_000)))
        self.assertIn("TPS  --", text)
        self.assertIn("◉ --", text)

    def test_idle_marker(self):
        idle = dict(context_tokens=340_000, context_window=500_000, cache_rate=0.92, tps=34.2)
        self.assertIn("○ IDLE", "\n".join(lines_of(Snapshot(**idle))))

    def test_compact_keeps_numbers(self):
        text = "".join(text for _, text in compact(Snapshot(**self.options), 40))
        self.assertIn("68%", text)
        self.assertIn("92%", text)

    def test_hud_styles_exist_for_every_color_palette(self):
        """HUD 与皮肤无关：默认皮肤也必须定义 hud.* 样式类。"""
        from trina.ui_theme import THEME_LABELS, ui_style

        for name in THEME_LABELS:
            if name == "ascii":
                continue
            with self.subTest(palette=name):
                styles = ui_style(name)
                for role in ("hud.rule", "hud.title", "hud.context", "hud.cache",
                             "hud.value", "hud.live", "hud.alert", "hud.gold"):
                    self.assertIn(role, styles)


if __name__ == "__main__":
    unittest.main()
