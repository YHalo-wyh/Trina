"""命令行编码工具：前台执行、工作区读取、原子写入与精确编辑。"""
from __future__ import annotations

import difflib
import hashlib
import os
import re
import shutil
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from pathlib import Path
from typing import Any

from ..scope import ensure_execution_active
from .external import run_external
from .registry import ParamSpec, Tool, ToolResult, ToolSpec
from ..native_tools import native_edit, native_read, native_write


_TEXT_LIMIT = 1_000_000
_WORKSPACE_EDIT_LOCK = threading.RLock()
_FLAG_RE = re.compile(r"flag\{[^\r\n}]{1,256}\}", re.IGNORECASE)
_VERIFIER_NAME_RE = re.compile(
    r"(?:^|[\s/\\'\"(\[])"
    r"(?:verifier|validator|verify(?:[_-]?flag)?|check(?:er)?(?:[_-]?flag)?|validate(?:[_-]?flag)?)(?:\.py)?"
    r"(?:$|[\s/\\'\"),.;:}])",
    re.IGNORECASE,
)


def _command(argv: list[str]) -> tuple[str, list[str]]:
    """返回实际子命令名和参数；兼容 ``busybox find``。"""
    name = Path(argv[0]).name.lower()
    if name in {"busybox", "busybox.exe"} and len(argv) > 1:
        return argv[1].lower(), argv[2:]
    return name, argv[1:]


def _is_unbounded_find(argv: list[str]) -> bool:
    """识别以文件系统根目录为搜索根的 find，避免把整机扫描交给超时回收。"""
    name, args = _command(argv)
    if name not in {"find", "find.exe"}:
        return False
    roots: list[str] = []
    for item in args:
        if item == "--" or (not roots and item in {"-H", "-L", "-P"}):
            continue
        if item.startswith("-") or item in {"!", "("}:
            break
        roots.append(item)
    return "/" in roots


def _authority_verifier_facts(argv: list[str], stdout: str, stderr: str, *, exit_code: int | None,
                              evidence_id: str) -> tuple[dict[str, Any], dict[str, Any]]:
    """识别本地题目验证器的确定性回执，不把普通命令输出当成成功证明。

    只有命令参数明确包含 verifier/validator/verify/check/checker/validate 入口、进程正常退出，
    并且输出存在独立的 ``OK`` 行时才登记权威验证结果。完整命令和输出仍保存在原始证据中。
    """
    command_text = " ".join(argv)
    verifier_match = _VERIFIER_NAME_RE.search(command_text)
    direct_execution = re.search(
        r"\b(?:python(?:\d+(?:\.\d+)?)?|pypy(?:\d+(?:\.\d+)?)?)(?:\.exe)?\s+[^\r\n]*"
        r"(?:verifier|validator|verify(?:[_-]?flag)?|check(?:er)?(?:[_-]?flag)?|validate(?:[_-]?flag)?)(?:\.py)?",
        command_text,
        re.IGNORECASE,
    )
    embedded_execution = "subprocess.run" in command_text or "subprocess.call" in command_text
    if not verifier_match or not (direct_execution or embedded_execution) or exit_code != 0:
        return {}, {}
    combined = "\n".join((stdout or "", stderr or ""))
    passed = bool(re.search(r"(?m)^\s*OK\s*$", combined))
    status = "passed" if passed else "failed"
    candidates = list(dict.fromkeys(_FLAG_RE.findall(command_text + "\n" + combined)))
    verification = {
        "status": status,
        "verifier": command_text[:600],
        "evidence_id": evidence_id,
        "flag_candidates": candidates[:8],
    }
    facts = {"goal_verifications": [verification]}
    if passed and candidates:
        facts["flags"] = [{"value": value, "source": "authority_verifier", "evidence_id": evidence_id}
                           for value in candidates]
    metadata = {"authority_verifier": verification}
    return facts, metadata


def _script_flag_facts(argv: list[str], stdout: str, stderr: str, *, exit_code: int | None,
                       evidence_id: str) -> tuple[dict[str, Any], dict[str, Any]]:
    """从真实利用/求解进程输出提取 flag，排除单纯 echo/cat 命令。"""
    if exit_code != 0:
        return {}, {}
    command_text = " ".join(argv)
    lowered = command_text.casefold()
    if re.search(r"(?:^|[;&|\s])(echo|printf)\s", lowered) or any(token in lowered for token in ("cat /flag", "cat /root/flag")):
        return {}, {}
    script_or_target = bool(re.search(
        r"(?:exploit|solve|poc|payload|writeup)\.(?:py|py3|sh)\b|"
        r"(?:^|[\s/])(?:pwn|challenge|target)[\w.-]*\b|"
        r"\.(?:elf|bin|out)\b",
        lowered,
    ))
    if not script_or_target:
        return {}, {}
    combined = "\n".join((stdout or "", stderr or ""))
    candidates = list(dict.fromkeys(_FLAG_RE.findall(combined)))
    if not candidates:
        return {}, {}
    verification = {"status": "observed", "source": "script_output", "evidence_id": evidence_id,
                    "flag_candidates": candidates[:8]}
    return {
        "flags": [{"value": value, "source": "script_output", "evidence_id": evidence_id}
                  for value in candidates[:8]]
    }, {"script_flag_output": verification}


