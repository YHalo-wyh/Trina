"""只读技能工具：按需列出并展开 SKILL.md 及专题参考文档。"""
from __future__ import annotations

from ..skills import discover_skills, load_skill_doc
from .registry import ParamSpec, Tool, ToolResult, ToolSpec


class ListSkills(Tool):
    spec = ToolSpec(
        name="list_skills",
        summary="列出当前可用的 SKILL.md 领域技能目录（名称、简介、来源与子文档列表）",
        category="utility",
        action_level="detect",
        read_only=True,
        params={
            "query": ParamSpec("str", "可选关键词筛选（匹配名称或简介）", required=False, default=""),
        },
    )

    def run(self, ctx, query: str = "") -> ToolResult:
        del ctx
        needle = query.strip().casefold()
        entries = [
            item.to_dict()
            for item in discover_skills()
            if not needle or needle in item.name.casefold() or needle in item.description.casefold()
        ]
        return ToolResult(
            summary=f"发现 {len(entries)} 个可用技能",
            data={"skills": entries, "total": len(entries)},
        )


class ReadSkill(Tool):
    spec = ToolSpec(
        name="read_skill",
        summary="按名称读取指定技能的 SKILL.md 正文或其目录下的专题参考文档（渐进式按需加载）",
        category="utility",
        action_level="detect",
        read_only=True,
        params={
            "name": ParamSpec("str", "技能名称（如 ctf-web、ctf-pwn、ctf-crypto、solve-challenge）"),
            "doc": ParamSpec("str", "可选子文档相对路径（如 rsa-attacks.md）；留空读取 SKILL.md", required=False, default=""),
            "max_chars": ParamSpec("int", "最大返回字符数（默认 24000，上限 64000）", required=False, default=24000),
        },
    )

    def run(self, ctx, name: str, doc: str = "", max_chars: int = 24000) -> ToolResult:
        del ctx
        limit = max(500, min(int(max_chars), 64000))
        try:
            entry, content, truncated = load_skill_doc(name, doc, max_chars=limit)
        except ValueError as exc:
            return ToolResult(ok=False, error=str(exc), category="invalid")
        doc_label = doc.strip() or "SKILL.md"
        return ToolResult(
            summary=f"已读取技能 {entry.name}/{doc_label}（{len(content)} 字符）",
            data={
                "name": entry.name,
                "doc": doc_label,
                "source": entry.source,
                "content": content,
                "truncated": truncated,
                "available_docs": list(entry.docs),
            },
        )


TOOLS = [ListSkills(), ReadSkill()]
