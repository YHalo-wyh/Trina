"""纯 Python pi-agent-core 内核抽象：标准生命周期事件流与 Steering / FollowUp 双队列。

设计对齐 `@mariozechner/pi-agent-core`，零外部 Node/IPC 开销：
1. ``PiEvent`` / ``PiEventStream``：覆盖 ``agent_start`` → ``turn_start`` →
   ``message_start/update/end`` → ``tool_execution_start/end`` → ``turn_end`` → ``agent_end``；
2. ``SteeringQueue``：批内工具边界高优转向，收到新指令立即注入并跳过后续冗余工具；
3. ``FollowUpQueue``：模型准备收尾前检查尾随队列，有排队任务则无缝继续下一轮。
"""
from __future__ import annotations

import queue
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable

PI_EVENT_TYPES = (
    "agent_start",
    "turn_start",
    "message_start",
    "message_update",
    "message_end",
    "tool_execution_start",
    "tool_execution_end",
    "steering_injected",
    "followup_injected",
    "turn_end",
    "agent_end",
)


@dataclass(frozen=True)
class PiEvent:
    """不可变 pi-agent-core 标准生命周期事件。"""

    type: str
    turn: int = 0
    payload: dict[str, Any] = field(default_factory=dict)
    ts: float = field(default_factory=lambda: round(time.time(), 4))

    def to_dict(self) -> dict[str, Any]:
        return {
            "type": self.type,
            "turn": self.turn,
            "ts": self.ts,
            "payload": dict(self.payload),
        }


PiListener = Callable[[PiEvent], None]


class PiEventStream:
    """线程安全的轻量事件订阅器；单监听异常绝不中断主循环。"""

    def __init__(self, *, max_history: int = 512) -> None:
        self._lock = threading.RLock()
        self._listeners: list[PiListener] = []
        self._history: list[PiEvent] = []
        self._max_history = max(0, int(max_history))

    def subscribe(self, listener: PiListener) -> Callable[[], None]:
        """注册事件监听器，返回幂等退订函数。"""
        with self._lock:
            if listener not in self._listeners:
                self._listeners.append(listener)

        def unsubscribe() -> None:
            with self._lock:
                try:
                    self._listeners.remove(listener)
                except ValueError:
                    pass

        return unsubscribe

    def emit(self, event_type: str, *, turn: int = 0, **payload: Any) -> PiEvent:
        event = PiEvent(type=event_type, turn=turn, payload=payload)
        with self._lock:
            if self._max_history:
                self._history.append(event)
                if len(self._history) > self._max_history:
                    self._history = self._history[-self._max_history:]
            snapshot = list(self._listeners)
        for listener in snapshot:
            try:
                listener(event)
            except Exception:  # pragma: no cover - 外部订阅异常隔离
                continue
        return event

    @property
    def history(self) -> list[PiEvent]:
        with self._lock:
            return list(self._history)

    def clear_history(self) -> None:
        with self._lock:
            self._history.clear()


class _MessageQueue:
    """线程安全的轻量消息队列（支持单条/批量排空）。"""

    def __init__(self) -> None:
        self._q: queue.Queue[dict[str, Any]] = queue.Queue()

    def push(self, content: str, *, role: str = "user", meta: dict[str, Any] | None = None) -> None:
        text = str(content or "").strip()
        if not text:
            return
        item: dict[str, Any] = {"role": role, "content": text}
        if meta:
            item["meta"] = dict(meta)
        self._q.put(item)

    def has_pending(self) -> bool:
        return not self._q.empty()

    def drain(self) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        while True:
            try:
                items.append(self._q.get_nowait())
            except queue.Empty:
                break
        return items


class SteeringQueue(_MessageQueue):
    """高优转向队列：在批内工具执行边界检查并中断后续未执行工具。"""


class FollowUpQueue(_MessageQueue):
    """尾随续跑队列：在模型无工具调用准备收尾前检查并无缝触发下一轮。"""


__all__ = [
    "FollowUpQueue",
    "PI_EVENT_TYPES",
    "PiEvent",
    "PiEventStream",
    "PiListener",
    "SteeringQueue",
]
