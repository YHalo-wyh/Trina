"""持久化内核会话：Python (IPython) 与 Bun。

每个会话是一个长期存在的子进程，通过 stdin/stdout 的逐行 JSON 协议执行代码。
内核里的 ``call_tool(name, params)`` 会发起回调，由宿主侧用同一个 ToolContext
执行已注册的 Agent 工具并把结果回传，因此内核也能复用 Trina 的工具链。
"""
from __future__ import annotations

import json
import os
import queue
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

_DRIVERS = Path(__file__).resolve().parent / "kernel_drivers"


class KernelSession:
    def __init__(self, language: str, ctx: Any):
        self.language = language
        self.ctx = ctx
        self.proc: subprocess.Popen | None = None
        self._queue: queue.Queue[str | None] = queue.Queue()
        self._stderr: list[str] = []
        self._seq = 0

    def alive(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def close(self) -> None:
        proc = self.proc
        self.proc = None
        if proc is None:
            return
        try:
            if proc.stdin:
                proc.stdin.close()
        except Exception:  # noqa: BLE001
            pass
        try:
            proc.terminate()
            proc.wait(timeout=2)
        except Exception:  # noqa: BLE001
            try:
                proc.kill()
            except Exception:  # noqa: BLE001
                pass
        for stream in (proc.stdout, proc.stderr):
            try:
                if stream is not None:
                    stream.close()
            except Exception:  # noqa: BLE001
                pass

    def start(self) -> None:
        if self.alive():
            return
        if getattr(getattr(self.ctx, "config", None), "sandbox_session", None) is not None:
            raise RuntimeError("编程沙箱模式下禁止启动宿主机持久内核")
        if self.language == "python":
            driver = _DRIVERS / "python_driver.py"
            argv = [sys.executable, "-u", str(driver)]
        else:
            bun = shutil.which("bun")
            if bun is None:
                raise RuntimeError("未安装 bun")
            driver = _DRIVERS / "bun_driver.mjs"
            argv = [bun, str(driver)]
        decision = self.ctx.guard.check_argv(argv, tool="eval", required_level=self.ctx.effective_level)
        if decision.denied:
            raise RuntimeError(decision.reason)
        from .scope import spawn_managed_process
        from .tools.external import _mcp_environment

        env = _mcp_environment({"PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"})
        self._stderr = []
        self._queue = queue.Queue()
        proc = spawn_managed_process(argv, cwd=str(self.ctx.workspace), env=env)
        self.proc = proc
        self.ctx.audit.append("external.kernel.start", tool="eval", language=self.language,
                              decision="allow", command=" ".join(argv))
        threading.Thread(target=self._pump, args=(proc,), daemon=True).start()
        threading.Thread(target=self._pump_err, args=(proc,), daemon=True).start()

    def _pump(self, proc: subprocess.Popen) -> None:
        assert proc.stdout is not None
        try:
            for line in proc.stdout:
                self._queue.put(line.rstrip("\n"))
        except Exception:  # noqa: BLE001
            pass
        finally:
            self._queue.put(None)

    def _pump_err(self, proc: subprocess.Popen) -> None:
        assert proc.stderr is not None
        try:
            for line in proc.stderr:
                self._stderr.append(line)
                del self._stderr[:-200]
        except Exception:  # noqa: BLE001
            pass

    def _write(self, payload: dict[str, Any]) -> None:
        proc = self.proc
        if proc is None or proc.stdin is None:
            raise RuntimeError("内核未启动")
        proc.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
        proc.stdin.flush()

    def _run_tool(self, msg: dict[str, Any]) -> dict[str, Any]:
        name = str(msg.get("name") or "")
        params = msg.get("params") or {}
        tools = getattr(self.ctx, "tools", None)
        if name == "eval":
            return {"ok": False, "error": "内核不能递归调用 eval", "result": None}
        if tools is None:
            return {"ok": False, "error": "当前上下文没有工具注册表，无法回调 Agent 工具", "result": None}
        try:
            result = tools.execute(name, params, self.ctx)
            data = result.to_dict()
            return {"ok": bool(result.ok), "error": result.error, "result": data}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}", "result": None}

    def execute(self, code: str, timeout: float = 60) -> dict[str, Any]:
        self.start()
        self._seq += 1
        rid = self._seq
        self._write({"type": "exec", "id": rid, "code": code})
        deadline = time.monotonic() + float(timeout)
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                self.close()
                return {"ok": False, "stdout": "", "stderr": "".join(self._stderr),
                        "error": f"内核执行超时 {float(timeout):.0f}s", "value": ""}
            try:
                line = self._queue.get(timeout=remaining)
            except queue.Empty:
                continue
            if line is None:
                stderr = "".join(self._stderr)
                self.close()
                return {"ok": False, "stdout": "", "stderr": stderr,
                        "error": "内核进程已退出", "value": ""}
            try:
                msg = json.loads(line)
            except json.JSONDecodeError:
                continue
            kind = msg.get("type")
            if kind == "tool_call":
                payload = self._run_tool(msg)
                try:
                    self._write({"type": "tool_result", "id": msg.get("id"), **payload})
                except Exception as exc:  # noqa: BLE001
                    return {"ok": False, "stdout": "", "stderr": "".join(self._stderr),
                            "error": f"回调回传失败: {exc}", "value": ""}
            elif kind == "exec_result" and msg.get("id") == rid:
                return msg


class KernelSessions:
    """每个 ToolContext 一份的会话表，按语言保存持久内核进程。"""

    def __init__(self, ctx: Any):
        self.ctx = ctx
        self._sessions: dict[str, KernelSession] = {}

    def get(self, language: str) -> KernelSession:
        session = self._sessions.get(language)
        if session is None:
            session = KernelSession(language, self.ctx)
            self._sessions[language] = session
        return session

    def close_all(self) -> None:
        for session in self._sessions.values():
            session.close()
        self._sessions.clear()


__all__ = ["KernelSession", "KernelSessions"]