def _path(ctx, raw: str, root: str = "project", *, for_write: bool = False) -> Path:
    """所有文件路径统一交给 ScopeGuard 裁决，禁止跨项目/跨任务逃逸。"""
    if not raw or "\x00" in raw:
        raise ValueError("path 不能为空且不能包含 NUL")
    sandbox = getattr(ctx.config, "sandbox_session", None)
    if sandbox and not ctx.extra.get("team_session"):
        if root != "project":
            raise ValueError("沙箱仅开放项目副本")
        return ctx.guard.check_workspace_path(str(sandbox.file(raw)), sandbox.project,
                                              ctx.config.runtime_root, for_write=for_write)
    base = ctx.workspace if root == "run" else Path.cwd()
    candidate = Path(raw)
    if not candidate.is_absolute():
        candidate = base / candidate
    return Path(ctx.guard.check_workspace_path(str(candidate), ctx.workspace, ctx.config.runtime_root, for_write=for_write))


def _digest(data: str) -> str:
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


_MAX_LINE_CHARS = 2_000
_MAX_READ_CHARS = 32_000
_MAX_STREAM_SCAN_BYTES = 16 * 1024 * 1024


def _line_hash(line: str) -> str:
    """2 字符内容短哈希（对标 OMP Hashline），用于锚定易漂移或重复代码行。"""
    return hashlib.blake2b(line.encode("utf-8", errors="replace"), digest_size=2).hexdigest()[:2]


def _read_source_lines(
    path: Path,
    start_line: int,
    line_count: int,
    *,
    anchors: bool = False,
) -> tuple[str, int, int]:
    """流式读取已通过范围检查的文本行，防超长单行和大文件撑爆内存与上下文。"""
    ensure_execution_active()
    size = path.stat().st_size
    with path.open("rb") as raw_stream:
        head = raw_stream.read(8192)
    if b"\x00" in head:
        raise ValueError("二进制文件不支持按文本读取")
    selected: list[str] = []
    total_lines = 0
    chars_used = 0
    end_line = start_line + line_count - 1
    with path.open("r", encoding="utf-8", errors="replace") as stream:
        for index, raw_line in enumerate(stream, 1):
            total_lines = index
            if index < start_line:
                continue
            if index <= end_line:
                line = raw_line.rstrip("\r\n")
                if len(line) > _MAX_LINE_CHARS:
                    line = line[:_MAX_LINE_CHARS] + "…[行已截断]"
                formatted = f"{index}#{_line_hash(line)}|{line}" if anchors else f"{index:>6}  {line}"
                if selected and chars_used + len(formatted) + 1 > _MAX_READ_CHARS:
                    end_line = index - 1
                    continue
                selected.append(formatted)
                chars_used += len(formatted) + 1
            elif size > _MAX_STREAM_SCAN_BYTES:
                break
    ensure_execution_active()
    return "\n".join(selected), total_lines, len(selected)


def _unified_diff_excerpt(before: str, after: str, label: str, max_chars: int = 4000) -> str:
    """生成修改后的紧凑 unified diff，让模型无需额外 read 即可核对改动与行号。"""
    diff_lines = list(difflib.unified_diff(
        before.splitlines(), after.splitlines(),
        fromfile=f"a/{label}", tofile=f"b/{label}", n=2, lineterm="",
    ))
    text = "\n".join(diff_lines)
    if len(text) > max_chars:
        return text[:max_chars] + "\n…[diff 已截断]"
    return text


def _is_wsl_windows_path(path: Path) -> bool:
    """识别 WSL 默认挂载位置的 Windows 盘符。"""
    parts = path.parts
    return (
        bool(os.environ.get("WSL_DISTRO_NAME"))
        and len(parts) > 2
        and parts[:2] == ("/", "mnt")
        and re.fullmatch(r"[a-zA-Z]", parts[2]) is not None
    )


