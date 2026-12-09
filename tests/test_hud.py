"""状态行仪表：矩形进度框、百分比、TPS 与宽度候选。"""
from __future__ import annotations

import unittest

from trina.hud import (BAR_COMPACT, BAR_FULL, COLORS, Snapshot, box, plain, status_variants, tps)


def filled_count(line) -> int:
    return plain(line).count("━")


class BoxTests(unittest.TestCase):
    def test_box_has_brackets_and_percentage(self):
        text = plain(box("CTX", 0.68, accent=COLORS["context"], cells=BAR_FULL))
        self.assertTrue(text.startswith("CTX ["))
        self.assertTrue(text.endswith("] 68%"))

    def test_bar_width_is_stable(self):
        for cells in (4, BAR_COMPACT, BAR_FULL, 12):
            with self.subTest(cells=cells):
                text = plain(box("CTX", 0.37, accent=COLORS["context"], cells=cells))
                self.assertEqual(text.count("━") + text.count("─"), cells)

    def test_fill_never_rounds_up_to_full(self):
        # 94% 时 8 格里只填 7 格，最后留一格空位，避免看起来已经满了。
        self.assertEqual(filled_count(box("CACHE", 0.94, accent=COLORS["cache"], cells=BAR_FULL)), 7)
        self.assertEqual(filled_count(box("CTX", 0.99, accent=COLORS["context"], cells=BAR_FULL)), 7)
        self.assertEqual(filled_count(box("CTX", 0.01, accent=COLORS["context"], cells=BAR_FULL)), 1)
        self.assertEqual(filled_count(box("CTX", 1.0, accent=COLORS["context"], cells=BAR_FULL)), BAR_FULL)
        self.assertEqual(filled_count(box("CTX", 0.0, accent=COLORS["context"], cells=BAR_FULL)), 0)

    def test_missing_value_shows_placeholder(self):
        text = plain(box("CTX", None, accent=COLORS["context"], cells=BAR_FULL))
        self.assertIn("--", text)
        self.assertNotIn("━", text)

    def test_out_of_range_values_are_clamped(self):
        self.assertEqual(filled_count(box("CTX", 5.0, accent=COLORS["context"], cells=BAR_FULL)), BAR_FULL)
        self.assertEqual(filled_count(box("CTX", -3.0, accent=COLORS["context"], cells=BAR_FULL)), 0)

    def test_both_boxes_share_the_purple_accent(self):
        self.assertEqual(COLORS["context"], COLORS["cache"])
        context = box("CTX", 0.5, accent=COLORS["context"], cells=BAR_FULL)
        cache = box("CACHE", 0.5, accent=COLORS["cache"], cells=BAR_FULL)
        self.assertEqual(context[2][0], cache[2][0])


class TpsTests(unittest.TestCase):
    def test_speed_and_placeholder(self):
        self.assertIn("34.2", plain(tps(Snapshot(tps=34.2))))
        self.assertIn("--", plain(tps(Snapshot())))

    def test_nan_and_infinity_do_not_leak(self):
        for value in (float("nan"), float("inf")):
            with self.subTest(value=value):
                self.assertIn("--", plain(tps(Snapshot(tps=value))))


class VariantTests(unittest.TestCase):
    snapshot = Snapshot(context_tokens=87_000, context_window=128_000, cache_rate=0.94,
                        threshold=0.8, tps=34.2, live=True)

    def test_three_variants_from_wide_to_narrow(self):
        variants = status_variants(self.snapshot)
        widths = [len(plain(variant)) for variant in variants]
        self.assertEqual(len(variants), 3)
        self.assertEqual(widths, sorted(widths, reverse=True))

    def test_full_variant_has_both_boxes_and_tps(self):
        text = plain(status_variants(self.snapshot)[0])
        self.assertIn("CTX [", text)
        self.assertIn("CACHE [", text)
        self.assertIn("68%", text)
        self.assertIn("94%", text)
        self.assertIn("TPS 34.2", text)

    def test_compact_variant_keeps_numbers_only(self):
        text = plain(status_variants(self.snapshot)[2])
        self.assertIn("CTX 68%", text)
        self.assertIn("CACHE 94%", text)
        self.assertIn("TPS 34.2", text)
        self.assertNotIn("━", text)

    def test_missing_metrics_render_placeholders(self):
        text = plain(status_variants(Snapshot())[0])
        self.assertIn("--", text)
        self.assertNotIn("None", text)


class SnapshotTests(unittest.TestCase):
    def test_ratio(self):
        self.assertAlmostEqual(Snapshot(context_tokens=64_000, context_window=128_000).ratio(), 0.5)

    def test_ratio_is_none_without_window(self):
        self.assertIsNone(Snapshot().ratio())
        self.assertIsNone(Snapshot(context_tokens=100).ratio())
        self.assertIsNone(Snapshot(context_window=0).ratio())


if __name__ == "__main__":
    unittest.main()
