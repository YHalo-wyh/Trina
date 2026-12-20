"""统一运行事件：事务持久化、顺序订阅、游标重放与显式消费确认。"""
from __future__ import annotations

import fnmatch
import json
import math
import sqlite3
import threading
import time
from contextlib import closing, contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable, Iterable

from .audit import DEFAULT_REDACT_KEYS, redact
from .blobs import PAYLOAD_LIMIT, BlobMissingError, BlobStore
from .sqlite_support import (
    SQLiteKeeper,
    connect_sqlite,
    initialize_sqlite,
    is_memory_path,
    retry_sqlite,
)


@dataclass(frozen=True)
class RuntimeEvent:
    """seq 只在所属 stream 内比较；payload 返回独立的 JSON 快照。"""

    seq: int
    stream_id: str
    run_id: str
    kind: str
    time: float
    source: str
    task_id: str
    worker_id: str
    call_id: str
    payload: dict[str, Any]
    version: int = 1

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class EventBus:
    """先提交 SQLite 再投递；订阅失败不会回滚已经执行的工具。

    默认使用短连接，运行作用域内按线程复用连接；每次写入仍独立提交，允许其他 CLI 进程重放和续流。运行事件与
    哈希链审计分别保存；事件重放只恢复观察，不重新执行任何工具。
    """

    _SCHEMA = """
        CREATE TABLE IF NOT EXISTS metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS events (
            seq INTEGER PRIMARY KEY AUTOINCREMENT, body TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS consumers (
            name TEXT PRIMARY KEY, cursor INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS runtime_state (
            seq INTEGER PRIMARY KEY, payload TEXT NOT NULL);
    """

    def __init__(self, path: str | Path, stream_id: str, *, create: bool = True, redact_keys: Iterable[str] = DEFAULT_REDACT_KEYS):
        self._memory = is_memory_path(path)
        if self._memory:
            self._keeper: SQLiteKeeper | None = SQLiteKeeper("trina-events")
            self.path = Path(":memory:")
            self._db_label = ":memory:"
        else:
            self._keeper = None
            self.path = Path(path).resolve()
            self._db_label = str(self.path)
        self.stream_id = stream_id
        self.redact_keys = tuple(key.lower() for key in redact_keys)
        self._condition = threading.Condition(threading.RLock())
        self._local = threading.local()
        self._subscribers: list[EventSubscription] = []
        self.errors: list[str] = []
        self.recovery_warnings: list[str] = []
        self.blobs = BlobStore(None if self._memory else self.path.parent / "blobs",
                               memory=self._memory)
        if not create and not self._memory and not self.path.is_file():
            raise FileNotFoundError(self.path)
        if create and not self._memory:
            self.path.parent.mkdir(parents=True, exist_ok=True)
        db = self._connect()
        try:
            if create:
                initialize_sqlite(db, self._SCHEMA, db_path=self._db_label, wal=not self._memory)

                def seed() -> None:
                    db.execute("INSERT OR IGNORE INTO metadata VALUES ('stream_id', ?)", (stream_id,))
                    db.execute("INSERT OR IGNORE INTO metadata VALUES ('version', '1')")
                    db.commit()

                retry_sqlite(seed, db_path=self._db_label, label="metadata")
            stored = retry_sqlite(
                lambda: dict(db.execute("SELECT key, value FROM metadata")),
                db_path=self._db_label, label="metadata-read",
            )
            if stored.get("version") != "1" or stored.get("stream_id") != stream_id:
                raise ValueError("事件存储版本或 stream_id 不匹配")
        finally:
            db.close()
        self._published_seq = self.last_seq

    def _connect(self) -> sqlite3.Connection:
        if self._keeper is not None:
            return self._keeper.connect()
        db = connect_sqlite(self.path)
        # 运行事件不是授权审计链。审计日志仍由 AuditLog 单独 fsync，事件流
        # 采用 WAL + NORMAL，避免每个思考/正文批次都等待一次完整磁盘同步。
        # 提交顺序、哈希链和最终状态仍由原有事务保证。
        return db

    def close(self) -> None:
        if self._keeper is not None:
            self._keeper.close()

    @contextmanager
    def _connection(self):
        """有运行作用域时复用本线程连接，作用域外维持原有短连接行为。"""
        db = getattr(self._local, "connection", None)
        if db is not None:
            yield db
        else:
            with closing(self._connect()) as db:
                yield db

    @contextmanager
    def keep_open(self):
        """按运行/线程复用连接，不持有写事务；嵌套作用域由最外层回收。"""
        if getattr(self._local, "connection", None) is not None:
            yield self._local.connection
            return
        with closing(self._connect()) as db:
            self._local.connection = db
            try:
                yield db
            finally:
                del self._local.connection

    @classmethod
    def open_existing(cls, path: str | Path) -> EventBus:
        resolved = Path(path).resolve()
        if not resolved.is_file():
            raise FileNotFoundError(resolved)

        def read_stream() -> tuple[Any, ...] | None:
            db = connect_sqlite(f"{resolved.as_uri()}?mode=ro", uri=True)
            try:
                return db.execute("SELECT value FROM metadata WHERE key='stream_id'").fetchone()
            finally:
                db.close()

        row = retry_sqlite(read_stream, db_path=str(resolved), label="open-existing")
        if row is None:
            raise ValueError("缺少事件 stream_id")
        return cls(resolved, row[0], create=False)

    @property
    def last_seq(self) -> int:
        def read() -> int:
            with self._connection() as db:
                return int(db.execute("SELECT COALESCE(MAX(seq), 0) FROM events").fetchone()[0])

        return retry_sqlite(read, db_path=self._db_label, label="last-seq")

    def _warn(self, message: str) -> None:
        self.recovery_warnings.append(message)
        del self.recovery_warnings[:-50]

    def publish(self, kind: str, *, run_id: str = "", source: str = "runtime", task_id: str = "",
                worker_id: str = "", call_id: str = "", **payload: Any) -> RuntimeEvent:
        if not kind or not isinstance(kind, str):
            raise ValueError("事件 kind 不能为空")
        # 在调用者继续修改对象前完成拷贝与脱敏。
        def safe(value: Any) -> Any:
            if isinstance(value, dict):
                return {key: (item if isinstance(item, str) and item.startswith("<redacted:") else
                              redact({key: item}, list(self.redact_keys))[key])
                        if key.lower() in self.redact_keys else safe(item) for key, item in value.items()}
            if isinstance(value, list):
                return [safe(item) for item in value]
            return value

        original = json.dumps(payload, ensure_ascii=False, default=str)
        original_obj = json.loads(original)
        snapshot = safe(original_obj)
        stored_payload = self.blobs.externalize(snapshot, wrap_limit=PAYLOAD_LIMIT)
        identity = dict(stream_id=self.stream_id, run_id=run_id or self.stream_id, kind=kind,
                        time=time.time(), source=source, task_id=task_id, worker_id=worker_id,
                        call_id=call_id, version=1)
        body = dict(identity, payload=stored_payload)
        encoded = json.dumps(body, ensure_ascii=False, separators=(",", ":"), default=str)
        runtime_text = ""
        if kind in {"state.updated", "runtime.checkpoint"}:
            # 恢复状态与 state.json 具有相同保真度；大状态整体进 blob，公开事件仍按配置脱敏。
            stored_original = self.blobs.externalize(original_obj, wrap_limit=PAYLOAD_LIMIT)
            runtime_text = json.dumps(stored_original, ensure_ascii=False, separators=(",", ":"), default=str)

        def write() -> int:
            with self._connection() as db:
                with db:
                    cursor = db.execute("INSERT INTO events(body) VALUES (?)", (encoded,))
                    seq = int(cursor.lastrowid)
                    if runtime_text:
                        db.execute("INSERT INTO runtime_state VALUES (?, ?)", (seq, runtime_text))
            return seq

        with self._condition:
            seq = retry_sqlite(write, db_path=self._db_label, label="publish")
            self._published_seq = seq
            subscribers = tuple(self._subscribers)
            self._condition.notify_all()
        event = RuntimeEvent(seq=seq, **identity, payload=snapshot)
        for subscription in subscribers:
            subscription.deliver_live(event)
        return event

    def runtime_payload(self, event: RuntimeEvent) -> dict[str, Any]:
        """仅供本地调度恢复读取完整状态，避免脱敏值改变事实身份或凭据。"""
        if event.stream_id != self.stream_id:
            raise ValueError("事件不属于当前流")
        if event.kind not in {"state.updated", "runtime.checkpoint"}:
            return event.payload

        def read() -> Any:
            with self._connection() as db:
                return db.execute("SELECT payload FROM runtime_state WHERE seq=?", (event.seq,)).fetchone()

        row = retry_sqlite(read, db_path=self._db_label, label="runtime-payload")
        if not row:
            return event.payload
        try:
            value = self.blobs.unpack_json(row[0], default=event.payload)
        except BlobMissingError as exc:
            self._warn(f"runtime_state artifact missing (seq={event.seq}, db={self._db_label}): {exc}")
            return event.payload
        return value if isinstance(value, dict) else event.payload

    def replay(self, after: int = 0, *, limit: int = 1000, kinds: Iterable[str] = (),
               task_id: str | None = None) -> list[RuntimeEvent]:
        """严格读取 seq > after；过滤不改变事件的原始序号。"""
        if after < 0 or limit < 1:
            raise ValueError("after 必须非负，limit 必须为正")
        patterns = tuple(kinds)
        rows: list[RuntimeEvent] = []

        def read_rows() -> list[Any]:
            with self._connection() as db:
                return db.execute(
                    "SELECT seq, body FROM events WHERE seq > ? ORDER BY seq", (after,)
                ).fetchall()

        for seq, body in retry_sqlite(read_rows, db_path=self._db_label, label="replay"):
            try:
                data = json.loads(body)
                if not isinstance(data, dict) or not isinstance(data.get("payload"), dict):
                    raise ValueError("事件行缺少 JSON payload 对象")
                data["payload"] = self.blobs.rehydrate(data["payload"])
                event = RuntimeEvent(seq=seq, **data)
            except (BlobMissingError, ValueError, TypeError, KeyError, AttributeError) as exc:
                self._warn(
                    f"跳过损坏事件 seq={seq} (db={self._db_label}): {type(exc).__name__}: {exc}"
                )
                continue
            if patterns and not any(fnmatch.fnmatchcase(event.kind, pattern) for pattern in patterns):
                continue
            if task_id is not None and event.task_id != task_id:
                continue
            rows.append(event)
            if len(rows) == limit:
                break
        return rows

    def wait(self, after: int, timeout: float = 1.0) -> bool:
        """同进程用条件通知，跨进程最多 100ms 后检查提交记录。"""
        deadline = time.monotonic() + max(0, timeout)
        with self._condition:
            while self.last_seq <= after:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return False
                self._condition.wait(min(.1, remaining))
            return True

    def subscribe(self, callback: Callable[[RuntimeEvent], None] | None = None, *, after: int | None = None,
                  name: str = "", kinds: Iterable[str] = (), task_id: str | None = None) -> EventSubscription:
        """注册与回放共用同一游标；回放到实时切换没有另一个易丢失的队列。"""
        with self._condition:
            if after is None:
                with self._connection() as db:
                    row = db.execute("SELECT cursor FROM consumers WHERE name=?", (name,)).fetchone() if name else None
                after = int(row[0]) if row else 0
            if after < 0 or after > self.last_seq:
                raise ValueError("订阅游标超出当前事件流")
            subscription = EventSubscription(self, after, name, tuple(kinds), task_id, callback)
            if callback is not None:
                self._subscribers.append(subscription)
        subscription.drain()
        return subscription

    def interrupt_open_calls(self) -> None:
        """进程恢复时标记失去执行器的调用；不假定旧工具可以自动重放。"""
        pending: dict[tuple[str, str], RuntimeEvent] = {}
        after = 0
        while batch := self.replay(after, kinds=("tool.requested", "tool.finished", "job.started", "job.finished")):
            for event in batch:
                identity = (event.kind.split(".")[0], event.call_id)
                if event.kind in {"tool.requested", "job.started"}:
                    pending[identity] = event
                else:
                    pending.pop(identity, None)
            after = batch[-1].seq
        for call in pending.values():
            self.publish(call.kind.split(".")[0] + ".finished", run_id=call.run_id, task_id=call.task_id, worker_id=call.worker_id,
                         call_id=call.call_id, source="recovery", tool=call.payload.get("tool", ""),
                         status="interrupted", ok=False, error="原执行进程已中断，未自动重放", duration=0,
                         parent_call_id=call.payload.get("parent_call_id", ""), follow_up=call.payload.get("follow_up", True))


