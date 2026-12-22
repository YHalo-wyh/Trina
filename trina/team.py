"""本地编程协作。项目共用一个任务库，每轮运行拥有独立的集成指针。"""
from __future__ import annotations

import hashlib
import html
import json
import re
import threading
import time
import uuid
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from contextlib import contextmanager
from pathlib import Path
from typing import Callable, Iterator

from .audit import AuditLog
from .config import TrinaConfig
from .events import EventBus
from .llm import make_backend
from .scope import ScopeGuard
from .state import RunState
from .team_agent import decompose, work
from .team_board import ACTIVE, LEASE_SECONDS, RevisionConflict, StaleClaim, TeamBoard
from .team_git import TeamGit
from .team_plan import MAX_WORKERS
from .tools.http import HttpClient
from .tools.registry import ToolContext
from .tools.team import Session


def metrics(state: dict) -> dict:
    events = state["events"]
    accepted = sum(t["status"] == "accepted" for t in state["tasks"])
    usages = [u for u in [state["planning"], *(e["data"].get("usage") for e in events)] if u and u["calls"]]
    cost = sum(u["cost_usd"] for u in usages) if usages and all(
        u["cost_reported_calls"] == u["calls"] for u in usages) else None
    cache = sum(u["cache_input_tokens"] for u in usages)
    deps = [t for t in state["tasks"] if t["needs"]]
    return {
        "accepted": accepted, "total": len(state["tasks"]),
        "elapsed_seconds": round(state.get("finished", time.time()) - state["started"], 3),
        "rework": sum(e["kind"] == "changes_requested" for e in events),
        "conflicts": sum(bool(e["data"].get("conflict")) for e in events),
        "dependent_pass_rate": sum(t["status"] == "accepted" for t in deps) / len(deps) if deps else None,
        "calls": sum(u["calls"] for u in usages),
        "cost_per_accepted_usd": round(cost / accepted, 6) if cost is not None and accepted else None,
        "cache_hit_rate": sum(u["cache_read_tokens"] for u in usages) / cache if cache and all(
            u["cache_read_reported_calls"] == u["calls"] for u in usages) else None,
    }


