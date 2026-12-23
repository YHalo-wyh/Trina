"""终端展示组件：自适应宽度、字面量渲染和无颜色降级，不参与执行决策。"""
from __future__ import annotations

import io
import os
import re
import shlex
import shutil
import sys
import unicodedata
from typing import Any, Callable

try:
    from wcwidth import wcwidth as _wcwidth, wcswidth as _wcswidth
except Exception:  # noqa: BLE001 - 无 wcwidth 时退化为 unicodedata
    _wcwidth = None
    _wcswidth = None


def _char_width(ch: str) -> int:
    if _wcwidth is not None:
        width = _wcwidth(ch)
        return 0 if width < 0 else width
    return 0 if unicodedata.combining(ch) else (2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1)


def get_cwidth(text: str) -> int:
    """轻量字符显示宽度计算，避免在非交互 CLI 启动时拉起整个 prompt_toolkit。"""
    if not text:
        return 0
    if text.isascii() and text.isprintable():
        return len(text)
    if _wcswidth is not None:
        width = _wcswidth(text)
        if width >= 0:
            return width
    return sum(_char_width(ch) for ch in text)

PHASES = {"recon": "侦察", "enum": "枚举", "vuln": "验证", "exploit": "利用", "post": "后续", "report": "报告"}
STATUSES = {"running": "运行中", "chat": "对话", "success": "完成", "partial": "部分完成", "failed": "Error", "blocked": "已阻止", "stopped": "已停止"}
VERDICTS = {"CONFIRMED": "已确认", "NOT_CONFIRMED": "本轮未确认", "INCONCLUSIVE": "证据不足"}
from .text import clean_text
from .tool_names import public_tool_name
from .output_styles import Palette, diff_style, output_style, palette_name
THEME = {"rose": "#edb2d2", "lilac": "#c7a5e8", "violet": "#9b7bc7", "muted": "#a595b3",
         "ink": "#1c1625", "selected": "#50355f", "text": "#ede5f2"}


class ResponsiveText(str):
    """保留渲染参数，让全屏终端改变宽度后能重新排版历史内容。"""

    def __new__(cls, value: str, renderer: Callable[[int], str] | None = None,
                fragments_renderer: Callable[[int], list[tuple[str, str]]] | None = None):
        instance = super().__new__(cls, value)
        instance._renderer = renderer
        instance._fragments_renderer = fragments_renderer
        return instance

    def at_width(self, width: int) -> str:
        return self._renderer(width) if self._renderer is not None else str(self)

    def fragments_at_width(self, width: int):
        return self._fragments_renderer(width) if self._fragments_renderer is not None else None


def _responsive(value: str, renderer: Callable[[int], str], width: int | None) -> str:
    """显式指定宽度时保持普通字符串；自动宽度渲染时附带可重排函数。"""
    return value if width is not None else ResponsiveText(value, renderer)

def terminal_width() -> int:
    return max(20, min(110, shutil.get_terminal_size(fallback=(88, 24)).columns))


def use_color(*, plain: bool = False) -> bool:
    return not plain and "NO_COLOR" not in os.environ and os.environ.get("TERM") != "dumb" and bool(getattr(sys.stdout, "isatty", lambda: False)())


def _wrap(text: str, width: int) -> str:
    """无 rich 时按显示单元折行，中文占两格，组合字符不额外占格。"""
    lines = []
    for line in clean_text(text).split("\n"):
        current, used = "", 0
        for ch in line:
            size = 0 if unicodedata.combining(ch) else (2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1)
            if used + size > width and current:
                lines.append(current)
                current, used = "", 0
            current += ch
            used += size
        lines.append(current)
    return "\n".join(lines)


