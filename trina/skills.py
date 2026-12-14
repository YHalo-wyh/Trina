"""轻量级 SKILL.md 发现与渐进式加载引擎。

扫描顺序（高优先级覆盖同名低优先级）：
1. 环境变量 ``TRINA_SKILL_DIRS``（系统路径分隔符分隔）
2. 项目本地 ``.trina/skills/``
3. 用户全局 ``~/.trina/skills/``
4. 仓库 / 包内置 ``skills/``

渐进式披露原则：发现阶段仅解析 frontmatter（name/description）与子文档列表，
不把整套技能正文塞入全局 system；模型或用户按需调用 ``read_skill`` / ``/skill`` 展开。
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
        path = Path(raw).expanduser().resolve()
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
    add("project", base_project / ".trina" / "skills")
    add("user", Path.home() / ".trina" / "skills")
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
    for idx in range(1, min(len(lines), 80)):
        if lines[idx].strip() == "---":
            end_idx = idx
            break
    if end_idx < 0:
        return {}, text
    header_raw = "\n".join(lines[1:end_idx])
    body = "\n".join(lines[end_idx + 1:]).lstrip("\r\n")
    try:
        parsed = yaml.safe_load(header_raw)
    except yaml.YAMLError:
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
            rel = path.relative_to(skill_dir).as_posix()
        except ValueError:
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
        if not root.is_dir():
            continue
        for child in sorted(root.iterdir()):
            if not child.is_dir():
                continue
            skill_file = child / "SKILL.md"
            if not skill_file.is_file():
                continue
            try:
                raw = skill_file.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            meta, body = _parse_frontmatter(raw)
            name = str(meta.get("name") or child.name).strip()
            if not name or name in found:
                continue
            description = str(meta.get("description") or "").strip() or _fallback_description(body)
            found[name] = SkillEntry(
                name=name,
                description=description,
                root=child.resolve(),
                skill_file=skill_file.resolve(),
                source=source,
                docs=_list_subdocs(child.resolve()),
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
    doc_rel = doc.strip()
    if not doc_rel or doc_rel.lower() == "skill.md":
        target_path = entry.skill_file
    else:
        rel_path = Path(doc_rel)
        if rel_path.is_absolute() or ".." in rel_path.parts:
            raise ValueError(f"技能 {target_name!r} 拒绝越界路径 {doc_rel!r}")
        candidate = (entry.root / rel_path).resolve()
        if not candidate.is_relative_to(entry.root) or not candidate.is_file():
            raise ValueError(f"技能 {target_name!r} 下不存在合法参考文档 {doc_rel!r}")
        target_path = candidate
    content = target_path.read_text(encoding="utf-8", errors="replace")
    truncated = len(content) > max_chars
    return entry, content[:max_chars], truncated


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
    "skill_search_roots",
    "skills_index_block",
]
