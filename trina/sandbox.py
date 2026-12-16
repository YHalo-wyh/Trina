"""编程沙箱。控制台保留在外部，文件工具只操作副本，命令只见只读输入和临时盘。"""
from __future__ import annotations

import os
import shutil
import stat
import tarfile
import tempfile
import uuid
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING

from .audit import AuditLog
from .scope import ScopeGuard, ScopeViolation, ensure_execution_active
from .tools.external import ExternalRun, run_external
from .tools.registry import ToolContext, ToolRegistry

if TYPE_CHECKING:
    from .config import TrinaConfig


IMAGE = "python:3.12-slim"
_SKIP = {".git", ".hg", ".svn", ".ssh", ".aws", ".gnupg", ".kube", ".docker",
         ".env", ".netrc", ".npmrc", ".pypirc", ".venv", "node_modules", "__pycache__",
         ".trina", ".gitmodules", "id_rsa", "id_ed25519", ".credentials", "credentials.json"}
_TOOLS = {"workspace_read", "workspace_read_many", "workspace_find", "workspace_search",
          "workspace_write", "workspace_edit", "workspace_edit_many", "terminal_exec"}


def coding_registry() -> ToolRegistry:
    """仅复用内置文件工具和同步命令，避免挂载其他工具和外部扩展。"""
    from .tools.workspace import TOOLS

    return ToolRegistry(t for t in TOOLS if t.spec.name in _TOOLS)


def _excluded(name: str) -> bool:
    lower = name.casefold().rstrip(" .")
    return (lower in _SKIP or lower.startswith(".env.") or ":" in name
            or lower.endswith((".pem", ".key", ".pfx", ".p12")))


def _linked(info: os.stat_result) -> bool:
    return bool(stat.S_ISLNK(info.st_mode)
                or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def host_program(name: str) -> str:
    """管理程序只从绝对 PATH 项解析，禁止 Windows 把项目目录放在优先位置。"""
    filename = name + ".exe" if os.name == "nt" else name
    folders = [Path(p) for p in os.get_exec_path() if Path(p).is_absolute()]
    if os.name == "nt" and name == "docker":
        folders.append(Path(os.environ["ProgramFiles"]) / "Docker/Docker/resources/bin")
    for folder in folders:
        program = folder / filename
        if program.is_file() and os.access(program, os.X_OK) and not program.resolve().is_relative_to(Path.cwd()):
            return str(program.resolve())
    raise ValueError(f"找不到已安装的 {name}，请检查本机 PATH")


def _environment() -> dict[str, str]:
    allowed = {"PATH", "SYSTEMROOT", "COMSPEC", "WINDIR", "TEMP", "TMP", "USERPROFILE", "HOME", "LANG"}
    return {k: v for k, v in os.environ.items() if k.upper() in allowed}


def git_environment() -> dict[str, str]:
    return dict(_environment(), GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_TERMINAL_PROMPT="0")


def _copy_files(src: Path, dst: Path | tarfile.TarFile, *, tracked: set[str] | None = None,
                omit: tuple[Path, ...] = ()) -> int:
    """复制普通文件，不跟随链接、Windows 目录联接或 Git 元数据。超过上限整体失败。"""
    count = size = 0
    folders = {p for name in tracked for p in Path(name).parents} if tracked is not None else None

    def visit(folder: Path) -> None:
        nonlocal count, size
        for path in folder.iterdir():
            ensure_execution_active()
            if _excluded(path.name) or path in omit:
                continue
            relative = path.relative_to(src)
            if folders is not None and relative not in folders and relative.as_posix() not in tracked:
                continue
            info = path.lstat()
            if _linked(info):
                continue
            if stat.S_ISDIR(info.st_mode):
                visit(path)
                continue
            if not stat.S_ISREG(info.st_mode) or tracked is not None and relative.as_posix() not in tracked:
                continue
            size += info.st_size
            count += 1
            if count > 25000 or size > 256 * 1024**2:
                raise ValueError("沙箱副本超过 25000 个文件或 256 MiB，请缩小项目范围")
            mode = 0o755 if info.st_mode & 0o111 else 0o644
            if isinstance(dst, tarfile.TarFile):
                # 只编码已筛选的普通文件，归档不携带宿主所有者、硬链接或设备节点。
                entry = tarfile.TarInfo(relative.as_posix())
                entry.mode, entry.size, entry.mtime = mode, info.st_size, int(info.st_mtime)
                with path.open("rb") as stream:
                    if not os.path.samestat(os.fstat(stream.fileno()), info):
                        raise ValueError("生成快照时文件已被替换")
                    dst.addfile(entry, stream)
                continue
            output = dst / relative
            output.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, output, follow_symlinks=False)
            if output.is_symlink():
                raise ValueError("复制期间文件变成了链接")
            if os.name != "nt":
                output.chmod(mode)

    visit(src)
    return count


