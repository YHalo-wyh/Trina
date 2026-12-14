"""ToolSpec → JSON Schema：把注册表里的工具声明翻译成模型原生 Tool Calling 用的 schema。

设计约束
--------
* **唯一数据源**：schema 只从 ``ToolSpec`` 推导，不维护第二份工具清单。
  改了工具声明，原生协议自动跟着变，不存在"schema 与实际执行不一致"。
* **只描述不执行**：本模块不调用任何工具；执行仍然只有
  ``ToolRegistry.execute()`` 一条路径（见 :mod:`trina.tools.registry`）。
* **finish 是控制面**：原生协议没有 ``final``，用一个 ``finish`` 工具表达"我要收尾"。
  它由 Agent 拦截，**永不进入注册表**，因此不构成第二条执行路径。

OpenAI / DeepSeek 兼容格式::

    {"type": "function",
     "function": {"name": "...", "description": "...",
                  "parameters": {"type": "object", "properties": {...}, "required": [...]}}}
"""

from __future__ import annotations

import json
from typing import Any

from ..tool_names import public_tool_name
from .registry import ParamSpec, ToolSpec

#: ParamSpec.type → JSON Schema type
TYPE_MAP = {
    "str": "string",
    "int": "integer",
    "float": "number",
    "bool": "boolean",
    "list": "array",
    "dict": "object",
}

#: 原生协议里代表"收尾"的控制面工具名（不是真工具）
FINISH_TOOL_NAME = "finish"

FINISH_SCHEMA: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": FINISH_TOOL_NAME,
        "description": (
            "结束本次任务并给出结论。只有在目标要求全部满足、或确认无法继续时才调用。"
            "调用后不会再执行任何工具。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "status": {
                    "type": "string",
                    "enum": ["success", "partial", "failed"],
                    "description": "任务结论；success 需要已有工具证据支撑",
                },
                "summary": {"type": "string", "description": "结论摘要，包含已验证的事实"},
            },
            "required": ["status", "summary"],
            "additionalProperties": False,
        },
    },
}


def param_schema(spec: ParamSpec, *, compact: bool = False) -> dict[str, Any]:
    """单个参数 → JSON Schema 片段。

    ``enum``/``default``/``example`` 都保留，让模型看到可选值而不是靠猜；
    ``bool`` 的 default 用 ``false`` 也要写出来（否则模型倾向于省略）。
    """
    node: dict[str, Any] = {"type": TYPE_MAP.get(spec.type, "string")}
    bits = [] if compact else ([spec.description] if spec.description else [])
    if spec.enum:
        node["enum"] = list(spec.enum)
        bits.append("取值: " + " | ".join(str(item) for item in spec.enum))
    if spec.default is not None:
        node["default"] = spec.default
        bits.append(f"默认 {spec.default!r}")
    if spec.example is not None and not compact:
        node["examples"] = [spec.example]
    if bits:
        node["description"] = "；".join(bits)
    return node


def function_schema(spec: ToolSpec, *, compact: bool = False) -> dict[str, Any]:
    """一个 ``ToolSpec`` → OpenAI function 定义。"""
    properties = {name: param_schema(param, compact=compact) for name, param in spec.params.items()}
    properties["_depends_on"] = {
        "type": "array", "items": {"type": "integer", "minimum": 1},
        "description": "本轮前序调用编号；依赖失败则跳过" if compact else "可选：依赖本轮前序工具调用的1基编号；依赖失败则不执行，执行器消费该字段",
    }
    required = [name for name, param in spec.params.items() if param.required]
    parameters: dict[str, Any] = {
        "type": "object",
        "properties": properties,
        "additionalProperties": False,
    }
    if required:
        parameters["required"] = required
    description = spec.summary
    if compact:
        description = description.split("；", 1)[0][:120]
    if spec.notes and not compact:
        description = f"{description}（{spec.notes}）"
    return {
        "type": "function",
        "function": {
            "name": public_tool_name(spec.name),
            "description": description,
            "parameters": parameters,
        },
    }


