"""首页字标：左侧像素 T 徽记，右侧白色 Trina 与版本号。

标志是字符网格画出来的：顶部粉到品红的横梁、竖向渐变的字干、底部青色收口，
上方一弯月牙与四颗星芒，两侧各一片叶形装饰。网格里放的是颜色键，再按半块字符
渲染——``▀`` 上半用前景色、下半用背景色，一格字符装两个像素。

右侧 ``trina`` 用 7×8 点阵字，一像素一格；没有颜色时换成 ``█/▀/▄/空格``，
轮廓依然成立。
"""
from __future__ import annotations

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
TEXT_INK = "#FFFFFF"
VERSION_INK = "#8A8A93"

#: 标志画布（像素）。
W, H = 34, 18

#: 7×8 点阵字，一像素一格。
GLYPHS = {
    "t": ("#######", "#######", "...##..", "...##..", "...##..", "...##..", "...##..", "...##.."),
    "r": (".......", ".......", ".#####.", ".##..#.", ".##....", ".##....", ".##....", ".##...."),
    "i": ("...##..", ".......", "..###..", "...##..", "...##..", "...##..", "...##..", "...##.."),
    "n": (".......", ".......", ".#####.", ".##..#.", ".##..#.", ".##..#.", ".##..#.", ".##..#."),
    "a": (".......", ".......", "..###..", ".....##", "..#####", ".##..##", "..#####", "......."),
}
TEXT = "trina"
GAP = " "


def _grid(phase: float = 0.0) -> list[list[str]]:
    """把标志画成字符网格：每格是颜色键或空格。"""
    cells = [[" "] * W for _ in range(H)]

    def put(x: int, y: int, key: str) -> None:
        if 0 <= x < W and 0 <= y < H:
            cells[y][x] = key

    # 顶部横梁：左粉、中品红、右粉。
    for x in range(4, 30):
        key = "P" if x < 13 else "M" if x < 21 else "P"
        put(x, 5, key)
        put(x, 6, key)

    # 竖干：品红 → 紫 → 蓝。
    for y in range(7, 16):
        key = "M" if y < 11 else "V" if y < 14 else "B"
        for x in range(14, 20):
            put(x, y, key)

    # 底部青色收口。
    for y in (16, 17):
        for x in range(13, 21):
            put(x, y, "C")

    # 两侧叶形装饰：每行向中轴收一格，形成斜翼。
    for step, (left, right) in enumerate(((5, 11), (6, 10), (7, 9))):
        y = 8 + step
        ink = "V" if step % 2 else "L"
        for x in range(left, right + 1):
            put(x, y, ink)
            put(W - 1 - x, y, ink)

    # 月牙：贴着横梁上方的一弯细弧，开口朝右。
    for x, y in ((18, 0), (17, 1), (16, 2), (16, 3), (17, 4)):
        put(x, y, "L")

    # 星芒：四角小十字；按帧号明暗交替，只有颜色变化，字形不变。
    for index, (cx, cy) in enumerate(((9, 2), (25, 2), (6, 4), (28, 4))):
        ink = "W" if (int(phase) + index) % 4 < 2 else "w"
        for dx, dy in ((0, 0), (-1, 0), (1, 0), (0, -1), (0, 1)):
            put(cx + dx, cy + dy, ink)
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


def text_rows() -> list[str]:
    """``trina`` 点阵文本，8 行、每行 39 列。"""
    rows: list[str] = []
    for line in range(8):
        rows.append(GAP.join(GLYPHS[letter][line] for letter in TEXT))
    return rows


def render(width: int = 80, *, colored: bool = False, phase: float = 0.0) -> list[list[tuple[str, str]]]:
    """按可用宽度选档：标志+文字 → 仅标志 → 纯文字。"""
    from . import __version__ as version

    width = max(5, width)
    logo = _half_rows(_grid(phase), colored=colored)
    text = text_rows()
    text_width = len(text[0])
    version_line = f"v{version}"
    version_row = ([(f"fg:{VERSION_INK}", version_line)] if colored else [("", version_line)])

    if width >= W + 3 + text_width:
        rows: list[list[tuple[str, str]]] = []
        for index, line in enumerate(logo):
            row = list(line) + [("", "   ")]
            if index < len(text):
                body = text[index].replace("#", "█").replace(".", " ")
                row.append((f"fg:{TEXT_INK}", body) if colored else ("", body))
            rows.append(row)
        rows.append([("", " " * (W + 3))] + version_row)
        return rows

    if width >= W:
        return [list(line) for line in logo] + [[("", " " * (W - len(version_line)))] + version_row]

    label = "TRINA"
    return [[(f"fg:{TEXT_INK}", label)] if colored else [("", label)], version_row]


def plain(lines: list[list[tuple[str, str]]]) -> list[str]:
    return ["".join(text for _, text in line) for line in lines]