def _atomic_write(path: Path, text: str) -> None:
    if path.is_dir():
        raise ValueError("写入目标必须是文件")
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", newline="", dir=path.parent,
            prefix=f".{path.name}.", suffix=".trina-tmp", delete=False,
        ) as handle:
            temporary = Path(handle.name)
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        temporary.replace(path)
    except BaseException:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
        raise


def _read_exact_text(path: Path) -> str:
    """按原始字节解码 UTF-8，严格保留文件的 LF / CRLF 行尾。"""
    return path.read_bytes().decode("utf-8", errors="strict")


def _match_line_endings(source: str, old: str, new: str) -> tuple[str, str]:
    """当源文件使用 CRLF 而调用方传入 LF 时自动对齐行尾，避免误匹配或破坏原行尾。"""
    if "\r\n" in source and "\r\n" not in old and "\n" in old:
        return old.replace("\n", "\r\n"), new.replace("\r\n", "\n").replace("\n", "\r\n")
    return old, new


class TerminalExec(Tool):
    spec = ToolSpec(
        name="terminal_exec",
        summary="在项目或本次运行目录前台执行 argv 命令，返回真实退出码与标准输出；适合编译、测试和代码检查",
        category="utility",
        action_level="exploit",
        params={
            "argv": ParamSpec("list", "程序及参数数组，不经过 shell"),
            "timeout": ParamSpec("float", "最长秒数", required=False, default=120),
            "input": ParamSpec("str", "可选标准输入，最多 64KiB", required=False, default=""),
            "cwd": ParamSpec("str", "执行目录", required=False, default="project", enum=["project", "run"]),
            "working_directory": ParamSpec("str", "可选的明确工作目录，例如已创建的 worktree；经过工作区护栏", required=False, default=""),
            "target": ParamSpec("str", "可选目标，用于审计与限速", required=False, default=""),
        },
        produces=["files"],
    )

    def run(self, ctx, argv, timeout=120, input="", cwd="project", target="", working_directory=""):
        if not argv or not all(isinstance(arg, str) and arg for arg in argv):
            return ToolResult(ok=False, error="argv 必须为非空字符串数组")
        if not 0 < float(timeout) <= 600:
            return ToolResult(ok=False, error="timeout 必须在 (0,600] 内")
        if len(input.encode("utf-8")) > 65_536:
            return ToolResult(ok=False, error="input 超过 64KiB")
        directory = Path.cwd() if cwd == "project" else ctx.workspace
        if getattr(ctx.config, "sandbox_session", None):
            directory = _path(ctx, working_directory or ".", cwd, for_write=True)
        elif working_directory:
            directory = _path(ctx, working_directory, for_write=True)
        if not directory.is_dir():
            return ToolResult(ok=False, error="执行目录不存在或不是目录")
        if _is_unbounded_find(argv):
            return ToolResult(
                ok=False,
                category="invalid",
                summary="已拒绝无界全盘搜索",
                error="find / 会扫描整个文件系统并产生长时间无效等待",
                data={"cwd": str(directory), "workspace": str(ctx.workspace)},
                next_hints=["先查看当前工作目录和任务合同给出的附件路径", "只对已知的具体目录执行 find"],
            )
        call = run_external(
            argv,
            ctx,
            tool=self.spec.name,
            target=target,
            required_level=ctx.effective_level,
            timeout=float(timeout),
            input_data=input or None,
            cwd=str(directory),
        )
        error = call.error or (f"退出码 {call.code}" if call.code not in (0, None) else "")
        from ..command_output import command_excerpt
        stdout_size, stderr_size = len(call.stdout or ""), len(call.stderr or "")
        output = command_excerpt(call.stdout or "", 12_000)
        stderr = command_excerpt(call.stderr or "", 4_000)
        hints = []
        if call.timed_out:
            hints = [
                "不要原样重试或扩大搜索范围",
                f"先检查执行目录 {directory} 与任务合同中的具体附件路径，再缩小命令范围",
            ]
        import json
        import uuid
        evidence_id = "cmd-" + uuid.uuid4().hex
        sandbox = getattr(ctx.config, "sandbox_session", None)
        actual_cwd = str(directory)
        if sandbox:
            relative = directory.relative_to(sandbox.project).as_posix()
            actual_cwd = "/tmp/project" + ("/" + relative if relative != "." else "")
        transcript = json.dumps({"argv": argv, "cwd": actual_cwd, "exit_code": call.code,
                                 "stdout": call.stdout, "stderr": call.stderr}, ensure_ascii=False)
        artifact = ctx.save_artifact(evidence_id + ".json", transcript)
        digest = _digest(transcript)
        verifier_facts, verifier_metadata = _authority_verifier_facts(
            argv, call.stdout or "", call.stderr or "", exit_code=call.code, evidence_id=evidence_id,
        )
        script_facts, script_metadata = _script_flag_facts(
            argv, call.stdout or "", call.stderr or "", exit_code=call.code, evidence_id=evidence_id,
        )
        if script_facts:
            verifier_facts = {**verifier_facts, **script_facts}
        if script_metadata:
            verifier_metadata = {**verifier_metadata, **script_metadata}
        authority = verifier_metadata.get("authority_verifier")
        summary = f"命令完成，退出码 {call.code}" if call.ok else (error or "命令执行失败")
        key_findings: list[str] = []
        if authority:
            if authority["status"] == "passed":
                summary += "；权威验证器回执 OK"
                key_findings.append("权威验证器已通过，结果已写入事实库")
            else:
                key_findings.append("检测到验证器入口，但没有独立 OK 回执")
        if script_metadata:
            key_findings.append("利用/求解进程输出包含 flag 候选，已写入任务事实")
        traffic_ids: list[str] = []
        traffic_store = ctx.extra.get("traffic")
        active_call_id = str(ctx.extra.get("_tool_call_id") or "")
        if traffic_store is not None and active_call_id:
            traffic_ids = [row["id"] for row in reversed(traffic_store.search(call_id=active_call_id, limit=50))]
        result_data: dict[str, Any] = {
            "exit_code": call.code, "stdout": output, "stderr": stderr,
            "cwd": actual_cwd, "evidence_id": evidence_id,
        }
        if sandbox:
            result_data.update(sandbox=sandbox.engine, network="none", ephemeral=True)
        if traffic_ids:
            result_data["traffic_ids"] = traffic_ids
            summary += f"；捕获 {len(traffic_ids)} 条 HTTP 流量"
        return ToolResult(
            ok=call.ok,
            category="timed_out" if call.timed_out else "",
            summary=summary,
            error=error,
            command=call.command,
            data=result_data,
            artifact_ref=str(artifact),
            truncated=stdout_size > len(output) or stderr_size > len(stderr),
            evidence=[{"id": evidence_id, "kind": "command", "path": str(artifact), "sha256": digest,
                       "exit_code": call.code, "target": target, "successful": call.ok}],
            facts=verifier_facts,
            metadata={**verifier_metadata, "command_output": {
                "stdout_chars": stdout_size, "stderr_chars": stderr_size, "sha256": digest,
            }},
            key_findings=key_findings,
            next_hints=hints,
        )


