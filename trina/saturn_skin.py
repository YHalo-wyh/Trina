"""Saturn 风格界面皮肤：琥珀金行星、星环青遥测、圆角轨道输入框。

视觉语汇参照 Saturn（Saturn-Universe/Saturn）的 TUI，落到 Trina 只保留字符层：

- 行星用盲文点阵立体光栅化，环面按前后遮挡决定明暗，帧号只改变自转相位；
- 分区标题金色大写，字段名压暗、字段值走星环青；
- 输入框是圆角单行框，左侧挂 ``◎ > `` 提示符；
- 底栏左侧主体标识，右侧 CTX 轨道仪表、速率与缓存命中率；
- 子 Worker 用 ``◎`` 根节点加 ``▸└─`` 缩进树，运行态用盲文转轮。

所有函数只返回字符；``colored=False`` 时输出不含任何 SGR 序列，字符布局与彩色时逐字符一致。
"""
from __future__ import annotations

import math
import re
import unicodedata
from typing import Final

RGB = tuple[int, int, int]

#: 前景色控制序列；宽度计算前先剔除，彩色与无色得到同一列宽。
_SGR = re.compile(r"\x1b\[[0-9;]*m")

#: 24 位前景色，取自 Saturn TUI 的 SATURN_COLORS 与 README 徽章。
GOLD_BRIGHT: Final[RGB] = (255, 230, 163)
GOLD: Final[RGB] = (240, 198, 116)
GOLD_DARK: Final[RGB] = (184, 138, 59)
BRIGHT_CYAN: Final[RGB] = (103, 232, 249)
CYAN: Final[RGB] = (34, 211, 238)
WHITE: Final[RGB] = (248, 250, 252)
DIM: Final[RGB] = (100, 116, 139)
GREEN: Final[RGB] = (134, 239, 172)
YELLOW: Final[RGB] = (253, 224, 71)
RED: Final[RGB] = (252, 165, 165)

#: 运行态转轮与主体字形。
SPINNER_FRAMES: Final = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"
RUN_FRAMES: Final = "◐◓◑◒"
ROOT_GLYPH: Final = "◎"
FOCUS_GLYPH: Final = "▸"
TREE_GLYPH: Final = "└─"
IDLE_GLYPH: Final = "·"
PROMPT_TEXT: Final = "◎ > "
SECTION_INDENT: Final = " "

_PLANET_COLS = 30
_PLANET_ROWS = 10
_BRAILLE_BITS: Final = ((0x01, 0x08), (0x02, 0x10), (0x04, 0x20), (0x40, 0x80))
_TAGLINE: Final = "o  Autonomous Pentest Kernel  *"

#: 五行的等宽块状字标，取自 Saturn 使用的标准块字体，拼成 TRINA。
_FONT: Final = {
    "T": (" _____ ", "|_   _|", "  | |  ", "  | |  ", "  |_|  "),
    "R": (" ____  ", "|  _ \\ ", "| |_) |", "|  _ < ", "|_| \\_\\"),
    "I": (" ___ ", "|_ _|", " | | ", " | | ", "|___|"),
    "N": (" _   _ ", "| \\ | |", "|  \\| |", "| |\\  |", "|_| \\_|"),
    "A": ("    _    ", "   / \\   ", "  / _ \\  ", " / ___ \\ ", "/_/   \\_\\"),
}


def cells(value: str) -> int:
    """终端显示宽度；忽略 SGR 序列，组合字符不计宽，全角按两格。"""
    return sum(0 if unicodedata.combining(char)
               else 2 if unicodedata.east_asian_width(char) in "WF" else 1
               for char in _SGR.sub("", value))


def fit(value: str, width: int, *, tail: bool = False) -> str:
    """按显示宽度截断并补省略号；宽高都按列算，不切坏全角字符。"""
    if width <= 0:
        return ""
    if cells(value) <= width:
        return value
    selected: list[str] = []
    used = 0
    source = reversed(value) if tail else value
    for char in source:
        size = cells(char)
        if used + size > width - 1:
            break
        selected.append(char)
        used += size
    return "…" + "".join(reversed(selected)) if tail else "".join(selected) + "…"


