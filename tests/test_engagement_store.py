"""ARTEX 风格 SQLite WAL 双图持久化、查询工具与代理过滤单测。"""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from trina.engagement_store import EngagementStore, normalize_target_key
from trina.state import RunState
from trina.tools.casebook import query_engagement
from trina.tools.http import _external_proxies
from trina.tools.http_proxy import TaskHttpProxy, is_trina_proxy_url


class TestEngagementStore(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "engagement.sqlite3"
        self.store = EngagementStore(self.db_path)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_normalize_and_reuse_same_target_engagement(self) -> None:
        self.assertEqual(normalize_target_key("HTTP://Example.COM:8080/api/"), "http://example.com:8080/api")
        first = self.store.get_or_create_engagement("http://127.0.0.1:8000/", workspace=self.tmp.name, goal="初探")
        second = self.store.get_or_create_engagement("HTTP://127.0.0.1:8000", workspace=self.tmp.name, goal="深测")
        self.assertEqual(first["engagement_id"], second["engagement_id"])
        self.assertEqual(second["goal"], "深测")
        self.assertEqual(len(self.store.list_engagements()), 1)

    def test_sync_and_hydrate_across_restarts(self) -> None:
        eng = self.store.get_or_create_engagement("http://10.0.0.5", workspace=self.tmp.name)
        eid = eng["engagement_id"]
        # 空状态不返回摘要，避免污染首轮上下文
        self.assertEqual(self.store.render_resume_digest(eid), "")

        state = RunState(run_id="run-1", target="http://10.0.0.5", goal="web audit")
        host = state.host("10.0.0.5")
        host.alive = True
        host.add_port(80, service="http", banner="nginx")
        host.technologies.append("nginx")
        host.web_paths.append("/admin")
        state.absorb({
            "credentials": [{"target": "10.0.0.5", "service": "http", "username": "alice", "verified": True}],
            "flags": [{"value": "flag{persist_ok}", "source": "exploit.py"}],
        })
        state.add_finding({
            "title": "Admin SQLi",
            "vuln_class": "sqli",
            "url": "http://10.0.0.5/admin",
            "parameter": "id",
            "severity": "high",
            "status": "verified",
            "evidence": [{"traffic_id": "tr-001"}],
        })
        state.casebook.setdefault("assets", []).append({
            "id": "ast-web-1",
            "type": "endpoint",
            "value": "http://10.0.0.5/api/orders",
            "tested_principals": ["anonymous", "alice"],
        })

        counts = self.store.sync_from_run_state(eid, state)
        self.assertGreaterEqual(counts["assets"], 4)
        self.assertEqual(counts["findings"], 1)
        self.assertGreaterEqual(counts["edges"], 4)

        # 模拟进程重启：重新打开 SQLite 并恢复到全新 RunState
        reopened = EngagementStore(self.db_path)
        reopened.upsert_exploration_node(eid, "dead-1", "failed_path", "目录爆破 /backup 返回 404", status="refuted")
        fresh = RunState(run_id="run-2", target="http://10.0.0.5", goal="resume")
        restored = reopened.hydrate_run_state(eid, fresh)
        self.assertEqual(restored["hosts"], 1)
        self.assertEqual(restored["credentials"], 1)
        self.assertEqual(restored["findings"], 1)
        self.assertEqual(restored["flags"], 1)
        self.assertIn("10.0.0.5", fresh.hosts)
        self.assertIn(80, fresh.hosts["10.0.0.5"].ports)
        self.assertEqual(fresh.findings[0].title, "Admin SQLi")

        digest = reopened.render_resume_digest(eid)
        self.assertIn("历史持久化上下文", digest)
        self.assertIn("Admin SQLi", digest)
        self.assertIn("目录爆破 /backup 返回 404", digest)

        # 结构化查询与删除
        q = reopened.query(eid, section="findings", status="verified", keyword="sqli")
        self.assertTrue(q["found"])
        self.assertEqual(len(q["findings"]), 1)
        self.assertTrue(reopened.delete_engagement(eid))
        self.assertIsNone(reopened.get_engagement(eid))

    def test_sync_from_coordination_snapshot(self) -> None:
        eng = self.store.get_or_create_engagement("127.0.0.1", workspace=self.tmp.name)
        eid = eng["engagement_id"]
        snap = {
            "asset_graph": [{"kind": "endpoint", "key": "http://127.0.0.1/login"}],
            "exploration_graph": [{"id": "exp-1", "kind": "hypothesis", "status": "refuted", "summary": "弱口令已排除"}],
            "intents": [{"id": "int-2", "target": "127.0.0.1", "goal": "测 JWT", "status": "pending", "depends_on": ["int-1"]}],
        }
        counts = self.store.sync_from_coordination(eid, snap)
        self.assertEqual(counts["assets"], 1)
        self.assertEqual(counts["nodes"], 2)
        self.assertEqual(counts["edges"], 1)

    def test_query_engagement_tool(self) -> None:
        eng = self.store.get_or_create_engagement("http://lab.local", workspace=self.tmp.name)
        eid = eng["engagement_id"]
        self.store.upsert_asset(eid, "endpoint", "http://lab.local/login", {"method": "POST"})
        ctx = SimpleNamespace(
            config=SimpleNamespace(workspace_dir=Path(self.tmp.name)),
            extra={"engagement_store": self.store, "engagement_id": eid},
        )
        res = query_engagement(ctx, section="assets", keyword="login")
        self.assertTrue(res.ok)
        self.assertEqual(len(res.data["assets"]), 1)

    def test_external_proxies_filters_only_trina_proxy(self) -> None:
        proxy = TaskHttpProxy()
        try:
            _, trina_url = proxy.register(
                http_client=None,
                traffic_store=None,  # type: ignore[arg-type]
                call_id="c1",
                lease=None,
            )
            self.assertTrue(is_trina_proxy_url(trina_url))
            self.assertFalse(is_trina_proxy_url("http://127.0.0.1:7890"))
            with mock.patch.dict(os.environ, {
                "HTTP_PROXY": trina_url,
                "HTTPS_PROXY": "http://127.0.0.1:7890",
                "NO_PROXY": "",
            }, clear=False):
                proxies = _external_proxies("https://example.com")
                self.assertNotIn("http", proxies)
                self.assertEqual(proxies.get("https"), "http://127.0.0.1:7890")
        finally:
            proxy.close()


if __name__ == "__main__":
    unittest.main()
