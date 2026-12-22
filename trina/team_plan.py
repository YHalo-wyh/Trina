"""本地编程任务的计划校验、关键路径排序和并发约束。"""
from __future__ import annotations

import re
from pathlib import PurePosixPath, PureWindowsPath
from typing import Any

MAX_WORKERS = 4
SLOTS = {"write": MAX_WORKERS, "explore": MAX_WORKERS, "review": 1}


def filename(value: str) -> str:
    """使用可移植的仓库相对文件名，禁止路径别名与 Git 元数据。"""
    if (not isinstance(value, str) or not value or value != PurePosixPath(value).as_posix()
            or any(c in value for c in "\\:*?\"<>|\0\r\n") or PureWindowsPath(value).anchor
            or any(part in {"", ".", ".."} or part.endswith((" ", "."))
                   or part.lower() in {".git", ".gitmodules"} or PureWindowsPath(part).is_reserved()
                   for part in value.split("/"))):
        raise ValueError(f"需要具体的仓库相对文件名: {value!r}")
    return value


def overlap(left: list[str], right: list[str]) -> bool:
    return any(a == b or a.startswith(b + "/") or b.startswith(a + "/")
               for a in map(str.casefold, left) for b in map(str.casefold, right))


def plan(raw: list[dict[str, Any]]) -> tuple[str, list[dict]]:
    if not isinstance(raw, list) or not 1 <= len(raw) <= 64:
        raise ValueError("计划需要 1 到 64 项任务")
    specs: dict[str, dict] = {}
    for task in raw:
        if not isinstance(task, dict) or set(task) - {"id", "goal", "kind", "files", "needs", "watch", "weight"}:
            raise ValueError("任务只接受 id、goal、kind、files、needs、watch 和 weight")
        name, goal = task.get("id"), task.get("goal")
        if not isinstance(name, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,48}", name) or name in specs:
            raise ValueError("任务 id 重复或无效")
        if not isinstance(goal, str) or not goal.strip():
            raise ValueError(f"{name} 缺少目标")
        kind = task.get("kind", "write")
        weight = task.get("weight", 1)
        if kind not in ("write", "explore") or type(weight) is not int or not 1 <= weight <= 10:
            raise ValueError("kind 需要 write/explore，weight 需要 1–10 的整数")
        spec = {"id": name, "goal": goal, "kind": kind, "weight": weight}
        for field in ("files", "needs", "watch"):
            items = task.get(field, [])
            if (not isinstance(items, list) or len(items) > 100
                    or not all(isinstance(x, str) and x.strip() for x in items) or len(items) != len(set(items))):
                raise ValueError(f"{name}.{field} 需要无重复的字符串列表")
            spec[field] = [filename(x) for x in items] if field == "files" else items
        if bool(spec["files"]) != (kind == "write"):
            raise ValueError("写任务必须声明 files，只读任务不能声明写入文件")
        specs[name] = spec

    # 先确定拓扑序，再从叶子向上累计最长路径。保留清单顺序打破同分。
    order: list[str] = []
    while len(order) < len(specs):
        ready = [k for k, v in specs.items() if k not in order and set(v["needs"]) <= set(order)]
        if not ready:
            raise ValueError("计划存在依赖环或未知的依赖")
        order.extend(ready)
    for name in reversed(order):
        specs[name]["priority"] = specs[name]["weight"] + max(
            (s["priority"] for s in specs.values() if name in s["needs"]), default=0)
    tasks = list(specs.values())
    writers = [s for s in tasks if s["kind"] == "write"]
    if not writers:
        mode = "explore"
    elif len(tasks) == 1:
        mode = "single"
    elif (len(writers) == len(tasks) and not any(s["needs"] for s in tasks)
          and not any(overlap(a["files"], b["files"]) for i, a in enumerate(tasks) for b in tasks[:i])):
        mode = "parallel"
    else:
        mode = "team"
    return mode, tasks