def paint(text: str, ink: RGB, colored: bool = True) -> str:
    """给一段文字上前景色；无色模式原样返回，不注入任何控制序列。"""
    if not colored or not text:
        return text
    return "\x1b[38;2;{};{};{}m{}\x1b[0m".format(*ink, text)


def _blend(start: RGB, end: RGB, ratio: float) -> RGB:
    ratio = min(1.0, max(0.0, ratio))
    return (round(start[0] + (end[0] - start[0]) * ratio),
            round(start[1] + (end[1] - start[1]) * ratio),
            round(start[2] + (end[2] - start[2]) * ratio))


def wordmark_lines() -> tuple[str, ...]:
    """返回五行块状字标，每行等宽，内容拼出 TRINA。"""
    letters = [_FONT[char] for char in "TRINA"]
    lines = []
    for row in range(5):
        lines.append(" ".join(letter[row] for letter in letters))
    return tuple(lines)


def render_wordmark(colored: bool = False) -> list[str]:
    """字标按列做金到浅金的横向渐变，只有前景色变化，字符不变。"""
    lines = wordmark_lines()
    if not colored:
        return list(lines)
    width = max(cells(line) for line in lines)
    painted = []
    for line in lines:
        run: list[str] = []
        for column, char in enumerate(line):
            if char == " ":
                run.append(" ")
            else:
                run.append(paint(char, _blend(GOLD_DARK, GOLD_BRIGHT, column / max(1, width - 1))))
        painted.append("".join(run))
    return painted


def _raster_planet(frame: int = 0) -> list[list[tuple[str, RGB | None]]]:
    """盲文点阵行星：球面漫反射 + 双层星环 + 背景星与卫星。"""
    cols, rows = _PLANET_COLS, _PLANET_ROWS
    zbuf = [[-999.0] * (cols * 2) for _ in range(rows * 4)]
    bits = [[0] * cols for _ in range(rows)]
    zcell = [[-999.0] * cols for _ in range(rows)]
    colors: list[list[RGB | None]] = [[None] * cols for _ in range(rows)]

    def plot(px: float, py: float, depth: float, ink: RGB) -> None:
        ix, iy = round(px), round(py)
        if not (0 <= ix < cols * 2 and 0 <= iy < rows * 4):
            return
        if depth < zbuf[iy][ix]:
            return
        zbuf[iy][ix] = depth
        column, row = ix >> 1, iy >> 2
        bits[row][column] |= _BRAILLE_BITS[iy & 3][ix & 1]
        if depth >= zcell[row][column]:
            zcell[row][column] = depth
            colors[row][column] = ink

    spin = frame * 0.08
    for index, (star_x, star_y) in enumerate(((4, 4), (55, 6), (6, 34), (54, 35))):
        if (frame + index * 7) % 24 < 12:
            plot(star_x, star_y, -50.0, DIM)

    center_x, center_y, radius = 30.0, 20.0, 12.2
    sin_pitch, cos_pitch = math.sin(0.25), math.cos(0.25)
    sin_roll, cos_roll = math.sin(-0.28), math.cos(-0.28)
    radius_squared = radius * radius
    band_phase = math.sin(spin) * 0.4
    for pixel_y in range(math.ceil(center_y - radius), math.ceil(center_y + radius) + 1):
        for pixel_x in range(math.ceil(center_x - radius), math.ceil(center_x + radius) + 1):
            dx, dy = pixel_x - center_x, pixel_y - center_y
            distance_squared = dx * dx + dy * dy
            if distance_squared > radius_squared:
                continue
            dz = math.sqrt(radius_squared - distance_squared)
            nx, ny, nz = dx / radius, dy / radius, dz / radius
            diffuse = nx * -0.52 + ny * -0.45 + nz * 0.72
            if diffuse < -0.35 and (pixel_x + pixel_y) & 1:
                continue
            latitude = ny * cos_roll - nx * sin_roll
            band = math.sin(latitude * 9 + band_phase)
            ink = GOLD_BRIGHT if diffuse > 0.42 else GOLD_DARK if diffuse < 0.0 or band < -0.6 else GOLD
            plot(pixel_x, pixel_y, dz, ink)

    occlusion = (radius + 0.5) ** 2

    def orbit_point(distance: float, angle: float) -> tuple[float, float, float] | None:
        x0, z0 = distance * math.cos(angle), distance * math.sin(angle)
        y1 = -z0 * sin_pitch
        z = z0 * cos_pitch
        x = x0 * cos_roll - y1 * sin_roll
        y = x0 * sin_roll + y1 * cos_roll
        if z < 0 and x * x + y * y < occlusion:
            return None
        return center_x + x * 1.18, center_y + y * 0.92, z

    def ring(inner: float, outer: float, step: float, back: RGB, front: RGB) -> None:
        distance = inner
        while distance <= outer:
            steps = round(distance * 6.5)
            for index in range(steps):
                angle = index / steps * 2 * math.pi + spin * 0.9
                point = orbit_point(distance, angle)
                if point is None:
                    continue
                x, y, z = point
                ink = front if z > 0 else back
                if z > 0 and math.sin(angle * 2 - spin * 2.2) > 0.84:
                    ink = WHITE
                plot(x, y, z + 5 if z > 0 else z, ink)
            distance += step

    ring(15.6, 18.0, 1.1, CYAN, BRIGHT_CYAN)
    ring(19.6, 21.6, 1.1, DIM, CYAN)
    moon = orbit_point(24.0, frame * 0.11)
    if moon is not None:
        plot(moon[0], moon[1], moon[2] + 6, WHITE)
        plot(moon[0] + 1, moon[1], moon[2] + 6, BRIGHT_CYAN)

    return [[(chr(0x2800 + bits[row][column]), colors[row][column]) for column in range(cols)]
            for row in range(rows)]


