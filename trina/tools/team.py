"""只挂载到本地编程子会话的文件、任务、消息与约定工具。"""
from __future__ import annotations

import hashlib
import threading
from dataclasses import dataclass, field, replace
from typing import Any

from ..team_board import TeamBoard
from ..team_git import TeamGit
from .registry import ParamSpec, Tool, ToolRegistry, ToolResult, ToolSpec
from .workspace import WorkspaceEdit, WorkspaceRead, WorkspaceWrite


@dataclass
class Session:
    board: TeamBoard
    claim: dict
    repo: TeamGit
    files: list[str]
    reads: set[str] = field(default_factory=set)
    digests: dict[str, str] = field(default_factory=dict)
    versions: dict[str, int] = field(default_factory=dict)
    proposals: dict[str, str] = field(default_factory=dict)
    check: tuple[str, ...] = ()
    lock: threading.Lock = field(default_factory=threading.Lock, repr=False, compare=False)

    def fact(self, key: str) -> dict:
        if not key.strip() or len(key) > 120:
            raise ValueError("约定名长度需要 1–120")
        fact = self.board.fact(self.claim, key)
        with self.lock:
            self.versions.setdefault(key, fact["rev"])
        return fact

    def context(self) -> dict:
        return {**self.board.context(self.claim), "facts": {key: self.fact(key) for key in self.claim["watch"]}}

    def search(self, query: str, offset: int) -> dict:
        """逐页搜索普通文本。只把返回的命中加入读集，避免把无关文件设成依赖。"""
        if not query.strip() or len(query) > 500:
            raise ValueError("搜索需要 1–500 字符的非空文本")
        names = list(dict.fromkeys([*self.files, *self.claim["files"]]))
        matches, scanned, size, skipped = [], 0, 0, 0
        while offset < len(names) and scanned < 500 and size < 8_000_000 and len(matches) < 30:
            name = names[offset]
            offset += 1
            scanned += 1
            try:
                path = self.repo.file(name)
                if not path.is_file() or path.stat().st_size > 1_000_000:
                    skipped += 1
                    continue
                raw = path.read_bytes()
                size += len(raw)
                if b"\x00" in raw:
                    skipped += 1
                    continue
                lines = raw.decode("utf-8").splitlines()
            except (ValueError, OSError):
                skipped += 1
                continue
            for number, line in enumerate(lines, 1):
                at = line.find(query)
                if at >= 0:
                    matches.append({"path": name, "line": number, "text": line[max(0, at - 80):at + 180]})
                    with self.lock:
                        self.reads.add(name)
                    break
        return {"matches": matches, "next_offset": offset if offset < len(names) else None,
                "scanned": scanned, "skipped": skipped}


class TeamFile(Tool):
    """复用现有文件编辑实现，所有入口在解析绝对路径前先绑定工作树。"""

    def __init__(self, delegate: Tool):
        self.delegate = delegate
        params = {k: v for k, v in delegate.spec.params.items() if k != "root"}
        params["path"] = ParamSpec("str", "当前工作树的相对文件名")
        self.spec = replace(delegate.spec, params=params)

    def run(self, ctx, path: str, **kwargs: Any) -> ToolResult:
        session: Session = ctx.extra["team_session"]
        writing = self.spec.name != "workspace_read"
        if writing and (session.claim["role"] != "write" or path not in session.claim["files"]):
            raise ValueError("只能修改分配给此写任务的文件")
        resolved = session.repo.file(path, write=writing)
        if writing:
            if resolved.is_file():
                seen = session.digests.get(path)
                if self.spec.name == "workspace_write" and not seen:
                    raise ValueError("覆盖已有文件前需要先 read；局部变更请用 edit")
                if resolved.stat().st_size > 1_000_000:
                    raise ValueError("文件过大，不能作为文本改写")
                if seen and hashlib.sha256(resolved.read_bytes()).hexdigest() != seen:
                    raise ValueError("文件自上次读取后已变化，请重新 read")
            elif path in session.digests:
                raise ValueError("原文件已移除，停止写入")
            temp = resolved.with_name(resolved.name + ".trina-tmp")
            if temp.exists() or temp.is_symlink():
                raise ValueError("临时文件路径已占用")
        elif path not in session.files and path not in session.claim["files"]:
            raise ValueError("只能读取基线或本任务的文件")
        original = resolved.stat() if not writing else None
        result = self.delegate.run(ctx, path=str(resolved), **kwargs)
        if result.ok:
            result.data["path"] = path
            digest = hashlib.sha256(resolved.read_bytes()).hexdigest()
            if not writing:
                current = resolved.stat()
                if (current.st_mtime_ns, current.st_size, current.st_ino) != (
                        original.st_mtime_ns, original.st_size, original.st_ino):
                    raise ValueError("读取过程中文件发生变化，请重新 read")
                lines = result.data["text"].splitlines()
                if len(result.data["text"]) > 16000:
                    selected = []
                    size = 0
                    for line in lines:
                        if selected and size + len(line) > 16000:
                            break
                        selected.append(line[:16000])
                        size += len(line) + 1
                    result.data.update(text="\n".join(selected), truncated=True)
                    lines = selected
                end = kwargs.get("start_line", 1) + len(lines) - 1
                result.data["next_line"] = end + 1 if end < result.data["total_lines"] else None
                with session.lock:
                    session.reads.add(path)
                    session.digests[path] = digest
            else:
                with session.lock:
                    session.digests[path] = digest
        return result


