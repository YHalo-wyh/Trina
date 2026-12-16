"""SQLite 连接初始化、WAL 启动与 SQLITE_BUSY 重试。

硬规则：连接创建后的**第一条** SQL 必须是 ``PRAGMA busy_timeout``。WAL 切换和
DDL 都可能立即获取文件锁，不能排在 busy handler 安装之前；Schema 初始化拆成
独立语句逐步执行，避免一条多语句脚本在锁竞争时整体失败。
"""
from __future__ import annotations

import functools
import random
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable, TypeVar

T = TypeVar("T")

BUSY_TIMEOUT_MS = 5000
BUSY_ATTEMPTS = 6
BUSY_BASE_DELAY = 0.05
BUSY_MAX_DELAY = 0.8

# SQLITE_BUSY=5, SQLITE_LOCKED=6, SQLITE_BUSY_RECOVERY=261,
# SQLITE_LOCKED_SHAREDCACHE=262, SQLITE_BUSY_SNAPSHOT=517, SQLITE_BUSY_TIMEOUT=773.
BUSY_CODES = frozenset({5, 6, 261, 262, 517, 773})
_BUSY_MARKERS = (
    "database is locked",
    "database table is locked",
    "database is busy",
    "database schema is locked",
    "sqlite_busy",
    "sqlite_locked",
)


class SQLiteBusyError(RuntimeError):
    """有界退避耗尽后仍被锁；消息保留具体 DB 路径便于排障。"""

    def __init__(self, db_path: str, attempts: int, original: sqlite3.Error):
        self.db_path = db_path
        self.attempts = attempts
        self.original = original
        super().__init__(
            f"SQLite 在 {attempts} 次有界重试后仍被占用（{db_path}）: "
            f"{type(original).__name__}: {original}"
        )


def is_memory_path(path: str | Path | None) -> bool:
    text = str(path or "").strip()
    return text == ":memory:" or text.startswith("file::memory:") or "mode=memory" in text


def memory_uri(prefix: str = "trina") -> str:
    return f"file:{prefix}-{uuid.uuid4().hex}?mode=memory&cache=shared"


def is_busy_error(exc: BaseException) -> bool:
    if not isinstance(exc, sqlite3.Error):
        return False
    code = getattr(exc, "sqlite_errorcode", None)
    if isinstance(code, int) and code in BUSY_CODES:
        return True
    if isinstance(code, int) and (code & 0xFF) in {5, 6}:
        return True
    message = str(exc).casefold()
    return any(marker in message for marker in _BUSY_MARKERS)


def retry_sqlite(
    operation: Callable[[], T],
    *,
    db_path: str | Path,
    attempts: int = BUSY_ATTEMPTS,
    base_delay: float = BUSY_BASE_DELAY,
    max_delay: float = BUSY_MAX_DELAY,
    label: str = "",
) -> T:
    """对 SQLITE_BUSY 错误族做有界指数退避；其他 SQLite 错误立即抛出。"""
    total = max(1, int(attempts))
    path = str(db_path)
    for attempt in range(total):
        try:
            return operation()
        except sqlite3.Error as exc:
            if not is_busy_error(exc):
                raise
            if attempt >= total - 1:
                raise SQLiteBusyError(path, total, exc) from exc
            delay = min(float(max_delay), float(base_delay) * (2 ** attempt))
            delay += random.uniform(0, min(float(base_delay), delay / 2 or 0.01))
            time.sleep(delay)
    raise AssertionError("unreachable")


def sqlite_retry_method(method: Callable[..., T]) -> Callable[..., T]:
    """给使用 ``self._db_label`` 的存储方法加上 SQLITE_BUSY 有界重试。"""

    @functools.wraps(method)
    def wrapper(self: Any, *args: Any, **kwargs: Any) -> T:
        db_path = getattr(self, "_db_label", str(getattr(self, "path", "sqlite")))
        return retry_sqlite(
            lambda: method(self, *args, **kwargs),
            db_path=db_path,
            label=method.__name__,
        )

    return wrapper


def connect_sqlite(
    path_or_uri: str | Path,
    *,
    uri: bool = False,
    timeout: float = BUSY_TIMEOUT_MS / 1000,
    busy_timeout_ms: int = BUSY_TIMEOUT_MS,
    row_factory: Callable[..., Any] | None = None,
) -> sqlite3.Connection:
    """新建连接并保证第一条 SQL 为 ``PRAGMA busy_timeout``。"""
    db = sqlite3.connect(str(path_or_uri), timeout=timeout, uri=uri)
    # 严禁在此前执行 WAL、DDL 或任何可能拿锁的语句。
    db.execute(f"PRAGMA busy_timeout={int(busy_timeout_ms)}")
    if row_factory is not None:
        db.row_factory = row_factory
    # 以下均为连接级设置，不获取数据库文件锁。
    db.execute("PRAGMA synchronous=NORMAL")
    db.execute("PRAGMA temp_store=MEMORY")
    db.execute("PRAGMA cache_size=-8192")
    return db


def split_statements(script: str) -> list[str]:
    """把简单 DDL 脚本拆成独立语句；本模块的表结构没有带分号的字符串字面量。"""
    return [part.strip() for part in script.split(";") if part.strip()]


def enable_wal(db: sqlite3.Connection, *, db_path: str | Path) -> None:
    retry_sqlite(
        lambda: db.execute("PRAGMA journal_mode=WAL").fetchone(),
        db_path=db_path,
        label="journal_mode",
    )


def initialize_sqlite(
    db: sqlite3.Connection,
    schema: str,
    *,
    db_path: str | Path,
    wal: bool = True,
) -> None:
    """先装好的 busy_timeout 已由 connect_sqlite 完成，这里分步做 WAL 与每条 DDL。"""
    if wal:
        enable_wal(db, db_path=db_path)
    statements = split_statements(schema)
    for statement in statements:
        retry_sqlite(lambda stmt=statement: db.execute(stmt), db_path=db_path, label="schema")
    retry_sqlite(db.commit, db_path=db_path, label="commit")


class SQLiteKeeper:
    """``:memory:`` 共享缓存数据库的保活连接。"""

    def __init__(self, prefix: str = "trina", *, row_factory: Callable[..., Any] | None = None):
        self.uri = memory_uri(prefix)
        self._lock = threading.RLock()
        self.connection = connect_sqlite(self.uri, uri=True, row_factory=row_factory)
        self.path = ":memory:"

    def connect(self, *, row_factory: Callable[..., Any] | None = None) -> sqlite3.Connection:
        return connect_sqlite(self.uri, uri=True, row_factory=row_factory)

    def close(self) -> None:
        with self._lock:
            try:
                self.connection.close()
            except sqlite3.Error:
                pass


__all__ = [
    "BUSY_CODES", "BUSY_TIMEOUT_MS", "SQLiteBusyError", "SQLiteKeeper",
    "connect_sqlite", "enable_wal", "initialize_sqlite", "is_busy_error",
    "is_memory_path", "memory_uri", "retry_sqlite", "split_statements", "sqlite_retry_method",
]
