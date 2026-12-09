"""状态行右侧的迷你仪表：CTX / CACHE 矩形进度框 + TPS。

不再画圆环：两个等宽小方框直接排在模型名右边，框内用 ``▓/░`` 表示已用与剩余，
框外标百分比；一个紫色（上下文）、一个粉色（缓存），末尾接实时 TPS。

只做显示：数字全部来自 ``Snapshot``，缺失显示 ``--``，不估算、不补零。
宽窄由 ``status_variants()`` 给出三档候选，由状态行按可用宽度挑第一个放得下的。
"""
from __future__ import annotations

import math
from dataclasses import dataclass

Fragment = tuple[str, str]

#: Moonlit · Fantasy Purple。
COLORS = {
    "context": "#B78CFF",
    "cache": "#B78CFF",
    "track": "#45394F",
    "text": "#E8E4F0",
    "muted": "#898397",
    "live": "#8CE6A4",
}

#: 进度框内部分段数：完整档 8 格，中等档 6 格。
BAR_FULL = 8
BAR_COMPACT = 6


@dataclass(frozen=True)
class Snapshot:
    """一帧仪表需要的数据；全部是已经发生的事实。"""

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


def _percent(ratio: float | None) -> str:
    return "--" if ratio is None else f"{min(100, round(ratio * 100))}%"


def _speed(tps: float | None) -> str:
    return "--" if tps is None or not math.isfinite(tps) else f"{tps:.1f}"


def box(label: str, ratio: float | None, *, accent: str, cells: int) -> list[Fragment]:
    """``CTX [━━━━─] 68%``：方括号是框，框内一条细线表示进度，框外百分比。

    用 ``━/─`` 而不是 ``▓/░``：细线和方括号笔画同宽同高，不会比框更粗。
    """
    total = max(1, cells)
    value = 0 if ratio is None else max(0, min(1.0, ratio))
    # 四舍五入更贴近真实比例；没到 100% 至少留一格空位，非零进度至少点亮一格。
    if value >= 1:
        filled = total
    else:
        filled = max(1 if value > 0 else 0, min(total - 1, round(value * total)))
    return [
        (f"fg:{COLORS['muted']}", f"{label} "),
        (f"fg:{COLORS['muted']}", "["),
        (f"fg:{accent}", "━" * filled),
        (f"fg:{COLORS['track']}", "─" * (total - filled)),
        (f"fg:{COLORS['muted']}", "] "),
        (f"fg:{COLORS['text']}", _percent(ratio)),
    ]


def tps(snapshot: Snapshot) -> list[Fragment]:
    """``TPS 34.2 tok/s``，运行中把数字调亮。"""
    tone = COLORS["live"] if snapshot.live else COLORS["text"]
    return [(f"fg:{COLORS['muted']}", "TPS "), (f"fg:{tone}", _speed(snapshot.tps)),
            (f"fg:{COLORS['muted']}", " tok/s")]


def status_variants(snapshot: Snapshot) -> tuple[tuple[Fragment, ...], ...]:
    """从宽到窄的候选，状态行挑第一个放得下的。

    完整档：两个 8 格框 + TPS；中等档：两个 6 格框，省略 TPS；
    紧凑档：只留 ``CTX 68% · CACHE 94% · TPS 34.2``。
    """
    ratio = snapshot.ratio()
    gap: Fragment = ("", "  ")
    full = [gap, *box("CTX", ratio, accent=COLORS["context"], cells=BAR_FULL), gap,
            *box("CACHE", snapshot.cache_rate, accent=COLORS["cache"], cells=BAR_FULL), gap,
            *tps(snapshot)]
    medium = [gap, *box("CTX", ratio, accent=COLORS["context"], cells=BAR_COMPACT), gap,
              *box("CACHE", snapshot.cache_rate, accent=COLORS["cache"], cells=BAR_COMPACT)]
    compact = [gap,
               (f"fg:{COLORS['context']}", f"CTX {_percent(ratio)}"),
               (f"fg:{COLORS['muted']}", " · "),
               (f"fg:{COLORS['cache']}", f"CACHE {_percent(snapshot.cache_rate)}"),
               (f"fg:{COLORS['muted']}", " · "),
               (f"fg:{COLORS['text']}", f"TPS {_speed(snapshot.tps)}")]
    return (tuple(full), tuple(medium), tuple(compact))


def plain(line: list[Fragment] | tuple[Fragment, ...]) -> str:
    """去掉样式，便于测试与预览。"""
    return "".join(text for _, text in line)