class EventSubscription:
    """poll 后由消费者 ack；失败或未确认批次在重新订阅时至少投递一次。"""

    def __init__(self, bus: EventBus, after: int, name: str, kinds: tuple[str, ...], task_id: str | None,
                 callback: Callable[[RuntimeEvent], None] | None):
        self.bus, self.cursor, self.name = bus, after, name
        self.kinds, self.task_id, self.callback = kinds, task_id, callback
        self.closed = False
        self._delivery = threading.Lock()

    def poll(self, *, timeout: float = 0, limit: int = 1000) -> list[RuntimeEvent]:
        deadline = time.monotonic() + max(0, timeout)
        while not self.closed:
            high_water = self.bus.last_seq
            batch = self.bus.replay(self.cursor, limit=limit, kinds=self.kinds, task_id=self.task_id)
            if batch:
                self.cursor = batch[-1].seq
                return batch
            self.cursor = max(self.cursor, high_water)
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not self.bus.wait(self.cursor, remaining):
                return []
        return []

    def ack(self) -> None:
        if not self.name:
            return
        with self.bus._connection() as db:
            with db:
                db.execute("INSERT INTO consumers VALUES (?, ?) ON CONFLICT(name) DO UPDATE "
                           "SET cursor=MAX(cursor, excluded.cursor)", (self.name, self.cursor))

    def drain(self) -> None:
        if self.closed or self.callback is None or not self._delivery.acquire(blocking=False):
            return
        failed = False
        try:
            while not self.closed:
                high_water = self.bus.last_seq
                batch = self.bus.replay(self.cursor, kinds=self.kinds, task_id=self.task_id)
                if not batch:
                    self.cursor = max(self.cursor, high_water)
                    break
                for event in batch:
                    self.callback(event)
                    self.cursor = event.seq
                    self.ack()
        except Exception as exc:
            failed = True
            self.bus.errors.append(f"{self.name or 'subscriber'} at {self.cursor}: {type(exc).__name__}: {exc}")
            del self.bus.errors[:-20]
        finally:
            self._delivery.release()
        # publish 恰好发生在空批次与释放投递锁之间时，补消费已提交的尾部。
        if not failed and not self.closed and self.bus.last_seq > self.cursor:
            self.drain()

    def deliver_live(self, event: RuntimeEvent) -> None:
        """连续已提交事件直接投递；缺口、并发积压和失败重试仍走持久重放。"""
        if self.closed or self.callback is None or not self._delivery.acquire(blocking=False):
            return
        failed = False
        try:
            if event.seq == self.cursor + 1:
                if (not self.kinds or any(fnmatch.fnmatchcase(event.kind, pattern) for pattern in self.kinds)) and (
                    self.task_id is None or event.task_id == self.task_id
                ):
                    # 订阅者得到独立快照，不能修改 publish 的返回值或后续订阅者。
                    self.callback(RuntimeEvent(**{**event.__dict__, "payload": json.loads(json.dumps(event.payload))}))
                self.cursor = event.seq
                self.ack()
        except Exception as exc:
            failed = True
            self.bus.errors.append(f"{self.name or 'subscriber'} at {self.cursor}: {type(exc).__name__}: {exc}")
            del self.bus.errors[:-20]
        finally:
            self._delivery.release()
        if not failed and not self.closed and self.bus._published_seq > self.cursor:
            self.drain()

    def close(self) -> None:
        self.closed = True
        with self.bus._condition:
            if self in self.bus._subscribers:
                self.bus._subscribers.remove(self)
            self.bus._condition.notify_all()


