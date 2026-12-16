"""SQLite WAL 启动、busy 重试、大载荷外置与选择性事件恢复。"""
from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from unittest import mock

from trina.engagement_store import EngagementStore
from trina.events import EventBus
from trina.scope import ExecutionLease, execution_window
from trina.sqlite_support import (
    BUSY_TIMEOUT_MS,
    SQLiteBusyError,
    connect_sqlite,
    initialize_sqlite,
    retry_sqlite,
)
from trina.tools.http import HttpResult
from trina.traffic import TrafficStore


class _FakeResult:
    def fetchone(self):
        return ("wal",)


class _FakeConnection:
    def __init__(self):
        self.statements: list[str] = []
        self.commits = 0
        self.row_factory = None

    def execute(self, sql, params=()):
        self.statements.append(str(sql))
        return _FakeResult()

    def commit(self):
        self.commits += 1


class StorageResilienceTests(unittest.TestCase):
    def test_busy_timeout_is_always_the_first_statement(self):
        fake = _FakeConnection()
        with mock.patch("trina.sqlite_support.sqlite3.connect", return_value=fake):
            connect_sqlite("C:/example/engagement.sqlite3", row_factory=sqlite3.Row)
        self.assertEqual(fake.statements[0], f"PRAGMA busy_timeout={BUSY_TIMEOUT_MS}")
        self.assertIn("PRAGMA synchronous=NORMAL", fake.statements[1:])

    def test_initialize_sqlite_splits_schema_statements_and_retries(self):
        fake = _FakeConnection()
        schema = "CREATE TABLE IF NOT EXISTS a (x TEXT);\nCREATE TABLE IF NOT EXISTS b (y TEXT);"
        initialize_sqlite(fake, schema, db_path="C:/tmp/engagement.sqlite3")
        statements = fake.statements
        self.assertEqual(statements[0], "PRAGMA journal_mode=WAL")
        creates = [s for s in statements if s.startswith("CREATE TABLE")]
        self.assertEqual(len(creates), 2)
        self.assertTrue(all(";" not in s for s in creates))
        self.assertGreaterEqual(fake.commits, 1)

    def test_retry_busy_family_is_bounded_and_mentions_db_path(self):
        path = "C:/tmp/work/engagement.sqlite3"

        def busy_once() -> str:
            busy_once.calls += 1
            if busy_once.calls < 3:
                raise sqlite3.OperationalError("database is locked")
            return "ok"

        busy_once.calls = 0
        with mock.patch("trina.sqlite_support.time.sleep"):
            self.assertEqual(retry_sqlite(busy_once, db_path=path, base_delay=0, max_delay=0), "ok")
        self.assertEqual(busy_once.calls, 3)

        def always_busy():
            raise sqlite3.OperationalError("database table is locked")

        with mock.patch("trina.sqlite_support.time.sleep"):
            with self.assertRaises(SQLiteBusyError) as raised:
                retry_sqlite(always_busy, db_path=path, attempts=3, base_delay=0, max_delay=0)
        self.assertIn(path, str(raised.exception))
        self.assertIn("3", str(raised.exception))

    def test_memory_backends_work_without_files(self):
        store = EngagementStore(":memory:")
        self.addCleanup(store.close)
        eng = store.get_or_create_engagement("http://127.0.0.1:8080", workspace="/tmp/ws")
        store.upsert_asset(eng["engagement_id"], "endpoint", "http://127.0.0.1:8080/a", {"method": "GET"})
        self.assertEqual(store.query(eng["engagement_id"], section="assets")["assets"][0]["data"]["method"], "GET")

        bus = EventBus(":memory:", "memory-stream")
        self.addCleanup(bus.close)
        event = bus.publish("state.updated", state={"ok": True})
        self.assertEqual(bus.replay(kinds=("state.updated",))[0].seq, event.seq)

        traffic = TrafficStore(Path(":memory:"))
        self.addCleanup(traffic.close)
        lease = ExecutionLease(10**9)
        with execution_window(lease):
            result = HttpResult(url="http://127.0.0.1/a", method="GET", status=200, headers={}, body="small")
            tid = traffic.record(result, "call-memory")
        self.assertEqual(traffic.get(tid)["response"]["body"], "small")

    def test_event_blob_externalization_replay_and_corrupt_row_skip(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / "events.sqlite3"
            bus = EventBus(path, "stream")
            self.addCleanup(bus.close)
            big = "A" * 50_000
            event = bus.publish("tool.finished", raw=big, summary="done")
            with closing(sqlite3.connect(path)) as db, db:
                body = db.execute("SELECT body FROM events WHERE seq=?", (event.seq,)).fetchone()[0]
                self.assertLess(len(body), 5000)
                self.assertNotIn("A" * 1000, body)
                self.assertEqual(len(list((root / "blobs").rglob("*"))), 2)

            self.assertEqual(bus.replay(kinds=("tool.finished",))[0].payload["raw"], big)

            with closing(sqlite3.connect(path)) as db, db:
                db.execute("INSERT INTO events(body) VALUES (?)", ("{\"truncated\":",))
                db.commit()
            good = bus.publish("tool.finished", raw="after-corrupt", summary="ok")
            events = bus.replay()
            self.assertEqual(events[-1].seq, good.seq)
            self.assertEqual([e.kind for e in events], ["tool.finished", "tool.finished"])
            self.assertTrue(bus.recovery_warnings)
            self.assertIn(str(path), bus.recovery_warnings[-1])
            self.assertIn("seq=", bus.recovery_warnings[-1])

    def test_engagement_large_data_is_externalized_and_searchable(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / "engagement.sqlite3"
            store = EngagementStore(path)
            eng = store.get_or_create_engagement("http://127.0.0.1:8080", workspace=str(root))
            eid = eng["engagement_id"]
            big = "B" * 60_000
            store.upsert_asset(eid, "endpoint", "http://127.0.0.1:8080/big", {"body": big, "marker": "needle-abc"})
            with closing(sqlite3.connect(path)) as db, db:
                raw = db.execute("SELECT data_json FROM assets").fetchone()[0]
                self.assertLess(len(raw), 5000)
            found = store.query(eid, section="assets", keyword="needle-abc")
            self.assertTrue(found["found"])
            self.assertEqual(found["assets"][0]["data"]["body"], big)
            reopened = EngagementStore(path)
            self.addCleanup(reopened.close)
            self.assertEqual(reopened.query(eid, section="assets")["assets"][0]["data"]["body"], big)
            store.close()

    def test_runtime_state_large_snapshot_is_externalized_and_restored(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "events.sqlite3"
            bus = EventBus(path, "stream")
            self.addCleanup(bus.close)
            big = "S" * 250_000
            bus.publish("state.updated", tool="demo", state={"raw": big, "n": 1})
            with closing(sqlite3.connect(path)) as db:
                body_len = db.execute("SELECT length(body) FROM events").fetchone()[0]
                state_len = db.execute("SELECT length(payload) FROM runtime_state").fetchone()[0]
            self.assertLess(body_len, 5000)
            self.assertLess(state_len, 5000)
            replayed = bus.replay(kinds=("state.updated",))[0]
            self.assertEqual(replayed.payload["state"]["raw"], big)
            self.assertEqual(bus.runtime_payload(replayed)["state"]["raw"], big)

    def test_replay_skips_missing_blob_and_keeps_later_events(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / "events.sqlite3"
            bus = EventBus(path, "stream")
            self.addCleanup(bus.close)
            first = bus.publish("tool.finished", raw="B" * 50_000)
            for blob in (root / "blobs").rglob("*"):
                if blob.is_file():
                    blob.unlink()
            good = bus.publish("tool.finished", raw="small")
            events = bus.replay(kinds=("tool.finished",))
            self.assertEqual([event.seq for event in events], [good.seq])
            self.assertTrue(any("blob 缺失" in warning for warning in bus.recovery_warnings))
            self.assertNotEqual(first.seq, good.seq)

    def test_traffic_large_bodies_are_externalized_but_remain_readable(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            workspace = root / "run"
            store = TrafficStore(workspace)
            self.addCleanup(store.close)
            big = "C" * 120_000
            with execution_window(ExecutionLease(10**9)):
                result = HttpResult(url="http://127.0.0.1/big", method="GET", status=200, headers={}, body=big)
                tid = store.record(result, "call-big")
            self.assertEqual(store.get(tid)["response"]["body"], big)
            with closing(sqlite3.connect(workspace / "traffic.sqlite3")) as db:
                stored = db.execute("SELECT payload FROM traffic").fetchone()[0]
            self.assertLess(len(stored), 5000)
            self.assertTrue(any((workspace / "blobs").rglob("*")))

    def test_concurrent_engagement_openers_share_wal(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "engagement.sqlite3"

            def worker(index: int) -> str:
                store = EngagementStore(path)
                try:
                    eng = store.get_or_create_engagement("http://127.0.0.1:9999", workspace=tmp)
                    store.upsert_asset(eng["engagement_id"], "endpoint",
                                       f"http://127.0.0.1:9999/{index}", {"index": index})
                    return eng["engagement_id"]
                finally:
                    store.close()

            with ThreadPoolExecutor(max_workers=6) as pool:
                engagements = list(pool.map(worker, range(12)))
            self.assertEqual(len(set(engagements)), 1)
            store = EngagementStore(path)
            self.addCleanup(store.close)
            self.assertEqual(store.query(engagements[0], section="assets")["found"], True)


if __name__ == "__main__":
    unittest.main()
