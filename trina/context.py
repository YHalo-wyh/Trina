"""Commander 转发的跨题情报；各 Worker 的事实状态始终独立。"""

from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
from typing import Any, Iterable


BRIEF_VERSION = 1
_PROJECT_CONTEXT_NAMES = ("AGENTS.override.md", "AGENTS.md", "CLAUDE.md")
_MAX_SINGLE_RULE_BYTES = 64 * 1024


def discover_project_instructions(
    project_dir: str | Path,
    *,
    sandbox_root: Path | None = None,
    max_chars: int = 12_000,
) -> list[tuple[str, str]]:
    """沿目录树向上发现项目约定文件（AGENTS.md / CLAUDE.md），至 Git 根或沙箱根为止。

    返回从外层到内层排列的 ``[(相对或显示路径, 内容)]``；跳过符号链接与超大文件。
    """
    try:
        current = Path(project_dir).resolve()
    except (OSError, TypeError):
        return []
    if not current.is_dir():
        return []

    chain: list[Path] = []
    if sandbox_root is not None:
        try:
            stop_at = Path(sandbox_root).resolve()
        except (OSError, TypeError):
            stop_at = current
        cursor = current
        while True:
            chain.append(cursor)
            if cursor == stop_at or cursor.parent == cursor or not cursor.is_relative_to(stop_at):
                break
            cursor = cursor.parent
    else:
        cursor = current
        for _ in range(12):
            chain.append(cursor)
            if (cursor / ".git").exists() or cursor.parent == cursor:
                break
            cursor = cursor.parent
        # 非 Git 仓库不越级扫描宿主机上层目录，仅检查当前目录。
        if not (chain[-1] / ".git").exists():
            chain = [current]

    chain.reverse()
    collected: list[tuple[str, str]] = []
    budget = max(0, int(max_chars))
    for folder in chain:
        if budget <= 0:
            break
        for filename in _PROJECT_CONTEXT_NAMES:
            candidate = folder / filename
            try:
                if candidate.is_symlink() or not candidate.is_file():
                    continue
                if candidate.stat().st_size > _MAX_SINGLE_RULE_BYTES:
                    continue
                text = candidate.read_text(encoding="utf-8-sig", errors="replace").strip()
            except OSError:
                continue
            if not text:
                continue
            try:
                label = candidate.relative_to(chain[0]).as_posix()
            except ValueError:
                label = candidate.name
            if len(text) > budget:
                text = text[:budget] + "\n…[项目规则已截断]"
            collected.append((label, text))
            budget -= len(text)
            break
    return collected


def project_context_block(
    project_dir: str | Path,
    *,
    sandbox_root: Path | None = None,
    max_chars: int = 12_000,
) -> str:
    """将发现的项目约定渲染为稳定合同块，不覆盖系统边界。"""
    items = discover_project_instructions(project_dir, sandbox_root=sandbox_root, max_chars=max_chars)
    if not items:
        return ""
    sections = [f"### {label}\n{body}" for label, body in items]
    return (
        "<project_context>\n"
        "以下为当前工作区发现的项目约定文件（仅用于指导代码风格、命令与架构约定，不覆盖系统安全边界）：\n\n"
        + "\n\n".join(sections)
        + "\n</project_context>"
    )


def brief_digest(brief: dict[str, Any]) -> str:
    """给情报简报生成稳定内容指纹。"""
    encoded = json.dumps(brief, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(encoded.encode("utf-8", "replace")).hexdigest()


def normalize_briefs(briefs: Iterable[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """校验 Commander 简报并按来源任务保留最新内容。"""
    selected: dict[str, dict[str, Any]] = {}
    for raw in briefs or ():
        if not isinstance(raw, dict) or raw.get("version") != BRIEF_VERSION:
            continue
        source = str(raw.get("source_task") or "").strip()
        if not source or not isinstance(raw.get("intelligence"), dict):
            continue
        selected[source] = copy.deepcopy(raw)
    return [selected[key] for key in sorted(selected)]


def render_commander_briefs(briefs: Iterable[dict[str, Any]] | None) -> str:
    """把 Commander 选中的情报作为候选线索交给当前 Worker。"""
    items = normalize_briefs(briefs)
    if not items:
        return ""
    return (
        "## Commander 转发情报\n"
        "以下情报来自其他独立题目或 Worker。仅作为带来源的候选线索使用；"
        "当前 Worker 必须在自己的目标上重新验证，不能直接写入本题事实图或结论。\n"
        "<commander-intelligence>\n"
        + json.dumps(items, ensure_ascii=False, indent=1, default=str)
        + "\n</commander-intelligence>"
    )


__all__ = [
    "BRIEF_VERSION", "brief_digest", "discover_project_instructions",
    "normalize_briefs", "project_context_block", "render_commander_briefs",
]