class ModelEventStream:
    """把后端 SSE 与非流式替身都规范为具有 request_id 的同一生命周期。"""

    def __init__(self, emit: Callable[..., Any], visible: Callable[[Any], None] | None = None):
        import uuid
        self.emit, self.visible = emit, visible
        self.request_id = uuid.uuid4().hex
        self._error_emitted = False
        self._lock = threading.RLock()
        self._pending: list[str] = []
        self._pending_chars = 0
        self._pending_event: Any = None
        self._timer: threading.Timer | None = None
        self._last_kind = ""
        self._finished = False
        self.emit("model.started", request_id=self.request_id, visible_text=visible is None)

    def on_event(self, event: Any) -> None:
        with self._lock:
            if self._finished:
                return
            if event.type in {"text_delta", "thinking_delta"} and event.delta:
                if self._pending_event is not None and (
                    self._pending_event.type != event.type or
                    getattr(self._pending_event, "after_tools", 0) != getattr(event, "after_tools", 0)
                ):
                    self._flush()
                first = event.type != self._last_kind
                self._pending_event = event
                self._pending.append(event.delta)
                self._pending_chars += len(event.delta)
                self._last_kind = event.type
                if first or self._pending_chars >= 4096:
                    self._flush()
                elif self._timer is None:
                    # 网络持续读入；一帧只持久化/投递一次，空闲尾部也须及时送达。
                    self._timer = threading.Timer(1 / 30, self._flush)
                    self._timer.daemon = True
                    self._timer.start()
                return
            self._flush()
            self._deliver(event)

    def _flush(self) -> None:
        with self._lock:
            if self._timer is not None:
                self._timer.cancel()
                self._timer = None
            if not self._pending:
                return
            from dataclasses import replace
            event = replace(self._pending_event, delta="".join(self._pending))
            self._pending.clear()
            self._pending_chars = 0
            self._pending_event = None
            self._deliver(event)

    def _deliver(self, event: Any) -> None:
        if event.type in {"text_delta", "thinking_delta"}:
            self.emit("model." + event.type, request_id=self.request_id, delta=event.delta)
        elif event.type == "start":
            self.emit("model.connected", request_id=self.request_id)
        elif event.type == "retry":
            self.emit("model.retry", request_id=self.request_id, attempt=event.attempt,
                      delay=event.delay, max_attempts=event.max_attempts, failure_kind="run_failure")
        elif event.type == "error":
            self._emit_error(event.delta or getattr(event.response, "error", "模型调用失败"))
        if self.visible is not None:
            self.visible(event)

    def finish(self, response: Any) -> None:
        with self._lock:
            if self._finished:
                return
            self._flush()
            self._finished = True
            self._finish(response)

    def _finish(self, response: Any) -> None:
        if not response.ok and response.finish_reason != "retry_cancelled":
            self._emit_error(response.error)
        for call in response.tool_calls:
            self.emit("model.tool_call", request_id=self.request_id, native_call_id=call.id,
                      tool=call.name, arguments=call.arguments)
        transport = getattr(response, "transport", None) or {}
        timing = {}
        for name in ("connect_seconds", "headers_seconds", "first_event_seconds"):
            value = transport.get(name)
            if type(value) in (int, float) and math.isfinite(value) and value >= 0:
                timing[name] = value
        if type(transport.get("connection_reused")) is bool:
            timing["connection_reused"] = transport["connection_reused"]
        self.emit("model.finished", request_id=self.request_id, ok=response.ok, error=response.error,
                  usage=response.usage.to_dict(), finish_reason=response.finish_reason,
                  **({"transport": timing} if timing else {}))

    def _emit_error(self, error: str) -> None:
        if not self._error_emitted:
            self.emit("model.error", request_id=self.request_id, error=error)
            self._error_emitted = True

    def invoke(self, method: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        try:
            return method(*args, **kwargs)
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"
            with self._lock:
                self._flush()
                self._finished = True
                self._emit_error(error)
                self.emit("model.finished", request_id=self.request_id, ok=False, error=error)
            raise
