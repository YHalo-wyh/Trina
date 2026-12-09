"""首页字标：左侧睡莲月牙标志，右侧白色 Trina 字标。

形状全部由像素栅格算出（月牙＝两个圆相减，花瓣＝旋转椭圆，茎与横臂是矩形，
水波是椭圆描边），再用 ``▀`` 把上下两个像素压成一格字符，前景上像素、背景下像素。
因此终端里看到的是字符拼出来的图案，不依赖图片协议，``colored=False`` 时退回纯字符。
"""
from __future__ import annotations

import math

#: 像素画布；字符行数是它的一半。
CANVAS_W, CANVAS_H = 36, 20
#: 标志与字标之间的空隙。
GAP = 4

PANEL = "#101014"
VIOLET = "#A78BFA"
VIOLET_LIGHT = "#C9B3F5"
VIOLET_DIM = "#6D5A94"
LOTUS = ("#8B5CF6", "#A78BFA", "#C4A5FF", "#DCC9FF")
CORE = "#FFF3D6"
WHITE = "#FFFFFF"

BRAILLE_ROWS = CANVAS_H // 2


def _ellipse(x: float, y: float, cx: float, cy: float, a: float, b: float, angle: float = 0.0) -> bool:
    dx, dy = x - cx, y - cy
    cos, sin = math.cos(-angle), math.sin(-angle)
    u, v = dx * cos - dy * sin, dx * sin + dy * cos
    return (u / a) ** 2 + (v / b) ** 2 <= 1.0


def shape(w: int = CANVAS_W, h: int = CANVAS_H) -> list[list[str | None]]:
    """返回逐像素颜色矩阵；``None`` 表示背景。"""
    cx, cy = w / 2, h * 0.42
    grid: list[list[str | None]] = [[None] * w for _ in range(h)]

    def put(x: float, y: float, ink: str) -> None:
        ix, iy = int(round(x)), int(round(y))
        if 0 <= ix < w and 0 <= iy < h:
            grid[iy][ix] = ink

    # 月牙：同心圆环只取左半侧 120°，与花瓣分开。
    for y in range(h):
        for x in range(w):
            dx, dy = x - (cx - 9.2), y - cy
            distance = math.hypot(dx, dy)
            angle = math.degrees(math.atan2(dy, dx))
            if 7.0 <= distance <= 8.4 and abs(angle) >= 95:
                put(x, y, VIOLET_LIGHT)

    # 外圈六片薄花瓣，向外张开；奇偶交替两档紫，形成层次。
    for index in range(6):
        angle = index * math.pi / 3
        px = cx + math.sin(angle) * 4.2
        py = cy - math.cos(angle) * 3.8
        ink = LOTUS[0] if index % 2 else LOTUS[1]
        for y in range(h):
            for x in range(w):
                if _ellipse(x, y, px, py, 3.4, 1.6, angle):
                    put(x, y, ink)
    # 内圈五片更短的花瓣。
    for index in range(5):
        angle = index * math.pi / 2.5 + 0.35
        px = cx + math.sin(angle) * 2.6
        py = cy - math.cos(angle) * 2.4
        for y in range(h):
            for x in range(w):
                if _ellipse(x, y, px, py, 2.8, 1.3, angle):
                    put(x, y, LOTUS[2])
    for y in range(h):
        for x in range(w):
            if _ellipse(x, y, cx, cy, 2.4, 2.0):
                put(x, y, LOTUS[3])
            if _ellipse(x, y, cx, cy, 1.3, 1.2):
                put(x, y, CORE)

    # T 形托座：横臂在前，竖茎贯穿到底。
    for y in range(int(cy) + 3, int(cy) + 5):
        for x in range(w):
            if abs(x - cx) <= 8.2:
                put(x, y, VIOLET)
    for y in range(int(cy) + 3, h):
        for x in range(w):
            if abs(x - cx) <= 1.4:
                put(x, y, VIOLET if y % 2 else VIOLET_LIGHT)

    # 水面：茎底两道横线，比同心椭圆更干净，也不会散成噪点。
    for x in range(w):
        if abs(x - cx) <= 9.5:
            put(x, h - 2, VIOLET_DIM)
        if abs(x - cx) <= 5.5:
            put(x, h - 1, VIOLET)

    # 星芒：中央一颗四角星，两侧各一颗小星。
    for sx, sy, size in ((cx, 1.6, 2), (cx - 8.4, 3.4, 1), (cx + 8.6, 2.6, 1)):
        for delta in range(-size, size + 1):
            put(sx + delta, sy, WHITE)
            put(sx, sy + delta, WHITE)
    return grid


def _cells(grid: list[list[str | None]], colored: bool = True) -> list[list[tuple[str, str]]]:
    """把像素矩阵压成字符行。

    两半都有色时用上下双色 ``▀``；只有一半时用 ``▀``/``▄`` 单色，
    这样无色终端也能看出轮廓，不会整片都是实心块。
    """
    lines: list[list[tuple[str, str]]] = []
    for row in range(len(grid) // 2):
        cells: list[tuple[str, str]] = []
        for column in range(len(grid[0])):
            top = grid[row * 2][column]
            bottom = grid[row * 2 + 1][column]
            if top and bottom:
                cells.append((f"fg:{top} bg:{bottom}", "▀") if colored else ("", "█"))
            elif top:
                cells.append((f"fg:{top}", "▀"))
            elif bottom:
                cells.append((f"fg:{bottom}", "▄"))
            else:
                cells.append(("", " "))
        lines.append(cells)
    return lines


def _merge(cells: list[tuple[str, str]]) -> list[tuple[str, str]]:
    merged: list[tuple[str, str]] = []
    for style, text in cells:
        if merged and merged[-1][0] == style:
            merged[-1] = (style, merged[-1][1] + text)
        else:
            merged.append((style, text))
    return merged


def wordmark() -> tuple[str, ...]:
    """白色 Trina 字标：实心块字体，五行等高。"""
    from .banner import compact_wordmark

    lines = compact_wordmark()
    width = max(len(line) for line in lines)
    return tuple(line.ljust(width) for line in lines)


def render(width: int = 80, *, colored: bool = False) -> list[list[tuple[str, str]]]:
    """按可用列数选档：标志+字标 → 仅标志 → 纯文字。"""
    width = max(5, width)
    mark = wordmark()
    mark_width = len(mark[0])
    logo = _cells(shape(), colored)

    if width >= CANVAS_W + GAP + mark_width:
        while len(logo) < len(mark):
            logo.append([("", " ")] * CANVAS_W)
        top = max(0, (len(logo) - len(mark)) // 2)
        rows: list[list[tuple[str, str]]] = []
        for index in range(len(logo)):
            line = _merge(logo[index]) + [("", " " * GAP)]
            title_index = index - top
            if 0 <= title_index < len(mark):
                text = mark[title_index]
                if colored:
                    line.append((f"fg:{WHITE}", text))
                else:
                    line.append(("", text))
            rows.append(line)
        return [_paint(row, colored) for row in rows]

    if width >= CANVAS_W:
        return [_paint(_merge(line), colored) for line in logo]

    label = "TRINA"
    return [[(f"fg:{WHITE}", label)] if colored else [("", label)]]


def _paint(cells: list[tuple[str, str]], colored: bool) -> list[tuple[str, str]]:
    """无色模式去掉所有样式，只留字符。"""
    return cells if colored else [("", text) for _, text in cells]


def plain(lines: list[list[tuple[str, str]]]) -> list[str]:
    return ["".join(text for _, text in line) for line in lines]
