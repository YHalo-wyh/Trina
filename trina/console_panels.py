"""可滚动的终端阅读页。按钮返回操作名，由调用方决定下一页。"""
from __future__ import annotations

from functools import lru_cache
from typing import Any, Sequence

from .console_state import _cells, _fit_cells
from .model_picker_view import directory_header
from .terminal import _wrap, clean_text


def show_page(title: str, *, rows: Sequence[tuple[str, Any]] = (),
              sections: Sequence[tuple[str, str]] = (), footer: str = "",
              actions: Sequence[tuple[str, str]] = (), plain: bool = False,
              theme: str = "dark", diff: bool = False) -> str | None:
    """展示快照。滚动与切换焦点都只操作本页，不请求模型或重跑工具。"""
    from prompt_toolkit.application.current import get_app
    from prompt_toolkit.key_binding import KeyBindings
    from prompt_toolkit.layout import HSplit, Window
    from prompt_toolkit.layout.controls import FormattedTextControl, UIContent, UIControl
    from prompt_toolkit.mouse_events import MouseEventType
    from .console_ui import _panel_app, run_panel

    top = selected = 0
    height = total = 1
    keys = KeyBindings()

    @lru_cache(maxsize=2)
    def content(width: int):
        lines = []
        indent = min(22, width // 3, max((_cells(k) for k, _ in rows), default=0) + 2)
        for key, value in rows:
            label = _fit_cells(key, max(1, indent - 1))
            if _cells(key) >= indent:
                lines.extend([("class:model.accent", line)] for line in _wrap(key, width).splitlines())
                label = ""
            for index, line in enumerate(_wrap(str(value), max(1, width - indent)).split("\n")):
                prefix = label if not index else ""
                lines.append([("class:model.accent", prefix + " " * (indent - _cells(prefix))), ("", line)])
        for heading, text in sections:
            if lines:
                lines.append([("", "")])
            if heading:
                lines.extend([("class:model.accent", line)] for line in _wrap(heading, width).splitlines())
            for raw in str(text).split("\n"):
                style = ""
                if diff:
                    if raw.startswith(("diff --git", "@@", "+++", "---")):
                        style = "class:model.accent"
                    elif raw.startswith("+"):
                        style = "class:model.live"
                    elif raw.startswith("-"):
                        style = "class:model.warning"
                elif raw.startswith(("# ", "## ", "### ")):
                    style = "class:model.accent"
                lines.extend([(style, line)] for line in _wrap(raw, width).split("\n"))
        if footer:
            lines.append([("", "")])
            lines.extend([("class:dim", line)] for line in _wrap(footer, width).splitlines())
        return lines or [[("class:dim", "暂无内容")]]

    def move(amount: int) -> None:
        nonlocal top
        top = max(0, min(top + amount, total - height))

    class Reader(UIControl):
        def is_focusable(self):
            return True

        def create_content(self, width: int, height_: int) -> UIContent:
            nonlocal height, total
            lines = content(max(1, width))
            height, total = max(1, height_), len(lines)
            move(0)
            return UIContent(get_line=lambda i: lines[top + i], line_count=min(height, total),
                             show_cursor=False)

        def mouse_handler(self, event):
            if event.event_type == MouseEventType.SCROLL_UP:
                move(-3)
            elif event.event_type == MouseEventType.SCROLL_DOWN:
                move(3)
            else:
                return NotImplemented

    @keys.add("up")
    @keys.add("down")
    @keys.add("pageup")
    @keys.add("pagedown")
    @keys.add("home")
    @keys.add("end")
    def scroll(event):
        key = event.key_sequence[-1].key.value
        page = max(1, height - 1)
        move({"up": -1, "down": 1, "pageup": -page, "pagedown": page,
              "home": -total, "end": total}[key])

    @keys.add("s-tab")
    @keys.add("left")
    @keys.add("tab")
    @keys.add("right")
    def focus(event):
        nonlocal selected
        if actions:
            delta = -1 if event.key_sequence[-1].key.value in {"left", "s-tab"} else 1
            selected = (selected + delta) % len(actions)

    @keys.add("enter")
    def accept(event):
        event.app.exit(result=actions[selected][0] if actions else None)

    @keys.add("escape")
    @keys.add("c-c")
    @keys.add("c-d")
    def close(event):
        event.app.exit(result=None)

    def button(action):
        def handle(event):
            if event.event_type == MouseEventType.MOUSE_UP:
                if action in ("↑", "↓"):
                    move(max(1, height - 1) * (-1 if action == "↑" else 1))
                else:
                    get_app().exit(result=action)
            else:
                return NotImplemented
        return handle

    def width():
        return max(1, get_app().output.get_size().columns - 4)

    def tabs():
        # 窄屏优先让当前操作完整可见。
        labels = [f" {clean_text(label)} " for _, label in actions]
        start = 0
        while start < selected and sum(_cells(s) + 1 for s in labels[start:selected + 1]) > width():
            start += 1
        result = []
        for i in range(start, len(labels)):
            style = "class:model.tab" if selected == i else "class:model.heading"
            result.extend([(style, labels[i], button(actions[i][0])), ("", " ")])
        return result

    def navigation():
        hint = "←→ 选择 · Enter 打开" if actions else "↑↓ 滚动 · PgUp/PgDn 翻页"
        # 布局测量可能先计算底栏，此时正文控件还没拿到视口。
        line_count = len(content(width()))
        size = max(1, get_app().output.get_size().rows - 5 - bool(actions))
        count = f"{min(line_count, top + size)}/{line_count}"
        return [("class:model.key", " Esc 返回 ", button(None)),
                ("class:model.key", " ↑ ", button("↑")), ("class:model.key", " ↓ ", button("↓")),
                ("class:dim", _fit_cells(f"{count}   {hint}", width() - 16))]

    reader = Reader()
    header = lambda: directory_header("◇", clean_text(title), "Trina", width())
    parts = [Window(FormattedTextControl(header), height=1),
             Window(height=1, char="─", style="class:model.rule"), Window(reader)]
    if actions:
        parts.append(Window(FormattedTextControl(tabs), height=1))
    parts.append(Window(FormattedTextControl(navigation), height=1))
    return run_panel(_panel_app(HSplit(parts), title, keys, reader,
                                expanded=True, plain=plain, theme=theme))