def render_planet(frame: int = 0, colored: bool = False) -> list[str]:
    """行星单独成块，宽 30 列、高 10 行，空白点画为空格。"""
    lines = []
    for row in _raster_planet(frame):
        if not colored:
            lines.append("".join(glyph if ink is not None else " " for glyph, ink in row))
            continue
        run: list[str] = []
        for glyph, ink in row:
            run.append(paint(glyph, ink) if ink is not None else " ")
        lines.append("".join(run))
    return lines


def render_compact_planet(colored: bool = False) -> list[str]:
    """窄终端的小行星，七行、二十二列，字符固定。"""
    rows = (
        ("      .     *      ", {".": CYAN, "*": BRIGHT_CYAN}),
        ("        .---.     o", {".": GOLD, "-": GOLD, "o": CYAN}),
        ("   o  .' ::: '.    ", {"o": CYAN, ".": GOLD, ":": GOLD}),
        ("  .--'  :::::  '--.", {"-": CYAN, ".": CYAN, "'": CYAN, ":": GOLD}),
        (" (=================) ", {"(": CYAN, "=": CYAN, ")": CYAN}),
        ("  '--.. ::::: ..--'  ", {"'": CYAN, "-": CYAN, ".": CYAN, ":": GOLD}),
        ("      * '---'  .    ", {"*": BRIGHT_CYAN, "'": GOLD, "-": GOLD, ".": CYAN}),
    )
    lines = []
    for text, inks in rows:
        if not colored:
            lines.append(text)
            continue
        lines.append("".join(paint(char, inks[char]) if char in inks else char for char in text))
    return lines