class CodeTeam:
    def __init__(self, config: TrinaConfig, run_id: str = ""):
        self.config = config
        self.project = config.sandbox_session.project if config.sandbox_session else Path.cwd().resolve()
        project_id = hashlib.sha256(str(self.project).encode()).hexdigest()[:20]
        self.run_id = run_id or "team-" + uuid.uuid4().hex[:16]
        if not re.fullmatch(r"team-[0-9a-f]{16}", self.run_id):
            raise ValueError("无效的 team 运行编号")
        self.workspace = (config.workspace_dir / self.run_id).resolve()
        path = config.workspace_dir / "teams" / project_id / "board.sqlite3"
        if run_id and not path.is_file():
            raise ValueError("当前项目没有任务板")
        self.board = TeamBoard(path, self.run_id)
        self._paused = threading.Event()
        self._cancelled = threading.Event()
        self.on_dispatch: Callable[[list[dict]], None] | None = None
        self.on_activity: Callable[[str, str], None] | None = None

    def pause(self) -> None:
        """控制台退出时停止新认领，现有会话在下一轮交还租约。"""
        self._paused.set()

    def cancel(self) -> None:
        self._cancelled.set()
        self.board.cancel_open()

    @contextmanager
    def _context(self, name: str) -> Iterator[TeamGit]:
        cfg = self.config
        audit = AuditLog.open(cfg.audit_dir, run_id=name, resume=True, redact_keys=cfg.audit.redact_keys,
                              record_output_digest=cfg.audit.record_output_digest)
        guard = ScopeGuard(cfg.scope, audit=audit)
        state = RunState(run_id=name, target="", goal="本地编程协作")
        events = EventBus(self.workspace / name / "events.sqlite3", name, redact_keys=cfg.audit.redact_keys)
        ctx = ToolContext(config=cfg, guard=guard, audit=audit, state=state, http=HttpClient(guard),
                          workspace=self.workspace, event_bus=events)
        ctx.extra["_tool_call_id"] = name
        try:
            yield TeamGit(ctx, self.project)
        finally:
            ctx.extra["background_jobs"].close()
            ctx.extra["kernel_sessions"].close_all()
            ctx.extra["traffic"].close()
            ctx.events.close()

    def start(self, *, tasks: list[dict] | None = None, goal: str = "", check: list[str] | None = None,
              workers: int = MAX_WORKERS, review: bool = False) -> dict:
        with self._context(self.run_id) as repo:
            base = repo.baseline()
            planning = {}
            if tasks is None:
                if not goal.strip():
                    raise ValueError("需要明确的编程目标或任务清单")
                backend = make_backend(self.config.llm)
                tasks = decompose(backend, goal, repo.files(base), writable=bool(check))
                planning = backend.ledger.to_dict()
            self.board.create(tasks, base, check=check or [], review=review, workers=workers,
                              planning=planning, goal=goal)
            if self._cancelled.is_set():
                self.board.cancel_open()
            repo.ctx.audit.append("team.created", base=base, tasks=[t["id"] for t in tasks])
            return self._dispatch(repo)

    def resume(self, check: list[str], retry: list[str]) -> dict:
        state = self.board.snapshot()
        if state["check"] != check:
            raise ValueError("恢复时需通过 --check 提供与创建时相同的验收命令")
        with self._context(self.run_id + "-" + uuid.uuid4().hex[:8]) as repo:
            if repo.baseline() != state["base"]:
                raise ValueError("项目 HEAD 已变化，保留旧任务，请从新基线创建计划")
            for name in retry:
                self.board.control(name, retry=True)
            return self._dispatch(repo)

    def status(self, after: int = 0) -> dict:
        state = self.board.snapshot()
        state["metrics"] = metrics(state)
        state["events"] = [e for e in state["events"] if e["seq"] > after]
        patch = self.workspace / f"{state['head']}.patch"
        if state.get("finished") and patch.is_file():
            state["patch"] = str(patch)
        return state

    def _dispatch(self, repo: TeamGit) -> dict:
        state = self.board.snapshot()
        count = state["workers"]
        shared = len(state["tasks"]) > 1
        with ThreadPoolExecutor(max_workers=count, thread_name_prefix="code-team") as pool:
            futures = set()
            while not self._paused.is_set() and not self._cancelled.is_set():
                claims, tasks = self.board.claim_batch(count - len(futures))
                if self.on_dispatch:
                    try:
                        self.on_dispatch(tasks)
                    except Exception as exc:
                        # 面板异常不能留下已签发却无人执行的租约。
                        repo.ctx.audit.append("team.display_error", error=type(exc).__name__)
                for task in claims:
                    futures.add(pool.submit(self._execute, task, state["check"], state["review"], shared))
                if not futures:
                    # 另一进程可能仍持有租约。等待它交付或到期，再由 claim 原子回收。
                    if any(t["status"] in ACTIVE for t in tasks):
                        time.sleep(1)
                        continue
                    break
                done, futures = wait(futures, return_when=FIRST_COMPLETED)
                for future in done:
                    future.result()
        state = self.status()
        if state.get("finished") and state["base"] != state["head"]:
            state["patch"] = str(repo.export(state["base"], state["head"]))
        repo.ctx.audit.append("team.stopped", head=state["head"], metrics=state["metrics"])
        state["audit"] = str(repo.ctx.audit.path)
        self._report(state)
        return state

    def _execute(self, task: dict, check: list[str], review: bool, shared: bool) -> None:
        done = threading.Event()

        def heartbeat() -> None:
            while not done.wait(LEASE_SECONDS / 3):
                try:
                    self.board.renew(task)
                except StaleClaim:
                    return

        thread = threading.Thread(target=heartbeat, daemon=True)
        thread.start()
        backend = None
        receipt = {}
        try:
            with self._context(task["owner"]) as repo:
                repo.ctx.extra["team_pause"] = self._paused
                if self.on_activity:
                    from .tool_names import public_tool_name

                    def activity(event):
                        tool = public_tool_name(event.payload.get("tool", "")) if event.kind == "tool.started" else ""
                        self.on_activity(task["owner"], tool)

                    repo.ctx.events.subscribe(activity, kinds=("tool.started", "tool.finished"))
                self.board.renew(task)
                is_review = task["role"] == "review"
                base = task["candidate_base"] if is_review else task["base"]
                if is_review:
                    repo.check_inputs(task)
                with repo.checkout(base):
                    if self._paused.is_set():
                        self.board.release(task)
                        return
                    session = Session(
                        self.board, task, repo, repo.files(base),
                        check=tuple(check) if not is_review and task["kind"] == "write" else (),
                    )
                    if not is_review:
                        backend = make_backend(self.config.llm)
                        result = work(backend, session, shared=shared)
                        if task["kind"] == "write":
                            result.update(repo.submit(task))
                        result.update(reads=sorted(session.reads), versions=session.versions,
                                      proposals=session.proposals, audit=str(repo.ctx.audit.path))
                        self.board.submit(task, result)
                        return
                    diff = ""
                    if task["kind"] == "write":
                        receipt, diff = repo.integrate(task, check)
                        if receipt["exit_code"] != 0:
                            raise ValueError(f"验收失败 (exit={receipt['exit_code']})\n{receipt['output'][-2000:]}")
                    if review or task["kind"] == "explore":
                        backend = make_backend(self.config.llm)
                        evidence = {"summary": task["result"]["summary"], "reads": task["result"]["reads"],
                                    "proposals": task["result"]["proposals"], "check": receipt.copy(),
                                    "diff": diff[:32000], "diff_truncated": len(diff) > 32000}
                        verdict = work(backend, session, shared=shared, evidence=evidence)
                        receipt.update(approved=True, **verdict)
                    receipt.update(audit=str(repo.ctx.audit.path))
                    if task["kind"] == "write":
                        self.board.renew(task)
                        receipt["ref"] = repo.pin(task, receipt["commit"])
                    self.board.accept(task, receipt)
        except StaleClaim:
            return
        except Exception as exc:
            try:
                if self._paused.is_set():
                    self.board.release(task)
                    return
                receipt["audit"] = str(self.config.audit_dir / (task["owner"] + ".jsonl"))
                self.board.reject(task, str(exc)[:3000], failed=task["role"] != "review",
                                  conflict=isinstance(exc, RevisionConflict),
                                  receipt=receipt, usage=backend.ledger.to_dict() if backend else {})
            except StaleClaim:
                pass
        finally:
            done.set()
            thread.join()

    def _report(self, state: dict) -> None:
        reports = self.config.report_dir
        reports.mkdir(parents=True, exist_ok=True)
        lines = [f"# Trina 编程协作 {self.run_id}", "", f"基线 `{state['base']}`",
                 f"集成提交 `{state['head']}`", f"审计 `{state['audit']}`", ""]
        for task in state["tasks"]:
            lines.extend([f"## {task['id']} · {task['status']}", "", task["goal"], "",
                          task["feedback"] or task["result"].get("summary", ""), ""])
            receipt = task.get("receipt") or task.get("last_failure")
            if receipt:
                lines.extend([f"验收记录 `{receipt['audit']}`", "",
                              receipt.get("summary", ""), receipt.get("output", ""), ""])
        if state.get("patch"):
            lines.append("补丁 " + state["patch"])
        text = "\n".join(lines)
        for path, content in (
            (reports / f"{self.run_id}_report.md", text),
            (reports / f"{self.run_id}_report.html", '<meta charset="utf-8"><pre>' + html.escape(text) + "</pre>"),
            (self.workspace / "state.json", json.dumps(state, ensure_ascii=False, indent=2)),
        ):
            temp = path.with_suffix("." + uuid.uuid4().hex + ".tmp")
            temp.write_text(content, encoding="utf-8")
            temp.replace(path)
