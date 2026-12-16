"""ARTEX 风格统一结构化持久化：SQLite WAL 双图（Asset Graph + Exploration Graph）。

零外部依赖，以 Engagement（目标/工作区空间）为边界，通过 5 张规范化表持久保存：
1. ``engagements``        任务/项目元信息与状态
2. ``assets``             资产图谱节点（host/port/url/endpoint/tech/principal/credential）
3. ``exploration_nodes``  探索图谱节点（intent/hypothesis/attempt/failed_path/fact/flag）
4. ``findings``           漏洞与发现（去重、版本哈希、复测关联）
5. ``edges``              统一关系边（exposes/tested_by/evidenced_by/traffic_ref/retests）

设计原则：
- 每次同步均走幂等 SQLite WAL 事务，进程异常中断不丢历史进度；
- 跨会话/跨重启可按目标检索历史摘要，或完整 hydrate 回新的 RunState 断点续跑；
- 完全向后兼容现有 state.json / traffic.sqlite3 / events.sqlite3 / chats.sqlite3。
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import time
from contextlib import closing
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from .blobs import BlobStore
from .sqlite_support import SQLiteKeeper, connect_sqlite, initialize_sqlite, is_memory_path, sqlite_retry_method as _sqlite_retry


def _now() -> float:
    return round(time.time(), 3)


def _dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


def _stable_id(prefix: str, *parts: Any) -> str:
    payload = _dumps(list(parts)).encode("utf-8")
    return f"{prefix}-{hashlib.sha256(payload).hexdigest()[:16]}"


def normalize_target_key(target: str) -> str:
    """规范化目标标识，便于跨会话命中同一 Engagement。"""
    raw = str(target or "").strip()
    if not raw:
        return ""
    if "://" in raw:
        parsed = urlsplit(raw)
        host = (parsed.hostname or "").casefold()
        port = f":{parsed.port}" if parsed.port else ""
        path = parsed.path.rstrip("/")
        return f"{parsed.scheme.casefold()}://{host}{port}{path}"
    return raw.casefold()


_SCHEMA = """
CREATE TABLE IF NOT EXISTS engagements (
    engagement_id TEXT PRIMARY KEY,
    target        TEXT NOT NULL,
    target_key    TEXT NOT NULL,
    workspace     TEXT NOT NULL DEFAULT '',
    goal          TEXT NOT NULL DEFAULT '',
    status        TEXT NOT NULL DEFAULT 'active',
    created_at    REAL NOT NULL,
    updated_at    REAL NOT NULL,
    meta_json     TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_engagements_target_key ON engagements(target_key, updated_at DESC);

CREATE TABLE IF NOT EXISTS assets (
    asset_id      TEXT PRIMARY KEY,
    engagement_id TEXT NOT NULL,
    kind          TEXT NOT NULL,
    asset_key     TEXT NOT NULL,
    data_json     TEXT NOT NULL DEFAULT '{}',
    first_seen    REAL NOT NULL,
    last_seen     REAL NOT NULL,
    UNIQUE(engagement_id, kind, asset_key)
);
CREATE INDEX IF NOT EXISTS idx_assets_engagement ON assets(engagement_id, kind);

CREATE TABLE IF NOT EXISTS exploration_nodes (
    node_id       TEXT PRIMARY KEY,
    engagement_id TEXT NOT NULL,
    kind          TEXT NOT NULL,
    status        TEXT NOT NULL DEFAULT 'open',
    summary       TEXT NOT NULL,
    data_json     TEXT NOT NULL DEFAULT '{}',
    updated_at    REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_exploration_engagement ON exploration_nodes(engagement_id, kind, status);

CREATE TABLE IF NOT EXISTS findings (
    finding_id    TEXT PRIMARY KEY,
    engagement_id TEXT NOT NULL,
    dedup_key     TEXT NOT NULL,
    title         TEXT NOT NULL,
    vuln_class    TEXT NOT NULL,
    severity      TEXT NOT NULL DEFAULT 'medium',
    status        TEXT NOT NULL DEFAULT 'detected',
    version_hash  TEXT NOT NULL,
    data_json     TEXT NOT NULL DEFAULT '{}',
    updated_at    REAL NOT NULL,
    UNIQUE(engagement_id, dedup_key)
);
CREATE INDEX IF NOT EXISTS idx_findings_engagement ON findings(engagement_id, severity, status);

CREATE TABLE IF NOT EXISTS edges (
    engagement_id TEXT NOT NULL,
    src_id        TEXT NOT NULL,
    dst_id        TEXT NOT NULL,
    relation      TEXT NOT NULL,
    created_at    REAL NOT NULL,
    PRIMARY KEY (engagement_id, src_id, dst_id, relation)
);
CREATE INDEX IF NOT EXISTS idx_edges_src ON edges(engagement_id, src_id);
CREATE INDEX IF NOT EXISTS idx_edges_dst ON edges(engagement_id, dst_id);
"""


class EngagementStore:
    """线程安全的 SQLite WAL 双图持久化存储。"""

    def __init__(self, path: str | Path):
        self._memory = is_memory_path(path)
        if self._memory:
            self._keeper: SQLiteKeeper | None = SQLiteKeeper("trina-engagement", row_factory=sqlite3.Row)
            self.path = Path(":memory:")
            self._db_label = ":memory:"
            self._blobs = BlobStore(None, memory=True)
        else:
            self._keeper = None
            self.path = Path(path).resolve()
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self._db_label = str(self.path)
            self._blobs = BlobStore(self.path.parent / "blobs")
        self._lock = threading.RLock()
        db = self._connect()
        try:
            initialize_sqlite(db, _SCHEMA, db_path=self._db_label, wal=not self._memory)
        finally:
            db.close()

    def _connect(self) -> sqlite3.Connection:
        if self._keeper is not None:
            return self._keeper.connect(row_factory=sqlite3.Row)
        return connect_sqlite(self.path, row_factory=sqlite3.Row)

    def close(self) -> None:
        """关闭内存后端的保活连接；文件后端为无状态短连接，无需处理。"""
        if self._keeper is not None:
            self._keeper.close()

    def _pack(self, value: Any) -> str:
        return self._blobs.pack_json(value)

    def _unpack(self, raw: str | None, default: Any) -> Any:
        return self._blobs.unpack_json(raw, default)

    # ------------------------------------------------------------------
    # Engagement 生命周期
    # ------------------------------------------------------------------
    @_sqlite_retry
    def get_or_create_engagement(
        self,
        target: str,
        *,
        workspace: str = "",
        goal: str = "",
        engagement_id: str = "",
        meta: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """按 engagement_id 或规范化 (target_key, workspace) 复用或新建 Engagement。"""
        now = _now()
        tkey = normalize_target_key(target)
        ws = str(Path(workspace).resolve()) if workspace else ""
        with self._lock, closing(self._connect()) as db:
            row = None
            if engagement_id:
                row = db.execute(
                    "SELECT * FROM engagements WHERE engagement_id=?",
                    (engagement_id,),
                ).fetchone()
            if row is None and tkey:
                row = db.execute(
                    "SELECT * FROM engagements WHERE target_key=? AND workspace=? ORDER BY updated_at DESC LIMIT 1",
                    (tkey, ws),
                ).fetchone()
            if row is not None:
                eid = row["engagement_id"]
                merged_meta = self._unpack(row["meta_json"], {})
                if meta:
                    merged_meta.update(meta)
                new_goal = goal.strip() or row["goal"]
                db.execute(
                    "UPDATE engagements SET goal=?, updated_at=?, meta_json=? WHERE engagement_id=?",
                    (new_goal, now, self._pack(merged_meta), eid),
                )
                db.commit()
                return self._row_to_engagement(
                    db.execute("SELECT * FROM engagements WHERE engagement_id=?", (eid,)).fetchone()
                )
            eid = engagement_id or _stable_id("eng", tkey or target or "workspace", ws or "default")
            db.execute(
                """
                INSERT INTO engagements
                    (engagement_id, target, target_key, workspace, goal, status, created_at, updated_at, meta_json)
                VALUES (?, ?, ?, ?, ?, 'active', ?, ?, ?)
                """,
                (eid, str(target or ""), tkey, ws, str(goal or ""), now, now, self._pack(meta or {})),
            )
            db.commit()
            return self._row_to_engagement(
                db.execute("SELECT * FROM engagements WHERE engagement_id=?", (eid,)).fetchone()
            )

    @_sqlite_retry
    def find_engagement(self, target: str, *, workspace: str = "") -> dict[str, Any] | None:
        tkey = normalize_target_key(target)
        if not tkey:
            return None
        ws = str(Path(workspace).resolve()) if workspace else ""
        with self._lock, closing(self._connect()) as db:
            row = db.execute(
                "SELECT * FROM engagements WHERE target_key=? AND workspace=? ORDER BY updated_at DESC LIMIT 1",
                (tkey, ws),
            ).fetchone()
            if row is None and ws:
                row = db.execute(
                    "SELECT * FROM engagements WHERE target_key=? ORDER BY updated_at DESC LIMIT 1",
                    (tkey,),
                ).fetchone()
            return self._row_to_engagement(row) if row is not None else None

    @_sqlite_retry
    def get_engagement(self, engagement_id: str) -> dict[str, Any] | None:
        with self._lock, closing(self._connect()) as db:
            row = db.execute(
                "SELECT * FROM engagements WHERE engagement_id=?",
                (engagement_id,),
            ).fetchone()
            if row is None:
                return None
            item = self._row_to_engagement(row)
            item["counts"] = self._counts(db, engagement_id)
            return item

    @_sqlite_retry
    def list_engagements(self, limit: int = 30) -> list[dict[str, Any]]:
        with self._lock, closing(self._connect()) as db:
            rows = db.execute(
                "SELECT * FROM engagements ORDER BY updated_at DESC LIMIT ?",
                (max(1, min(int(limit), 200)),),
            ).fetchall()
            items: list[dict[str, Any]] = []
            for row in rows:
                item = self._row_to_engagement(row)
                item["counts"] = self._counts(db, item["engagement_id"])
                items.append(item)
            return items

    @_sqlite_retry
    def set_status(self, engagement_id: str, status: str) -> None:
        with self._lock, closing(self._connect()) as db:
            db.execute(
                "UPDATE engagements SET status=?, updated_at=? WHERE engagement_id=?",
                (status, _now(), engagement_id),
            )
            db.commit()

    @_sqlite_retry
    def delete_engagement(self, engagement_id: str) -> bool:
        with self._lock, closing(self._connect()) as db:
            cur = db.execute("DELETE FROM engagements WHERE engagement_id=?", (engagement_id,))
            if cur.rowcount == 0:
                return False
            for table in ("assets", "exploration_nodes", "findings", "edges"):
                db.execute(f"DELETE FROM {table} WHERE engagement_id=?", (engagement_id,))
            db.commit()
            return True

    # ------------------------------------------------------------------
    # 原子 Upsert 原语
    # ------------------------------------------------------------------
    @_sqlite_retry
    def upsert_asset(
        self,
        engagement_id: str,
        kind: str,
        asset_key: str,
        data: dict[str, Any] | None = None,
        *,
        asset_id: str = "",
    ) -> str:
        with self._lock, closing(self._connect()) as db:
            aid = self._upsert_asset_tx(db, engagement_id, kind, asset_key, data or {}, asset_id=asset_id)
            db.execute("UPDATE engagements SET updated_at=? WHERE engagement_id=?", (_now(), engagement_id))
            db.commit()
            return aid

    @_sqlite_retry
    def upsert_exploration_node(
        self,
        engagement_id: str,
        node_id: str,
        kind: str,
        summary: str,
        *,
        status: str = "open",
        data: dict[str, Any] | None = None,
    ) -> str:
        with self._lock, closing(self._connect()) as db:
            nid = self._upsert_node_tx(db, engagement_id, node_id, kind, summary, status=status, data=data or {})
            db.execute("UPDATE engagements SET updated_at=? WHERE engagement_id=?", (_now(), engagement_id))
            db.commit()
            return nid

    @_sqlite_retry
    def upsert_finding(self, engagement_id: str, finding: dict[str, Any]) -> str:
        with self._lock, closing(self._connect()) as db:
            fid = self._upsert_finding_tx(db, engagement_id, finding)
            db.execute("UPDATE engagements SET updated_at=? WHERE engagement_id=?", (_now(), engagement_id))
            db.commit()
            return fid

    @_sqlite_retry
    def add_edge(self, engagement_id: str, src_id: str, dst_id: str, relation: str) -> None:
        if not (src_id and dst_id and relation):
            return
        with self._lock, closing(self._connect()) as db:
            self._add_edge_tx(db, engagement_id, src_id, dst_id, relation)
            db.commit()

    # ------------------------------------------------------------------
    # 与 RunState / CoordinationRuntime 的增量双向同步
    # ------------------------------------------------------------------
    @_sqlite_retry
    def sync_from_run_state(self, engagement_id: str, state: Any) -> dict[str, int]:
        """将 RunState 的资产、凭据、发现、探索与 casebook 增量幂等写入 SQLite。"""
        counts = {"assets": 0, "nodes": 0, "findings": 0, "edges": 0}
        with self._lock, closing(self._connect()) as db:
            # 1. 主机、端口、技术栈与路径 -> Asset Graph
            for host_key, host_state in getattr(state, "hosts", {}).items():
                host_data = host_state.to_dict() if hasattr(host_state, "to_dict") else dict(host_state)
                host_id = self._upsert_asset_tx(db, engagement_id, "host", str(host_key), host_data)
                counts["assets"] += 1
                for port_key, port_info in (host_data.get("ports") or {}).items():
                    port_id = self._upsert_asset_tx(
                        db,
                        engagement_id,
                        "port",
                        f"{host_key}:{port_key}",
                        {"host": host_key, "port": int(port_key), **(port_info if isinstance(port_info, dict) else {})},
                    )
                    counts["assets"] += 1
                    self._add_edge_tx(db, engagement_id, host_id, port_id, "exposes")
                    counts["edges"] += 1
                for path in host_data.get("web_paths") or []:
                    path_id = self._upsert_asset_tx(
                        db, engagement_id, "endpoint", f"{host_key}{path}", {"host": host_key, "path": path}
                    )
                    counts["assets"] += 1
                    self._add_edge_tx(db, engagement_id, host_id, path_id, "exposes")
                    counts["edges"] += 1
                for tech in host_data.get("technologies") or []:
                    tech_id = self._upsert_asset_tx(
                        db, engagement_id, "technology", f"{host_key}:{tech}", {"host": host_key, "name": tech}
                    )
                    counts["assets"] += 1
                    self._add_edge_tx(db, engagement_id, host_id, tech_id, "runs")
                    counts["edges"] += 1

            # 2. 凭据 -> Asset Graph (credential / principal)
            for cred in getattr(state, "credentials", []):
                cd = cred.to_dict() if hasattr(cred, "to_dict") else dict(cred)
                ckey = f"{cd.get('target', '')}:{cd.get('service', '')}:{cd.get('username', '')}"
                self._upsert_asset_tx(db, engagement_id, "credential", ckey, cd)
                counts["assets"] += 1

            # 3. 发现与漏洞 -> Findings + 证据/流量边
            for finding in getattr(state, "findings", []):
                fd = finding.to_dict() if hasattr(finding, "to_dict") else dict(finding)
                fid = self._upsert_finding_tx(db, engagement_id, fd)
                counts["findings"] += 1
                for ev in fd.get("evidence") or []:
                    if isinstance(ev, dict):
                        tid = str(ev.get("traffic_id") or ev.get("id") or "").strip()
                        if tid:
                            self._add_edge_tx(db, engagement_id, fid, tid, "evidenced_by")
                            counts["edges"] += 1

            # 4. Flags -> Exploration Graph
            for flag in getattr(state, "flags", []):
                if isinstance(flag, dict):
                    val = str(flag.get("value") or flag.get("flag") or "")
                    if val:
                        nid = _stable_id("flag", val, flag.get("source", ""))
                        self._upsert_node_tx(
                            db, engagement_id, nid, "flag", val[:200], status="verified", data=flag
                        )
                        counts["nodes"] += 1

            # 5. Casebook（资产登记、事实观察、越权主体、复测记录）
            casebook = getattr(state, "casebook", None) or {}
            if isinstance(casebook, dict):
                for item in casebook.get("assets", []) or []:
                    if isinstance(item, dict):
                        kind = str(item.get("type") or item.get("kind") or "asset")
                        akey = str(item.get("value") or item.get("url") or item.get("host") or item.get("id") or "")
                        if akey:
                            aid = self._upsert_asset_tx(db, engagement_id, kind, akey, item)
                            counts["assets"] += 1
                            for principal in item.get("tested_principals") or []:
                                pid = self._upsert_asset_tx(
                                    db, engagement_id, "principal", str(principal), {"name": str(principal)}
                                )
                                self._add_edge_tx(db, engagement_id, pid, aid, "tested_by")
                                counts["edges"] += 1
                for bucket_name, node_kind in (("facts", "fact"), ("intelligence", "intelligence")):
                    for item in casebook.get(bucket_name, []) or []:
                        if isinstance(item, dict):
                            nid = str(item.get("id") or _stable_id(node_kind, item.get("text", "")))
                            self._upsert_node_tx(
                                db,
                                engagement_id,
                                nid,
                                node_kind,
                                str(item.get("text") or "")[:300],
                                status="verified",
                                data=item,
                            )
                            counts["nodes"] += 1
                for item in casebook.get("retests", []) or []:
                    if isinstance(item, dict):
                        nid = str(item.get("id") or _stable_id("retest", item))
                        self._upsert_node_tx(
                            db,
                            engagement_id,
                            nid,
                            "retest",
                            f"{item.get('finding_id', '')}: {item.get('result', '')}",
                            status=str(item.get("result") or "completed"),
                            data=item,
                        )
                        counts["nodes"] += 1
                        if item.get("finding_id"):
                            self._add_edge_tx(db, engagement_id, nid, str(item["finding_id"]), "retests")
                            counts["edges"] += 1

            db.execute("UPDATE engagements SET updated_at=? WHERE engagement_id=?", (_now(), engagement_id))
            db.commit()
        return counts

    @_sqlite_retry
    def sync_from_coordination(self, engagement_id: str, runtime: Any) -> dict[str, int]:
        """将 CoordinationRuntime 的双图（asset_graph / exploration_graph）与 Intent 增量落盘。"""
        counts = {"assets": 0, "nodes": 0, "edges": 0}
        snap = runtime.snapshot() if hasattr(runtime, "snapshot") else (runtime if isinstance(runtime, dict) else {})
        if not isinstance(snap, dict):
            return counts
        with self._lock, closing(self._connect()) as db:
            for item in snap.get("asset_graph", []) or []:
                if isinstance(item, dict):
                    kind = str(item.get("kind") or "asset")
                    akey = str(item.get("key") or item.get("id") or item.get("target") or "")
                    if akey:
                        self._upsert_asset_tx(db, engagement_id, kind, akey, item)
                        counts["assets"] += 1
            for item in snap.get("exploration_graph", []) or []:
                if isinstance(item, dict):
                    nid = str(item.get("id") or _stable_id("exp", item))
                    kind = str(item.get("kind") or "attempt")
                    status = str(item.get("status") or "open")
                    summary = str(item.get("summary") or item.get("goal") or item.get("reason") or nid)[:300]
                    self._upsert_node_tx(db, engagement_id, nid, kind, summary, status=status, data=item)
                    counts["nodes"] += 1
            for intent in snap.get("intents", []) or []:
                if isinstance(intent, dict):
                    iid = str(intent.get("id") or _stable_id("intent", intent.get("goal", "")))
                    status = str(intent.get("status") or "pending")
                    summary = f"{intent.get('target', '')} | {intent.get('goal', '')}".strip(" |")[:300]
                    self._upsert_node_tx(db, engagement_id, iid, "intent", summary, status=status, data=intent)
                    counts["nodes"] += 1
                    for dep in intent.get("depends_on") or []:
                        self._add_edge_tx(db, engagement_id, str(dep), iid, "blocks")
                        counts["edges"] += 1
            db.execute("UPDATE engagements SET updated_at=? WHERE engagement_id=?", (_now(), engagement_id))
            db.commit()
        return counts

    @_sqlite_retry
    def hydrate_run_state(self, engagement_id: str, state: Any) -> dict[str, int]:
        """从持久化双图恢复历史资产、凭据与发现到新 RunState，支持断点续跑。"""
        restored = {"hosts": 0, "credentials": 0, "findings": 0, "flags": 0}
        with self._lock, closing(self._connect()) as db:
            asset_rows = db.execute(
                "SELECT kind, asset_key, data_json FROM assets WHERE engagement_id=? ORDER BY first_seen ASC",
                (engagement_id,),
            ).fetchall()
            for row in asset_rows:
                kind = row["kind"]
                data = self._unpack(row["data_json"], {})
                if kind == "host" and hasattr(state, "host"):
                    host = state.host(str(row["asset_key"]))
                    if data.get("alive") is not None and host.alive is None:
                        host.alive = data.get("alive")
                    for p, pinfo in (data.get("ports") or {}).items():
                        try:
                            host.add_port(int(p), **(pinfo if isinstance(pinfo, dict) else {}))
                        except (TypeError, ValueError):
                            pass
                    for tech in data.get("technologies") or []:
                        if tech not in host.technologies:
                            host.technologies.append(tech)
                    for path in data.get("web_paths") or []:
                        if path not in host.web_paths:
                            host.web_paths.append(path)
                    restored["hosts"] += 1
                elif kind == "credential" and hasattr(state, "absorb") and isinstance(data, dict):
                    state.absorb({"credentials": [data]})
                    restored["credentials"] += 1

            finding_rows = db.execute(
                "SELECT data_json FROM findings WHERE engagement_id=? ORDER BY updated_at ASC",
                (engagement_id,),
            ).fetchall()
            for row in finding_rows:
                fd = self._unpack(row["data_json"], {})
                if isinstance(fd, dict) and fd.get("title") and hasattr(state, "add_finding"):
                    state.add_finding(fd)
                    restored["findings"] += 1

            flag_rows = db.execute(
                "SELECT data_json FROM exploration_nodes WHERE engagement_id=? AND kind='flag'",
                (engagement_id,),
            ).fetchall()
            for row in flag_rows:
                flag = self._unpack(row["data_json"], {})
                val = str(flag.get("value") or flag.get("flag") or "") if isinstance(flag, dict) else ""
                if val and hasattr(state, "absorb"):
                    state.absorb({"flags": [{"value": val, "source": str(flag.get("source") or "engagement_store")}]})
                    restored["flags"] += 1
        return restored

    # ------------------------------------------------------------------
    # 查询与跨会话精炼摘要
    # ------------------------------------------------------------------
    @_sqlite_retry
    def query(
        self,
        engagement_id: str,
        *,
        section: str = "all",
        kind: str = "",
        status: str = "",
        keyword: str = "",
        limit: int = 50,
    ) -> dict[str, Any]:
        """结构化检索指定 Engagement 的资产图、探索图、发现与关系边。"""
        lim = max(1, min(int(limit), 200))
        kw = str(keyword or "").strip().casefold()
        sec = str(section or "all").strip().casefold()
        result: dict[str, Any] = {"engagement_id": engagement_id}

        with self._lock, closing(self._connect()) as db:
            eng = db.execute("SELECT * FROM engagements WHERE engagement_id=?", (engagement_id,)).fetchone()
            if eng is None:
                return {"engagement_id": engagement_id, "found": False}
            result["found"] = True
            result["engagement"] = self._row_to_engagement(eng)
            result["counts"] = self._counts(db, engagement_id)

            if sec in ("all", "assets"):
                rows = db.execute(
                    "SELECT * FROM assets WHERE engagement_id=? ORDER BY last_seen DESC LIMIT ?",
                    (engagement_id, lim * 2),
                ).fetchall()
                items = []
                for r in rows:
                    if kind and r["kind"] != kind:
                        continue
                    data = self._unpack(r["data_json"], {})
                    if kw and kw not in r["asset_key"].casefold() and kw not in _dumps(data).casefold():
                        continue
                    items.append({
                        "asset_id": r["asset_id"],
                        "kind": r["kind"],
                        "key": r["asset_key"],
                        "data": data,
                        "last_seen": r["last_seen"],
                    })
                    if len(items) >= lim:
                        break
                result["assets"] = items

            if sec in ("all", "exploration", "nodes"):
                rows = db.execute(
                    "SELECT * FROM exploration_nodes WHERE engagement_id=? ORDER BY updated_at DESC LIMIT ?",
                    (engagement_id, lim * 2),
                ).fetchall()
                items = []
                for r in rows:
                    if kind and r["kind"] != kind:
                        continue
                    if status and r["status"] != status:
                        continue
                    data = self._unpack(r["data_json"], {})
                    if kw and kw not in r["summary"].casefold() and kw not in _dumps(data).casefold():
                        continue
                    items.append({
                        "node_id": r["node_id"],
                        "kind": r["kind"],
                        "status": r["status"],
                        "summary": r["summary"],
                        "data": data,
                        "updated_at": r["updated_at"],
                    })
                    if len(items) >= lim:
                        break
                result["exploration_nodes"] = items

            if sec in ("all", "findings"):
                rows = db.execute(
                    "SELECT * FROM findings WHERE engagement_id=? ORDER BY updated_at DESC LIMIT ?",
                    (engagement_id, lim * 2),
                ).fetchall()
                items = []
                for r in rows:
                    if kind and r["vuln_class"] != kind:
                        continue
                    if status and r["status"] != status:
                        continue
                    data = self._unpack(r["data_json"], {})
                    if kw and kw not in r["title"].casefold() and kw not in _dumps(data).casefold():
                        continue
                    items.append({
                        "finding_id": r["finding_id"],
                        "title": r["title"],
                        "vuln_class": r["vuln_class"],
                        "severity": r["severity"],
                        "status": r["status"],
                        "version_hash": r["version_hash"],
                        "data": data,
                        "updated_at": r["updated_at"],
                    })
                    if len(items) >= lim:
                        break
                result["findings"] = items

            if sec in ("all", "edges"):
                rows = db.execute(
                    "SELECT src_id, dst_id, relation, created_at FROM edges WHERE engagement_id=? ORDER BY created_at DESC LIMIT ?",
                    (engagement_id, lim),
                ).fetchall()
                result["edges"] = [dict(r) for r in rows]

        return result

    @_sqlite_retry
    def render_resume_digest(self, engagement_id: str, *, max_chars: int = 2000) -> str:
        """生成可注入首轮动态上下文的精炼历史摘要；无历史数据时返回空字符串。"""
        with self._lock, closing(self._connect()) as db:
            counts = self._counts(db, engagement_id)
            if counts["assets"] == 0 and counts["findings"] == 0 and counts["exploration_nodes"] == 0:
                return ""
            eng = db.execute("SELECT target, status FROM engagements WHERE engagement_id=?", (engagement_id,)).fetchone()
            if eng is None:
                return ""
            lines = [
                f"# 历史持久化上下文（Engagement: {engagement_id} | 目标: {eng['target']}）",
                f"- 累计资产 {counts['assets']}、发现 {counts['findings']}、探索节点 {counts['exploration_nodes']}、关系边 {counts['edges']}（可用 `query_engagement` 按需检索详情，避免重复已证否路线）。",
            ]
            # 重点展示高价值发现
            findings = db.execute(
                "SELECT finding_id, severity, status, title, vuln_class FROM findings WHERE engagement_id=? ORDER BY updated_at DESC LIMIT 6",
                (engagement_id,),
            ).fetchall()
            if findings:
                lines.append("- 已有发现：" + "；".join(
                    f"[{r['severity']}/{r['status']}] {r['title']} ({r['vuln_class']})" for r in findings
                ))
            # 展示已发现主机/端口概览
            hosts = db.execute(
                "SELECT asset_key, data_json FROM assets WHERE engagement_id=? AND kind='host' ORDER BY last_seen DESC LIMIT 6",
                (engagement_id,),
            ).fetchall()
            if hosts:
                host_summaries = []
                for h in hosts:
                    hd = self._unpack(h["data_json"], {})
                    ports = ",".join(sorted((hd.get("ports") or {}).keys())[:8])
                    host_summaries.append(f"{h['asset_key']}({ports or 'no-ports'})")
                lines.append("- 已知主机：" + ", ".join(host_summaries))
            # 展示已失败/证否路径，防止重复踩坑
            failed = db.execute(
                "SELECT summary FROM exploration_nodes WHERE engagement_id=? AND status IN ('failed','refuted','blocked') ORDER BY updated_at DESC LIMIT 5",
                (engagement_id,),
            ).fetchall()
            if failed:
                lines.append("- 已排除/受阻路径：" + "；".join(r["summary"][:80] for r in failed))

        text = "\n".join(lines)
        return text[:max_chars]

    # ------------------------------------------------------------------
    # 内部事务辅助
    # ------------------------------------------------------------------
    def _upsert_asset_tx(
        self,
        db: sqlite3.Connection,
        engagement_id: str,
        kind: str,
        asset_key: str,
        data: dict[str, Any],
        *,
        asset_id: str = "",
    ) -> str:
        now = _now()
        existing = db.execute(
            "SELECT asset_id, data_json FROM assets WHERE engagement_id=? AND kind=? AND asset_key=?",
            (engagement_id, kind, asset_key),
        ).fetchone()
        if existing is not None:
            merged = self._unpack(existing["data_json"], {})
            if isinstance(merged, dict) and isinstance(data, dict):
                merged.update(data)
            else:
                merged = data
            db.execute(
                "UPDATE assets SET data_json=?, last_seen=? WHERE asset_id=?",
                (self._pack(merged), now, existing["asset_id"]),
            )
            return existing["asset_id"]
        aid = asset_id or _stable_id("ast", engagement_id, kind, asset_key)
        db.execute(
            """
            INSERT INTO assets (asset_id, engagement_id, kind, asset_key, data_json, first_seen, last_seen)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (aid, engagement_id, kind, asset_key, self._pack(data), now, now),
        )
        return aid

    def _upsert_node_tx(
        self,
        db: sqlite3.Connection,
        engagement_id: str,
        node_id: str,
        kind: str,
        summary: str,
        *,
        status: str = "open",
        data: dict[str, Any] | None = None,
    ) -> str:
        now = _now()
        nid = str(node_id or _stable_id(kind, engagement_id, summary))
        db.execute(
            """
            INSERT INTO exploration_nodes (node_id, engagement_id, kind, status, summary, data_json, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(node_id) DO UPDATE SET
                status=excluded.status,
                summary=excluded.summary,
                data_json=excluded.data_json,
                updated_at=excluded.updated_at
            """,
            (nid, engagement_id, kind, status, summary[:500], self._pack(data or {}), now),
        )
        return nid

    def _upsert_finding_tx(
        self,
        db: sqlite3.Connection,
        engagement_id: str,
        finding: dict[str, Any],
    ) -> str:
        now = _now()
        vuln_class = str(finding.get("vuln_class") or "unknown")
        target = str(finding.get("url") or finding.get("target") or "")
        parameter = str(finding.get("parameter") or "")
        dedup_key = f"{vuln_class}|{target}|{parameter}"
        version_hash = hashlib.sha256(_dumps(finding).encode("utf-8")).hexdigest()[:16]
        existing = db.execute(
            "SELECT finding_id FROM findings WHERE engagement_id=? AND dedup_key=?",
            (engagement_id, dedup_key),
        ).fetchone()
        if existing is not None:
            fid = existing["finding_id"]
            db.execute(
                """
                UPDATE findings
                SET title=?, severity=?, status=?, version_hash=?, data_json=?, updated_at=?
                WHERE finding_id=?
                """,
                (
                    str(finding.get("title") or ""),
                    str(finding.get("severity") or "medium"),
                    str(finding.get("status") or "detected"),
                    version_hash,
                    self._pack(finding),
                    now,
                    fid,
                ),
            )
            return fid
        fid = str(finding.get("id") or _stable_id("fnd", engagement_id, dedup_key))
        db.execute(
            """
            INSERT INTO findings
                (finding_id, engagement_id, dedup_key, title, vuln_class, severity, status, version_hash, data_json, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                fid,
                engagement_id,
                dedup_key,
                str(finding.get("title") or ""),
                vuln_class,
                str(finding.get("severity") or "medium"),
                str(finding.get("status") or "detected"),
                version_hash,
                self._pack(finding),
                now,
            ),
        )
        return fid

    def _add_edge_tx(
        self,
        db: sqlite3.Connection,
        engagement_id: str,
        src_id: str,
        dst_id: str,
        relation: str,
    ) -> None:
        db.execute(
            """
            INSERT OR IGNORE INTO edges (engagement_id, src_id, dst_id, relation, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (engagement_id, src_id, dst_id, relation, _now()),
        )

    def _counts(self, db: sqlite3.Connection, engagement_id: str) -> dict[str, int]:
        return {
            table: int(
                db.execute(
                    f"SELECT COUNT(*) FROM {table} WHERE engagement_id=?", (engagement_id,)
                ).fetchone()[0]
            )
            for table in ("assets", "exploration_nodes", "findings", "edges")
        }

    def _row_to_engagement(self, row: sqlite3.Row) -> dict[str, Any]:
        return {
            "engagement_id": row["engagement_id"],
            "target": row["target"],
            "target_key": row["target_key"],
            "workspace": row["workspace"],
            "goal": row["goal"],
            "status": row["status"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "meta": self._unpack(row["meta_json"], {}),
        }