class WorkspaceRead(Tool):
    spec = ToolSpec(
        name="workspace_read",
        summary="流式按 UTF-8 读取项目或本次运行目录中的文本文件，支持大文件分段、行号与可选内容哈希锚点",
        category="workspace",
        action_level="detect",
        read_only=True,
        params={
            "path": ParamSpec("str", "相对路径或允许范围内的绝对路径"),
            "start_line": ParamSpec("int", "起始行（1-based）", required=False, default=1),
            "line_count": ParamSpec("int", "最多返回行数", required=False, default=240),
            "root": ParamSpec("str", "相对路径基准", required=False, default="project", enum=["project", "run"]),
            "anchors": ParamSpec("bool", "是否在行号旁附加 2 字符内容哈希锚点（如 12#a3|...）", required=False, default=False),
        },
    )

    def run(self, ctx, path, start_line=1, line_count=240, root="project", anchors=False):
        try:
            resolved = _path(ctx, path, root)
            if not resolved.is_file():
                return ToolResult(ok=False, error="文件不存在或不是普通文件")
            start = int(start_line)
            limit = int(line_count)
            if start < 1 or not 1 <= limit <= 1000:
                return ToolResult(ok=False, error="start_line 必须大于 0，line_count 必须在 [1,1000]")
            if anchors:
                numbered, total_lines, count = _read_source_lines(resolved, start, limit, anchors=True)
            else:
                numbered, total_lines, count = _read_source_lines(resolved, start, limit)
            last_line = start + count - 1 if count else start - 1
            has_more = last_line < total_lines or (resolved.stat().st_size > _MAX_STREAM_SCAN_BYTES and count > 0)
            data: dict[str, Any] = {
                "path": str(resolved),
                "text": numbered,
                "total_lines": total_lines,
                "returned_lines": count,
                "truncated": has_more,
            }
            if has_more:
                data["next_line"] = last_line + 1
            return ToolResult(
                summary=f"读取 {resolved.name} 第 {start}-{max(start, last_line)} 行（共 {total_lines} 行）",
                data=data,
            )
        except (OSError, ValueError) as exc:
            return ToolResult(ok=False, error=str(exc))


