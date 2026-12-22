"""编程项目任务板。每次状态转换和对应事件在同一 SQLite 事务提交。"""
from __future__ import annotations

import json
import sqlite3
import time
import uuid
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Iterator

from .scope import ensure_execution_active
from .team_plan import MAX_WORKERS, SLOTS, overlap, plan

LEASE_SECONDS = 90
ACTIVE = ("running", "reviewing")
STOPPED = ("failed", "changes_requested", "cancelled")


class StaleClaim(ValueError):
    """任务已被回收、取消或提交。"""


class RevisionConflict(ValueError):
    """当前候选与 Worker 读取的版本不兼容。"""


def _json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False)


class TeamBoard:
    def __init__(self, path: Path, run_id: str):
        self.path = path
        self.run_id = run_id
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(path, timeout=10)) as db:
            db.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS runs(run TEXT PRIMARY KEY, data TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS tasks(run TEXT, name TEXT, rev INTEGER, data TEXT NOT NULL,
                    PRIMARY KEY(run,name));
                CREATE TABLE IF NOT EXISTS events(seq INTEGER PRIMARY KEY, run TEXT, at REAL, name TEXT,
                    rev INTEGER, kind TEXT, data TEXT);
                CREATE INDEX IF NOT EXISTS by_run ON events(run,seq);
                CREATE TABLE IF NOT EXISTS facts(run TEXT, key TEXT, rev INTEGER, value TEXT, source TEXT,
                    PRIMARY KEY(run,key));
                CREATE TABLE IF NOT EXISTS inbox(seq INTEGER PRIMARY KEY, run TEXT, recipient TEXT,
                    sender TEXT, body TEXT, ack INTEGER DEFAULT 0);
                CREATE INDEX IF NOT EXISTS unread ON inbox(run,recipient,ack);
            """)

    @contextmanager
    def _tx(self, *, read: bool = False) -> Iterator[sqlite3.Connection]:
        ensure_execution_active()
        with closing(sqlite3.connect(self.path, timeout=10)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN" if read else "BEGIN IMMEDIATE")
            yield db
            ensure_execution_active()

    def _run(self, db: sqlite3.Connection) -> dict:
        row = db.execute("SELECT data FROM runs WHERE run=?", (self.run_id,)).fetchone()
        if not row:
            raise ValueError(f"当前项目没有协作任务 {self.run_id}")
        return json.loads(row[0])

    def _tasks(self, db: sqlite3.Connection) -> dict[str, dict]:
        return {row[0]: json.loads(row[1]) for row in db.execute(
            "SELECT name,data FROM tasks WHERE run=? ORDER BY rowid", (self.run_id,))}

    def _save(self, db: sqlite3.Connection, task: dict, status: str, **detail) -> None:
        old = task["rev"]
        task.update(rev=old + 1, status=status)
        if status not in ACTIVE:
            task.update(owner="", expires=0)
        changed = db.execute("UPDATE tasks SET rev=?,data=? WHERE run=? AND name=? AND rev=?",
                             (old + 1, _json(task), self.run_id, task["id"], old))
        if changed.rowcount != 1:
            raise StaleClaim("任务版本已变化")
        db.execute("INSERT INTO events(run,at,name,rev,kind,data) VALUES(?,?,?,?,?,?)",
                   (self.run_id, time.time(), task["id"], old + 1, status, _json(detail)))

    def create(self, raw: list[dict], base: str, *, check: list[str], review: bool = False,
               workers: int = MAX_WORKERS, planning: dict | None = None, goal: str = "") -> None:
        mode, specs = plan(raw)
        if not 1 <= workers <= MAX_WORKERS:
            raise ValueError("并发数必须在 1–4 之间")
        if any(t["kind"] == "write" for t in specs) and not check:
            raise ValueError("写任务需要用户通过 --check 明确指定验收命令")
        if not isinstance(check, list) or not all(isinstance(x, str) and x and "\0" not in x for x in check):
            raise ValueError("--check 需要非空的命令参数数组")
        run = dict(run_id=self.run_id, base=base, head=base, mode=mode, workers=workers,
                   check=check, review=review, started=time.time(), planning=planning or {})
        if goal and goal.strip():
            run["goal"] = goal.strip()
        with self._tx() as db:
            db.execute("INSERT INTO runs VALUES(?,?)", (self.run_id, _json(run)))
            for spec in specs:
                task = dict(spec, rev=0, attempt=0, result={}, feedback="")
                db.execute("INSERT INTO tasks VALUES(?,?,0,'{}')", (self.run_id, spec["id"]))
                self._save(db, task, "pending" if spec["needs"] else "ready")

    def _refresh(self, db: sqlite3.Connection, tasks: dict[str, dict]) -> None:
        for task in tasks.values():
            if task["status"] in ACTIVE and task["expires"] <= time.time():
                self._save(db, task, "submitted" if task["status"] == "reviewing" else "ready",
                           reason="lease_expired", owner=task["owner"])
        # 传播上游暂不可用的状态，重试后也能解除多层阻塞。
        for task in sorted(tasks.values(), key=lambda t: -t["priority"]):
            if task["status"] in ("pending", "blocked", "ready"):
                deps = [tasks[n]["status"] for n in task["needs"]]
                status = ("blocked" if any(d in (*STOPPED, "blocked") for d in deps)
                          else "ready" if all(d == "accepted" for d in deps) else "pending")
                if task["status"] != status:
                    self._save(db, task, status)

    def claim(self) -> dict | None:
        claims, _ = self.claim_batch(1)
        return claims[0] if claims else None

    def claim_batch(self, capacity: int) -> tuple[list[dict], list[dict]]:
        """一次事务填充空闲槽位。返回本批租约和同一时点的全板快照。"""
        if not 1 <= capacity <= MAX_WORKERS:
            raise ValueError("空闲槽位需要在 1–4 之间")
        claims = []
        with self._tx() as db:
            run, tasks = self._run(db), self._tasks(db)
            self._refresh(db, tasks)
            busy = [t for t in tasks.values() if t["status"] in ACTIVE]
            reserved = [t for t in tasks.values() if t["status"] in (*ACTIVE, "submitted")]
            # 等正在集成的补丁落定。过期补丁仍被拒绝，重新签发写任务并从新基线生成。
            if not reserved and not any(t["status"] == "ready" for t in tasks.values()):
                stale = next((t for t in tasks.values()
                              if t["status"] == "changes_requested" and t.get("retry_stale")), None)
                if stale:
                    stale["retry_stale"] = False
                    self._save(db, stale, "pending", reason="retry_stale", base=run["head"])
                    self._refresh(db, tasks)
            for task in sorted(tasks.values(), key=lambda t: (t["status"] != "submitted", -t["priority"])):
                if len(busy) >= run["workers"] or len(claims) >= capacity:
                    break
                if task["status"] not in ("submitted", "ready"):
                    continue
                review = task["status"] == "submitted"
                role = "review" if review else task["kind"]
                if sum(t["role"] == role for t in busy) >= SLOTS[role]:
                    continue
                if not review and any(overlap(task["files"], t["files"]) for t in reserved):
                    continue
                owner = uuid.uuid4().hex
                task.update(owner=owner, expires=time.time() + LEASE_SECONDS, role=role)
                if review:
                    task["candidate_base"] = run["head"]
                else:
                    task.update(attempt=task["attempt"] + 1, base=run["head"], writer=owner,
                                deps={n: tasks[n]["rev"] for n in task["needs"]})
                self._save(db, task, "reviewing" if review else "running", owner=owner, base=run["head"])
                busy.append(task)
                if not review:
                    reserved.append(task)
                claims.append(dict(task))
        return claims, list(tasks.values())

    def _owned(self, db: sqlite3.Connection, claim: dict) -> dict:
        row = db.execute("SELECT data FROM tasks WHERE run=? AND name=? AND rev=?",
                         (self.run_id, claim["id"], claim["rev"])).fetchone()
        task = json.loads(row[0]) if row else {}
        if (task.get("status") not in ACTIVE or task["owner"] != claim["owner"]
                or task["expires"] <= time.time()):
            raise StaleClaim("任务租约失效，拒绝迟到结果")
        return task

    def renew(self, claim: dict) -> None:
        with self._tx() as db:
            task = self._owned(db, claim)
            task["expires"] = time.time() + LEASE_SECONDS
            db.execute("UPDATE tasks SET data=? WHERE run=? AND name=?", (_json(task), self.run_id, task["id"]))

    def submit(self, claim: dict, result: dict) -> None:
        with self._tx() as db:
            task = self._owned(db, claim)
            if task["status"] != "running" or not result.get("summary") or result.get("partial"):
                raise ValueError("只有完整的 Worker 产物可以送审")
            if task["kind"] == "write" and not result.get("patch_sha256"):
                raise ValueError("写任务缺少补丁")
            task["result"] = result
            self._save(db, task, "submitted", artifact=result.get("patch"), usage=result.get("usage"))

    def _fact(self, db: sqlite3.Connection, key: str) -> dict:
        row = db.execute("SELECT rev,value,source FROM facts WHERE run=? AND key=?",
                         (self.run_id, key)).fetchone()
        return dict(row) if row else {"rev": 0, "value": "", "source": ""}

    def accept(self, claim: dict, receipt: dict) -> None:
        with self._tx() as db:
            task, run, tasks = self._owned(db, claim), self._run(db), self._tasks(db)
            if task["status"] != "reviewing" or task["owner"] == task["writer"]:
                raise ValueError("只有独立验收者可以通过任务")
            result = task["result"]
            if run["head"] != task["candidate_base"] or any(
                    tasks[n]["rev"] != rev or tasks[n]["status"] != "accepted" for n, rev in task["deps"].items()):
                raise RevisionConflict("依赖或集成版本已变化")
            if task["kind"] == "write":
                if (not receipt.get("commit") or receipt["commit"] == run["head"]
                        or receipt.get("patch_sha256") != result["patch_sha256"]
                        or receipt.get("check") != run["check"] or receipt.get("exit_code") != 0):
                    raise ValueError("缺少对应补丁与集成提交的成功测试回执")
                run["head"] = receipt["commit"]
            if (run["review"] or task["kind"] == "explore") and receipt.get("approved") is not True:
                raise ValueError("缺少独立复核")
            versions = result.get("versions", {})
            for key, rev in versions.items():
                if self._fact(db, key)["rev"] != rev:
                    raise RevisionConflict(f"共享约定 {key} 已变化，需要重新生成结果")
            for key, value in result.get("proposals", {}).items():
                rev = versions[key] + 1
                db.execute("INSERT OR REPLACE INTO facts VALUES(?,?,?,?,?)",
                           (self.run_id, key, rev, value, task["id"]))
                for peer in tasks.values():
                    if key in peer["watch"] and peer["id"] != task["id"] and peer["status"] != "accepted":
                        self._send(db, task["id"], peer["id"], f"{key} 已更新至版本 {rev}")
            task.update(receipt=receipt, feedback="", integrated=run["head"])
            self._save(db, task, "accepted", commit=run["head"], usage=receipt.get("usage"))
            tasks[task["id"]] = task
            self._refresh(db, tasks)
            if all(t["status"] == "accepted" for t in tasks.values()):
                run["finished"] = time.time()
            db.execute("UPDATE runs SET data=? WHERE run=?", (_json(run), self.run_id))

    def reject(self, claim: dict, reason: str, *, failed: bool = False, **detail) -> None:
        with self._tx() as db:
            task = self._owned(db, claim)
            task["feedback"] = reason
            task["retry_stale"] = bool(detail.get("conflict") and task["role"] == "review"
                                       and task["kind"] == "write" and task["attempt"] == 1
                                       and task["base"] != task["candidate_base"])
            if detail.get("receipt"):
                task["last_failure"] = detail["receipt"]
            self._save(db, task, "failed" if failed else "changes_requested", reason=reason, **detail)
            self._refresh(db, self._tasks(db))

    def control(self, name: str, *, retry: bool = False) -> None:
        with self._tx() as db:
            tasks = self._tasks(db)
            task = tasks.get(name)
            if not task or task["status"] == "accepted" or retry and task["status"] not in STOPPED:
                raise ValueError("不存在可执行此操作的任务")
            self._save(db, task, "pending" if retry else "cancelled", reason="retry" if retry else "cancel")
            self._refresh(db, tasks)

    def cancel_open(self) -> None:
        """整批取消立即使旧租约失效，保留已验收的交付。"""
        with self._tx() as db:
            for task in self._tasks(db).values():
                if task["status"] not in (*STOPPED, "accepted"):
                    self._save(db, task, "cancelled", reason="cancel_all")

    def release(self, claim: dict) -> None:
        with self._tx() as db:
            task = self._owned(db, claim)
            self._save(db, task, "submitted" if task["status"] == "reviewing" else "ready",
                       reason="interrupted", owner=task["owner"])

    def _send(self, db: sqlite3.Connection, sender: str, recipient: str, body: str) -> None:
        db.execute("INSERT INTO inbox(run,recipient,sender,body) VALUES(?,?,?,?)",
                   (self.run_id, recipient, sender, body))

    def message(self, claim: dict, *, to: str = "", body: str = "", ack: int = 0) -> list[dict]:
        with self._tx(read=not to and not ack) as db:
            name = self._owned(db, claim)["id"]
            if to:
                if to not in self._tasks(db) or not 0 < len(body.strip()) <= 2000:
                    raise ValueError("收件人或消息内容无效")
                self._send(db, name, to, body)
            if ack:
                db.execute("UPDATE inbox SET ack=1 WHERE run=? AND recipient=? AND seq=?", (self.run_id, name, ack))
            return [dict(r) for r in db.execute(
                "SELECT seq,sender,body FROM inbox WHERE run=? AND recipient=? AND ack=0 ORDER BY seq LIMIT 16",
                (self.run_id, name))]

    def fact(self, claim: dict, key: str) -> dict:
        with self._tx(read=True) as db:
            self._owned(db, claim)
            return self._fact(db, key)

    def context(self, claim: dict) -> dict:
        """只传依赖摘要、原始总目标和同伴进度，避免重复载入事件、其他任务的产物和审计。"""
        with self._tx(read=True) as db:
            run = self._run(db)
            task = self._owned(db, claim)
            peers, parallel = {}, {}
            for name, status, files in db.execute(
                    "SELECT name,json_extract(data,'$.status'),json_extract(data,'$.files') FROM tasks WHERE run=?",
                    (self.run_id,)):
                peers[name] = status
                if name != task["id"] and status in ("ready", "running", "submitted", "reviewing"):
                    parallel[name] = json.loads(files)[:32]
            deps = {}
            for name in task["needs"]:
                row = db.execute("""SELECT rev, json_extract(data,'$.result.summary') AS summary,
                                 json_extract(data,'$.integrated') AS revision FROM tasks WHERE run=? AND name=?""",
                                 (self.run_id, name)).fetchone()
                deps[name] = {"summary": row["summary"], "rev": row["rev"], "commit": row["revision"]}
            ctx_data: dict = {"peers": peers, "dependencies": deps, "parallel_files": parallel}
            project_goal = str(run.get("goal") or "").strip()
            if project_goal and project_goal != str(task.get("goal") or "").strip():
                ctx_data["project_goal"] = project_goal
            return ctx_data

    def snapshot(self, after: int = 0) -> dict:
        with self._tx(read=True) as db:
            events = [{**dict(r), "data": json.loads(r["data"])} for r in db.execute(
                "SELECT seq,at,name,rev,kind,data FROM events WHERE run=? AND seq>? ORDER BY seq",
                (self.run_id, after))]
            return {**self._run(db), "tasks": list(self._tasks(db).values()), "events": events}