def _wsl_path(path: Path) -> str:
    if len(path.drive) != 2 or not path.drive[0].isalpha():
        raise ValueError("WSL 沙箱只支持本地盘符路径")
    return f"/mnt/{path.drive[0].lower()}/" + path.relative_to(path.anchor).as_posix()


def _launcher(engine: str, source: Path, relative: str, cmd: list[str], seconds: int) -> list[str]:
    """所有用户参数作为独立 argv 传递。副本只读挂载，实际执行使用临时盘。"""
    # 每次调用都由隔离环境内的 timeout 限时，客户端退出也不会无限等待。
    setup = ('set -eu; mkdir /tmp/project; tar --no-same-owner -xf /input/project.tar -C /tmp/project; '
             'cd "/tmp/project/$1"; shift; exec /usr/bin/timeout -k 2 -- "$@"')
    action = ["-c", setup, "sandbox", relative, str(seconds), *cmd]
    if engine == "docker":
        if "," in str(source):
            raise ValueError("需要本地 Docker 和不含逗号的临时目录")
        endpoint = "npipe:////./pipe/docker_engine" if os.name == "nt" else "unix:///var/run/docker.sock"
        return [host_program("docker"), "--host", endpoint, "run", "--rm", "--pull=never", "--network=none", "--read-only",
                "--cap-drop=ALL", "--security-opt=no-new-privileges", "--user=65534:65534",
                "--pids-limit=128", "--cpus=1", "--memory=1024m", "--init", "-i",
                "--tmpfs=/tmp:rw,exec,nosuid,nodev,size=512m", "--env=HOME=/tmp",
                "--mount", f"type=bind,src={source},dst=/input,readonly",
                "--entrypoint=/bin/sh", IMAGE, *action]
    if engine != "bwrap":
        raise ValueError("不支持的沙箱后端")
    host = []
    mount = str(source)
    if os.name == "nt":
        host = [str(Path(os.environ["SystemRoot"]) / "System32/wsl.exe"), "--cd", "/", "--exec"]
        mount = _wsl_path(source)
    return [*host, "/usr/bin/bwrap", "--unshare-all", "--unshare-user", "--disable-userns",
            "--die-with-parent", "--new-session", "--cap-drop", "ALL", "--clearenv",
            "--setenv", "PATH", "/usr/local/bin:/usr/bin:/bin", "--setenv", "HOME", "/tmp",
            "--setenv", "LANG", "C.UTF-8", "--ro-bind", "/usr", "/usr",
            "--symlink", "usr/bin", "/bin", "--symlink", "usr/lib", "/lib",
            "--symlink", "usr/lib64", "/lib64", "--proc", "/proc", "--dev", "/dev",
            "--size", "536870912", "--tmpfs", "/tmp", "--ro-bind", mount, "/input",
            "--remount-ro", "/", "--chdir", "/tmp", "--", "/bin/sh", *action]


