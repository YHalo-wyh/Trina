"""首页字标：左侧方形像素 T 徽记，右侧白色 Trina 与版本号。

徽记画在 16×16 像素的方形画布上（终端里就是 16 列 × 8 行，格子本身 2:1，
因此看起来是正方形）：横梁左粉右品红、字干三档渐变、底部青色收口、两侧小翼，
上方一弯月牙和一颗星芒。右侧文字用 `banner.compact_wordmark()` 的五行实心块字体，
比徽记矮，保持"字标不抢标志"的比例。

半块字符渲染：``▀`` 上半用前景、下半用背景；无色模式换成 ``█/▀/▄/空格``。
"""
from __future__ import annotations

import math

PANEL = "#101014"

#: 颜色键 → 十六进制。
INK = {
    "P": "#FF5FA2",   # 粉
    "M": "#C13BF0",   # 品红
    "V": "#8B5CF6",   # 紫
    "B": "#5B8DEF",   # 蓝
    "C": "#4FE3D0",   # 青
    "L": "#B78CFF",   # 淡紫
    "W": "#FFFFFF",   # 星芒
    "w": "#6F6A7A",   # 星芒暗帧
}
#: 五行点阵字，比徽记矮，笔画一像素一格。
GLYPHS = {
    "T": ("#####", "..#..", "..#..", "..#..", "..#.."),
    "r": (".....", ".####", ".#...", ".#...", ".#..."),
    "i": (".#...", ".....", ".#...", ".#...", ".#..."),
    "n": (".....", ".####", ".#..#", ".#..#", ".#..#"),
    "a": (".....", ".###.", "#...#", "#...#", ".###."),
}
TEXT = "Trina"
TEXT_INK = "#FFFFFF"
VERSION_INK = "#8A8A93"

#: 方形画布：16×16 像素 = 16 列 × 8 行字符。
W = H = 16
GAP = 3


def _grid(phase: float = 0.0) -> list[list[str]]:
    """把徽记画成 16×16 字符网格：每格是颜色键或空格。"""
    cells = [[" "] * W for _ in range(H)]

    def put(x: int, y: int, key: str) -> None:
        if 0 <= x < W and 0 <= y < H:
            cells[y][x] = key

    # 横梁：两行，左粉、中品红、右粉。
    for x in range(2, 14):
        key = "P" if x < 6 else "M" if x < 10 else "P"
        put(x, 5, key)
        put(x, 6, key)

    # 字干：四格宽，品红 → 紫 → 蓝。
    for y in range(7, 13):
        key = "M" if y < 9 else "V" if y < 11 else "B"
        for x in range(6, 10):
            put(x, y, key)

    # 底部青色收口。
    for y in (13, 14):
        for x in range(5, 11):
            put(x, y, "C")

    # 两侧小翼：每侧两格，靠中轴高、向外低一格。
    for x, y, key in ((4, 8, "L"), (3, 9, "V"), (11, 8, "L"), (12, 9, "V")):
        put(x, y, key)

    # 月牙：左上四像素弧。
    for x, y in ((5, 1), (4, 2), (4, 3), (6, 2)):
        put(x, y, "L")

    # 星芒：右上十字，按帧明暗切换，字形不变。
    spark = "W" if math.sin(phase * 3) >= 0 else "w"
    for dx, dy in ((0, 0), (-1, 0), (1, 0), (0, -1), (0, 1)):
        put(11 + dx, 2 + dy, spark)
    return cells


def _merge(line: list[tuple[str, str]]) -> list[tuple[str, str]]:
    merged: list[tuple[str, str]] = []
    for style, text in line:
        if merged and merged[-1][0] == style:
            merged[-1] = (style, merged[-1][1] + text)
        else:
            merged.append((style, text))
    return merged


def _half_rows(cells: list[list[str]], *, colored: bool) -> list[list[tuple[str, str]]]:
    """像素网格压成字符行。"""
    rows: list[list[tuple[str, str]]] = []
    for row in range(len(cells) // 2):
        line: list[tuple[str, str]] = []
        for column in range(W):
            top, bottom = cells[row * 2][column], cells[row * 2 + 1][column]
            top_ink, bottom_ink = INK.get(top), INK.get(bottom)
            if top_ink and bottom_ink and colored:
                style, glyph = f"fg:{top_ink} bg:{bottom_ink}", "▀"
            elif top_ink and bottom_ink:
                style, glyph = f"fg:{top_ink}", "█"
            elif top_ink:
                style, glyph = f"fg:{top_ink}", "▀"
            elif bottom_ink:
                style, glyph = f"fg:{bottom_ink}", "▄"
            else:
                style, glyph = "", " "
            line.append((style, glyph))
        rows.append(_merge(line))
    return rows


def text_lines() -> tuple[str, ...]:
    """五行点阵字拼出的 Trina，笔画用实心块。"""
    rows = [""] * 5
    for index, letter in enumerate(TEXT):
        glyph = GLYPHS[letter]
        for row in range(5):
            rows[row] += glyph[row]
            if index != len(TEXT) - 1:
                rows[row] += " "
    return tuple(row.replace("#", "█").replace(".", " ") for row in rows)


def render(width: int = 80, *, colored: bool = False, phase: float = 0.0) -> list[list[tuple[str, str]]]:
    """按可用宽度选档：徽记+文字 → 仅徽记 → 纯文字。"""
    from . import __version__ as version

    width = max(5, width)
    logo = _half_rows(_grid(phase), colored=colored)
    text = text_lines()
    text_width = max(len(line) for line in text)
    version_line = f"v{version}"
    version_row = [(f"fg:{VERSION_INK}", version_line)] if colored else [("", version_line)]

    if width >= W + GAP + text_width:
        top = max(0, (len(logo) - len(text)) // 2)
        rows: list[list[tuple[str, str]]] = []
        for index, line in enumerate(logo):
            row = list(line) + [("", " " * GAP)]
            text_index = index - top
            if 0 <= text_index < len(text):
                body = text[text_index]
                row.append((f"fg:{TEXT_INK}", body) if colored else ("", body))
            rows.append(row)
        rows.append([("", " " * (W + GAP))] + version_row)
        return rows

    if width >= W + 6:
        return [list(line) for line in logo] + [[("", " " * (W - len(version_line)))] + version_row]

    label = "TRINA"
    return [[(f"fg:{TEXT_INK}", label)] if colored else [("", label)], version_row]


def plain(lines: list[list[tuple[str, str]]]) -> list[str]:
    return ["".join(text for _, text in line) for line in lines]