def render_logo(width: int = 80, *, colored: bool = False, frame: int = 0) -> list[str]:
    """按可用列数在三档字标里选一档；宽度永远不超过 ``width``。"""
    width = max(5, width)
    mark = render_wordmark(colored)
    mark_width = max(cells(line) for line in mark)
    gap_text = SECTION_INDENT * 4
    if width >= _PLANET_COLS + len(gap_text) + mark_width:
        planet = render_planet(frame, colored)
        combined = []
        for index, row in enumerate(planet):
            title_index = index - 3
            if 0 <= title_index < len(mark):
                combined.append(row + gap_text + mark[title_index])
            elif index == 9:
                inset = gap_text + " " * max(0, (mark_width - len(_TAGLINE)) // 2)
                combined.append(row + inset + paint(_TAGLINE, BRIGHT_CYAN, colored))
            else:
                combined.append(row)
        return combined
    if width >= mark_width:
        inset = " " * max(0, (width - mark_width) // 2)
        body = [inset + line for line in mark]
        body.append(inset + paint(_TAGLINE, BRIGHT_CYAN, colored))
        return body
    if width >= 22:
        return render_compact_planet(colored)
    return ["TRINA"]


def section_header(label: str, colored: bool = False) -> str:
    """金色大写分区标题，与 Saturn 侧的 SESSION / SATELLITES 同形。"""
    return SECTION_INDENT + paint(label.upper() if label.isascii() else label, GOLD, colored)


def rule(width: int, colored: bool = False) -> str:
    """分区之间的暗色细线，长度按列裁到 ``width``。"""
    return SECTION_INDENT + paint("─" * max(0, width - 1), DIM, colored)


def field(name: str, value: str, colored: bool = False) -> str:
    """一行键值：字段名压暗，字段值走星环青。"""
    return "  " + paint(name, DIM, colored) + " " + paint(value, CYAN, colored)


def gauge(ratio: float, cells_count: int = 8) -> str:
    """轨道仪表：卫星落在已用比例对应的格子上，走过的部分重线、未走的轻线。

    与方块填充的差别只在字形：位置本身就是比例，不用数格子；宽度仍严格等于
    ``cells_count``，无色终端下靠重线/轻线区分已用与未用。
    """
    total = max(0, cells_count)
    if total <= 0:
        return ""
    span = total - 1
    clamped = min(1.0, max(0.0, ratio))
    position = min(span, max(0, round(clamped * span)))
    satellite = "◉" if clamped >= 0.85 else "●"
    return "═" * position + satellite + "─" * (span - position)


def context_telemetry(tokens: int | None, window: int, *, cache: int | None = None,
                      colored: bool = False, cells_count: int = 8) -> str:
    """``CTX ▓▓░░░░░░ 42% · CACHE 88%``：百分比缺失时退回到窗口总量。"""
    if window <= 0:
        return paint("CTX --", DIM, colored)
    if tokens is None:
        return paint("CTX " + _short(window), CYAN, colored)
    ratio = max(0.0, tokens / window)
    percent = min(999, round(ratio * 100))
    ink = RED if ratio >= 0.85 else YELLOW if ratio >= 0.65 else CYAN
    bar = paint(gauge(ratio, cells_count), ink, colored)
    body = "CTX {} {}%".format(bar, percent)
    if cache is not None:
        body += " · CACHE {}%".format(min(100, max(0, cache)))
    return paint(body, ink, colored)


def _short(value: int) -> str:
    if value >= 1_000_000:
        return f"{value / 1_000_000:.2f}M"
    if value >= 1_000:
        return f"{value / 1_000:.1f}k"
    return str(value)


def composer_top(label: str, width: int, colored: bool = False) -> str:
    """``╭─ Trina ─────╮``；宽度严格等于 ``width``，放不下标题就退成纯框。"""
    width = max(2, width)
    lead = f"╭─ {label} "
    if cells(lead) + 1 > width:
        return paint("╭" + "─" * (width - 2) + "╮", CYAN, colored)
    return paint(lead + "─" * (width - cells(lead) - 1) + "╮", CYAN, colored)


def composer_bottom(width: int, colored: bool = False) -> str:
    """输入框底边；与 ``composer_top`` 同宽。"""
    width = max(2, width)
    return paint("╰" + "─" * (width - 2) + "╯", CYAN, colored)


def composer_row(content: str, width: int, *, colored: bool = False,
                 prompt: bool = True) -> str:
    """输入框正文行：左挂提示符，右侧补齐到框内宽度，总宽等于 ``width``。"""
    width = max(2, width)
    inner = max(0, width - 2)
    head = PROMPT_TEXT if prompt else ""
    body = fit(" " + head + content, inner)
    pad = " " * max(0, inner - cells(body))
    if colored and prompt and body.startswith(" " + head):
        middle = " " + paint(head, GOLD) + body[1 + len(head):]
    else:
        middle = body
    edge = paint("│", CYAN, colored)
    return edge + middle + pad + edge


def dock(left: str, right: str, width: int, colored: bool = False) -> str:
    """底栏一行：左主体、右遥测；右侧放不下就整体丢弃，绝不截断左栏。"""
    width = max(1, width)
    if right and cells(left) + 2 + cells(right) <= width:
        gap = " " * (width - cells(left) - cells(right))
        return left + gap + right
    return fit(left, width)


def satellite_rows(rows: list[tuple[str, str, str]], *, colored: bool = False,
                   selected: int = -1) -> list[str]:
    """子 Worker 缩进树：``◎ 主体``、``▸└─ ⠋ 名字 状态``、``└─ · 名字 排队``。

    每一项是 ``(名字, 状态, 角色)``，角色为 ``main`` 时画根节点。
    """
    lines: list[str] = []
    for index, (name, state, role) in enumerate(rows):
        if role == "main":
            marker = paint(ROOT_GLYPH, GOLD, colored)
            line = f"{marker} {paint(fit(name, 24), WHITE, colored)}"
        else:
            focus = FOCUS_GLYPH if index == selected else " "
            glyph, ink = _state_glyph(state)
            marker = paint(glyph, ink, colored)
            head = paint(focus + TREE_GLYPH, DIM, colored)
            line = f"{head} {marker} {paint(fit(name, 20), WHITE, colored)}  {paint(state, DIM, colored)}"
        lines.append(line)
    return lines


def _state_glyph(state: str) -> tuple[str, RGB]:
    """状态到字形与颜色：运行走转轮首帧，排队是点，失败是叉。"""
    lowered = state.lower()
    if "fail" in lowered or "error" in lowered:
        return "×", RED
    if "done" in lowered or "completed" in lowered:
        return "✓", GREEN
    if "queue" in lowered or "排队" in state:
        return IDLE_GLYPH, DIM
    if "think" in lowered or "run" in lowered or "运行" in state:
        return SPINNER_FRAMES[0], CYAN
    return IDLE_GLYPH, DIM


def spinner_for(state: str, frame: int = 0) -> str:
    """运行态取盲文转轮，其余状态取静态字形。"""
    glyph, _ = _state_glyph(state)
    if glyph == SPINNER_FRAMES[0]:
        return SPINNER_FRAMES[frame % len(SPINNER_FRAMES)]
    return glyph


def theme_palette() -> dict[str, str]:
    """十六进制配色，供 ``ui_theme`` 与 ``output_styles`` 复用同一套值。"""
    return {
        "text": "#f8fafc", "muted": "#94a3b8", "primary": "#f0c674", "secondary": "#67e8f9",
        "border": "#22d3ee", "surface": "#1e293b", "surface_alt": "#0f172a", "ink": "#020617",
        "success": "#86efac", "waiting": "#fde047", "error": "#fca5a5", "running": "#7dd3fc",
    }


def output_palette() -> dict[str, str]:
    """正文语义配色：标题走琥珀金，引用走星环青，代码保留冷灰。"""
    return {
        "text": "#f8fafc", "heading": "bold #f0c674", "code": "#a5b4fc", "quote": "#22d3ee",
        "muted": "#94a3b8", "thinking": "#fcd34d", "running": "#7dd3fc", "success": "#86efac",
        "warning": "#fde047", "error": "#fca5a5", "diff_added": "#86efac",
        "diff_removed": "#fca5a5", "diff_header": "#67e8f9",
    }
