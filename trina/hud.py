"""输入区下方的 HUD：上下文与缓存分段圆环、压力指示与实时输出速率。

只做显示，不做预测：圆环用盲文点阵现画，段数固定（上下文 24 段、缓存 18 段），
点亮的段数按实际比例取整；不保存历史、不画趋势线。样式名统一为 ``hud.*``，
由 ``ui_theme`` 映射到具体颜色，因此去掉样式后同一份字符仍然成立。
"""
from __future__ import annotations

import math
from dataclasses import dataclass

Fragment = tuple[str, str]

_BRAILLE = ((0x01, 0x08), (0x02, 0x10), (0x04, 0x20), (0x40, 0x80))
CONTEXT_SEGMENTS = 24
CACHE_SEGMENTS = 18
#: 圆环尺寸：(列, 行)；盲文点阵的实际分辨率是 列×2 × 行×4。
CONTEXT_SIZE = (13, 6)
CACHE_SIZE = (9, 4)
#: 完整 HUD 需要的终端行数；低于它退化成一行紧凑读数。
FULL_MIN_ROWS = 30
TITLE = "TRINA · MOONLIT HUD"


@dataclass(frozen=True)
class Snapshot:
    """一帧 HUD 需要的数据；全部来自已发生的事实，缺失就是缺失。"""

    context_tokens: int | None = None
    context_window: int = 0
    cache_rate: float | None = None
    threshold: float = 0.8
    tps: float | None = None
    live: bool = False

    def ratio(self) -> float | None:
        if self.context_tokens is None or self.context_window <= 0:
            return None
        return max(0.0, self.context_tokens / self.context_window)

    def remaining(self) -> int | None:
        if self.context_tokens is None or self.context_window <= 0:
            return None
        return max(0, self.context_window - self.context_tokens)

    def pressure(self) -> str:
        ratio = self.ratio()
        if ratio is None:
            return "UNKNOWN"
        if ratio >= 0.9:
            return "CRITICAL"
        if ratio >= self.threshold:
            return "ELEVATED"
        return "NORMAL"


def _number(value: int) -> str:
    if value >= 1_000_000:
        return f"{value / 1_000_000:.1f}M".replace(".0M", "M")
    if value >= 1_000:
        return f"{value / 1_000:.1f}k".replace(".0k", "k")
    return str(int(value))


def _percent(ratio: float | None) -> str:
    return "--" if ratio is None else f"{min(999, round(ratio * 100))}%"


