"""统一事件的终端投影；实时订阅与历史重放使用同一套渲染。"""
from __future__ import annotations

import json
import shlex
import threading
from collections import Counter, OrderedDict
from dataclasses import dataclass
from typing import Any, Callable

from .events import RuntimeEvent
from .terminal import render_answer, render_message, render_process, render_tool_call, render_user_block, tool_card_input
from .tool_names import public_tool_name


_OUTPUT_HEAD_CHARS = 1200
_OUTPUT_TAIL_CHARS = 4800
_OUTPUT_HEAD_LINES = 60
_OUTPUT_TAIL_LINES = 239
_PREVIEW_LINES = 12
_PROGRESS_INTERVAL = 4
_READ_TOOLS = {"read", "workspace_read_many"}


@dataclass
class _OutputPreview:
    """控制台只缓存可显示的首尾，原始增量由事件库保存。"""

    head: str = ""
    tail: str = ""
    length: int = 0
    retained: str | None = ""

    def append(self, text: str) -> None:
        self.length += len(text)
        if self.retained is not None:
            self.retained = self.retained + text if self.length <= 65_536 else None
        self.head += text[:_OUTPUT_HEAD_CHARS - len(self.head)]
        self.tail = (self.tail + text[-_OUTPUT_TAIL_CHARS:])[-_OUTPUT_TAIL_CHARS:]

    def display(self) -> tuple[str, bool]:
        overlap = len(self.head) + len(self.tail) - self.length
        if overlap >= 0:
            text = self.head + self.tail[overlap:]
            lines = text.splitlines()
            if len(lines) <= _OUTPUT_HEAD_LINES + _OUTPUT_TAIL_LINES + 1:
                return text, False
            head, tail = lines[:_OUTPUT_HEAD_LINES], lines[-_OUTPUT_TAIL_LINES:]
        else:
            head = self.head.splitlines()[:_OUTPUT_HEAD_LINES]
            tail = self.tail.splitlines()[-_OUTPUT_TAIL_LINES:]
        return "\n".join([*head, "… 中间输出已折叠 …", *tail]), True