@dataclass(frozen=True)
class SandboxSession:
    engine: str
    project: Path

    def bind(self, config: TrinaConfig) -> TrinaConfig:
        """独立保存对话、任务板和运行产物，避免普通会话恢复沙箱历史。"""
        run = replace(config.run, workspace=str(self.project.parent / "runs"))
        return replace(config, run=run, sandbox_session=self)

    def visible(self, path: Path) -> bool:
        """遍历时逐项过滤，既不跟随链接也不读取 Git 内部文件。"""
        try:
            return not _excluded(path.name) and not _linked(path.lstat())
        except OSError:
            return False

    def file(self, raw: str) -> Path:
        """无论信任模式如何，普通对话只能读写当前副本。"""
        candidate = Path(raw)
        path = self.project / candidate
        if (candidate.anchor and not candidate.is_absolute()) or not path.is_relative_to(self.project):
            raise ValueError("沙箱只允许访问当前副本中的项目文件")
        current = self.project
        for part in path.relative_to(self.project).parts:
            if part == ".." or _excluded(part) or part.endswith((" ", ".")) or Path(part).is_reserved():
                raise ValueError("沙箱不允许访问此路径")
            current /= part
            try:
                if _linked(current.lstat()):
                    raise ValueError("沙箱不跟随文件链接或目录联接")
            except FileNotFoundError:
                pass
        resolved = path.resolve()
        if resolved != path or not resolved.is_relative_to(self.project):
            raise ValueError("沙箱路径无效")
        return path

    def execute(self, ctx: ToolContext, argv: list[str], *, directory: Path, tool: str,
                level: str, timeout: float, stdin: str | None = None, stream: bool = True) -> ExternalRun:
        decision = ctx.guard.check_argv(argv, tool=tool, required_level=level)
        if decision.denied:
            raise ScopeViolation(decision)
        if tool == "team.check" and directory != (ctx.workspace / ctx.state.run_id / "src"):
            raise ValueError("沙箱只验收当前团队的候选工作树")
        base = directory if tool == "team.check" else self.project
        if base == self.project:
            self.file(str(directory))
        relative = directory.relative_to(base).as_posix()
        ctx.audit.append("sandbox.command", tool=tool, engine=self.engine, network="none")
        try:
            with tempfile.TemporaryDirectory(prefix="trina-input-") as temp:
                staging = Path(temp).resolve() / "input"
                staging.mkdir()
                # 每次只传一个归档，避免 WSL 按文件往返访问 Windows 挂载盘。
                snapshot = staging / "project.tar"
                with tarfile.open(snapshot, "w") as archive:
                    _copy_files(base, archive)
                snapshot.chmod(0o644)
                staging.chmod(0o755)
                env = _environment()
                if self.engine == "docker":
                    env["DOCKER_CONFIG"] = str(staging.parent / "docker-config")
                command = _launcher(self.engine, staging, relative, argv, max(1, int(timeout)))
                result = run_external(command, ctx, tool="sandbox.launch", required_level=level,
                                      timeout=timeout, input_data=stdin, cwd=str(staging.parent), env=env, stream_output=stream)
        except (OSError, ValueError) as exc:
            return ExternalRun(ok=False, error=f"沙箱执行失败，未在宿主运行命令：{exc}")
        result.command = " ".join(argv)
        if not result.ok and not result.error:
            result.error = result.stderr.strip()[-500:] or f"沙箱退出码 {result.code}"
        return result

    @classmethod
    def start(cls, config: TrinaConfig, engine: str) -> SandboxSession:
        """先运行无副作用的隔离自检，再复制项目并创建独立的 Git 基线。"""
        from .state import RunState

        name = "sandbox-" + uuid.uuid4().hex[:12]
        folder = (config.workspace_dir / name).resolve()
        folder.mkdir(mode=0o700, parents=True)
        session = cls(engine, folder / "project")
        session.project.mkdir()
        audit = AuditLog.open(config.audit_dir, name, redact_keys=config.audit.redact_keys)
        ctx = ToolContext(config=config, guard=ScopeGuard(config.scope, audit=audit), audit=audit,
                          state=RunState(run_id=name, target="", goal="隔离编程"), workspace=folder, http=None)
        ctx.extra["_tool_call_id"] = name
        try:
            marker = uuid.uuid4().hex
            (session.project / "probe").write_text(marker, encoding="ascii")
            # 同时检查隔离目录、输入只读、网络接口和挂载内容，不能只看后端的退出码。
            check = ("import os, socket, pathlib; p = pathlib.Path; "
                     "assert os.getcwd() == '/tmp/project'; "
                     "assert not p('/mnt/c').exists() and not p('/var/run/docker.sock').exists(); "
                     "assert os.statvfs('/input').f_flag & os.ST_RDONLY; "
                     "assert [n for _, n in socket.if_nameindex()] == ['lo']; "
                     "print(p('probe').read_text())")
            probe = session.execute(ctx, ["python3", "-I", "-c", check],
                                    directory=session.project, tool="sandbox.probe", level="detect",
                                    timeout=25, stream=False)
            if not probe.ok or probe.stdout.strip() != marker:
                raise ValueError(f"{engine} 隔离自检失败：{probe.error or '无法读取输入副本'}")
            (session.project / "probe").unlink()

            def git(repo: Path, *args: str) -> str:
                result = run_external([host_program("git"), "-c", "core.hooksPath=" + str(folder / "no-hooks"),
                                       "-c", "core.fsmonitor=false", "-c", "user.name=Trina",
                                       "-c", "user.email=trina@localhost", *args], ctx, tool="sandbox.git",
                                      cwd=str(repo), env=git_environment(), stream_output=False)
                if not result.ok:
                    raise ValueError(result.error or result.stderr or "沙箱 Git 初始化失败")
                return result.stdout

            source = Path.cwd().resolve()
            if source == Path(source.anchor) or source == Path.home().resolve():
                raise ValueError("请在具体项目目录里打开沙箱")
            tracked = None
            if any((p / ".git").exists() for p in (source, *source.parents)):
                tracked = set(git(source, "ls-files", "--cached", "-z", "--", ".").split("\0"))
            count = _copy_files(source, session.project, tracked=tracked,
                                omit=(folder, config.workspace_dir.resolve(), config.report_dir.resolve(),
                                      config.audit_dir.resolve()))
            git(session.project, "init", "-q", "-b", "main")
            if os.name == "nt":
                # 工作树中的 CRLF 在提交时规范为 LF，保持 Linux 验收与 diff --check 一致。
                git(session.project, "config", "--local", "core.autocrlf", "input")
            git(session.project, "add", "-f", "--", ".")
            git(session.project, "commit", "-qm", "Sandbox baseline", "--allow-empty")
            audit.append("sandbox.open", engine=engine, files=count, network="none")
            return session
        except BaseException:
            # 仅清理由本次调用新建、尚未交给用户的副本，保留失败审计。
            shutil.rmtree(session.project, ignore_errors=True)
            raise
        finally:
            ctx.extra["background_jobs"].close()
            ctx.extra["kernel_sessions"].close_all()
            ctx.extra["traffic"].close()
            ctx.events.close()
