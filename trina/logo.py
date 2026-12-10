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
#: 参考图重采样得到的徽记网格（18×22 像素）。
#: 徽记：圆角方框 + 白色 T，边框按行渐变（16 色阶用 l/m/p 三档）。
MARK = (
    "    llllllllllll    ",
    "  llllllllllllllll  ",
    "ll                ll",
    "ll                ll",
    "ll                ll",
    "ll   WWWWWWWWWW   ll",
    "ll   WWWWWWWWWW   ll",
    "mm       WWW      mm",
    "mm       WWW      mm",
    "mm       WWW      mm",
    "mm       WWW      mm",
    "mm       WWW      mm",
    "mm       WWW      mm",
    "pp       WWW      pp",
    "pp       WWW      pp",
    "pp                pp",
    "pp                pp",
    "pp                pp",
    "  pppppppppppppppp  ",
    "    pppppppppppp    ",
)

#: 字标：手工 6×7 点阵，笔画两像素，字间留一列。
#: 字标：参考图重采样，字母 a 手工改为可读字形。
#: 字标：参考图重采样，字母 a 手工改为可读字形。
#: 字标：34×10 像素，字母 a 手工改为可读字形。
#: 字标：手工 6×10 点阵，笔画统一，字母同基线同左沿。
#: 字标：按参考图 33×9 原生分辨率重采样。
TEXT = (
    "WWWWWWWW          WW                  ",
    "WWWWWWWW          WW                  ",
    "   WW                                 ",
    "   WW    W WWW   WWW    WWWWW   WWWWW ",
    "   WW    WWWWWW  WWW    WWWWWW  WWWWWW",
    "   WW    WWW  WW  WW    W    W      WW",
    "   WW    WW        W    W    W   WWWWW",
    "   WW    WW        W    W    W   WWWWW",
    "   WW    WW        W    W    W WWW  WW",
    "   WW    WW       WW    W    W WW   WW",
    "   WW    WW      WWWWW  W    W  WWWWWW",
    "   WW    WW      WWWWW  W    W   WWWWW",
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
    # 起点取偶数：半块字符一行覆盖两个像素，奇数起点会让字标整体错半行。
    top = ((CANVAS_H - TEXT_H) // 2) & ~1
    for y, row in enumerate(TEXT):
        for x, key in enumerate(row):
            if key != " ":
                cells[top + y][MARK_W + GAP + x] = key
    return cells


def _blend(start: str, end: str, ratio: float) -> str:
    ratio = max(0.0, min(1.0, ratio))
    a = tuple(int(start[i:i + 2], 16) for i in (1, 3, 5))
    b = tuple(int(end[i:i + 2], 16) for i in (1, 3, 5))
    return "#" + "".join(f"{round(x + (y - x) * ratio):02X}" for x, y in zip(a, b))


def _ink(key: str, phase: float) -> str | None:
    """按帧号做颜色呼吸：只改颜色，不改字形，动画帧之间字符完全一致。"""
    if key == "r" and math.sin(phase * 3) < 0:
        return "#5E4699"
    if key == "l":                      # 月牙与花瓣边缘
        return _blend("#B78CFF", "#EDE4FF", 0.5 + 0.5 * math.sin(phase * 2))
    if key == "c":                      # 花心高光
        return _blend("#E6DBFF", "#FFFDF5", 0.5 + 0.5 * math.sin(phase * 2 + 1.2))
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
        for column in range(len(cells[0])):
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


def _half_rows_MARK(*, colored: bool, phase: float = 0.0) -> list[list[tuple[str, str]]]:
    """只渲染徽记：20×20 像素压成 20 列 × 10 行。"""
    cells = [[" "] * MARK_W for _ in range(MARK_H)]
    for y, row in enumerate(MARK):
        for x, key in enumerate(row):
            cells[y][x] = key
    return _half_rows(cells, colored=colored, phase=phase)


def _text_cells(colored: bool) -> list[list[tuple[str, str]]]:
    """字标按一像素一格输出，与参考图逐格对齐。"""
    rows: list[list[tuple[str, str]]] = []
    style = f"fg:{TEXT_INK}" if colored else ""
    for line in TEXT:
        line = line.rstrip()
        row: list[tuple[str, str]] = []
        for char in line:
            row.append((style, "█") if char != " " else ("", " "))
        rows.append(_merge(row))
    return rows


def render(width: int = 80, *, colored: bool = False, phase: float = 0.0) -> list[list[tuple[str, str]]]:
    """按可用宽度选档：徽记 + 字标 → 只留徽记 → 纯文字。

    徽记走半块字符（一格两像素）；字标走整格字符（一格一像素），
    这样 33×9 的采样结果能一格不差地还原成参考图的样子。
    """
    from . import __version__ as version

    width = max(5, width)
    mark_rows = _half_rows_MARK(colored=colored, phase=phase)
    text_rows = _text_cells(colored)
    version_line = f"v{version}"
    version_row = [(f"fg:{VERSION_INK}", version_line)] if colored else [("", version_line)]

    height = max(len(mark_rows), len(text_rows))
    body_w = MARK_W + GAP + TEXT_W
    if width >= body_w + 2:
        pad = " " * max(0, (width - body_w) // 2)
        top = max(0, (height - len(text_rows)) // 2)
        rows: list[list[tuple[str, str]]] = []
        for index in range(height):
            row: list[tuple[str, str]] = [("", pad)]
            row.extend(mark_rows[index] if index < len(mark_rows) else [("", " " * MARK_W)])
            text_index = index - top
            if 0 <= text_index < len(text_rows):
                row.append(("", " " * GAP))
                row.extend(text_rows[text_index])
            rows.append(_trim(row))
        # 版本号贴在字标正下方，独占一行。
        rows.append([("", pad + " " * (MARK_W + GAP))] + version_row)
        return rows

    # 窄屏只保留徽记。
    if width >= MARK_W + 8:
        pad = " " * max(0, (width - MARK_W) // 2)
        inner = " " * max(0, (MARK_W - len(version_line)) // 2)
        return [[("", pad)] + list(line) for line in mark_rows] + [[("", pad + inner)] + version_row]

    label = "TRINA"
    pad = " " * max(0, (width - len(label)) // 2)
    return [[("", pad), (f"fg:{TEXT_INK}", label)] if colored else [("", pad + label)], version_row]


def _trim(row: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """去掉行尾的空白片段，便于按列号右接内容。"""
    trimmed = list(row)
    while trimmed and not trimmed[-1][1].strip():
        trimmed.pop()
    return trimmed


def plain(lines: list[list[tuple[str, str]]]) -> list[str]:
    return ["".join(text for _, text in line) for line in lines]