class TeamTask(Tool):
    spec = ToolSpec(
        name="task", category="workspace", action_level="detect", read_only=True,
        summary="查看依赖摘要、筛选文件名或定位源码",
        params={"action": ParamSpec("str", "context 依赖，files 文件名，search 每个文件首条匹配", enum=["context", "files", "search"]),
                "query": ParamSpec("str", "文件名子串或源码原文", required=False, default=""),
                "offset": ParamSpec("int", "续查用上页 next_offset", required=False, default=0)})

    def run(self, ctx, action, query="", offset=0):
        session: Session = ctx.extra["team_session"]
        if action == "context":
            return ToolResult(data=session.context())
        if offset < 0:
            raise ValueError("offset 不能为负")
        if action == "search":
            return ToolResult(data=session.search(query, offset))
        names = [f for f in session.files if query.casefold() in f.casefold()]
        return ToolResult(data={"files": names[offset:offset + 100], "total": len(names),
                                "next_offset": offset + 100 if offset + 100 < len(names) else None})


class TeamAgent(Tool):
    spec = ToolSpec(
        name="agent", category="workspace", action_level="verify", summary="给同计划任务发消息、收取消息或确认已读",
        params={"action": ParamSpec("str", "操作", enum=["send", "inbox", "ack"]),
                "to": ParamSpec("str", "任务 id", required=False, default=""),
                "body": ParamSpec("str", "正文", required=False, default=""),
                "seq": ParamSpec("int", "确认的消息编号", required=False, default=0)})

    def run(self, ctx, action, to="", body="", seq=0):
        session: Session = ctx.extra["team_session"]
        if (action == "send" and not to) or (action == "ack" and seq < 1):
            raise ValueError("发送需要收件人，确认需要消息编号")
        messages = session.board.message(session.claim, to=to if action == "send" else "",
                                         body=body, ack=seq if action == "ack" else 0)
        return ToolResult(data={"unread": messages})


class TeamMemory(Tool):
    spec = ToolSpec(
        name="memory", category="workspace", action_level="verify", summary="读版本化约定，或提出随验收生效的改动",
        params={"action": ParamSpec("str", "操作", enum=["get", "propose"]),
                "key": ParamSpec("str", "约定名"),
                "value": ParamSpec("str", "提议的新值", required=False, default=""),
                "rev": ParamSpec("int", "提议所依据的版本，新建用 0", required=False, default=0)})

    def run(self, ctx, action, key, value="", rev=0):
        session: Session = ctx.extra["team_session"]
        fact = session.fact(key)
        if action == "propose":
            if not 0 < len(value.strip()) <= 4000 or rev != fact["rev"] or rev != session.versions[key]:
                raise ValueError("约定版本已变化或内容长度不在 1–4000")
            session.proposals[key] = value
        return ToolResult(data={**fact, "proposal": session.proposals.get(key)})


class TeamCheck(Tool):
    """允许写 Worker 在隔离工作树内运行用户预设的 --check 验收命令自测，禁止注入任意命令。"""

    spec = ToolSpec(
        name="check", category="workspace", action_level="exploit",
        summary="在当前隔离工作树运行任务预设的验收检查命令，确认测试通过后再交付",
        params={
            "timeout": ParamSpec("float", "最长秒数（默认 120）", required=False, default=120),
        },
    )

    def run(self, ctx, timeout=120):
        session: Session = ctx.extra["team_session"]
        if session.claim["role"] != "write" or not session.check:
            raise ValueError("当前任务未开启工作树自测")
        if not 0 < float(timeout) <= 300:
            raise ValueError("timeout 必须在 (0,300] 内")
        from ..command_output import command_excerpt
        from .external import run_external

        res = run_external(
            list(session.check), ctx, tool="team.check", required_level="exploit",
            timeout=float(timeout), cwd=str(session.repo.tree), stream_output=False,
        )
        combined = "\n".join(part for part in (res.error, res.stdout, res.stderr) if part).strip()
        excerpt = command_excerpt(combined, 12_000)
        return ToolResult(
            ok=res.ok,
            summary=f"自测通过（exit={res.code}）" if res.ok else f"自测失败（exit={res.code}）",
            error="" if res.ok else (res.error or f"退出码 {res.code}"),
            data={"exit_code": res.code, "output": excerpt, "seconds": round(res.duration, 3)},
        )


TOOLS: list[Tool] = [TeamFile(WorkspaceRead()), TeamFile(WorkspaceEdit()), TeamFile(WorkspaceWrite()),
                     TeamTask(), TeamAgent(), TeamMemory(), TeamCheck()]


def registry(role: str, shared: bool, *, allow_check: bool = False) -> ToolRegistry:
    from . import build_registry

    source = build_registry(["team"])
    allowed = {"workspace_read", "task"}
    if role == "write":
        allowed.update({"workspace_write", "workspace_edit"})
        if allow_check:
            allowed.add("check")
    if shared and role != "review":
        allowed.update({"agent", "memory"})
    return ToolRegistry(source.get(name) for name in sorted(allowed))
