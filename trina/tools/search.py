"""工作区文本检索：优先 ripgrep，缺失时使用有界 Python 降级。"""
from __future__ import annotations

import fnmatch
import json
import os
from pathlib import Path
import shutil

from .external import run_external
from .registry import ParamSpec, Tool, ToolResult, ToolSpec
from ..native_tools import native_search


_SKIP_DIRS = {".git", ".hg", ".svn", ".venv", "node_modules", "__pycache__"}
_MAX_FILE_BYTES = 2 * 1024 * 1024


def _root(ctx, raw: str) -> Path:
    if not raw or "\x00" in raw:
        raise ValueError("path 不能为空且不能包含 NUL")
    from .workspace import _path
    resolved = _path(ctx, raw)
    if not resolved.is_dir():
        raise ValueError("检索路径不存在或不是目录")
    return resolved


def _matches_globs(path: Path, globs: list[str]) -> bool:
    rendered = path.as_posix()
    return not globs or any(fnmatch.fnmatch(rendered, pattern) or fnmatch.fnmatch(path.name, pattern)
                            for pattern in globs)


def _python_search(root: Path, query: str, *, globs: list[str], case_sensitive: bool,
                   fixed: bool, hidden: bool, max_results: int, sandbox=None,
                   context_lines: int = 0, files_only: bool = False) -> list[dict]:
    """无 rg 时的有界降级；跳过大文件、二进制和依赖目录，支持上下文行与仅列文件名。"""
    import re

    flags = 0 if case_sensitive else re.IGNORECASE
    pattern = re.compile(re.escape(query) if fixed else query, flags)
    matches: list[dict] = []
    for current, dirs, files in os.walk(root):
        base = Path(current)
        dirs[:] = [name for name in dirs if name not in _SKIP_DIRS and (hidden or not name.startswith("."))
                   and (not sandbox or sandbox.visible(base / name))]
        for name in files:
            if len(matches) >= max_results:
                return matches
            if not hidden and name.startswith("."):
                continue
            path = base / name
            if sandbox and not sandbox.visible(path):
                continue
            relative = path.relative_to(root)
            if not _matches_globs(relative, globs):
                continue
            try:
                if path.stat().st_size > _MAX_FILE_BYTES:
                    continue
                raw = path.read_bytes()
                if b"\x00" in raw[:8192]:
                    continue
                text = raw.decode("utf-8", errors="replace")
            except OSError:
                continue
            lines = text.splitlines()
            for idx, line in enumerate(lines):
                line_no = idx + 1
                found = pattern.search(line) if files_only else None
                if files_only:
                    if found:
                        matches.append({"path": relative.as_posix(), "line": line_no,
                                        "column": found.start() + 1, "text": line[:1000]})
                        break
                    continue
                for hit in pattern.finditer(line):
                    entry: dict = {"path": relative.as_posix(), "line": line_no,
                                   "column": hit.start() + 1, "text": line[:1000]}
                    if context_lines > 0:
                        before = lines[max(0, idx - context_lines):idx]
                        after = lines[idx + 1:idx + 1 + context_lines]
                        entry["before"] = [row[:500] for row in before]
                        entry["after"] = [row[:500] for row in after]
                    matches.append(entry)
                    if len(matches) >= max_results:
                        return matches
    return matches


def _parse_rg_json(stdout: str, root: Path, max_results: int) -> list[dict]:
    matches: list[dict] = []
    pending_before: list[tuple[str, int, str]] = []
    last_match: dict | None = None
    for line in stdout.splitlines():
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            continue
        kind = record.get("type")
        if kind == "begin":
            pending_before.clear()
            last_match = None
            continue
        if kind not in {"match", "context"}:
            continue
        data = record.get("data", {})
        raw_path = str((data.get("path") or {}).get("text", ""))
        path = Path(raw_path)
        if path.is_absolute():
            try:
                raw_path = path.relative_to(root).as_posix()
            except ValueError:
                raw_path = path.as_posix()
        else:
            raw_path = path.as_posix()
        text = str((data.get("lines") or {}).get("text", "")).rstrip("\r\n")[:1000]
        line_no = int(data.get("line_number") or 0)
        if kind == "context":
            if last_match is not None and last_match["path"] == raw_path and line_no > last_match["line"]:
                last_match.setdefault("after", []).append(text[:500])
            else:
                pending_before.append((raw_path, line_no, text[:500]))
            continue
        submatches = data.get("submatches") or [{}]
        before = [row for p, ln, row in pending_before if p == raw_path and ln < line_no]
        pending_before.clear()
        for submatch in submatches:
            entry: dict = {"path": raw_path, "line": line_no,
                           "column": int(submatch.get("start") or 0) + 1, "text": text}
            if before:
                entry["before"] = list(before)
            matches.append(entry)
            last_match = entry
            if len(matches) >= max_results:
                return matches
    return matches


def _render_matches(matches: list[dict], *, files_only: bool = False) -> str:
    if files_only:
        return "\n".join(dict.fromkeys(item["path"] for item in matches))
    lines: list[str] = []
    for item in matches:
        before = item.get("before") or []
        for idx, row in enumerate(before):
            lines.append(f"{item['path']}:{item['line'] - len(before) + idx}- {row}")
        lines.append(f"{item['path']}:{item['line']}:{item['column']}: {item['text']}")
        for idx, row in enumerate(item.get("after") or [], 1):
            lines.append(f"{item['path']}:{item['line'] + idx}- {row}")
    return "\n".join(lines)


