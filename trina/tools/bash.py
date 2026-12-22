"""前台 bash 工具：``bash -lc`` 执行命令；POSIX 优先分配受控 PTY。

与 ``terminal_exec`` 的 argv 形式互补：这里直接收一条 shell 命令。
所有调用（含 POSIX PTY 与编程沙箱）统一经 ``run_external``、护栏与审计链。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import uuid
from pathlib import Path
from typing import Any

from .external import run_external, which
from .registry import ParamSpec, Tool, ToolResult, ToolSpec
from .workspace import _path

_ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")


class BashTool(Tool):
    spec = ToolSpec(
        name="bash",
        summary="在项目或本次运行目录执行 bash 命令（bash -lc），支持管道、重定向与命令组合；POSIX 下优先使用 PTY",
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
        sandbox = getattr(ctx.config, "sandbox_session", None)
        try:
            directory = _path(ctx, ".", cwd, for_write=True) if sandbox else (Path.cwd() if cwd == "project" else ctx.workspace)
        except ValueError as exc:
            return ToolResult(ok=False, error=str(exc))
        if not directory.is_dir():
            return ToolResult(ok=False, error="执行目录不存在或不是目录")
        if sandbox is not None:
            argv = ["/bin/sh", "-c", command]
            use_pty = False
        else:
            bash = which("bash")
            if bash is None:
                return ToolResult(ok=False, error="未安装外部程序 bash")
            argv = [bash, "-lc", command]
            use_pty = bool(pty) and os.name == "posix"
        call = run_external(
            argv, ctx, tool=self.spec.name, target=target,
            required_level=ctx.effective_level, timeout=float(timeout),
            cwd=str(directory), use_pty=use_pty,
        )
        raw_stdout = call.stdout or ""
        raw_stderr = call.stderr or ""
        if use_pty:
            raw_stdout = _ANSI.sub("", raw_stdout).replace("\r\n", "\n").replace("\r", "\n")
        error = call.error or (f"退出码 {call.code}" if call.code not in (0, None) else "")
        hints = ["不要原样重试或扩大搜索范围"] if call.timed_out else []
        from ..command_output import command_excerpt
        stdout_excerpt = command_excerpt(raw_stdout, 12_000)
        stderr_excerpt = command_excerpt(raw_stderr, 4_000)
        evidence_id = "cmd-" + uuid.uuid4().hex
        actual_cwd = str(directory)
        if sandbox is not None:
            relative = directory.relative_to(sandbox.project).as_posix()
            actual_cwd = "/tmp/project" + ("/" + relative if relative != "." else "")
        transcript = json.dumps({
            "argv": argv, "cwd": actual_cwd, "exit_code": call.code,
            "stdout": raw_stdout, "stderr": raw_stderr,
        }, ensure_ascii=False)
        artifact = ctx.save_artifact(evidence_id + ".json", transcript)
        digest = hashlib.sha256(transcript.encode("utf-8")).hexdigest()
        data: dict[str, Any] = {
            "exit_code": call.code,
            "stdout": stdout_excerpt,
            "stderr": stderr_excerpt,
            "cwd": actual_cwd,
            "pty": use_pty,
            "engine": "bash-pty" if use_pty else "bash",
            "evidence_id": evidence_id,
        }
        if sandbox is not None:
            data.update(sandbox=sandbox.engine, network="none", ephemeral=True)
        return ToolResult(
            ok=call.ok,
            category="timed_out" if call.timed_out else "",
            summary=f"bash 完成，退出码 {call.code}" if call.ok else (error or "bash 执行失败"),
            error=error,
            command=call.command,
            data=data,
            raw=raw_stdout,
            artifact_ref=str(artifact),
            truncated=len(raw_stdout) > len(stdout_excerpt) or len(raw_stderr) > len(stderr_excerpt),
            duration=call.duration,
            evidence=[{"id": evidence_id, "kind": "command", "path": str(artifact), "sha256": digest,
                       "command": call.command, "exit_code": call.code, "successful": call.ok}],
            metadata={"command_output": {
                "stdout_chars": len(raw_stdout), "stderr_chars": len(raw_stderr), "sha256": digest,
            }},
            next_hints=hints,
        )


TOOLS: list[Tool] = [BashTool()]

__all__ = ["TOOLS", "BashTool"]
