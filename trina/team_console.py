"""交互式本地代码协作。普通输入只作为目标，检查命令只从显式命令接收。"""
from __future__ import annotations

import copy
import json
import threading
from pathlib import Path
from typing import Callable

from .config import TrinaConfig
from .team import CodeTeam


class TeamConsole:
    def __init__(self, emit: Callable[[str], None]):
        self.emit = emit
        self.enabled = False
        self.check: list[str] = []
        self.team: CodeTeam | None = None
        self.thread: threading.Thread | None = None
        self._closed = False

    @property
    def running(self) -> bool:
        return self.thread is not None and self.thread.is_alive()

    @property
    def badge(self) -> str:
        if self.running:
            return "团队运行中"
        return "团队模式" if self.enabled else ""

    def close(self) -> None:
        self._closed = True
        self.enabled = False
        self.check = []
        if self.running and self.team:
            self.team.pause()

    def reset(self) -> None:
        self.enabled = False
        self.check = []
        if not self.running:
            self.team = None

    def _current(self) -> CodeTeam:
        if not self.team:
            raise ValueError("还没有团队任务。输入 /team 加上目标即可开始")
        return self.team

    @staticmethod
    def render(state: dict) -> str:
        tasks = state["tasks"]
        count = sum(t["status"] == "accepted" for t in tasks)
        labels = {"pending": "等依赖", "ready": "待执行", "running": "执行中", "submitted": "已提交",
                  "reviewing": "验收中", "accepted": "通过", "changes_requested": "需返工",
                  "failed": "失败", "blocked": "阻塞", "cancelled": "已取消"}
        lines = [f"{state['run_id']} · {state['mode']} · 已通过 {count}/{len(tasks)}"]
        for task in tasks:
            status = task["status"]
            note = task["feedback"] or task["result"].get("summary") or task["goal"]
            lines.append(f"{task['id']} · {labels.get(status, status)} · {note[:500]}")
        if state.get("patch"):
            lines.extend([f"集成提交 {state['head']}", f"补丁 {state['patch']}"])
        if any(t["status"] in ("changes_requested", "failed", "cancelled") for t in tasks):
            lines.append("用 /team retry <任务名> 重新执行")
        return "\n".join(lines)

    def status_text(self, config: TrinaConfig, rest: list[str]) -> str:
        if len(rest) > 1:
            raise ValueError("用法 /team status [运行编号]")
        if not rest and self.team is None:
            return "还没有团队任务。输入 /team 加上目标即可开始"
        team = CodeTeam(config, rest[0]) if rest else self._current()
        try:
            return self.render(team.status())
        except ValueError:
            if team is self.team and self.running:
                return f"{team.run_id} · 正在生成计划"
            raise

    def command(self, config: TrinaConfig, args: list[str], *, busy: bool = False) -> None:
        action, rest = (args[0], args[1:]) if args else ("on", [])
        if action in ("on", "off") and not rest:
            self.enabled = action == "on"
            if self.enabled:
                self.emit("已开启团队模式，直接输入编程目标。/team status 查看进度，/team off 返回对话"
                          + ("" if self.check else "\n当前只读。写入前用 /team check <命令> 设置验收"))
            else:
                self.check = []
                self.emit("已返回普通对话" + ("，后台团队继续运行" if self.running else ""))
            return
        if action == "check":
            if rest:
                self.check = [] if rest == ["off"] else rest
            self.emit("团队验收 · " + (" ".join(self.check) if self.check else "只读"))
            return
        if action == "status":
            self.emit(self.status_text(config, rest))
            return
        if action == "cancel":
            if len(rest) > 1:
                raise ValueError("用法 /team cancel [任务名]")
            team = self._current()
            if rest:
                team.board.control(rest[0])
            else:
                team.cancel()
            self.emit("已取消 " + (rest[0] if rest else team.run_id))
            return
        if busy or self.running:
            raise ValueError("已有任务运行中。用 /team status 查看团队进度")
        options = list(args)
        check = self.check.copy()
        if "--check" in options:
            index = options.index("--check")
            check, options = options[index + 1:], options[:index]
            if not check:
                raise ValueError("--check 后需要验收命令")
        if action in ("resume", "retry"):
            values = options[1:]
            if len(values) > 1 or action == "retry" and not values:
                raise ValueError("用法 /team resume [运行编号] 或 /team retry <任务名>")
            run_id = values[0] if action == "resume" and values else self._current().run_id
            team = CodeTeam(copy.deepcopy(config), run_id)
            if team.status()["check"] != check:
                raise ValueError("请用 --check 重新指定原验收命令")
            self._start(team, lambda: team.resume(check, values if action == "retry" else []))
            return
        review = "--review" in options
        if review:
            options.remove("--review")
        tasks = None
        if options[:1] == ["plan"]:
            if len(options) != 2:
                raise ValueError("用法 /team plan <任务清单.json>")
            plan = config.sandbox_session.file(options[1]) if config.sandbox_session else Path(options[1])
            tasks = json.loads(plan.read_text(encoding="utf-8-sig"))
            if not isinstance(tasks, list):
                raise ValueError("计划需要 JSON 任务数组")
            options = []
        self.launch(config, " ".join(options), tasks=tasks, check=check, review=review)

    def launch(self, config: TrinaConfig, goal: str, *, tasks: list[dict] | None = None,
               check: list[str] | None = None, review: bool = False) -> None:
        if self.running:
            raise ValueError("团队正在执行。/team status 查看进度，/team off 返回普通对话")
        if tasks is None and not goal.strip():
            raise ValueError("请输入团队目标")
        team = CodeTeam(copy.deepcopy(config))
        argv = list(self.check if check is None else check)
        self._start(team, lambda: team.start(tasks=tasks, goal=goal, check=argv, review=review))

    def _start(self, team: CodeTeam, run: Callable[[], dict]) -> None:
        def execute() -> None:
            try:
                message = self.render(run())
            except Exception as exc:
                message = f"{team.run_id} · {exc}"
            if not self._closed:
                self.emit(message)

        self.team = team
        self.thread = threading.Thread(target=execute, name=team.run_id, daemon=True)
        self.emit(f"{team.run_id} · 已启动 · /team status 查看进度")
        self.thread.start()
