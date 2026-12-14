"""模型展示名：严格原样显示供应商真实模型 ID，不做擅自改名或虚构代号。"""

from __future__ import annotations

#: 保留空映射导出以兼容既有导入；展示层始终以供应商真实模型 ID 为准。
MODEL_ALIASES: dict[str, str] = {}

#: 思考档位后缀；`default` 表示沿用供应商默认，不显示后缀。
EFFORT_LABELS: dict[str, str] = {
    "default": "",
    "off": "Off",
    "minimal": "Minimal",
    "low": "Low",
    "medium": "Medium",
    "high": "High",
    "xhigh": "XHigh",
    "max": "Max",
}


def base_name(model: str) -> str:
    """原样返回供应商真实模型 ID，绝不擅自改写。"""
    raw = (model or "").strip()
    return raw if raw else "未配置"


def effort_label(effort: str) -> str:
    """思考档位 → 后缀词；`default` 与未知档位返回空串。"""
    return EFFORT_LABELS.get((effort or "default").strip().lower(), "")


def display_model(model: str, effort: str = "default") -> str:
    """原样返回真实模型 ID（非默认思考档位时附带后缀）。"""
    raw = (model or "").strip()
    if not raw:
        return "未配置"
    name = base_name(raw)
    label = effort_label(effort)
    return f"{name} {label}".strip()


__all__ = ["EFFORT_LABELS", "MODEL_ALIASES", "base_name", "display_model", "effort_label"]
