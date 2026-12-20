"""本地编程命令的有界摘要与只读记录。"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

from .text import clean_text


_DIAGNOSTIC = re.compile(
    r"\b(?:fail(?:ed|ure|ures)?|error(?:s)?|traceback|exception|panic|fatal|assertionerror)\b|失败|错误", re.I)
_GAP = "\n… 输出已截断 …\n"
MAX_RECORD_BYTES = 8 * 1024 * 1024


def command_excerpt(text: str, limit: int) -> str:
    """首尾之间留一段诊断，避免长测试日志把中间的报错挤掉。"""
    if len(text) <= limit:
        return text
    if limit < 80:
        return text[-limit:] if limit > 0 else ""
    head = limit // 4
    diagnostic = limit // 3
    tail = limit - head - diagnostic - 2 * len(_GAP)
    match = _DIAGNOSTIC.search(text, head, len(text) - tail)
    if match:
        start = max(head, text.rfind("\n", head, match.start()) + 1, match.start() - diagnostic // 3)
        if start + diagnostic < len(text) - tail:
            return text[:head] + _GAP + text[start:start + diagnostic] + _GAP + text[-tail:]
    return text[:head] + _GAP + text[-(limit - head - len(_GAP)):]


def read_command_record(workspace: Path, evidence_id: str, digest: str) -> tuple[str, str]:
    """只从当前对话目录读取匹配的命令记录。事件里的展示路径不能用来打开文件。"""
    if not re.fullmatch(r"cmd-[a-f0-9]{32}", evidence_id) or not re.fullmatch(r"[a-f0-9]{64}", digest):
        raise ValueError("记录编号或校验值无效")
    root = workspace.resolve(strict=True)
    path = root / (evidence_id + ".json")
    if path.is_symlink() or path.resolve(strict=True).parent != root or not path.is_file():
        raise ValueError("记录路径无效")
    with path.open("rb") as stream:
        raw = stream.read(MAX_RECORD_BYTES + 1)
    if len(raw) > MAX_RECORD_BYTES:
        raise ValueError("记录超过 8 MiB，请在本地打开记录文件")
    if hashlib.sha256(raw).hexdigest() != digest:
        raise ValueError("记录内容已变化")
    data = json.loads(raw)
    if not isinstance(data, dict) or not all(isinstance(data.get(key), str) for key in ("stdout", "stderr")):
        raise ValueError("记录格式无效")
    return clean_text(data["stdout"]), clean_text(data["stderr"])
