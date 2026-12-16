"""Trina IPython kernel 驱动：stdin/stdout 逐行 JSON 协议。

宿主发 ``{"type":"exec","id":n,"code":"..."}``；驱动回 ``exec_result``。
内核代码可直接调用 ``call_tool("read", {...})``，驱动逐行转发到宿主并等待回执。
"""
from __future__ import annotations

import contextlib
import io
import json
import sys
import traceback

_OUT = sys.stdout
_IN = sys.stdin

try:
    from IPython.core.interactiveshell import InteractiveShell
except Exception:  # pragma: no cover - IPython 缺失时退回标准 exec
    InteractiveShell = None


def _send(payload: dict) -> None:
    _OUT.write(json.dumps(payload, ensure_ascii=False) + "\n")
    _OUT.flush()


def _call_tool(name: str, params: dict | None = None, **kwargs):
    if params is None:
        params = dict(kwargs)
    elif kwargs:
        params = {**params, **kwargs}
    call_id = f"tc-{_call_tool.count}"
    _call_tool.count += 1
    _send({"type": "tool_call", "id": call_id, "name": name, "params": params or {}})
    while True:
        line = _IN.readline()
        if not line:
            raise RuntimeError("宿主连接已关闭")
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue
        if msg.get("type") == "tool_result" and msg.get("id") == call_id:
            if msg.get("ok"):
                return msg.get("result")
            raise RuntimeError(msg.get("error") or "工具调用失败")


_call_tool.count = 0


def main() -> None:
    namespace = {"__name__": "__trina_kernel__", "call_tool": _call_tool}
    shell = None
    if InteractiveShell is not None:
        shell = InteractiveShell.instance()
        shell.colors = "NoColor"
        shell.user_ns.update(namespace)
    while True:
        line = _IN.readline()
        if not line:
            break
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue
        if msg.get("type") != "exec":
            continue
        code = msg.get("code") or ""
        out, err = io.StringIO(), io.StringIO()
        ok, error, value = True, "", ""
        try:
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                if shell is not None:
                    result = shell.run_cell(code, store_history=False)
                    if getattr(result, "error_before_exec", None):
                        ok = False
                        exc = result.error_before_exec
                        error = "".join(traceback.format_exception_only(type(exc), exc)).strip()
                    elif getattr(result, "error_in_exec", None):
                        ok = False
                        exc = result.error_in_exec
                        error = "".join(traceback.format_exception_only(type(exc), exc)).strip()
                    elif getattr(result, "result", None) is not None:
                        value = repr(result.result)
                else:
                    exec(compile(code, "<trina-kernel>", "exec"), namespace, namespace)  # noqa: S102
        except Exception as exc:  # noqa: BLE001
            ok = False
            error = "".join(traceback.format_exception_only(type(exc), exc)).strip()
        _send({
            "type": "exec_result", "id": msg.get("id"), "ok": ok,
            "stdout": out.getvalue(), "stderr": err.getvalue(),
            "error": error, "value": value,
        })


if __name__ == "__main__":
    main()
