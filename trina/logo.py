"""首页字标：左侧托莉娜象征性睡莲纹章，右侧白色 Trina 与内置版本号（OMP Lockup 布局）。

左侧 17×16 像素（终端 17 列 × 8 行）以奇数中轴对称勾勒五瓣分离的托莉娜睡莲、
催眠香雾星尘与幽水倒影涟漪；右侧 25×8 像素排白色 ``Trina`` 字标，版本号嵌入字标下方
与最深层水波同行底对齐。整块画布统一走半块字符 ``▀``（上半前景、下半背景，一格两像素），
``colored=False`` 时按覆盖率退化为 ``█/▀/▄/空格``。
"""
from __future__ import annotations

import math

#: 托莉娜主题色键 → 十六进制。
INK = {
    "s": "#EDE4FF",   # 冠顶主露珠星芒
    "d": "#B794F6",   # 两侧升腾睡雾孢子
    "l": "#E4D4FF",   # 苍白银紫瓣尖
    "c": "#F2E6FF",   # 内瓣柔光过渡
    "g": "#FFF2D6",   # 花心催眠甘露高光
    "m": "#B482FF",   # 花瓣中段睡雾紫罗兰
    "p": "#7E3FF2",   # 花托天鹅绒紫
    "r": "#4E2299",   # 花萼与深水暗绒紫
    "W": "#FFFFFF",   # 字标与花蕊核心纯白
}
TEXT_INK = "#FFFFFF"
VERSION_INK = "#747473"

#: 左侧托莉娜五瓣睡莲纹章（17×16 像素 = 17 列 × 8 行）。
MARK = (
    "        s        ",
    "  d           d  ",
    "        l        ",
    "       lcl       ",
    "   l   lcl   l   ",
    "  lml  lgl  lml  ",
    "l  mml lgl lmm  l",
    "lm mmllgWgllmm ml",
    " mmpppmgWgmpppmm ",
    "  rrppppppppprr  ",
    "    rrrrrrrrr    ",
    "                 ",
    " mmmm       mmmm ",
    "     ppppppp     ",
    "                 ",
    "      rrrrr      ",
)

#: 右侧白色半块像素字标 Trina（25×8 像素 = 25 列 × 4 行）。
TEXT = (
    "WWWWW       W            ",
    "  W                      ",
    "  W   W WW WW  WWW   WWW ",
    "  W   WW    W  W  W     W",
    "  W   W     W  W  W  WWWW",
    "  W   W     W  W  W W   W",
    "  W   W     W  W  W W   W",
    "  W   W    WWW W  W  WWWW",
)

MARK_W, MARK_H = len(MARK[0]), len(MARK)
TEXT_W, TEXT_H = len(TEXT[0]), len(TEXT)
TEXT_TOP = 4
GAP = 3
CANVAS_W = MARK_W + GAP + TEXT_W
CANVAS_H = MARK_H


def _compose() -> list[list[str]]:
    """把睡莲纹章与字标拼到同一张像素画布，字标对齐花冠中段偶数行。"""
    cells = [[" "] * CANVAS_W for _ in range(CANVAS_H)]
    for y, row in enumerate(MARK):
        for x, key in enumerate(row):
            cells[y][x] = key
    for y, row in enumerate(TEXT):
        for x, key in enumerate(row):
            if key != " ":
                cells[TEXT_TOP + y][MARK_W + GAP + x] = key
    return cells


def _blend(start: str, end: str, ratio: float) -> str:
    ratio = max(0.0, min(1.0, ratio))
    a = tuple(int(start[i:i + 2], 16) for i in (1, 3, 5))
    b = tuple(int(end[i:i + 2], 16) for i in (1, 3, 5))
    return "#" + "".join(f"{round(x + (y - x) * ratio):02X}" for x, y in zip(a, b))


def _ink(key: str, phase: float) -> str | None:
    """按帧号做托莉娜睡雾与甘露微光呼吸：只改颜色，不改字形。"""
    if key == "s":
        return _blend("#C7B2F5", "#FFFDF7", 0.5 + 0.5 * math.sin(phase * 2.0))
    if key == "d":
        return _blend("#7E5BEF", "#E2CEFF", 0.5 + 0.5 * math.sin(phase * 2.0 + 1.6))
    if key == "l":
        return _blend("#D4BEFF", "#F3ECFF", 0.5 + 0.5 * math.sin(phase * 1.6 + 0.5))
    if key == "g":
        return _blend("#EAD8FF", "#FFF6DF", 0.5 + 0.5 * math.sin(phase * 2.2 + 1.0))
    if key == "r":
        return _blend("#3F1B7D", "#5D2AB5", 0.5 + 0.5 * math.sin(phase * 1.5 + 2.2))
    if key == "W":
        return _blend("#ECE6F8", "#FFFFFF", 0.5 + 0.5 * math.sin(phase * 1.8 + 0.6))
    return INK.get(key)


def _merge(line: list[tuple[str, str]]) -> list[tuple[str, str]]:
    merged: list[tuple[str, str]] = []
    for style, text in line:
        if not text:
            continue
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


def _slice_cols(line: list[tuple[str, str]], limit: int) -> list[tuple[str, str]]:
    """截取前 ``limit`` 列的样式片段，不足部分补空格。"""
    kept: list[tuple[str, str]] = []
    used = 0
    for style, chunk in line:
        if used >= limit:
            break
        room = limit - used
        kept.append((style, chunk[:room]))
        used += min(len(chunk), room)
    if used < limit:
        kept.append(("", " " * (limit - used)))
    return kept


def _trim(row: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """去掉行尾的空白片段，避免超出可用列宽并保证有色/无色行长一致。"""
    trimmed = list(row)
    while trimmed and not trimmed[-1][1].strip():
        trimmed.pop()
    return trimmed


def render(width: int = 80, *, colored: bool = False, phase: float = 0.0) -> list[list[tuple[str, str]]]:
    """按可用宽度选档（OMP Lockup 布局）：睡莲纹章+字标+内置版本号 → 仅纹章 → 纯文字。"""
    from . import __version__ as version

    width = max(5, width)
    lines = _half_rows(_compose(), colored=colored, phase=phase)
    version_line = f"v{version}"
    version_row = [(f"fg:{VERSION_INK}", version_line)] if colored else [("", version_line)]
    lockup_w = MARK_W + GAP + max(TEXT_W, len(version_line))

    if width >= lockup_w + 2:
        pad = " " * max(0, (width - lockup_w) // 2)
        rows = [_trim([("", pad)] + list(line)) for line in lines[:-1]]
        # 版本号嵌入 Lockup 底行右侧，与纹章最深层水波同行底对齐。
        bottom = _merge([("", pad)] + _slice_cols(lines[-1], MARK_W) + [("", " " * GAP)] + version_row)
        rows.append(bottom)
        return rows

    if width >= MARK_W + 8:
        pad = " " * max(0, (width - MARK_W) // 2)
        inner = " " * max(0, (MARK_W - len(version_line)) // 2)
        narrow = [_trim([("", pad)] + _slice_cols(line, MARK_W)) for line in lines]
        return narrow + [[("", pad + inner)] + version_row]

    label = "TRINA"
    pad = " " * max(0, (width - len(label)) // 2)
    v_pad = " " * max(0, (width - len(version_line)) // 2)
    head = [("", pad), (f"fg:{TEXT_INK}", label)] if colored else [("", pad + label)]
    tail = [("", v_pad)] + version_row if colored else [("", v_pad + version_line)]
    return [head, tail]


def plain(lines: list[list[tuple[str, str]]]) -> list[str]:
    return ["".join(text for _, text in line) for line in lines]