def tool_schemas(
    registry: Any,
    *,
    include: Any = None,
    exclude: Any = (),
    include_finish: bool = True,
    compact: bool = False,
) -> list[dict[str, Any]]:
    """注册表 → 原生工具 schema 列表。

    ``include`` 给出白名单时只导出这些工具（阶段裁剪用），``exclude`` 优先。
    """
    allowed = {registry.resolve_name(name) for name in include} if include is not None else None
    blocked = {registry.resolve_name(name) for name in exclude}
    rows: list[dict[str, Any]] = []
    for name in registry.names():
        if allowed is not None and name not in allowed:
            continue
        if name in blocked:
            continue
        tool = registry.get(name)
        if tool is None:
            continue
        rows.append(function_schema(tool.spec, compact=compact))
    if include_finish:
        rows.append(json.loads(json.dumps(FINISH_SCHEMA)))
    return rows


def parse_arguments(raw: Any) -> tuple[dict[str, Any], str]:
    """解析工具调用参数。

    原生协议给的是 JSON 字符串，但不同供应商会给出 ``{}``、空串、甚至已经是 dict。
    返回 ``(params, error)``；``error`` 非空时调用方应按协议错误处理，不要执行。
    """
    if isinstance(raw, dict):
        return dict(raw), ""
    text = str(raw or "").strip()
    if not text:
        return {}, ""
    try:
        value = json.loads(text)
    except (json.JSONDecodeError, TypeError, ValueError) as exc:
        return {}, f"参数不是合法 JSON：{exc}"
    if not isinstance(value, dict):
        return {}, f"参数必须是 JSON 对象，得到 {type(value).__name__}"
    return value, ""


def schema_signature(schemas: list[dict[str, Any]]) -> str:
    """schema 内容指纹（顺序无关），用于审计"这一步用了哪版工具定义"。"""
    import hashlib

    canonical = json.dumps(schemas, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]


class FrozenToolSchemas:
    """会话级工具 Schema 字节冻结器（对标 OMP SentToolDefinitions）。

    已发送给模型的工具定义在会话周期内保持原顺序与字节结构不变：
    后续撤回工具只更新 ``tool_allowlist`` 由 ``ToolRegistry`` 在执行层拦截，
    不在 wire 层删改 ``tools`` 列表，避免打碎供应商 System+Tools KV 前缀缓存；
    仅当动态挂载此前未声明过的新工具时才在 ``finish`` 前追加。
    """

    def __init__(self) -> None:
        self._ordered_names: list[str] = []
        self._definitions: dict[str, dict[str, Any]] = {}
        self._finish: dict[str, Any] | None = None

    @staticmethod
    def _tool_name(entry: dict[str, Any]) -> str:
        fn = entry.get("function") if isinstance(entry.get("function"), dict) else {}
        return str(fn.get("name") or "")

    def freeze(self, schemas: list[dict[str, Any]] | None) -> list[dict[str, Any]] | None:
        if schemas is None:
            return None
        include_finish = False
        for entry in schemas:
            name = self._tool_name(entry)
            if not name:
                continue
            if name == FINISH_TOOL_NAME:
                include_finish = True
                if self._finish is None:
                    self._finish = json.loads(json.dumps(entry))
                continue
            if name not in self._definitions:
                self._ordered_names.append(name)
                self._definitions[name] = json.loads(json.dumps(entry))
        rows = [json.loads(json.dumps(self._definitions[name])) for name in self._ordered_names]
        if include_finish or self._finish is not None:
            rows.append(json.loads(json.dumps(self._finish or FINISH_SCHEMA)))
        return rows


__all__ = [
    "FINISH_SCHEMA",
    "FINISH_TOOL_NAME",
    "FrozenToolSchemas",
    "TYPE_MAP",
    "function_schema",
    "param_schema",
    "parse_arguments",
    "schema_signature",
    "tool_schemas",
]
