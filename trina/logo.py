"""首页字标：左侧睡莲托座徽记，右侧白色 Trina——按参考图降采样复刻。

两幅图案不是手画的，而是把参考图按目标像素尺寸重采样、再用亮度分档得到的字符网格：
左侧 18×24 像素（终端 18 列 × 12 行），右侧 32×20 像素。两幅拼在同一张画布上，
用半块字符渲染——``▀`` 上半取前景色、下半取背景色，一格装两个像素。

亮度键：``r`` 深紫 → ``p`` 紫 → ``m`` 淡紫 → ``l`` 浅紫 → ``c`` 近白 → ``W`` 纯白；
空格是背景。``colored=False`` 时按覆盖率换成 ``█/▀/▄/空格``，无色终端也能看出轮廓。
"""
from __future__ import annotations

import math

#: 亮度键 → 十六进制。
INK = {
    "r": "#7A5BC4",
    "p": "#8B5CF6",
    "m": "#B98CFF",
    "l": "#DCC9FF",
    "c": "#F4ECFF",
    "W": "#FFFFFF",
}
TEXT_INK = "#FFFFFF"
VERSION_INK = "#8A8A93"

#: 参考图重采样得到的徽记网格（14×16 像素）。
#: 参考图重采样得到的徽记网格（18×24 像素）。
#: 参考图按原生分辨率重采样得到的徽记网格（26×30 像素）。
#: 参考图重采样得到的徽记网格（16×20 像素）。
MARK = (
    "      llllm     ",
    "    ll        p ",
    "   l         llm",
    "  l     mc      ",
    " l    m cc l    ",
    " l  p mcccWmmp  ",
    "ll p pmlccWmlrp ",
    "l  pprmmccmmrpp ",
    "l               ",
    "m   WWWWWWWWWW  ",
    "l   WW  WW   W  ",
    "        WW      ",
    "        WW      ",
    "        WW      ",
    "   m    WW      ",
    "   l    WW      ",
    "        WW      ",
    "    p pmmmmp p  ",
    "     pppp pppp  ",
    "         p      ",
)

#: 参考图重采样得到的字标网格（26×11 像素）。
#: 参考图重采样得到的字标网格（28×11 像素）。
TEXT = (
    "WWWWW       WW              ",
    "WWWWW       WW              ",
    "  W                         ",
    "  W   W WW      WWW   WWW   ",
    "  W   WWWWWWWW  WWW   WWW   ",
    "  W   WW  W WW  W  W     W  ",
    "  W   W     WW  W  W  WWWW  ",
    "  W   W     WW  W  W WWWWW  ",
    "  W   W     WW  W  W W   W  ",
    "  W   W    WWWW W  W WWWWW  ",
    "  W   W    WWWW W  W  WWWW  ",
)

MARK_W, MARK_H = len(MARK[0]), len(MARK)
TEXT_W, TEXT_H = len(TEXT[0]), len(TEXT)
GAP = 3
CANVAS_W, CANVAS_H = MARK_W + GAP + TEXT_W, MARK_H


def _compose() -> list[list[str]]:
    """把徽记与字标拼到同一张像素画布，字标垂直居中。"""
    cells = [[" "] * CANVAS_W for _ in range(CANVAS_H)]
    for y, row in enumerate(MARK):
        for x, key in enumerate(row):
            cells[y][x] = key
    top = max(0, (CANVAS_H - TEXT_H) // 2)
    for y, row in enumerate(TEXT):
        for x, key in enumerate(row):
            if key != " ":
                cells[top + y][MARK_W + GAP + x] = key
    return cells


def _ink(key: str, phase: float) -> str | None:
    """按帧号给最深的紫色做明暗脉动：只改颜色，不改字形。"""
    if key == "r" and math.sin(phase * 3) < 0:
        return "#5E4699"
    return INK.get(key)


def _merge(line: list[tuple[str, str]]) -> list[tuple[str, str]]:
    merged: list[tuple[str, str]] = []
    for style, text in line:
        if merged and merged[-1][0] == style:
            merged[-1] = (style, merged[-1][1] + text)
        else:
            merged.append((style, text))
    return merged


def _half_rows(cells: list[list[str]], *, colored: bool, phase: float = 0.0) -> list[list[tuple[str, str]]]:
    """像素网格压成字符行：上下两像素合成一个 ``▀``。"""
    rows: list[list[tuple[str, str]]] = []
    for row in range(len(cells) // 2):
        line: list[tuple[str, str]] = []
        for column in range(CANVAS_W):
            top, bottom = cells[row * 2][column], cells[row * 2 + 1][column]
            top_ink = _ink(top, phase)
            bottom_ink = _ink(bottom, phase)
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


def render(width: int = 80, *, colored: bool = False, phase: float = 0.0) -> list[list[tuple[str, str]]]:
    """按可用宽度选档：整块标志 → 只留徽记 → 纯文字。"""
    from . import __version__ as version

    width = max(5, width)
    lines = _half_rows(_compose(), colored=colored, phase=phase)
    version_line = f"v{version}"
    version_row = [(f"fg:{VERSION_INK}", version_line)] if colored else [("", version_line)]

    if width >= CANVAS_W + 2:
        pad = " " * max(0, (width - CANVAS_W) // 2)
        centred = [[("", pad)] + list(line) for line in lines]
        inner = " " * max(0, (CANVAS_W - len(version_line)) // 2)
        return centred + [[("", pad + inner)] + version_row]

    # 窄屏只保留徽记：裁掉右侧字标列。
    narrow: list[list[tuple[str, str]]] = []
    for line in lines:
        kept: list[tuple[str, str]] = []
        used = 0
        for style, text in line:
            if used >= MARK_W:
                break
            room = MARK_W - used
            kept.append((style, text[:room]))
            used += min(len(text), room)
        narrow.append(_merge(kept))
    if width >= MARK_W + 8:
        pad = " " * max(0, (width - MARK_W) // 2)
        inner = " " * max(0, (MARK_W - len(version_line)) // 2)
        return [[("", pad)] + list(line) for line in narrow] + [[("", pad + inner)] + version_row]

    label = "TRINA"
    pad = " " * max(0, (width - len(label)) // 2)
    return [[("", pad), (f"fg:{TEXT_INK}", label)] if colored else [("", pad + label)], version_row]


def plain(lines: list[list[tuple[str, str]]]) -> list[str]:
    return ["".join(text for _, text in line) for line in lines]