class WorkspaceSearch(Tool):
    spec = ToolSpec(
        name="workspace_search",
        summary="用 ripgrep 在当前项目内检索文本，支持上下文行和仅列文件；rg 缺失时自动有界降级",
        category="workspace",
        action_level="detect",
        read_only=True,
        params={
            "query": ParamSpec("str", "检索文本或正则表达式"),
            "path": ParamSpec("str", "项目内检索目录", required=False, default="."),
            "globs": ParamSpec("list", "可选文件 glob，例如 *.py 或 docs/**", required=False, default=[]),
            "fixed": ParamSpec("bool", "按字面量匹配", required=False, default=False),
            "case_sensitive": ParamSpec("bool", "区分大小写", required=False, default=False),
            "hidden": ParamSpec("bool", "包含隐藏文件，仍排除版本库和依赖目录", required=False, default=False),
            "context_lines": ParamSpec("int", "每处命中前后额外显示的上下文行数（0–10）", required=False, default=0),
            "files_only": ParamSpec("bool", "仅返回包含命中的去重文件路径列表，节省上下文", required=False, default=False),
            "max_results": ParamSpec("int", "最多返回结果数（1–500）", required=False, default=100),
        },
    )

    def run(self, ctx, query, path=".", globs=None, fixed=False, case_sensitive=False,
            hidden=False, context_lines=0, files_only=False, max_results=100):
        try:
            if not isinstance(query, str) or not query or "\x00" in query:
                return ToolResult(ok=False, category="invalid", error="query 不能为空且不能包含 NUL")
            globs = list(globs or [])
            if any(not isinstance(item, str) or not item or "\x00" in item for item in globs):
                return ToolResult(ok=False, category="invalid", error="globs 必须是非空字符串数组")
            limit = int(max_results)
            if not 1 <= limit <= 500:
                return ToolResult(ok=False, category="invalid", error="max_results 必须在 [1,500] 内")
            ctx_lines = max(0, min(int(context_lines), 10))
            root = _root(ctx, path)
            sandbox = getattr(ctx.config, "sandbox_session", None)
            rg = None if sandbox else shutil.which("rg")
            if rg:
                if files_only:
                    argv = [rg, "--files-with-matches", "--max-filesize", "2M", "--no-messages"]
                else:
                    argv = [rg, "--json", "--max-filesize", "2M", "--max-columns", "1000",
                            "--max-columns-preview", "--no-messages"]
                    if ctx_lines > 0:
                        argv.extend(["-C", str(ctx_lines)])
                argv += ["--fixed-strings"] if fixed else []
                argv += ["--case-sensitive"] if case_sensitive else ["--ignore-case"]
                argv += ["--hidden"] if hidden else []
                for pattern in globs:
                    argv.extend(["--glob", pattern])
                for skipped in sorted(_SKIP_DIRS):
                    argv.extend(["--glob", "!" + skipped + "/**"])
                argv.extend(["--", query, "."])
                call = run_external(argv, ctx, tool=self.spec.name, required_level=ctx.effective_level,
                                    timeout=20, cwd=str(root), stream_output=False)
                # rg: 0=命中，1=无命中，其他为执行错误。
                if call.code not in (0, 1):
                    return ToolResult(ok=False, error=call.error or call.stderr or f"rg 退出码 {call.code}",
                                      command=call.command, data={"exit_code": call.code, "engine": "ripgrep"})
                if files_only:
                    files = []
                    for row in (call.stdout or "").splitlines():
                        rel = row.strip().replace("\\", "/")
                        if rel.startswith("./"):
                            rel = rel[2:]
                        if rel:
                            files.append(rel)
                        if len(files) >= limit:
                            break
                    matches = [{"path": item, "line": 0, "column": 0, "text": ""} for item in files]
                else:
                    matches = _parse_rg_json(call.stdout or "", root, limit)
                engine, command = "ripgrep", call.command
            else:
                try:
                    matches = _python_search(
                        root, query, globs=globs, case_sensitive=bool(case_sensitive),
                        fixed=bool(fixed), hidden=bool(hidden), max_results=limit, sandbox=sandbox,
                        context_lines=ctx_lines, files_only=bool(files_only),
                    )
                except Exception as exc:  # 正则错误等输入问题
                    return ToolResult(ok=False, category="invalid", error=str(exc))
                engine, command = "python", ""
            rendered = _render_matches(matches, files_only=bool(files_only))
            data: dict = {
                "engine": engine, "root": str(root), "matches": matches,
                "text": rendered, "truncated": len(matches) >= limit,
            }
            if files_only:
                data["files"] = list(dict.fromkeys(item["path"] for item in matches))
            return ToolResult(summary=f"{engine} 检索完成，命中 {len(matches)} 处", command=command, data=data)
        except (OSError, ValueError) as exc:
            return ToolResult(ok=False, category="invalid", error=str(exc))


TOOLS = [WorkspaceSearch()]
