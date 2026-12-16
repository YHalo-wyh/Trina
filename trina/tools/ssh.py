"""SSH / SSHFS 工具：远程命令、SFTP 传输与 sshfs 挂载。

所有远程主机都必须经过 ScopeGuard 检查（ToolRegistry 会先对 ``host`` 做目标校验），
SSHFS 走 ``run_external``，不直接拼接 shell 字符串。
"""
from __future__ import annotations

import shutil
import time
from pathlib import Path
from typing import Any

from ..scope import ScopeViolation
from .external import run_external, which
from .registry import ParamSpec, Tool, ToolResult, ToolSpec

_ACTIONS = ("exec", "upload", "download", "mount", "unmount")


def _local_path(ctx: Any, value: str) -> Path:
    """把本地路径限制在任务工作区或项目目录内。"""
    if not value:
        raise ValueError("local_path 不能为空")
    raw = Path(value)
    candidates = [raw] if raw.is_absolute() else [ctx.workspace / raw, Path.cwd() / raw]
    for candidate in candidates:
        resolved = candidate.resolve()
        for root in (ctx.workspace.resolve(), Path.cwd().resolve()):
            if resolved == root or root in resolved.parents:
                return resolved
    raise ValueError(f"本地路径不在工作区内: {value}")


class SshTool(Tool):
    spec = ToolSpec(
        name="ssh",
        summary="SSH 远程命令与 SFTP 传输；action=mount/unmount 时通过 sshfs 挂载远程目录",
        category="utility",
        action_level="exploit",
        params={
            "action": ParamSpec("str", "操作类型", required=False, default="exec", enum=list(_ACTIONS)),
            "host": ParamSpec("str", "远程主机"),
            "port": ParamSpec("int", "SSH 端口", required=False, default=22),
            "username": ParamSpec("str", "远程用户名"),
            "password": ParamSpec("str", "密码（可选）", required=False, default=""),
            "key_path": ParamSpec("str", "私钥文件路径（可选）", required=False, default=""),
            "command": ParamSpec("str", "action=exec 时执行的远程命令", required=False, default=""),
            "local_path": ParamSpec("str", "上传/下载的本地路径（工作区内）", required=False, default=""),
            "remote_path": ParamSpec("str", "上传/下载/挂载的远端路径", required=False, default=""),
            "mount_point": ParamSpec("str", "sshfs 本地挂载点", required=False, default=""),
            "timeout": ParamSpec("float", "超时秒数", required=False, default=60),
        },
        produces=["files"],
    )

    def run(self, ctx, action="exec", host="", port=22, username="", password="", key_path="",
            command="", local_path="", remote_path="", mount_point="", timeout=60):
        started = time.monotonic()
        action = str(action or "exec").strip().lower()
        if action not in _ACTIONS:
            return ToolResult(ok=False, error=f"不支持的操作: {action}", duration=time.monotonic() - started)
        if not str(host or "").strip() or not str(username or "").strip():
            return ToolResult(ok=False, error="host 与 username 不能为空", duration=time.monotonic() - started)
        if not 0 < float(timeout) <= 600:
            return ToolResult(ok=False, error="timeout 必须在 (0,600] 内", duration=time.monotonic() - started)
        target = f"{host}:{int(port)}"
        try:
            decision = ctx.guard.check_target(target, action="ssh")
        except Exception:  # noqa: BLE001
            decision = None
        if decision is not None and decision.denied:
            return ToolResult(ok=False, denied=True, error=decision.reason, summary=decision.reason,
                              duration=time.monotonic() - started)
        if action == "exec":
            return self._exec(ctx, host, int(port), username, password, key_path, command, float(timeout), target, started)
        if action in ("upload", "download"):
            return self._transfer(ctx, action, host, int(port), username, password, key_path,
                                  local_path, remote_path, float(timeout), target, started)
        if action == "mount":
            return self._mount(ctx, host, int(port), username, password, key_path, remote_path, mount_point,
                               float(timeout), target, started)
        return self._unmount(ctx, mount_point, float(timeout), target, started)

    def _connect(self, host: str, port: int, username: str, password: str, key_path: str, timeout: float):
        import paramiko

        client = paramiko.SSHClient()
        client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        kwargs: dict[str, Any] = {
            "hostname": host, "port": port, "username": username,
            "timeout": timeout, "banner_timeout": timeout, "auth_timeout": timeout,
            "allow_agent": False, "look_for_keys": False,
        }
        if key_path:
            kwargs["key_filename"] = str(Path(key_path).expanduser())
        if password:
            kwargs["password"] = password
        client.connect(**kwargs)
        return client

    def _exec(self, ctx, host, port, username, password, key_path, command, timeout, target, started):
        if not str(command or "").strip():
            return ToolResult(ok=False, error="action=exec 需要 command", duration=time.monotonic() - started)
        try:
            client = self._connect(host, port, username, password, key_path, timeout)
        except Exception as exc:  # noqa: BLE001
            return ToolResult(ok=False, error=f"SSH 连接失败: {exc}", summary=f"SSH {host}:{port} 连接失败",
                              duration=time.monotonic() - started)
        try:
            stdin, stdout, stderr = client.exec_command(command, timeout=timeout)
            out = stdout.read().decode("utf-8", "replace")
            err = stderr.read().decode("utf-8", "replace")
            code = stdout.channel.recv_exit_status()
        except Exception as exc:  # noqa: BLE001
            return ToolResult(ok=False, error=f"SSH 命令失败: {exc}", duration=time.monotonic() - started)
        finally:
            try:
                client.close()
            except Exception:  # noqa: BLE001
                pass
        out_tail = out[-12_000:]
        err_tail = err[-4_000:]
        return ToolResult(
            ok=code == 0,
            summary=f"SSH 命令完成，退出码 {code}",
            error="" if code == 0 else f"退出码 {code}",
            command=command,
            data={"exit_code": code, "stdout": out_tail, "stderr": err_tail, "host": host, "port": port},
            raw=out,
            duration=time.monotonic() - started,
        )

    def _transfer(self, ctx, action, host, port, username, password, key_path, local_path, remote_path,
                  timeout, target, started):
        if not str(remote_path or "").strip():
            return ToolResult(ok=False, error=f"action={action} 需要 remote_path", duration=time.monotonic() - started)
        try:
            local = _local_path(ctx, local_path)
        except ValueError as exc:
            return ToolResult(ok=False, error=str(exc), duration=time.monotonic() - started)
        try:
            client = self._connect(host, port, username, password, key_path, timeout)
        except Exception as exc:  # noqa: BLE001
            return ToolResult(ok=False, error=f"SSH 连接失败: {exc}", duration=time.monotonic() - started)
        try:
            sftp = client.open_sftp()
            if action == "upload":
                if not local.is_file():
                    return ToolResult(ok=False, error=f"本地文件不存在: {local}",
                                      duration=time.monotonic() - started)
                sftp.put(str(local), remote_path)
            else:
                local.parent.mkdir(parents=True, exist_ok=True)
                sftp.get(remote_path, str(local))
            sftp.close()
        except Exception as exc:  # noqa: BLE001
            return ToolResult(ok=False, error=f"SFTP 失败: {exc}", duration=time.monotonic() - started)
        finally:
            try:
                client.close()
            except Exception:  # noqa: BLE001
                pass
        return ToolResult(
            ok=True,
            summary=f"SFTP {action} 完成: {local}",
            data={"local_path": str(local), "remote_path": remote_path, "host": host, "action": action},
            duration=time.monotonic() - started,
        )

    def _mount(self, ctx, host, port, username, password, key_path, remote_path, mount_point,
               timeout, target, started):
        sshfs = which("sshfs")
        if sshfs is None:
            return ToolResult(ok=False, error="未安装 sshfs；请先安装 sshfs 后重试",
                              summary="sshfs 未安装", duration=time.monotonic() - started)
        if not str(mount_point or "").strip():
            return ToolResult(ok=False, error="action=mount 需要 mount_point", duration=time.monotonic() - started)
        remote = f"{username}@{host}:{remote_path or '/'}"
        argv = [sshfs, remote, mount_point, "-p", str(port)]
        if key_path:
            argv += ["-o", f"IdentityFile={Path(key_path).expanduser()}"]
        if password:
            argv += ["-o", "password_stdin"]
        try:
            call = run_external(argv, ctx, tool="ssh", target=target, required_level=ctx.effective_level,
                                timeout=timeout, input_data=(password + "\n") if password else None)
        except ScopeViolation as exc:
            return ToolResult(ok=False, denied=True, error=exc.decision.reason,
                              summary=exc.decision.reason, duration=time.monotonic() - started)
        return ToolResult(
            ok=call.ok,
            summary=f"sshfs 挂载{'完成' if call.ok else '失败'}: {mount_point}",
            error=call.error,
            command=call.command,
            data={"mount_point": mount_point, "remote": remote, "stdout": call.stdout, "stderr": call.stderr},
            duration=time.monotonic() - started,
        )

    def _unmount(self, ctx, mount_point, timeout, target, started):
        if not str(mount_point or "").strip():
            return ToolResult(ok=False, error="action=unmount 需要 mount_point", duration=time.monotonic() - started)
        if which("fusermount"):
            argv = ["fusermount", "-u", mount_point]
        elif which("umount"):
            argv = ["umount", mount_point]
        else:
            return ToolResult(ok=False, error="未找到 fusermount/umount，无法卸载",
                              duration=time.monotonic() - started)
        call = run_external(argv, ctx, tool="ssh", target=target, required_level=ctx.effective_level,
                            timeout=timeout)
        return ToolResult(ok=call.ok, summary=f"sshfs 卸载{'完成' if call.ok else '失败'}: {mount_point}",
                          error=call.error, command=call.command, duration=time.monotonic() - started)


TOOLS: list[Tool] = [SshTool()]

__all__ = ["TOOLS", "SshTool"]