class WorkspaceReadMany(Tool):
    """一次读取多个已知短文本文件，减少模型为独立读取反复往返。"""

    spec = ToolSpec(
        name="workspace_read_many",
        summary="批量读取多个已确认路径的文本文件；缺失文件单独报错，已读取内容仍返回",
        category="workspace",
        action_level="detect",
        read_only=True,
        params={
            "paths": ParamSpec("list", "明确的文件路径列表，最多 12 个", required=False, default=[]),
            "path": ParamSpec("str", "兼容单文件读取的相对路径；批量场景优先使用 paths", required=False, default=""),
            "line_count": ParamSpec("int", "每个文件最多返回行数", required=False, default=240),
            "root": ParamSpec("str", "相对路径基准", required=False, default="project", enum=["project", "run"]),
        },
    )

    def run(self, ctx, paths=None, path="", line_count=240, root="project"):
        if not paths and path:
            paths = [path]
        if not isinstance(paths, list) or not 1 <= len(paths) <= 12:
            return ToolResult(ok=False, error="paths 需要1..12个文件路径")
        if not 1 <= int(line_count) <= 1000:
            return ToolResult(ok=False, error="line_count 必须在 [1,1000]")
        code_route = ctx.extra.get("tool_route") == "code"
        readable: list[tuple[str, Path]] = []
        errors: list[str] = []
        try:
            # 先完成整批路径检查，拒绝时不返回任何已读内容。
            resolved_paths = [_path(ctx, str(raw_path), root) for raw_path in paths]
            for raw_path, resolved in zip(paths, resolved_paths):
                if not resolved.is_file():
                    errors.append(f"文件不存在或不是普通文件: {raw_path}")
                    continue
                if resolved.stat().st_size > _TEXT_LIMIT:
                    return ToolResult(ok=False, error=f"文件超过 1MiB: {raw_path}")
                readable.append((str(raw_path), resolved))
            count = int(line_count)
            if code_route and len(readable) > 1 and any(_is_wsl_windows_path(item) for _, item in readable):
                # 每项只读取已验证文件，继承执行租约。汇总在原线程按请求顺序完成。
                with ThreadPoolExecutor(max_workers=min(4, len(readable))) as pool:
                    pending = [pool.submit(copy_context().run, _read_source_lines, item, 1, count)
                               for _, item in readable]
                    results = [future.result() for future in pending]
            else:
                results = [_read_source_lines(item, 1, count) for _, item in readable]
        except (OSError, UnicodeError, ValueError) as exc:
            return ToolResult(ok=False, error=str(exc))
        chunks = [f"## {path}\n{text}" for (path, _), (text, _, _) in zip(readable, results)]
        files = [{"path": path, "total_lines": total, "returned_lines": returned}
                 for (path, _), (_, total, returned) in zip(readable, results)]
        return ToolResult(
            ok=not errors,
            summary=f"批量读取 {len(files)} 个文件",
            error=errors[0] if errors else "",
            errors=errors,
            data={"text": "\n\n".join(chunks), "files": files, "count": len(files)},
        )


class WorkspaceWrite(Tool):
    spec = ToolSpec(
        name="workspace_write",
        summary="在项目或本次运行目录原子创建/覆盖 UTF-8 文本文件",
        category="workspace",
        action_level="exploit",
        params={
            "path": ParamSpec("str", "相对路径或允许范围内的绝对路径"),
            "content": ParamSpec("str", "完整文件内容，最多 1MiB"),
            "root": ParamSpec("str", "相对路径基准", required=False, default="project", enum=["project", "run"]),
        },
        produces=["files"],
    )

    def run(self, ctx, path, content, root="project"):
        try:
            if len(content.encode("utf-8")) > _TEXT_LIMIT:
                return ToolResult(ok=False, error="content 超过 1MiB")
            resolved = _path(ctx, path, root, for_write=True)
            before = resolved.read_text(encoding="utf-8", errors="replace") if resolved.is_file() else ""
            _atomic_write(resolved, content)
            ctx.audit.append(
                "workspace.write", decision="allow", path=str(resolved), bytes=len(content.encode("utf-8")),
                before_sha256=_digest(before), after_sha256=_digest(content),
            )
            return ToolResult(summary=f"已写入 {resolved}", data={"path": str(resolved), "bytes": len(content.encode('utf-8'))})
        except (OSError, ValueError) as exc:
            return ToolResult(ok=False, error=str(exc))