def _center(text: str, width: int) -> str:
    lines = []
    for line in _wrap(text, width).split("\n"):
        cells = sum(0 if unicodedata.combining(ch) else (2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1) for ch in line)
        lines.append(" " * max(0, (width - cells) // 2) + line)
    return "\n".join(lines)


def render_panel(title: str, *, rows: list[tuple[str, Any]] | None = None, sections: list[tuple[str, str]] | None = None,
                 footer: str = "", width: int | None = None, color: bool = False, accent: str = THEME["lilac"]) -> str:
    """返回完整卡片；所有动态值用 Text，禁止作为 rich markup 执行。"""
    requested_width = width
    original_title, original_rows, original_sections, original_footer = title, rows, sections, footer
    width = max(20, width if width is not None else terminal_width())
    title, footer = clean_text(title), clean_text(footer)
    rows = [(clean_text(k), clean_text(v)) for k, v in rows or []]
    sections = [(clean_text(k), clean_text(v)) for k, v in sections or []]
    try:
        from rich.console import Console, Group
        from rich.panel import Panel
        from rich.table import Table
        from rich.text import Text
        from rich import box
    except ImportError:
        lines = [title, "─" * min(width, 36)]
        lines.extend(f"{k}  {v}" for k, v in rows)
        for heading, body in sections:
            lines.extend((["", heading] if heading else [""]) + [body])
        if footer:
            lines.extend(["", footer])
        value = _wrap("\n".join(lines), width)
        return _responsive(value, lambda new_width: str(render_panel(
            original_title, rows=original_rows, sections=original_sections, footer=original_footer,
            width=new_width, color=color, accent=accent)), requested_width)
    parts = []
    if rows:
        if width < 48:
            for key, value in rows:
                parts.extend([Text(key, style="dim"), Text(value, overflow="fold")])
        else:
            table = Table.grid(padding=(0, 2), expand=True)
            table.add_column(style="dim", width=10)
            table.add_column(ratio=1, overflow="fold")
            for key, value in rows:
                table.add_row(Text(key), Text(value, overflow="fold"))
            parts.append(table)
    for heading, body in sections:
        if parts:
            parts.append(Text(""))
        if heading:
            parts.append(Text(heading, style=f"bold {accent}"))
        parts.append(Text(body, overflow="fold"))
    if footer:
        parts.extend([Text(""), Text(footer, style="dim", overflow="fold")])
    output = io.StringIO()
    console = Console(file=output, width=width, height=25, force_terminal=color, color_system="truecolor" if color else None,
                      no_color=not color, legacy_windows=False, highlight=False)
    console.print(Panel(Group(*parts), title=Text(title, style=f"bold {accent}"), title_align="left",
                        border_style=accent, box=box.ROUNDED, padding=(1, 2) if width >= 48 else (0, 1)))
    value = output.getvalue().rstrip("\n")
    return _responsive(value, lambda new_width: str(render_panel(
        original_title, rows=original_rows, sections=original_sections, footer=original_footer,
        width=new_width, color=color, accent=accent)), requested_width)


def render_message(message: str, *, label: str = "提示", width: int | None = None, color: bool = False,
                   palette: Palette = "trina") -> str:
    requested_width = width
    requested_color = color
    color = color and palette_name(palette) != "mono"
    width = max(20, width if width is not None else terminal_width())
    heading, body = clean_text(label), clean_text(message)
    text = f"{heading}  {body}"
    role = "error" if label.strip("[] ") in ("错误", "拒绝") else "warning" if label.strip("[] ") in ("警告", "超时") else "heading"
    if text.isprintable() and len(text) <= width and get_cwidth(text) <= width:
        from .markdown_view import fragments_to_ansi
        fragments = [(output_style(role, palette, color=color), heading),
                     (output_style("text", palette, color=color), "  " + body)]
        return _responsive(fragments_to_ansi(fragments), lambda new_width: str(render_message(
            message, label=label, width=new_width, color=requested_color, palette=palette)), requested_width)
    try:
        from rich.console import Console
        from rich.text import Text
    except ImportError:
        value = _wrap(text, width)
        return _responsive(value, lambda new_width: str(render_message(
            message, label=label, width=new_width, color=requested_color, palette=palette)), requested_width)
    stream = io.StringIO()
    content = Text(text, style=output_style("text", palette, color=color), overflow="fold")
    content.stylize(output_style(role, palette, color=color), 0, len(clean_text(label)))
    Console(file=stream, width=width, height=25, force_terminal=color, color_system="truecolor" if color else None,
            no_color=not color, legacy_windows=False, highlight=False).print(content)
    value = stream.getvalue().rstrip("\n")
    return _responsive(value, lambda new_width: str(render_message(
        message, label=label, width=new_width, color=requested_color, palette=palette)), requested_width)


def render_user_block(message: str, *, width: int | None = None, color: bool = False,
                      palette: Palette = "trina") -> str:
    """用户输入整块铺底色，形成一层遮罩，与模型正文分开。

    底色取主题 ``surface``，行首留一格内边距、右缘补到列宽，因此整行连成一条色带；
    不再显示「你」之类的人称标签，身份由底色承担。窗口变宽时按 ``ResponsiveText``
    重新排版，避免历史块停留在旧宽度。
    """
    requested_width, requested_color = width, color
    palette = palette_name(palette)
    width = max(12, width if width is not None else terminal_width())
    lines: list[str] = []
    for raw in (clean_text(message).splitlines() or [""]):
        lines.extend(_wrap_clean_line(raw, max(1, width - 2)) or [""])
    if not lines:
        lines = [""]
    from .ui_theme import block_colors
    background, foreground = block_colors(palette)
    if not color or not background:
        value = "\n".join("  " + line for line in lines)
        return _responsive(value, lambda new_width: str(render_user_block(
            message, width=new_width, color=requested_color, palette=palette)), requested_width)
    from .markdown_view import fragments_to_ansi
    style = f"bg:{background} {foreground}"
    fragments: list[tuple[str, str]] = []
    for index, line in enumerate(lines):
        if index:
            fragments.append(("", "\n"))
        fragments.append((style, " " + line + " " * max(0, width - 1 - get_cwidth(line))))
    return _responsive(fragments_to_ansi(fragments), lambda new_width: str(render_user_block(
        message, width=new_width, color=requested_color, palette=palette)), requested_width)


def render_process(message: str, *, label: str = "过程", width: int | None = None, color: bool = False,
                   palette: Palette = "trina") -> str:
    """普通进展直接写入内容区，不套工具窗口。"""
    requested_width = width
    width = max(20, width if width is not None else terminal_width())
    text = _wrap(f"{clean_text(label)}  {clean_text(message)}", width)
    if color:
        from .markdown_view import fragments_to_ansi
        value = fragments_to_ansi([(output_style("thinking" if "思考" in label else "muted", palette), text)])
    else:
        value = text
    return _responsive(value, lambda new_width: str(render_process(
        message, label=label, width=new_width, color=color, palette=palette)), requested_width)


def render_answer(message: str, *, width: int | None = None, color: bool = False, palette: Palette = "trina") -> str:
    """正式输出使用流式 Markdown 排版，清除控制字符，不附会话统计。"""
    requested_width = width
    width = max(20, width if width is not None else terminal_width())
    try:
        from .markdown_view import fragments_to_ansi, render_markdown_fragments, wrap_fragments
    except ImportError:
        value = _wrap(message, width)
        return _responsive(value, lambda new_width: str(render_answer(
            message, width=new_width, color=color, palette=palette)), requested_width)
    fragments = render_markdown_fragments(message, color=color, palette=palette)
    wrapped = wrap_fragments(fragments, width)
    value = fragments_to_ansi(wrapped) if color else "".join(text for _, text in wrapped)
    if requested_width is not None:
        return value
    return ResponsiveText(value,
                          lambda new_width: str(render_answer(message, width=new_width, color=color, palette=palette)),
                          lambda _new_width: render_markdown_fragments(message, color=color, palette=palette))


def streaming_answer(message: str, *, color: bool = False, palette: Palette = "trina") -> ResponsiveText:
    """流式正文的延迟排版对象；未绘制的 delta 不产生 ANSI 或语法高亮。"""
    from .markdown_view import fragments_to_ansi, render_markdown_fragments, wrap_fragments

    fragments = None

    def layout(_width: int) -> list[tuple[str, str]]:
        nonlocal fragments
        if fragments is None:
            fragments = render_markdown_fragments(message or " ", color=color, palette=palette)
        return fragments

    def render(width: int) -> str:
        wrapped = wrap_fragments(layout(width), max(20, width))
        return fragments_to_ansi(wrapped) if color else "".join(text for _, text in wrapped)

    return ResponsiveText(message, render, layout)


def render_thinking(message: str, *, final: bool = False, elapsed: float | None = None,
                    width: int | None = None, color: bool = False,
                    palette: Palette = "trina") -> str:
    """供应商返回的思考单独显示，轻量排版；秒数直接显示在思考标题旁边，不带闹钟图标。"""
    requested_width = width
    width = max(20, width if width is not None else terminal_width())
    suffix = f" · {max(0, round(elapsed))}s" if elapsed is not None else ""
    heading = ("◇ 思考" if final else "◌ 思考中") + suffix
    value = heading + "\n" + "\n".join("  " + line for line in _wrap(clean_text(message), max(1, width - 2)).splitlines())
    if color:
        from .markdown_view import fragments_to_ansi
        value = fragments_to_ansi([(output_style("thinking", palette), value)])
    return _responsive(value, lambda new_width: str(render_thinking(
        message, final=final, elapsed=elapsed, width=new_width, color=color, palette=palette)), requested_width)


def render_tool_call(tool: str, params: dict[str, Any], *, status: str = "running", output: str = "",
                     stderr: str = "", error: str = "", duration: float = 0, command: str = "",
                     exit_code: int | None = None, width: int | None = None, color: bool = False,
                     palette: Palette = "trina", record: str = "") -> str:
    """工具结果和状态共用一个窗口，普通参数按字面量展示。"""
    requested_width = width
    width = max(20, width if width is not None else terminal_width())
    original = dict(tool=tool, params=params, status=status, output=output, stderr=stderr, error=error,
                    duration=duration, command=command, exit_code=exit_code, color=color, palette=palette, record=record)
    fragments = render_tool_call_fragments(**original, width=width)
    if color:
        from .markdown_view import fragments_to_ansi
        value = fragments_to_ansi(fragments)
    else:
        value = "".join(text for _, text in fragments)
    if requested_width is not None:
        return value
    return ResponsiveText(value, lambda new_width: str(render_tool_call(**original, width=new_width)),
                          lambda new_width: render_tool_call_fragments(**original, width=new_width))


def tool_card_input(tool: str, params: dict[str, Any], command: str = "") -> str | list[str] | tuple[str, ...] | dict[str, Any]:
    """优先显示调用方提交的脚本或参数，旧事件回退到记录中的命令行。"""
    name = public_tool_name(tool)
    if name == "bash":
        script = params.get("command")
        if isinstance(script, str) and script.strip():
            return script
    if name in {"bash", "shell", "terminal_start"}:
        argv = params.get("argv")
        if isinstance(argv, (list, tuple)) and argv and all(isinstance(arg, str) for arg in argv):
            return argv
        return command
    return {} if command or "argv" in params else params


def render_tool_call_fragments(tool: str, params: dict[str, Any], *, status: str = "running", output: str = "",
                               stderr: str = "", error: str = "", duration: float = 0, command: str = "",
                               exit_code: int | None = None, width: int = 88,
                               color: bool = False, palette: Palette = "trina", record: str = "") -> list[tuple[str, str]]:
    """工具流的延迟排版入口，供全屏 transcript 直接消费。"""
    import json
    width = max(20, width)
    label = {"requested": "准备", "awaiting_approval": "待审批", "running": "运行中", "completed": "完成",
             "failed": "Error", "denied": "已拒绝", "invalid": "参数错误", "unavailable": "不可用",
             "timed_out": "超时", "interrupted": "已中断", "cancelled": "已取消"}.get(status, status)
    visible_input = tool_card_input(tool, params, command)
    # 审批和等待期间保留原始参数，收到文件正文后再把参数压成一行位置说明。
    if output and isinstance(visible_input, dict) and public_tool_name(tool) in {"read", "workspace_read_many"}:
        paths = visible_input.get("paths") or [visible_input.get("path")]
        if isinstance(paths, list) and all(isinstance(path, str) and path for path in paths):
            root = "[run] " if visible_input.get("root") == "run" else ""
            location = root + ", ".join(paths)
            if start := visible_input.get("start_line"):
                location += f"  第 {start} 行起"
            if count := visible_input.get("line_count"):
                location += f"  {'每个文件' if len(paths) > 1 else ''}最多 {count} 行"
            visible_input = location
    if isinstance(visible_input, dict):
        arguments = json.dumps(visible_input, ensure_ascii=False) if visible_input else ""
        if _cells(arguments) > width - 4:
            arguments = json.dumps(visible_input, ensure_ascii=False, indent=2)
        input_label = "参数"
    else:
        arguments = visible_input if isinstance(visible_input, str) else shlex.join(visible_input)
        input_label = ""
    from .ui_theme import ascii_mode
    separator = " | " if ascii_mode(palette) else " · "
    title = separator.join((clean_text(public_tool_name(tool)), label))
    details = f"{duration:.1f}s" if status not in {"requested", "awaiting_approval", "running"} or duration else ""
    if exit_code is not None:
        details = separator.join(part for part in (details, f"exit {exit_code}") if part)
    if (status == "completed" and exit_code == 0 and public_tool_name(tool) in {"bash", "shell"}
            and not (output or stderr or error)):
        output = "（无输出）"
    return _render_tool_box_fragments(title, arguments, output, stderr, error, details, record,
                                      width=width, color=color, palette=palette, status=status, input_label=input_label,
                                      is_diff=tool == "workspace_git" and params.get("action") == "diff")


def _cells(text: str) -> int:
    """与折行和 prompt_toolkit 一样逐字符计宽，变体选择符不单独占列。"""
    return len(text) if text.isascii() else sum(_char_width(ch) for ch in text)


def _wrap_clean_line(text: str, width: int) -> list[str]:
    """对已清洗的单行做硬折行；ASCII 工具日志直接切片。"""
    if not text:
        return [""]
    if text.isascii():
        return [text[index:index + width] for index in range(0, len(text), width)]
    lines, current, used = [], "", 0
    for char in text:
        size = get_cwidth(char)
        if used + size > width and current:
            lines.append(current)
            current, used = "", 0
        current += char
        used += size
    lines.append(current)
    return lines


def _clean_tool_text(value: str) -> str:
    """保留终端日志缩进，按八列制表位对齐源码和诊断指示行。"""
    text = clean_text(value.replace("\r\n", "\n").replace("\r", "\n"), preserve_tabs=True)
    if "\t" not in text:
        return text
    lines = []
    for line in text.split("\n"):
        head, *segments = line.split("\t")
        column = _cells(head)
        parts = [head]
        for segment in segments:
            padding = 8 - column % 8
            parts.extend((" " * padding, segment))
            column += padding + _cells(segment)
        lines.append("".join(parts))
    return "\n".join(lines)


_DIAGNOSTIC_GUTTER = re.compile(r"^(?: +\d+ *| +)\| ")


def _wrap_tool_line(line: str, width: int) -> list[str]:
    if _cells(line) <= width:
        return [line]
    gutter = _DIAGNOSTIC_GUTTER.match(line)
    if gutter and gutter.end() < width // 2:
        size = gutter.end()
        first, *rest = _wrap_clean_line(line[size:], width - size)
        return [line[:size] + first, *(" " * (size - 2) + "| " + part for part in rest)]
    return _wrap_clean_line(line, width)


def _render_tool_box_fragments(title: str, arguments: str, output: str, stderr: str, error: str,
                               details: str, record: str, *, input_label: str,
                               width: int, color: bool, palette: Palette = "trina", status: str = "running",
                               is_diff: bool = False) -> list[tuple[str, str]]:
    """线性绘制工具窗口；输出增量只进行文本折行和补齐。"""
    inner = max(1, width - 4)
    palette = palette_name(palette)
    from .ui_theme import ascii_mode
    compatible = ascii_mode(palette)
    vertical, horizontal = ("|", "-") if compatible else ("│", "─")
    role = ("error" if error or status in {"failed", "invalid", "interrupted"} else
            "success" if status == "completed" else "warning" if status in {"denied", "timed_out", "cancelled", "unavailable"} else "running")
    border_style = output_style(role, palette, color=color)
    input_style = output_style("code", palette, color=color)
    text_style = output_style("text", palette, color=color)
    stderr_style = output_style("warning", palette, color=color)
    error_style = output_style("error", palette, color=color)
    section_style = output_style("muted", palette, color=color)
    lines: list[list[tuple[str, str]]] = []

    def row(text: str, style: str = "") -> list[tuple[str, str]]:
        pad = " " * max(0, inner - _cells(text))
        return [(border_style, vertical), ("", " "), (style, text), ("", pad + " "), (border_style, vertical)]

    def section(label: str, text: str, style: str, *, diff: bool = False) -> None:
        if not text.strip():
            return
        if label:
            lines.append(row(label, section_style))
        for source_line in text.splitlines():
            line_style = diff_style(source_line, palette, color=color) if diff else style
            for wrapped in _wrap_tool_line(source_line, inner):
                lines.append(row(wrapped, line_style))

    safe_title = " ".join(clean_text(title).splitlines())
    title_lines = _wrap_clean_line(safe_title, max(1, width - 5))
    top_lead = ("+- " if compatible else "╭─ ") + title_lines[0] + " "
    corner = "+" if compatible else "╮"
    top_tail = f" {details} {horizontal}{corner}" if details else corner
    details_fit = len(title_lines) == 1 and _cells(top_lead + top_tail) < width
    if not details_fit:
        top_tail = corner
    lines.append([(border_style, top_lead + horizontal * max(0, width - _cells(top_lead + top_tail)) + top_tail)])
    for title_tail in title_lines[1:]:
        for wrapped in _wrap_clean_line(title_tail, inner):
            lines.append(row(wrapped, border_style))
    if details and not details_fit:
        for wrapped in _wrap_clean_line(details, inner):
            lines.append(row(wrapped, border_style))
    safe_input, safe_output, safe_stderr, safe_error = map(_clean_tool_text, (arguments, output, stderr, error))
    section(input_label, safe_input, input_style)
    if (not input_label and safe_input.strip()) or safe_output.strip() or safe_stderr.strip() or safe_error.strip():
        lead, label = "+---" if compatible else "├───", " Output "
        fill = horizontal * (width - _cells(lead + label) - 1)
        lines.append([(border_style, lead), (section_style, label), (border_style, fill + ("+" if compatible else "┤"))])
    section("", safe_output, text_style, diff=is_diff)
    section("stderr" if safe_output.strip() else "", safe_stderr, stderr_style)
    if safe_error.strip() not in {safe_output.strip(), safe_stderr.strip()}:
        section("Error", safe_error, error_style)
    section("", clean_text(record), section_style)
    lines.append([(border_style, ("+" if compatible else "╰") + horizontal * (width - 2) + ("+" if compatible else "╯"))])
    fragments: list[tuple[str, str]] = []
    for index, line in enumerate(lines):
        for style, text in line:
            if text:
                if fragments and fragments[-1][0] == style:
                    fragments[-1] = style, fragments[-1][1] + text
                else:
                    fragments.append((style, text))
        if index < len(lines) - 1:
            fragments.append(("", "\n"))
    return fragments


def render_home(*, width: int | None = None, color: bool = False, phase: float = 0,
                palette: Palette = "trina", rows: int | None = None) -> str:
    """首页显示睡莲月牙标志与右侧字标；Saturn 皮肤改用行星加块状字标。

    传入 ``rows`` 时按可视行数上下留白，让标志落在终端垂直中间。
    """
    from . import __version__
    from .banner import render_version
    from .ui_theme import theme_name

    requested_width = width
    width = max(20, width if width is not None else terminal_width())
    if theme_name(palette) == "saturn":
        from .saturn_skin import render_logo
        logo = "\n".join(render_logo(width, colored=color, frame=int(round(phase / .3))))
        logo += "\n" + render_version(__version__, width, color=color, phase=phase)
    else:
        from .logo import render as render_mark
        mark = render_mark(width, colored=color, phase=phase)
        if color:
            from .markdown_view import fragments_to_ansi
            fragments: list[tuple[str, str]] = []
            for index, line in enumerate(mark):
                if index:
                    fragments.append(("", "\n"))
                fragments.extend(line)
            logo = fragments_to_ansi(fragments)
        else:
            # 无色模式直接拼字符，避免混入 SGR 复位序列。
            logo = "\n".join("".join(text for _, text in line) for line in mark)
    # 默认标志自带版本号，不再重复追加。
    if rows is not None and rows > 0:
        used = logo.count("\n") + 1
        pad = max(0, (rows - used) // 2)
        if pad:
            logo = "\n" * pad + logo
    value = logo + "\n"
    return _responsive(value, lambda new_width: str(render_home(
        width=new_width, color=color, phase=phase, palette=palette)), requested_width)


def show_home(*, output, color: bool, palette: Palette = "trina") -> None:
    """字符输出不依赖终端图片能力，也不探测标准输入。"""
    output(render_home(color=color, palette=palette))


def render_step(step: Any, *, width: int | None = None, color: bool = False) -> str:
    status = "拒绝" if step.denied else ("完成" if step.ok else "Error")
    phase = PHASES.get(step.phase, step.phase)
    seconds = float(getattr(step, "duration", 0) or 0) + float(getattr(step, "llm_seconds", 0) or 0)
    return render_message(f"{phase} · {public_tool_name(step.action)} · {seconds:.1f}s\n    {step.summary or getattr(step, 'error', '') or '无摘要'}",
                          label=f"{step.index:02d} {status}", width=width, color=color)


def render_approval(request: dict[str, Any], timeout: float | None, *, width: int | None = None, color: bool = False) -> str:
    import json
    from .audit import redact
    footer = (f"输入 y 允许 / n 拒绝 · {timeout:g} 秒未答复按拒绝处理。"
              if timeout is not None else "输入 y 允许 / n 拒绝；直接回车按拒绝处理。")
    return render_panel("待审批", rows=[("动作", public_tool_name(request.get("tool", ""))), ("等级", request.get("level", "")),
                        ("检查项", request.get("test_id") or "未指定"),
                        ("参数", json.dumps(redact(request.get("params") or {}), ensure_ascii=False))],
                        sections=[("理由", str(request.get("thought") or "未提供"))],
                        footer=footer,
                        width=width, color=color, accent="yellow")
