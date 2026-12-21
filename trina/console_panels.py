"""可滚动的终端阅读页。按钮返回操作名，由调用方决定下一页。"""
from __future__ import annotations

from functools import lru_cache
from typing import Any, Callable, Sequence

from .console_state import _cells, _fit_cells
from .model_picker_view import directory_header
from .terminal import _wrap, clean_text


def show_tool_log(title: str, text: str, *, plain: bool, theme: str) -> None:
    """按需打开只读快照，搜索、复制和滚动均不触发工具。"""
    from prompt_toolkit import search
    from prompt_toolkit.filters import is_searching
    from prompt_toolkit.key_binding import KeyBindings
    from prompt_toolkit.layout import HSplit, Window
    from prompt_toolkit.layout.controls import FormattedTextControl
    from prompt_toolkit.widgets import SearchToolbar, TextArea
    from .console_ui import _panel_app, run_panel
    from .transcript import copy_to_terminal

    bar = SearchToolbar()
    area = TextArea(text=text, read_only=True, scrollbar=True, search_field=bar,
                    preview_search=True, wrap_lines=True)
    keys = KeyBindings()
    copied = False

    @keys.add("escape")
    @keys.add("c-c")
    def close(event):
        if is_searching():
            search.stop_search()
        else:
            event.app.exit()

    @keys.add("/", filter=~is_searching)
    @keys.add("c-f", filter=~is_searching)
    def find(event):
        search.start_search(direction=search.SearchDirection.FORWARD)

    @keys.add("n", filter=~is_searching)
    def find_next(event):
        if area.control.search_state.text:
            area.buffer.apply_search(area.control.search_state, include_current_position=False)

    @keys.add("home", filter=~is_searching)
    @keys.add("end", filter=~is_searching)
    def jump(event):
        area.buffer.cursor_position = len(text) if event.key_sequence[-1].key.value == "end" else 0

    @keys.add("c-y", filter=~is_searching)
    def copy(event):
        nonlocal copied
        selection = area.buffer.document.selection
        value = area.buffer.copy_selection().text if selection else text
        event.app.clipboard.set_text(value)
        copy_to_terminal(value, event.app.output)
        copied = True

    def hints():
        doc = area.buffer.document
        return [("class:model.key", " Esc 返回  / 搜索  n 下一处  Ctrl+Y " + ("已复制" if copied else "复制")),
                ("class:dim", f"   {doc.cursor_position_row + 1}/{doc.line_count}")]

    body = HSplit([Window(FormattedTextControl([("class:model.accent", title)]), height=1),
                   area, bar, Window(FormattedTextControl(hints), height=1)])
    run_panel(_panel_app(body, title, keys, area, expanded=True, plain=plain, theme=theme))


def show_page(title: str, *, rows: Sequence[tuple[str, Any]] = (),
              sections: Sequence[tuple[str, str]] = (), footer: str = "",
              actions: Sequence[tuple[str, str]] = (), plain: bool = False,
              theme: str = "dark", diff: bool = False, live: Callable[[], str] | None = None) -> str | None:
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
    def content(width: int, update: str):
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
        for heading, text in [*sections, *([("", update)] if update else [])]:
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
            lines = content(max(1, width), live() if live else "")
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
        line_count = len(content(width(), live() if live else ""))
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
    app = _panel_app(HSplit(parts), title, keys, reader, expanded=True, plain=plain, theme=theme)
    if live:
        app.refresh_interval = .4
    return run_panel(app)
