"""首页字标：左侧睡莲托举的白色 T 徽记，右侧白色 Trina 与版本号。

复刻像素徽记的做法：左侧一弯月牙、两枚星芒，中间三层莲瓣（外紫内白）坐在白色
T 形托座上，底部两圈紫色水波；右侧是白色 `Trina` 点阵字，比徽记略矮。

形状写成几何：月牙是圆环截取左半段，莲瓣是旋转椭圆，T 是矩形，水波是椭圆描边。
半块字符渲染：``▀`` 上半用前景、下半用背景；无色模式换成 ``█/▀/▄/空格``。
"""
from __future__ import annotations

import math

PANEL = "#101014"

#: 颜色键 → 十六进制。
INK = {
    "P": "#8B5CF6",   # 外瓣紫
    "M": "#B98CFF",   # 中瓣淡紫
    "L": "#DCC9FF",   # 内瓣浅紫
    "C": "#F4ECFF",   # 花心近白
    "W": "#FFFFFF",   # T 形托座与字标
    "R": "#7A5BC4",   # 水波
    "S": "#C9B3F5",   # 月牙与星芒
    "s": "#6F5C9A",   # 星芒暗帧
}
TEXT_INK = "#FFFFFF"
VERSION_INK = "#8A8A93"

#: 徽记画布（像素）。
W, H = 28, 20

#: 七行点阵字，笔画一像素一格。
GLYPHS = {
    "T": ("#####", "..#..", "..#..", "..#..", "..#..", "..#..", "..#.."),
    "r": (".....", ".....", ".####", ".#...", ".#...", ".#...", ".#..."),
    "i": (".#...", ".....", ".#...", ".#...", ".#...", ".#...", ".#..."),
    "n": (".....", ".....", ".####", ".#..#", ".#..#", ".#..#", ".#..#"),
    "a": (".....", ".....", ".###.", "#...#", "#...#", "#...#", ".###."),
}
TEXT = "Trina"
GAP = 3


def _petal(x: float, y: float, cx: float, cy: float, a: float, b: float, angle: float) -> bool:
    dx, dy = x - cx, y - cy
    cos, sin = math.cos(-angle), math.sin(-angle)
    u, v = dx * cos - dy * sin, dx * sin + dy * cos
    return (u / a) ** 2 + (v / b) ** 2 <= 1.0


#: 莲瓣逐行图案：以 T 的中轴（第 14 列）对称展开。
_LOTUS = (
    (3, 13, "PPP"),
    (4, 12, "PMMMP"),
    (5, 11, "PMLLLMP"),
    (6, 11, "PMcCcMP"),
    (7, 12, "PMMMP"),
    (8, 13, "PMP"),
)
#: 月牙弧线：左上起、左下收。
_CRESCENT = ((6, 2), (5, 3), (4, 4), (3, 5), (2, 6), (2, 7), (2, 8), (2, 9),
             (3, 10), (4, 11), (5, 12), (6, 13))


def _grid(phase: float = 0.0) -> list[list[str]]:
    """把徽记画成字符网格：月牙、莲瓣、星芒按坐标铺，T 形托座与水波按像素铺。"""
    cells = [[" "] * W for _ in range(H)]

    def put(x: int, y: int, key: str) -> None:
        if 0 <= x < W and 0 <= y < H:
            cells[y][x] = key

    for x, y in _CRESCENT:
        put(x, y, "S")

    for row, column, chunk in _LOTUS:
        for offset, key in enumerate(chunk):
            put(column + offset, row, "C" if key == "c" else key)

    # T 形托座：白色横梁与竖干。
    for x in range(6, 22):
        put(x, 10, "W")
        put(x, 11, "W")
    for y in range(12, 18):
        for x in range(13, 17):
            put(x, y, "W")

    # 水波：三道横线，越靠下越短，读作向外扩散的涟漪。
    for x in range(4, 25):
        if (x - 4) % 3 != 2:
            put(x, 16, "R")
    for x in range(7, 22):
        if (x - 7) % 3 != 2:
            put(x, 17, "R")
    for x in range(11, 18):
        put(x, 18, "R")

    # 星芒：右上与左下各一颗，按帧明暗切换。
    spark = "S" if math.sin(phase * 3) >= 0 else "s"
    for sx, sy in ((22, 3), (9, 15)):
        for dx, dy in ((0, 0), (-1, 0), (1, 0), (0, -1), (0, 1)):
            put(sx + dx, sy + dy, spark)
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
    """七行点阵 `Trina`，笔画实心。"""
    rows = [""] * 7
    for index, letter in enumerate(TEXT):
        glyph = GLYPHS[letter]
        for row in range(7):
            rows[row] += glyph[row]
            if index != len(TEXT) - 1:
                rows[row] += " "
    return tuple(row.replace("#", "█").replace(".", " ") for row in rows)


def render(width: int = 80, *, colored: bool = False, phase: float = 0.0) -> list[list[tuple[str, str]]]:
    """按可用宽度选档：徽记+字标 → 仅徽记 → 纯文字。"""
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
