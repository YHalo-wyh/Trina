"""持久化代码内核工具：``eval``。

每个语言一条长期会话：Python 走 IPython（缺失时退回标准 exec），JavaScript 走 Bun。
内核代码可调用 ``call_tool(name, params)`` / ``callTool(name, params)`` 回调 Agent 工具。
"""
from __future__ import annotations

import time
from typing import Any

from .registry import ParamSpec, Tool, ToolResult, ToolSpec

_LANGUAGES = ("python", "bun")


class EvalTool(Tool):
    spec = ToolSpec(
        name="eval",
        summary="持久化 Python (IPython) / Bun 内核单元格；内核内可 call_tool/callTool 回调 Agent 工具",
        category="utility",
        action_level="exploit",
        params={
            "language": ParamSpec("str", "内核语言", required=False, default="python", enum=list(_LANGUAGES)),
            "code": ParamSpec("str", "在持久内核中执行的代码"),
            "timeout": ParamSpec("float", "等待结果的最长秒数", required=False, default=60),
            "reset": ParamSpec("bool", "执行前重启内核，清空状态", required=False, default=False),
        },
        produces=["files"],
    )

    def run(self, ctx, language="python", code="", timeout=60, reset=False):
        started = time.monotonic()
        lang = str(language or "python").strip().lower()
        if lang not in _LANGUAGES:
            return ToolResult(ok=False, error=f"不支持的内核语言: {language}", duration=time.monotonic() - started)
        if not isinstance(code, str) or not code.strip():
            return ToolResult(ok=False, error="code 不能为空", duration=time.monotonic() - started)
        if not 0 < float(timeout) <= 600:
            return ToolResult(ok=False, error="timeout 必须在 (0,600] 内", duration=time.monotonic() - started)
        sessions = ctx.extra.get("kernel_sessions")
        if sessions is None:
            from ..kernels import KernelSessions

            sessions = KernelSessions(ctx)
            ctx.extra["kernel_sessions"] = sessions
        session = sessions.get(lang)
        if reset:
            session.close()
        try:
            result = session.execute(code, float(timeout))
        except Exception as exc:  # noqa: BLE001
            return ToolResult(ok=False, error=f"{type(exc).__name__}: {exc}",
                              summary=f"{lang} 内核启动失败", duration=time.monotonic() - started)
        stdout = (result.get("stdout") or "")[-12_000:]
        stderr = (result.get("stderr") or "")[-4_000:]
        ok = bool(result.get("ok"))
        value = result.get("value") or ""
        error = result.get("error") or ""
        return ToolResult(
            ok=ok,
            summary=f"{lang} 内核执行完成" if ok else f"{lang} 内核执行失败",
            error=error,
            data={"language": lang, "stdout": stdout, "stderr": stderr, "value": value, "error": error},
            raw=stdout,
            duration=time.monotonic() - started,
        )


TOOLS: list[Tool] = [EvalTool()]

__all__ = ["TOOLS", "EvalTool"]