def _ring_rows(ratio: float, segments: int, size: tuple[int, int]) -> list[list[tuple[str, str]]]:
    """圆环成品行：``(kind, text)``，kind 为 ``on`` / ``off`` / ``blank``。"""
    cols, rows = size
    lit = round(min(1.0, max(0.0, ratio)) * segments)
    bits = [[0] * cols for _ in range(rows)]
    states: list[list[bool | None]] = [[None] * cols for _ in range(rows)]
    center_x, center_y = cols, rows * 2
    outer = min(cols, rows * 2) - 1.2
    inner_base = outer * 0.72
    limit = int(outer) + 1
    for delta_y in range(-limit, limit + 1):
        for delta_x in range(-limit, limit + 1):
            distance = math.hypot(delta_x, delta_y)
            if distance > outer:
                continue
            # 12 点方向为 0 段，顺时针推进；段号落在 [0, segments)。
            angle = math.atan2(delta_x, -delta_y) % (2 * math.pi)
            index = int(angle / (2 * math.pi) * segments) % segments
            # 点亮的段画得更厚，无色终端下也能看出走到哪一段。
            inner = inner_base * (0.84 if index < lit else 1.0)
            if distance < inner:
                continue
            pixel_x, pixel_y = center_x + delta_x, center_y + delta_y
            if not (0 <= pixel_x < cols * 2 and 0 <= pixel_y < rows * 4):
                continue
            bits[pixel_y // 4][pixel_x // 2] |= _BRAILLE[pixel_y % 4][pixel_x % 2]
            if index < lit:
                states[pixel_y // 4][pixel_x // 2] = True
    result: list[list[tuple[str, str]]] = []
    for row in range(rows):
        cells: list[tuple[str, str]] = []
        for column in range(cols):
            mask = bits[row][column]
            if not mask:
                cells.append(("blank", " "))
            else:
                cells.append(("on" if states[row][column] else "off", chr(0x2800 + mask)))
        result.append(cells)
    return result


def _merge(cells: list[tuple[str, str]], on_style: str) -> list[Fragment]:
    fragments: list[Fragment] = []
    for kind, text in cells:
        style = "class:" + (on_style if kind == "on" else "hud.ring.off")
        if fragments and fragments[-1][0] == style:
            fragments[-1] = (style, fragments[-1][1] + text)
        else:
            fragments.append((style, text))
    return fragments


def _center_plain(text: str, width: int) -> str:
    pad = max(0, (width - len(text)) // 2)
    return " " * pad + text


def _column(title: str, ratio: float, segments: int, size: tuple[int, int], on_style: str,
            value: str, detail: str) -> list[list[Fragment]]:
    cols = size[0]
    lines: list[list[Fragment]] = [[("class:hud.label", _center_plain(title, cols + 2))]]
    for cells in _ring_rows(ratio, segments, size):
        lines.append(_merge(cells, on_style))
    lines.append([("class:hud.value", _center_plain(value, cols + 2))])
    lines.append([("class:hud.dim", _center_plain(detail, cols + 2))])
    return lines


def _stress(snapshot: Snapshot) -> list[Fragment]:
    remaining = snapshot.remaining()
    pressure = snapshot.pressure()
    tone = ("hud.alert" if pressure == "CRITICAL"
            else "hud.gold" if pressure == "ELEVATED" else "hud.live")
    return [
        ("class:hud.dim", "Remaining "),
        ("class:hud.value", "--" if remaining is None else _number(remaining)),
        ("class:hud.dim", "    Pressure "),
        ("class:" + tone, pressure),
        ("class:hud.dim", "    Threshold "),
        ("class:hud.value", f"{round(snapshot.threshold * 100)}%"),
    ]


def _tps_line(snapshot: Snapshot, width: int) -> list[Fragment]:
    speed = "--" if snapshot.tps is None else f"{snapshot.tps:.1f} tok/s"
    left: list[Fragment] = [("class:hud.dim", " TPS  "), ("class:hud.value", speed)]
    mark = "● LIVE " if snapshot.live else "○ IDLE "
    used = _cells(left) + len(mark)
    return left + [("", " " * max(2, width - used)), ("class:" + ("hud.live" if snapshot.live else "hud.dim"), mark)]


def _side_by_side(left: list[list[Fragment]], right: list[list[Fragment]],
                  width: int) -> list[list[Fragment]]:
    left_width = max(_cells(line) for line in left)
    right_width = max(_cells(line) for line in right)
    offset = " " * max(0, (width - left_width - 4 - right_width) // 2)
    body: list[list[Fragment]] = []
    for index in range(max(len(left), len(right))):
        line: list[Fragment] = [("", offset)]
        line += left[index] if index < len(left) else [("", " " * left_width)]
        line.append(("", " " * 4))
        line += right[index] if index < len(right) else [("", " " * right_width)]
        body.append(line)
    return body


def _cells(fragments: list[Fragment]) -> int:
    return sum(len(text) for _, text in fragments)


def _fit(text: str, width: int) -> str:
    return text if len(text) <= width else text[: max(0, width - 1)] + "…"


def compact(snapshot: Snapshot, width: int) -> list[Fragment]:
    """一行读数：圆环退化成数字，仍然只显示实测值。"""
    speed = f"{snapshot.tps:.1f} t/s" if snapshot.tps is not None else "-- t/s"
    text = f" ◉ {_percent(snapshot.ratio())}  ·  C {_percent(snapshot.cache_rate)}  ·  {speed} "
    return [("class:hud.compact", _fit(text, width))]


def render(snapshot: Snapshot, width: int, *, rows: int = 40) -> list[list[Fragment]]:
    """整块 HUD；终端行数或宽度不够时退化成一行紧凑读数。"""
    width = max(1, width)
    stress = _stress(snapshot)
    rings_width = CONTEXT_SIZE[0] + 2 + 4 + CACHE_SIZE[0] + 2
    if rows < FULL_MIN_ROWS or width < rings_width or width < _cells(stress) + 2:
        return [compact(snapshot, width)]
    ratio = snapshot.ratio()
    on_style = "hud.context.gold" if ratio is not None and ratio >= snapshot.threshold else "hud.context"
    left = _column("CONTEXT", ratio or 0.0, CONTEXT_SEGMENTS, CONTEXT_SIZE, on_style,
                   f"◉ {_percent(ratio)}", _ratio_detail(snapshot))
    right = _column("CACHE", snapshot.cache_rate or 0.0, CACHE_SEGMENTS, CACHE_SIZE, "hud.cache",
                    f"◉ {_percent(snapshot.cache_rate)}", "HIT RATE")
    body = _side_by_side(left, right, width)
    title = _center([("class:hud.title", TITLE)], width)
    return [[("class:hud.rule", "━" * width)], title, *body, _center(stress, width),
            [("class:hud.rule", "━" * width)], _tps_line(snapshot, width)]


def _ratio_detail(snapshot: Snapshot) -> str:
    if snapshot.context_tokens is None or snapshot.context_window <= 0:
        return "NO DATA"
    return f"{_number(snapshot.context_tokens)}/{_number(snapshot.context_window)}"


def _center(fragments: list[Fragment], width: int) -> list[Fragment]:
    pad = " " * max(0, (width - _cells(fragments)) // 2)
    return [("", pad), *fragments]


def plain(lines: list[list[Fragment]]) -> list[str]:
    """去掉样式，便于测试与纯文本预览。"""
    return ["".join(text for _, text in line) for line in lines]
