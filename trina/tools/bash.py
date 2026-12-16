"""前台 bash 工具：``bash -lc`` 执行命令；POSIX 优先分配 PTY。

与 ``terminal_exec`` 的 argv 形式互补：这里直接收一条 shell 命令。
所有调用仍经 ``ctx.guard.check_argv`` / ``run_external`` 与审计链。
"""
from __future__ import annotations

import hashlib
import os
import re
import time
from pathlib import Path
from typing import Any

from ..scope import ScopeViolation
from .external import run_external, which
from .registry import ParamSpec, Tool, ToolResult, ToolSpec

_ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")


class BashTool(Tool):
    spec = ToolSpec(
        name="bash",
        summary="在项目或本次运行目录执行 bash 命令（bash -lc），返回退出码与输出；POSIX 下优先使用 PTY",
        category="utility",
        action_level="exploit",
        params={
            "command": ParamSpec("str", "shell 命令字符串，经 bash -lc 执行"),
            "timeout": ParamSpec("float", "最长秒数", required=False, default=120),
            "cwd": ParamSpec("str", "执行目录", required=False, default="project", enum=["project", "run"]),
            "pty": ParamSpec("bool", "在支持 PTY 的环境中分配终端（默认开启）", required=False, default=True),
            "target": ParamSpec("str", "可选目标，用于审计与限速", required=False, default=""),
        },
        produces=["files"],
    )

    def run(self, ctx, command, timeout=120, cwd="project", pty=True, target=""):
        if not isinstance(command, str) or not command.strip():
            return ToolResult(ok=False, error="command 必须是非空字符串")
        if not 0 < float(timeout) <= 600:
            return ToolResult(ok=False, error="timeout 必须在 (0,600] 内")
        directory = Path.cwd() if cwd == "project" else ctx.workspace
        if not directory.is_dir():
            return ToolResult(ok=False, error="执行目录不存在或不是目录")
        bash = which("bash")
        if bash is None:
            return ToolResult(ok=False, error="未安装外部程序 bash")
        argv = [bash, "-lc", command]
        started = time.monotonic()
        if bool(pty) and os.name == "posix":
            out, code, timed_out = _run_posix_pty(argv, ctx=ctx, tool=self.spec.name,
                                                 target=target, timeout=float(timeout),
                                                 cwd=str(directory))
            elapsed = time.monotonic() - started
            text = _ANSI.sub("", out).replace("\r\n", "\n").replace("\r", "\n")
            ok = (not timed_out) and code == 0
            error = "" if ok else (f"超时 {float(timeout):.0f}s" if timed_out else f"退出码 {code}")
            result = ToolResult(
                ok=ok,
                category="timed_out" if timed_out else "",
                summary=(f"bash 完成，退出码 {code}" if ok else (error or "bash 执行失败")),
                error=error,
                command=" ".join(argv),
                data={"exit_code": code, "stdout": text[-12_000:], "stderr": "",
                      "cwd": str(directory), "pty": True, "engine": "bash-pty"},
                raw=text,
                duration=elapsed,
            )
            _record_audit(ctx, result, argv, target)
            return result
        call = run_external(
            argv, ctx, tool=self.spec.name, target=target,
            required_level=ctx.effective_level, timeout=float(timeout), cwd=str(directory),
        )
        error = call.error or (f"退出码 {call.code}" if call.code not in (0, None) else "")
        hints = ["不要原样重试或扩大搜索范围"] if call.timed_out else []
        data: dict[str, Any] = {
            "exit_code": call.code,
            "stdout": (call.stdout or "")[-12_000:],
            "stderr": (call.stderr or "")[-4_000:],
            "cwd": str(directory),
            "pty": False,
            "engine": "bash",
        }
        digest = hashlib.sha256((call.stdout or "").encode("utf-8", "replace")).hexdigest()
        return ToolResult(
            ok=call.ok,
            category="timed_out" if call.timed_out else "",
            summary=f"bash 完成，退出码 {call.code}" if call.ok else (error or "bash 执行失败"),
            error=error,
            command=call.command,
            data=data,
            raw=call.stdout or "",
            duration=call.duration,
            evidence=[{"kind": "command", "command": call.command, "exit_code": call.code,
                       "stdout_sha256": digest, "successful": call.ok}],
            next_hints=hints,
        )


def _record_audit(ctx: Any, result: ToolResult, argv: list[str], target: str) -> None:
    try:
        ctx.audit.append(
            "external.run", tool="bash", decision="allow", command=result.command,
            code=result.data.get("exit_code"), target=target,
            duration=round(result.duration, 2),
            stdout_digest=hashlib.sha256((result.raw or "").encode("utf-8", "replace")).hexdigest(),
            stdout_bytes=len(result.raw or ""),
            pty=True,
        )
    except Exception:  # noqa: BLE001 - 审计失败不覆盖执行结果
        pass


def _run_posix_pty(argv: list[str], *, ctx: Any, tool: str, target: str, timeout: float,
                   cwd: str) -> tuple[str, int, bool]:
    """在 POSIX PTY 中执行 argv，返回 ``(合并输出, 退出码, 是否超时)``。"""
    import pty
    import select
    import signal
    import subprocess

    decision = ctx.guard.check_argv(argv, tool=tool, target=target,
                                    required_level=ctx.effective_level)
    if decision.denied:
        raise ScopeViolation(decision)
    host = target
    ctx.throttle(host)
    master, slave = pty.openpty()
    proc = subprocess.Popen(
        argv, cwd=cwd, stdin=slave, stdout=slave, stderr=slave,
        close_fds=True, start_new_session=True,
    )
    os.close(slave)
    chunks: list[bytes] = []
    timed_out = False
    deadline = time.monotonic() + timeout
    try:
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                timed_out = True
                break
            ready, _, _ = select.select([master], [], [], min(0.1, remaining))
            if ready:
                try:
                    data = os.read(master, 65536)
                except OSError:
                    break
                if not data:
                    break
                chunks.append(data)
            elif proc.poll() is not None:
                # 子进程退出后再把 PTY 里残留的输出读干净。
                while True:
                    ready2, _, _ = select.select([master], [], [], 0)
                    if not ready2:
                        break
                    try:
                        data = os.read(master, 65536)
                    except OSError:
                        break
                    if not data:
                        break
                    chunks.append(data)
                break
        if timed_out or proc.poll() is None:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except Exception:  # noqa: BLE001
                try:
                    proc.kill()
                except Exception:  # noqa: BLE001
                    pass
        try:
            code = proc.wait(timeout=3)
        except Exception:  # noqa: BLE001
            code = -1
    finally:
        try:
            os.close(master)
        except OSError:
            pass
    from ..process_output import ProcessOutputDecoder

    raw = b"".join(chunks)
    text = ProcessOutputDecoder().decode(raw, final=True)
    return text, code, timed_out


TOOLS: list[Tool] = [BashTool()]

__all__ = ["TOOLS", "BashTool"]