class WorkspaceEdit(Tool):
    spec = ToolSpec(
        name="workspace_edit",
        summary="用精确文本匹配修改项目文件（支持单处 old/new 或同文件多处 edits 原子提交），返回统一 diff",
        category="workspace",
        action_level="exploit",
        params={
            "path": ParamSpec("str", "相对路径或允许范围内的绝对路径"),
            "old": ParamSpec("str", "单处修改时必须存在的原文本；使用 edits 时可留空", required=False, default=""),
            "new": ParamSpec("str", "单处修改时替换后的文本", required=False, default=""),
            "expected": ParamSpec("int", "期望匹配次数", required=False, default=1),
            "edits": ParamSpec("list", "可选：同文件多处原子编辑数组，每项含 old、new 与可选 expected", required=False, default=[]),
            "root": ParamSpec("str", "相对路径基准", required=False, default="project", enum=["project", "run"]),
        },
        produces=["files"],
    )

    def run(self, ctx, path, old="", new="", expected=1, edits=None, root="project"):
        with _WORKSPACE_EDIT_LOCK:
            try:
                resolved = _path(ctx, path, root, for_write=True)
                if not resolved.is_file():
                    return ToolResult(ok=False, error="文件不存在或不是普通文件")
                if resolved.stat().st_size > _TEXT_LIMIT:
                    return ToolResult(ok=False, error="文件超过 1MiB，不能直接编辑")
                hunks = list(edits or [])
                if not hunks:
                    if not old:
                        return ToolResult(ok=False, error="old 不能为空（或提供 edits 数组）")
                    hunks = [{"old": old, "new": new, "expected": int(expected)}]
                source = _read_exact_text(resolved)
                updated = source
                total_replacements = 0
                for idx, hunk in enumerate(hunks, 1):
                    if not isinstance(hunk, dict):
                        return ToolResult(ok=False, error=f"第 {idx} 项编辑必须是对象")
                    h_old = hunk.get("old")
                    h_new = hunk.get("new")
                    h_expected = int(hunk.get("expected", 1))
                    if not isinstance(h_old, str) or not h_old or not isinstance(h_new, str) or h_expected < 1:
                        return ToolResult(ok=False, error=f"第 {idx} 项编辑需要非空 old、字符串 new 和正整数 expected")
                    target_old, target_new = h_old, h_new
                    matches = updated.count(target_old)
                    if matches == 0:
                        target_old, target_new = _match_line_endings(updated, h_old, h_new)
                        matches = updated.count(target_old)
                    if matches != h_expected:
                        return ToolResult(ok=False, error=f"匹配次数为 {matches}，期望 {h_expected}；未修改")
                    updated = updated.replace(target_old, target_new, h_expected)
                    total_replacements += h_expected
                if len(updated.encode("utf-8")) > _TEXT_LIMIT:
                    return ToolResult(ok=False, error="修改后文件超过 1MiB")
                _atomic_write(resolved, updated)
                ctx.audit.append(
                    "workspace.edit", decision="allow", path=str(resolved), replacements=total_replacements,
                    before_sha256=_digest(source), after_sha256=_digest(updated),
                )
                diff = _unified_diff_excerpt(source, updated, str(path))
                return ToolResult(
                    summary=f"已修改 {resolved}（{total_replacements} 处）",
                    data={"path": str(resolved), "replacements": total_replacements, "diff": diff},
                )
            except (OSError, UnicodeError, ValueError) as exc:
                return ToolResult(ok=False, error=str(exc))


