"""轻量级 SKILL.md 发现与渐进式加载引擎。

扫描顺序（高优先级覆盖同名低优先级）：
1. 环境变量 ``TRINA_SKILL_DIRS``（系统路径分隔符分隔）
2. 项目内的 .trina、.agents、.claude、.codex 技能目录
3. 用户目录下的 .trina/skills、.agents/skills
4. 仓库 / 包内置 skills/

发现时只读文件开头和参考文档目录。正文由 read_skill 或 /skills 按需展开。
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

import yaml

from .config import PROJECT_ROOT


@dataclass(frozen=True)
class SkillEntry:
    name: str
    description: str
    root: Path
    skill_file: Path
    source: str
    docs: tuple[str, ...] = field(default_factory=tuple)

    def to_dict(self) -> dict[str, object]:
        return {
            "name": self.name,
            "description": self.description,
            "source": self.source,
            "docs": list(self.docs),
            "doc_count": len(self.docs),
        }


def skill_search_roots(
    project_dir: Path | None = None,
    extra_dirs: Iterable[str | Path] | None = None,
) -> list[tuple[str, Path]]:
    """返回按优先级排列的 (source, directory) 列表。"""
    roots: list[tuple[str, Path]] = []
    seen: set[Path] = set()

    def add(source: str, candidate: str | Path) -> None:
        raw = str(candidate).strip()
        if not raw:
            return
        try:
            path = Path(raw).expanduser().resolve()
        except (OSError, RuntimeError):
            return
        if source == "env" and path.name == "SKILL.md" and path.is_file():
            path = path.parent
        if path in seen:
            return
        seen.add(path)
        roots.append((source, path))

    for item in extra_dirs or ():
        add("env", item)
    env_dirs = os.environ.get("TRINA_SKILL_DIRS", "")
    if env_dirs:
        for chunk in env_dirs.split(os.pathsep):
            add("env", chunk)
    base_project = Path(project_dir) if project_dir is not None else Path.cwd()
    for folder in (".trina", ".agents", ".claude", ".codex"):
        add("project", base_project / folder / "skills")
    for folder in (".trina", ".agents"):
        add("user", Path.home() / folder / "skills")
    add("builtin", PROJECT_ROOT / "skills")
    add("builtin", Path(__file__).resolve().parent / "skills")
    return roots


def _parse_frontmatter(text: str) -> tuple[dict[str, object], str]:
    """解析可选 YAML frontmatter，畸形输入安全降级而不抛异常。"""
    if not text.startswith("---"):
        return {}, text
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}, text
    end_idx = -1
    for idx in range(1, len(lines)):
        if lines[idx].rstrip() == "---":
            end_idx = idx
            break
    if end_idx < 0:
        return {}, text
    header_raw = "\n".join(lines[1:end_idx])
    body = "\n".join(lines[end_idx + 1:]).lstrip("\r\n")
    try:
        parsed = yaml.safe_load(header_raw)
    except (yaml.YAMLError, RecursionError, ValueError):
        parsed = {}
    return (parsed if isinstance(parsed, dict) else {}), body


def _fallback_description(body: str) -> str:
    for line in body.splitlines():
        cleaned = line.strip().lstrip("#").strip()
        if cleaned:
            return cleaned[:240]
    return ""


def _list_subdocs(skill_dir: Path) -> tuple[str, ...]:
    docs: list[str] = []
    for path in sorted(skill_dir.rglob("*.md")):
        if path.name.lower() == "skill.md" and path.parent == skill_dir:
            continue
        try:
            if not path.is_file() or not path.resolve().is_relative_to(skill_dir):
                continue
            rel = path.relative_to(skill_dir).as_posix()
        except (OSError, RuntimeError, ValueError):
            continue
        docs.append(rel)
    return tuple(docs)


def discover_skills(
    *,
    project_dir: Path | None = None,
    extra_dirs: Iterable[str | Path] | None = None,
) -> list[SkillEntry]:
    """按优先级扫描所有技能目录，返回去重且按名称排序的技能条目。"""
    found: dict[str, SkillEntry] = {}
    for source, root in skill_search_roots(project_dir=project_dir, extra_dirs=extra_dirs):
        try:
            if not root.is_dir():
                continue
            # 显式路径可以指向技能本身，也可以指向多个技能的父目录。
            single = source == "env" and (root / "SKILL.md").is_file()
            children = [root] if single else sorted(root.iterdir())
        except OSError:
            continue
        for child in children:
            try:
                if not child.is_dir():
                    continue
                child = child.resolve()
                skill_file = (child / "SKILL.md").resolve()
                if not child.is_relative_to(root) or not skill_file.is_relative_to(child) or not skill_file.is_file():
                    continue
                with skill_file.open(encoding="utf-8-sig", errors="replace") as stream:
                    raw = stream.read(16_384)
            except (OSError, RuntimeError):
                continue
            meta, body = _parse_frontmatter(raw)
            name = str(meta.get("name") or child.name).strip()
            if not name or name in found:
                continue
            description = " ".join(str(meta.get("description") or "").split()) or _fallback_description(body) or name
            found[name] = SkillEntry(
                name=name,
                description=description,
                root=child,
                skill_file=skill_file,
                source=source,
                docs=_list_subdocs(child),
            )
    return [found[key] for key in sorted(found)]


def load_skill_doc(
    name: str,
    doc: str = "",
    *,
    project_dir: Path | None = None,
    extra_dirs: Iterable[str | Path] | None = None,
    max_chars: int = 32_000,
) -> tuple[SkillEntry, str, bool]:
    """按名称加载 SKILL.md 或该技能目录下的参考子文档，拒绝路径穿越。"""
    target_name = name.strip()
    if not target_name:
        raise ValueError("技能名称不能为空")
    skills = {item.name: item for item in discover_skills(project_dir=project_dir, extra_dirs=extra_dirs)}
    entry = skills.get(target_name)
    if entry is None:
        raise ValueError(f"未找到技能 {target_name!r}；先用 list_skills 查看可用技能")
    content, truncated = read_skill_file(entry, doc, max_chars=max_chars)
    return entry, content, truncated


def read_skill_file(entry: SkillEntry, doc: str = "", *, max_chars: int = 32_000) -> tuple[str, bool]:
    """复用已发现的条目，读取前重新检查链接，避免切换参考页时重复扫描。"""
    doc_rel = doc.strip() or "SKILL.md"
    rel_path = Path(doc_rel)
    if rel_path.anchor or ".." in rel_path.parts:
        raise ValueError(f"技能 {entry.name!r} 拒绝越界路径 {doc_rel!r}")
    candidate = entry.skill_file if doc_rel.lower() == "skill.md" else entry.root / rel_path
    try:
        target = candidate.resolve()
        if not target.is_relative_to(entry.root) or not target.is_file():
            raise ValueError(f"技能 {entry.name!r} 下不存在合法参考文档 {doc_rel!r}")
        with target.open(encoding="utf-8-sig", errors="replace") as stream:
            content = stream.read(max_chars + 1)
    except (OSError, RuntimeError) as exc:
        raise ValueError(f"无法读取 {entry.name!r} 下的 {doc_rel!r}") from exc
    return content[:max_chars], len(content) > max_chars


def skills_index_block(skills: Iterable[SkillEntry] | None = None) -> str:
    """渲染紧凑的技能目录，用于渐进式披露。"""
    entries = list(skills) if skills is not None else discover_skills()
    if not entries:
        return ""
    lines = ["## 可用技能（按需调用 read_skill 读取详情）"]
    for item in entries:
        brief = item.description.splitlines()[0][:140]
        extra = f"（含 {len(item.docs)} 篇参考）" if item.docs else ""
        lines.append(f"- `{item.name}`{extra}: {brief}")
    return "\n".join(lines)


__all__ = [
    "SkillEntry",
    "discover_skills",
    "load_skill_doc",
    "read_skill_file",
    "skill_search_roots",
    "skills_index_block",
]