class EventTranscript:
    """call_id 定位工具窗口，消息增量保留在主内容区，不解析日志猜测状态。"""

    def __init__(self, output: Callable[[str], None], *, editor: Any = None, color: bool = False, palette="trina",
                 record_loader: Callable[[str, str, str], tuple[str, str]] | None = None):
        self.output, self.editor, self.color = output, editor, color
        self.palette = palette
        self.record_loader = record_loader
        self.calls: OrderedDict[str, dict[str, Any]] = OrderedDict()
        self.cursor: dict[str, int] = {}
        self._model_errors: OrderedDict[tuple[str, str], None] = OrderedDict()
        self._thinking: dict[str, str] = {}
        self._model_text: Any = None
        self._model_final_text = ""
        self._assistant_id: tuple[str, str] | None = None
        self._assistant_text = ""
        self._chat_source: tuple[str, str] | None = None
        self._round_has_text = False
        self._recent_tools: list[tuple[str, str]] = []
        self._lock = threading.RLock()

    def consume(self, event: RuntimeEvent) -> None:
        with self._lock:
            self._consume(event)

    def _consume(self, event: RuntimeEvent) -> None:
        if event.seq <= self.cursor.get(event.stream_id, 0):
            return
        payload = event.payload
        request_id = str(payload.get("request_id", ""))
        source = (event.stream_id, event.worker_id)
        if event.kind == "model.started":
            from .brain.chat import _VisibleStream
            if source == self._chat_source:
                self._round_has_text = False
            self._model_text = _VisibleStream(self._visible_text) if payload.get("visible_text") else None
            self._model_final_text = ""
            self._assistant_id = None
            self._assistant_text = ""
        elif event.kind == "model.thinking_delta":
            # 隐式推理只驱动 ConsoleState 的阶段提示，不进入正式转录。
            self._thinking[request_id] = "active"
        elif event.kind == "model.text_delta":
            self._finish_thinking(request_id)
            if self._model_text is not None:
                from .llm import LLMStreamEvent
                self._model_text.on_event(LLMStreamEvent("text_delta", delta=str(payload.get("delta", ""))))
        elif event.kind == "model.finished" and (payload.get("ok") is not False
                                                 or payload.get("finish_reason") == "retry_cancelled"):
            self._finish_thinking(request_id)
            if self._model_text is not None and self._model_text.opened:
                self._model_final_text = self._model_text.displayed.rstrip()
                self._model_text.finish(self._model_final_text)
            self._model_text = None
        elif event.kind == "model.error" or (event.kind == "model.finished" and payload.get("ok") is False):
            self._finish_thinking(request_id)
            partial = self._assistant_text or (self._model_text.displayed if self._model_text is not None else "")
            self._model_text = None
            self._assistant_id = None
            self._assistant_text = ""
            identity = (event.stream_id, str(payload.get("request_id", event.seq)))
            if identity not in self._model_errors:
                from .brain.failure import LLM_FAILURE_CN, classify_llm_response
                from .llm import LLMResponse
                from .llm.openai_backend import is_tls_eof

                error = str(payload.get("error") or "供应商未返回错误详情")
                if is_tls_eof(error):
                    if self.editor is not None:
                        self.editor.update_stream(partial, final=True)
                    message = "模型连接提前关闭（TLS）。可在 /model 中检测当前供应商的连接。"
                    if partial:
                        message = "回复中断，已显示的正文不完整。 " + message
                else:
                    if self.editor is not None:
                        self.editor.update_stream("", final=True)
                    kind = classify_llm_response(LLMResponse(ok=False, error=error))
                    message = f"{LLM_FAILURE_CN[kind]} · {error}"
                self.output(render_message(message, label="错误", color=self.color, palette=self.palette))
                self._model_errors[identity] = None
                while len(self._model_errors) > 256:
                    self._model_errors.popitem(last=False)
        elif event.kind == "model.retry":
            attempt = payload.get("attempt")
            label = f"重试 {attempt}/{limit}" if (limit := payload.get("max_attempts")) else f"第 {attempt} 次重试"
            self.output(render_process(f"{label} · {payload.get('delay')}s 后发送请求",
                                       label="模型", color=self.color, palette=self.palette))
        elif event.kind == "chat.turn_finished":
            reason = payload.get("reason")
            if reason == "model_summary":
                self.output(render_process("模型已提交阶段性总结", label="收尾", color=self.color, palette=self.palette))
            elif reason == "step_limit" and isinstance(limit := payload.get("limit"), int) and limit > 0:
                unit = "动作次数" if payload.get("counter") == "actions" else "决策轮数"
                self.output(render_process(f"已达到本轮{unit}上限（{limit}）",
                                           label="收尾", color=self.color, palette=self.palette))
        elif event.kind == "user.message":
            if not event.worker_id:
                self._chat_source = source
                self._round_has_text = False
                self._recent_tools.clear()
            self.output(render_user_block(str(payload.get("text", "")), color=self.color, palette=self.palette))
        elif event.kind == "assistant.delta" and self.editor is not None:
            identity = (event.stream_id, str(payload.get("message_id", "")))
            if self._assistant_id != identity:
                self._assistant_id = identity
                self._assistant_text = ""
            self._assistant_text += str(payload.get("delta", ""))
            self.editor.update_stream(self._assistant_text)
        elif event.kind == "assistant.message":
            text, final = str(payload.get("text", "")), bool(payload.get("final"))
            if final and text.strip() and source == self._chat_source:
                self._round_has_text = True
                self._recent_tools.clear()
            self._assistant_id = None if final else (event.stream_id, str(payload.get("message_id", "")))
            self._assistant_text = "" if final else text
            if final and text.rstrip() == self._model_final_text and self._model_final_text:
                self._model_final_text = ""
            elif self.editor is not None:
                self.editor.update_stream(text, final=final)
            elif final and text:
                self.output(render_answer(text, color=self.color, palette=self.palette))
        elif event.kind.startswith(("tool.", "job.")) and event.call_id:
            kind = event.kind.replace("job.", "tool.", 1) if event.kind.startswith("job.") else event.kind
            row = self.calls.get(event.call_id)
            if row is None:
                row = dict(tool=payload.get("tool", "工具"), params={}, status="requested",
                           output=_OutputPreview(), stderr=_OutputPreview())
                self.calls[event.call_id] = row
            if kind in {"tool.requested", "tool.validated", "tool.started"}:
                row.update(tool=payload.get("tool", row["tool"]), params=payload.get("params", row["params"]))
                row["status"] = "running" if kind == "tool.started" else "requested"
            elif kind == "tool.approval_requested":
                row["status"] = "awaiting_approval"
            elif kind == "tool.output":
                field = "stderr" if payload.get("stream") == "stderr" else "output"
                row[field].append(str(payload.get("delta", "")))
            elif kind == "tool.finished":
                data = payload.get("data") or {}
                stdout, stderr = data.get("stdout"), data.get("stderr")
                output = str(stdout) if stdout is not None else ""
                tool = payload.get("tool", row["tool"])
                if public_tool_name(tool) in _READ_TOOLS and isinstance(data.get("text"), str):
                    output = data["text"]
                elif stdout is None:
                    output = str(payload.get("raw") or "") or (json.dumps(data, ensure_ascii=False, indent=2) if data else "")
                if output or not row["output"].length:
                    row["output"] = _OutputPreview()
                    row["output"].append(output or str(payload.get("summary") or ""))
                if stderr:
                    row["stderr"] = _OutputPreview()
                    row["stderr"].append(str(stderr))
                meta = (payload.get("metadata") or {}).get("command_output") or {}
                if tool in {"terminal_exec", "shell"} and isinstance(meta, dict) and meta.get("sha256"):
                    row["record_key"] = (event.run_id, str(data.get("evidence_id", "")), str(meta["sha256"]))
                row["truncated"] = bool(payload.get("truncated"))
                row.update(status=payload.get("status", "failed"), error=payload.get("error", ""),
                           duration=float(payload.get("duration") or 0), command=payload.get("command", "") or "",
                           tool=payload.get("tool", row["tool"]),
                           exit_code=data.get("exit_code"), artifact_ref=payload.get("artifact_ref"))
            if self.editor is not None or kind == "tool.finished":
                self._show_tool(event.call_id, row)
            if event.kind == "tool.finished" and source == self._chat_source and not self._round_has_text:
                self._tool_progress(row)
            while len(self.calls) > 128:
                self.calls.popitem(last=False)
        self.cursor[event.stream_id] = event.seq

    def _tool_progress(self, row: dict[str, Any]) -> None:
        """长时间只有工具时，按真实终态汇总。与模型正文分开，不写回对话。"""
        self._recent_tools.append((public_tool_name(row["tool"]), row["status"]))
        if len(self._recent_tools) < _PROGRESS_INTERVAL:
            return
        counts = Counter(tool for tool, _ in self._recent_tools)
        labels = {"completed": "成功", "denied": "被拒绝", "timed_out": "超时", "failed": "失败",
                  "invalid": "参数错误", "unavailable": "不可用", "interrupted": "中断", "cancelled": "取消"}
        results = Counter(labels.get(status, "未完成") for _, status in self._recent_tools)
        details = [f"{name} × {count}" for name, count in counts.items()]
        details.append("，".join(f"{count} 次{status}" for status, count in results.items()))
        self.output(render_process(" · ".join(details), label="工具进度", color=self.color, palette=self.palette))
        self._recent_tools.clear()

    def _show_tool(self, call_id: str, row: dict[str, Any]) -> None:
        output, clipped_output = row["output"].display()
        stderr, clipped_stderr = row["stderr"].display()
        snapshot = {**row, "output": output, "stderr": stderr}
        artifact = snapshot.pop("artifact_ref", None)
        key = snapshot.pop("record_key", None)
        truncated = snapshot.pop("truncated", False)
        if clipped_output or clipped_stderr or truncated:
            snapshot["record"] = f"记录  {artifact}" if artifact else "查看运行事件的 JSON 记录"
        if self.editor is None:
            self.output(render_tool_call(**snapshot, color=self.color, palette=self.palette))
            return
        from .terminal import ResponsiveText, render_tool_call_fragments, _clean_tool_text, _wrap_tool_line

        # 历史缓冲按卡片实际保留的可显示内容计量。
        visible_input = tool_card_input(row["tool"], row["params"], row.get("command", ""))
        name = public_tool_name(row["tool"])
        raw = (f"{name} · {row['status']}\n{visible_input}\n{output}\n{stderr}\n"
               f"{row.get('error', '')}\n{snapshot.get('record', '')}")
        retained = row["output"].retained, row["stderr"].retained
        loader = self.record_loader

        def log_text() -> tuple[str, str]:
            """仅在用户打开阅读页时读磁盘，失败时明确标出回退范围。"""
            from .text import clean_text
            note = ""
            stdout, errors = retained
            partial = truncated or stdout is None or errors is None
            if partial and key and loader:
                try:
                    stdout, errors = loader(*key)
                    partial = False
                except (OSError, ValueError, RecursionError) as exc:
                    note = str(exc) if isinstance(exc, ValueError) else "无法读取本地记录"
            if partial:
                note = " · ".join(filter(None, ("仅显示保留部分", note, artifact)))
            body = "\n".join(filter(None, (note, str(visible_input) if visible_input else "",
                                         stdout if stdout is not None else output,
                                         errors if errors is not None else stderr, snapshot.get("error"))))
            return clean_text(name + (" · 部分输出" if partial else " · 工具输出")), clean_text(body)

        def summary(width: int) -> str | None:
            from .console_state import _fit_cells
            from .ui_theme import ascii_mode
            if card.activity == "detailed" or not card.compactable or card.expanded:
                return None
            card.foldable = True
            if card.activity == "hidden":
                return ""
            if isinstance(visible_input, dict):
                subject = next((visible_input[k] for k in ("path", "paths", "pattern", "query", "action")
                                if visible_input.get(k)), "")
            else:
                subject = shlex.join(visible_input) if isinstance(visible_input, (list, tuple)) else visible_input
            if not subject:
                subject = output.split("\n", 1)[0]
            elif output and "\n" not in output.rstrip("\n") and len(output) <= 100:
                subject = f"{subject}  {output.rstrip()}"
            simple = ascii_mode(self.palette)
            icon = ("+" if simple else "✓") if snapshot["status"] == "completed" else ("..." if simple else "⋯")
            duration = f"  {snapshot['duration']:.1f}s" if snapshot.get("duration") else ""
            hint = "  已复制保留输出" if card.copied else "  F3 展开"
            return _fit_cells(f"{icon} {name}{duration}{hint}  {subject}", width)

        def display(width: int) -> dict[str, Any]:
            from .ui_theme import ascii_mode
            shown = dict(snapshot)
            simple = ascii_mode(self.palette)
            separator, dots = (" | ", "...") if simple else (" · ", "…")
            card.foldable = card.compactable and card.activity != "detailed"
            for field, clipped in (("output", clipped_output), ("stderr", clipped_stderr)):
                lines = [line for source in _clean_tool_text(shown[field]).splitlines()
                         for line in _wrap_tool_line(source, max(16, width - 4))]
                if len(lines) <= _PREVIEW_LINES:
                    continue
                card.foldable = True
                if not card.expanded:
                    # 读文件多留开头，命令和错误多留结尾。按实际视口宽度计算遗漏行。
                    head = 8 if field == "output" and name in _READ_TOOLS else 4
                    gap = "中间输出已折叠" if clipped else f"省略 {len(lines) - _PREVIEW_LINES} 行"
                    shown[field] = "\n".join([*lines[:head], f"{dots} {gap} {dots}", *lines[head - _PREVIEW_LINES:]])
            hints = []
            if card.foldable:
                expand = "F3 展开保留内容" if snapshot.get("record") else "F3 展开"
                hints.append("F3 收起" if card.expanded else expand)
            if card.copied or card.foldable:
                hints.append("已复制保留输出" if card.copied else "F4 复制")
            if snapshot.get("record"):
                hints.append("F5 查看记录")
            shown["record"] = "\n".join(filter(None, (snapshot.get("record", ""), separator.join(hints))))
            return shown

        def render(width: int) -> str:
            line = summary(width)
            return line if line is not None else str(render_tool_call(
                **display(width), color=self.color, width=width, palette=self.palette))

        def fragments(width: int):
            line = summary(width)
            if line is not None:
                return [("class:dim" if self.color else "", line)] if line else []
            return render_tool_call_fragments(**display(width), color=self.color, width=width, palette=self.palette)

        card = ResponsiveText(raw, render, fragments)
        card.log_text = log_text
        card.activity = "detailed"
        card.compactable = snapshot["status"] in {"running", "requested", "completed"}
        card.expanded = False
        card.copied = False
        self.editor.update_tool(call_id, card)

    def _visible_text(self, text: str, final: bool) -> None:
        if self.editor is not None:
            self.editor.update_stream(text, final=final)
        elif final and text:
            self.output(render_answer(text, color=self.color, palette=self.palette))

    def _finish_thinking(self, request_id: str) -> None:
        self._thinking.pop(request_id, None)