class WorkspaceEditMany(Tool):
    """先校验一组精确替换（支持同文件多处编辑），再一次提交所有文件修改。"""

    spec = ToolSpec(
        name="workspace_edit_many",
        summary="批量精确修改一个或多个代码文件（允许同一文件多处替换）；全部校验通过后原子提交",
        category="workspace",
        action_level="exploit",
        params={
            "edits": ParamSpec("list", "编辑对象数组（最多 24 项），每项含 path、old、new，可选 expected/root", required=True),
        },
        produces=["files"],
    )

    def run(self, ctx, edits):
        # 多 Worker 可能共享同一项目目录。锁住“读取—校验—提交”整个事务，
        # 避免两个 Worker 同时通过旧内容校验后，后写入者静默覆盖先写入者。
        with _WORKSPACE_EDIT_LOCK:
            return self._run_locked(ctx, edits)

    def _run_locked(self, ctx, edits):
        if not isinstance(edits, list) or not 1 <= len(edits) <= 24:
            return ToolResult(ok=False, error="edits 需要1..24个编辑对象")
        prepared: list[dict[str, Any]] = []
        by_key: dict[str, dict[str, Any]] = {}
        try:
            for index, item in enumerate(edits, 1):
                if not isinstance(item, dict):
                    return ToolResult(ok=False, error=f"第 {index} 项不是对象")
                raw_path = str(item.get("path") or "")
                old = item.get("old")
                new = item.get("new")
                expected = int(item.get("expected", 1))
                root = str(item.get("root", "project"))
                if not raw_path or not isinstance(old, str) or not old or not isinstance(new, str) or expected < 1:
                    return ToolResult(ok=False, error=f"第 {index} 项需要 path、非空 old/new 和正整数 expected")
                resolved = _path(ctx, raw_path, root, for_write=True)
                key = os.path.normcase(str(resolved))
                entry = by_key.get(key)
                if entry is None:
                    if not resolved.is_file():
                        return ToolResult(ok=False, error=f"文件不存在或不是普通文件: {raw_path}")
                    if resolved.stat().st_size > _TEXT_LIMIT:
                        return ToolResult(ok=False, error=f"第 {index} 项文件超过 1MiB，未修改任何文件")
                    source = _read_exact_text(resolved)
                    entry = {
                        "path": raw_path,
                        "resolved": resolved,
                        "source": source,
                        "updated": source,
                        "expected": 0,
                        "before_sha256": _digest(source),
                        "after_sha256": _digest(source),
                    }
                    by_key[key] = entry
                    prepared.append(entry)
                target_old, target_new = old, new
                matches = entry["updated"].count(target_old)
                if matches == 0:
                    target_old, target_new = _match_line_endings(entry["updated"], old, new)
                    matches = entry["updated"].count(target_old)
                if matches != expected:
                    return ToolResult(ok=False, error=f"第 {index} 项匹配次数为 {matches}，期望 {expected}；未修改任何文件")
                updated = entry["updated"].replace(target_old, target_new, expected)
                if len(updated.encode("utf-8")) > _TEXT_LIMIT:
                    return ToolResult(ok=False, error=f"第 {index} 项修改后文件超过 1MiB")
                entry["updated"] = updated
                entry["expected"] += expected
                entry["after_sha256"] = _digest(updated)
            # 编辑窗口内如果有其他进程或 Worker 改写了文件，拒绝覆盖新内容。
            for item in prepared:
                current = _read_exact_text(item["resolved"])
                if _digest(current) != item["before_sha256"]:
                    return ToolResult(ok=False, error=f"文件在批量编辑期间发生变化：{item['path']}；未修改任何文件")
            for item in prepared:
                _atomic_write(item["resolved"], item["updated"])
        except (OSError, UnicodeError, ValueError) as exc:
            for item in prepared:
                try:
                    _atomic_write(item["resolved"], item["source"])
                except (OSError, UnicodeError):
                    pass
            return ToolResult(ok=False, error=f"批量编辑失败，已尝试回滚：{exc}")
        diffs: list[str] = []
        for item in prepared:
            ctx.audit.append(
                "workspace.edit_many", decision="allow", path=str(item["resolved"]),
                replacements=item["expected"], before_sha256=item["before_sha256"],
                after_sha256=item["after_sha256"],
            )
            diff_piece = _unified_diff_excerpt(item["source"], item["updated"], item["path"], max_chars=1500)
            if diff_piece:
                diffs.append(diff_piece)
        result_rows = [{key: item[key] for key in ("path", "expected", "before_sha256", "after_sha256")} for item in prepared]
        return ToolResult(
            summary=f"已批量修改 {len(prepared)} 个文件",
            data={"edits": result_rows, "count": len(result_rows), "diff": "\n".join(diffs)[:6000]},
            metadata={"atomic_batch": True},
        )


_FIND_IGNORED_DIRS = frozenset({
    ".git", ".hg", ".svn", ".venv", "venv", "node_modules", "__pycache__",
    ".pytest_cache", ".mypy_cache", ".ruff_cache", "dist", "build",
})


class WorkspaceFind(Tool):
    """OMP 风格极速文件树/通配符发现工具（只读、零 shell 开销、自动忽略常见噪声目录）。"""

    spec = ToolSpec(
        name="workspace_find",
        summary="按通配符或目录快速列出工作区文件（自动忽略 .git/.venv/node_modules，按修改时间排序）",
        category="workspace",
        action_level="detect",
        read_only=True,
        params={
            "path": ParamSpec("str", "起始目录（默认当前项目根目录）", required=False, default="."),
            "pattern": ParamSpec("str", "文件名或相对路径 glob 模式（如 *.py、*test*）", required=False, default="*"),
            "max_depth": ParamSpec("int", "最大遍历深度（默认 6，上限 12）", required=False, default=6),
            "limit": ParamSpec("int", "最多返回文件数（默认 100，上限 500）", required=False, default=100),
            "include_hidden": ParamSpec("bool", "是否包含隐藏文件/目录（默认 false）", required=False, default=False),
        },
    )

    def run(
        self,
        ctx: ToolContext,
        path: str = ".",
        pattern: str = "*",
        max_depth: int = 6,
        limit: int = 100,
        include_hidden: bool = False,
    ) -> ToolResult:
        import fnmatch
        from ..scope import ScopeViolation
        from .registry import denied_result

        try:
            sandbox = getattr(ctx.config, "sandbox_session", None)
            root = (_path(ctx, path or ".") if sandbox else
                    ctx.guard.check_workspace_path(path or ".", ctx.workspace, ctx.config.runtime_root))
        except ScopeViolation as exc:
            return denied_result(exc.decision)
        except ValueError as exc:
            return ToolResult(ok=False, error=str(exc))
        if not root.exists():
            return ToolResult(ok=False, error=f"目录不存在: {path}")
        if not root.is_dir():
            return ToolResult(ok=False, error=f"不是目录: {path}")

        depth_limit = max(1, min(int(max_depth), 12))
        max_items = max(1, min(int(limit), 500))
        pat = str(pattern or "*").strip() or "*"
        matches: list[tuple[float, str, int]] = []
        truncated = False
        root_str = str(root)
        used_rg = False

        # 优先借助 ripgrep --files 遵守 .gitignore 规则，避免将构建产物/依赖目录混入结果。
        rg = None if sandbox or getattr(ctx, "audit", None) is None else shutil.which("rg")
        if rg:
            argv = [rg, "--files", "--max-depth", str(depth_limit)]
            if include_hidden:
                argv.append("--hidden")
            for skipped in sorted(_FIND_IGNORED_DIRS):
                argv.extend(["--glob", "!" + skipped + "/**"])
            argv.append(".")
            call = run_external(argv, ctx, tool=self.spec.name,
                                required_level=getattr(ctx, "effective_level", "detect"),
                                timeout=15, cwd=root_str, stream_output=False)
            if call.code in (0, 1):
                used_rg = True
                for raw_rel in (call.stdout or "").splitlines():
                    rel_path = raw_rel.strip().replace("\\", "/")
                    if rel_path.startswith("./"):
                        rel_path = rel_path[2:]
                    if not rel_path:
                        continue
                    fname = rel_path.rsplit("/", 1)[-1]
                    if pat != "*" and not (fnmatch.fnmatch(fname, pat) or fnmatch.fnmatch(rel_path, pat)):
                        continue
                    full = root / rel_path
                    try:
                        st = full.stat()
                        matches.append((st.st_mtime, rel_path, int(st.st_size)))
                    except OSError:
                        matches.append((0.0, rel_path, 0))
                    if len(matches) >= 20_000:
                        truncated = True
                        break

        if not used_rg:
            for cur_dir, dirs, files in os.walk(root_str):
                rel_dir = os.path.relpath(cur_dir, root_str)
                depth = 0 if rel_dir == "." else rel_dir.count(os.sep) + 1
                dirs[:] = sorted(
                    d for d in dirs
                    if d not in _FIND_IGNORED_DIRS and (include_hidden or not d.startswith("."))
                    and (not sandbox or sandbox.visible(Path(cur_dir) / d))
                )
                if depth >= depth_limit:
                    dirs[:] = []
                for fname in sorted(files):
                    if not include_hidden and fname.startswith("."):
                        continue
                    rel_path = fname if rel_dir == "." else f"{rel_dir}/{fname}".replace("\\", "/")
                    if not (fnmatch.fnmatch(fname, pat) or fnmatch.fnmatch(rel_path, pat)):
                        continue
                    full = Path(cur_dir) / fname
                    if sandbox and not sandbox.visible(full):
                        continue
                    try:
                        st = full.stat()
                        matches.append((st.st_mtime, rel_path, int(st.st_size)))
                    except OSError:
                        matches.append((0.0, rel_path, 0))
                    if len(matches) >= 20_000:
                        truncated = True
                        break
                if truncated:
                    break

        matches.sort(key=lambda item: (-item[0], item[1]))
        if len(matches) > max_items:
            truncated = True
            matches = matches[:max_items]
        rows = [{"path": rel, "bytes": size} for _, rel, size in matches]
        return ToolResult(
            summary=f"找到 {len(rows)} 个文件（模式 {pat}）" + ("，结果已截断" if truncated else ""),
            data={"root": str(root), "pattern": pat, "files": rows, "truncated": truncated},
        )


from .git import WorkspaceGit
from .search import WorkspaceSearch


TOOLS = [
    TerminalExec(),
    WorkspaceRead(),
    WorkspaceReadMany(),
    WorkspaceWrite(),
    WorkspaceEdit(),
    WorkspaceEditMany(),
    WorkspaceFind(),
    WorkspaceSearch(),
    WorkspaceGit(),
]
