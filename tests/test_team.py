"""普通编程项目的共享任务板、独立工作树和验收回归。"""
from __future__ import annotations

import contextlib
import io
import json
import shutil
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from trina.audit import AuditLog
from trina.cli import main
from trina.config import TrinaConfig
from trina.team import CodeTeam
from trina.team_board import LEASE_SECONDS, StaleClaim, TeamBoard
from trina.team_plan import filename, plan
from trina.tools import build_registry
from trina.tools.team import registry


def writer(name, *, needs=None, files=None, weight=1):
    return {"id": name, "goal": "实现 " + name, "files": files or [name + ".py"],
            "needs": needs or [], "weight": weight}


def explore(name):
    return {"id": name, "goal": "查看模块", "kind": "explore"}


def output(**fields):
    return json.dumps(fields, ensure_ascii=False)


def step(pattern, **fields):
    return {"match": pattern, "response": output(**fields)}


def action(pattern, tool, **params):
    return step(pattern, tool=tool, params=params)


def write_steps(name, content):
    pattern = f'"id": "{name}", "role": "write"'
    return [action(pattern, "write", path=f"{name}.py", content=content),
            step(pattern, summary=f"{name} 完成", partial=False)]


class BoardTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "board.sqlite3"
        self.board = TeamBoard(self.path, "run")

    def setup_plan(self, tasks):
        self.board.create(tasks, "a", check=["test"])

    def statuses(self):
        return {t["id"]: t["status"] for t in self.board.snapshot()["tasks"]}

    def test_validation_and_modes(self):
        for path in ("../x", "./x", "C:/x", "a//b", "bad\\x", "/a", "abc/./x", ".git/config", "CON", "."):
            with self.subTest(path=path), self.assertRaises(ValueError):
                filename(path)
        for tasks in ([], [writer("a", needs=["b"])], [writer("a"), writer("a")],
                      [writer("a", needs=["b"]), writer("b", needs=["a"])],
                      [dict(writer("a"), check=["bad"])], [dict(explore("a"), files=["b"])]):
            with self.assertRaises(ValueError):
                plan(tasks)
        for expected, tasks in (("single", [writer("a")]), ("explore", [explore("a")]),
                                ("parallel", [writer("a"), writer("b")]),
                                ("team", [writer("a"), writer("b", files=["A.py"])])):
            self.assertEqual(plan(tasks)[0], expected)
        with self.assertRaises(ValueError):
            self.board.create([writer("a")], "head", check=[])

    def test_dispatch_fills_free_slots_with_one_consistent_snapshot(self):
        self.setup_plan([writer("a"), writer("overlap", files=["A.py"]), writer("b"),
                         writer("c", needs=["b"]), explore("read1"), explore("read2"), explore("read3")])
        claims, tasks = self.board.claim_batch(4)
        self.assertEqual({t["id"] for t in claims}, {"a", "b", "read1", "read2"})
        self.assertEqual(len({t["owner"] for t in claims}), 4)
        self.assertEqual(tasks, self.board.snapshot()["tasks"])
        self.assertIsNone(self.board.claim())
        self.board.submit(claims[0], {"summary": "完成", "patch_sha256": "digest"})
        review, _ = self.board.claim_batch(4)
        self.assertEqual([t["role"] for t in review], ["review"])
        with self.assertRaises(ValueError):
            self.board.claim_batch(0)

    def test_active_dock_and_unabridged_result(self):
        from trina.team_console import TeamConsole
        import threading
        self.setup_plan([explore("read1"), explore("read2")])
        team = TeamConsole(lambda _: None)
        team.thread = threading.current_thread()
        claims, tasks = self.board.claim_batch(2)
        team._dispatch(tasks)
        team._activity("expired", "stale")
        team._activity(claims[0]["owner"], "read")
        self.assertEqual(len(team.dock()), 3)
        self.assertIn(" · read ", team.dock()[1][1])
        self.assertNotIn("stale", team.live_text())
        self.assertNotIn("read2", team.live_text("read1"))
        self.board.submit(claims[0], {"summary": "x" * 600 + "最后的证据"})
        state = self.board.snapshot()
        team._dispatch(state["tasks"])
        self.assertIn("最后的证据", team.live_text("read1"))
        self.assertIn("x" * 600, team.render(state))
        self.assertIn("/team status", team.render(state, brief=True))

    def test_atomic_claim_critical_path_slots_and_file_reservation(self):
        self.setup_plan([writer("a"), writer("b"), writer("c", needs=["b"], weight=8),
                         writer("d", files=["B.py"]), explore("read1"), explore("read2"), explore("read3")])
        first = self.board.claim()
        self.assertEqual(first["id"], "b")
        with ThreadPoolExecutor(max_workers=6) as pool:
            claims = list(pool.map(lambda _: TeamBoard(self.path, "run").claim(), range(6)))
        self.assertEqual({c["id"] for c in claims if c}, {"a", "read1", "read2"})
        self.assertEqual(sum(bool(c) for c in claims), 3)
        self.board.submit(first, {"summary": "完成", "patch_sha256": "digest"})
        review = self.board.claim()
        self.assertEqual(review["role"], "review")
        self.board.reject(review, "测试失败")
        self.assertEqual(self.statuses()["c"], "blocked")
        self.board.control("b", retry=True)
        self.assertEqual(self.statuses()["c"], "pending")

    def test_recover_expired_writer_and_reviewer_reject_duplicate_and_partial(self):
        self.setup_plan([writer("a"), writer("b", needs=["a"])])
        with patch("trina.team_board.time.time", return_value=100):
            abandoned = self.board.claim()
        with patch("trina.team_board.time.time", return_value=100 + LEASE_SECONDS + 1):
            claim = TeamBoard(self.path, "run").claim()
            self.assertNotEqual(abandoned["owner"], claim["owner"])
            with self.assertRaises(StaleClaim):
                self.board.renew(abandoned)
            with self.assertRaises(ValueError):
                self.board.submit(claim, {"partial": True, "summary": "一部分"})
            with self.assertRaises(ValueError):
                self.board.accept(claim, {})
            result = {"summary": "完成", "patch_sha256": "digest"}
            self.board.submit(claim, result)
            with self.assertRaises(StaleClaim):
                self.board.submit(claim, result)
            old_review = self.board.claim()
        review = self.board.claim()
        with self.assertRaises(StaleClaim):
            self.board.accept(old_review, {})
        self.assertEqual(review["result"], result)
        receipt = {"exit_code": 0, "check": ["test"], "commit": "next", "patch_sha256": "wrong"}
        with self.assertRaises(ValueError):
            self.board.accept(review, receipt)
        self.assertIsNone(self.board.claim())
        self.board.accept(review, dict(receipt, patch_sha256="digest"))
        child = self.board.claim()
        self.assertEqual(child["base"], "next")
        self.assertEqual(child["deps"], {"a": review["rev"] + 1})
        self.board.control("b")
        with self.assertRaises(StaleClaim):
            self.board.submit(child, result)
        self.assertTrue(self.board.snapshot(after=review["rev"])["events"])

    def test_memory_cas_and_inbox_isolation(self):
        self.setup_plan([explore("first"), dict(explore("second"), watch=["api"])])
        a, b = self.board.claim(), self.board.claim()
        self.board.message(a, to="second", body="见约定")
        seq = self.board.message(b)[0]["seq"]
        self.board.message(a, ack=seq)
        self.assertEqual(self.board.message(b)[0]["body"], "见约定")
        self.assertFalse(self.board.message(b, ack=seq))
        result = {"summary": "ok", "versions": {"api": 0}, "proposals": {"api": "v1"}}
        self.board.submit(a, result)
        self.assertEqual(self.board.fact(b, "api")["rev"], 0)
        self.board.accept(self.board.claim(), {"approved": True})
        self.assertEqual(self.board.fact(b, "api")["rev"], 1)
        self.assertIn("api", self.board.message(b)[0]["body"])
        self.board.submit(b, result)
        with self.assertRaisesRegex(ValueError, "约定"):
            self.board.accept(self.board.claim(), {"approved": True})

    def test_private_registry(self):
        self.assertEqual(registry("review", True).names(), ["task", "workspace_read"])
        self.assertNotIn("workspace_write", registry("explore", True).names())
        self.assertNotIn("agent", registry("write", False).names())
        self.assertNotIn("agent", build_registry().names())
        self.assertIsNone(registry("write", True).get("shell"))

    def test_release_and_cancel_are_fenced(self):
        self.setup_plan([writer("a"), writer("b", needs=["a"])])
        old = self.board.claim()
        self.board.release(old)
        self.assertEqual(self.statuses()["a"], "ready")
        current = self.board.claim()
        self.assertNotEqual(old["owner"], current["owner"])
        self.board.cancel_open()
        self.assertEqual(self.statuses(), {"a": "cancelled", "b": "cancelled"})
        with self.assertRaises(StaleClaim):
            self.board.renew(current)


@unittest.skipUnless(shutil.which("git"), "需要 Git")
class TeamIntegrationTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.project = self.root / "project"
        self.project.mkdir()
        current = patch("pathlib.Path.cwd", return_value=self.project)
        current.start()
        self.addCleanup(current.stop)
        self.script = self.root / "fixture.json"
        self.cfg = TrinaConfig().with_overrides(
            run__workspace=str(self.root / "runs"), audit__dir=str(self.root / "logs"),
            report__output_dir=str(self.root / "reports"), llm__backend="replay", llm__max_steps=8,
            llm__replay_script=str(self.script), scope__max_qps=1000)
        self.team = CodeTeam(self.cfg)
        with self.team._context("setup") as repo:
            repo.git("init", "-b", "main", write=True)
            (self.project / "base.py").write_text("a = 1\n", encoding="utf-8")
            repo.git("add", "--", "base.py", write=True)
            repo.git("commit", "-m", "base", write=True)
            self.base = repo.baseline()
        self.check = [sys.executable, "-B", "-c",
                      "from pathlib import Path; assert all('BAD' not in f.read_text() for f in Path().glob('*.py'))"]

    def replay(self, *steps):
        self.script.write_text(output(steps=steps), encoding="utf-8")

    def assert_clean(self):
        with self.team._context("verify") as repo:
            self.assertEqual(repo.baseline(), self.base)
            self.assertEqual(repo.git("worktree", "list", "--porcelain").count("worktree "), 1)
        self.assertEqual((self.project / "base.py").read_text(), "a = 1\n")
        for log in self.cfg.audit_dir.glob("*.jsonl"):
            verified, error = AuditLog(log, log.stem).verify()
            self.assertTrue(verified, error)

    def test_parallel_git_and_independent_review(self):
        self.replay(*write_steps("a", "x = 3\n"), *write_steps("b", "y = 4\n"),
                    step('"role": "review"', approved=True, summary="符合要求"))
        manifest = self.root / "tasks.json"
        manifest.write_text(json.dumps([writer("a"), writer("b")]), encoding="utf-8")
        config = self.root / "config.yaml"
        config.write_text("llm:\n  backend: replay\n  max_steps: 6\n", encoding="utf-8")
        stream = io.StringIO()
        with contextlib.redirect_stdout(stream):
            code = main(["team", "run", "--config", str(config), "--plan", str(manifest),
                         "--replay", str(self.script), "--review", "--check", *self.check])
        state = json.loads(stream.getvalue())
        self.team = CodeTeam(self.cfg, state["run_id"])
        self.assertIn("finished", state, [(t["status"], t["feedback"]) for t in state["tasks"]])
        self.assertEqual(code, 0)
        self.assertEqual(state["patch"], self.team.status()["patch"])
        self.assertEqual(state["metrics"]["accepted"], 2)
        self.assertEqual(state["mode"], "parallel")
        self.assertTrue(all(t["receipt"]["exit_code"] == 0 for t in state["tasks"]))
        self.assertTrue(all(t["receipt"]["approved"] for t in state["tasks"]))
        patch_text = Path(state["patch"]).read_text(encoding="utf-8")
        self.assertIn("+x = 3", patch_text)
        self.assertIn("+y = 4", patch_text)
        with self.team._context("check-patch") as repo:
            repo.git("apply", "--check", "--", state["patch"])
            self.assertEqual(repo.git("show", state["head"] + ":a.py").strip(), "x = 3")
            self.assertEqual(repo.git("show", state["head"] + ":b.py").strip(), "y = 4")
        self.assertTrue((self.team.workspace / "state.json").is_file())
        self.assertTrue((self.cfg.report_dir / f"{self.team.run_id}_report.html").is_file())
        self.assert_clean()

    def test_failed_check_blocks_downstream_resume_from_same_base(self):
        self.replay(*write_steps("a", "BAD\n"))
        state = self.team.start(tasks=[writer("a"), dict(writer("b", needs=["a"]), watch=["format"])],
                                check=self.check)
        self.assertEqual([t["status"] for t in state["tasks"]], ["changes_requested", "blocked"], state)
        self.assertEqual(state["head"], self.base)
        self.assertTrue(Path(state["tasks"][0]["result"]["patch"]).is_file())
        failure = state["tasks"][0]["last_failure"]
        self.assertNotEqual(failure["exit_code"], 0)
        self.assertIn("AssertionError", failure["output"])
        self.assertTrue(Path(failure["audit"]).is_file())
        resumed = CodeTeam(self.cfg, self.team.run_id)
        with self.assertRaises(ValueError):
            resumed.resume(["different"], ["a"])
        self.replay(action('"id": "a"', "memory", action="propose", key="format", value="number"),
                    action('"id": "a"', "agent", action="send", to="b", body="use numbers"),
                    *write_steps("a", "new = 1\n"),
                    action('"id": "b".*number.*use numbers', "write", path="b.py", content="new = 2\n"),
                    step('"id": "b"', summary="沿用约定"))
        final = resumed.resume(self.check, ["a"])
        self.assertIn("finished", final, [t["feedback"] for t in final["tasks"]])
        self.assertEqual(final["metrics"]["rework"], 1)
        self.assertEqual(final["tasks"][1]["base"], final["tasks"][0]["integrated"])
        self.assertEqual(final["tasks"][1]["result"]["versions"], {"format": 1})
        self.assertEqual(final["tasks"][0]["attempt"], 2)
        self.assert_clean()

    def test_dirty_project_and_out_of_scope_edits(self):
        draft = self.project / "draft.txt"
        draft.write_text("local")
        with self.assertRaisesRegex(ValueError, "未提交"):
            self.team.start(tasks=[writer("a")], check=self.check)
        self.assertEqual(draft.read_text(), "local")
        draft.unlink()
        self.replay(action("write", "write", path="../base.py", content="NO"),
                    action("write", "write", path="base.py", content="NO"),
                    step("write", summary="changed"))
        state = self.team.start(tasks=[writer("a")], check=self.check)
        self.assertEqual(state["tasks"][0]["status"], "failed")
        self.assertEqual(state["head"], self.base)
        self.assert_clean()

    def test_cli_goal_and_read_only_evidence(self):
        self.replay(step("编程 Commander", tasks=[explore("read")]),
                    action('"role": "explore"', "read", path="base.py"),
                    step('"role": "explore"', summary="base.py 第一行 a = 1"),
                    step('"role": "review"', approved=True, summary="已核实"))
        stream = io.StringIO()
        config = self.root / "config.yaml"
        config.write_text("llm:\n  backend: replay\n  max_steps: 6\n", encoding="utf-8")
        with contextlib.redirect_stdout(stream):
            code = main(["team", "run", "--config", str(config), "--goal", "查看模块",
                         "--replay", str(self.script)])
        state = json.loads(stream.getvalue())
        self.assertEqual(code, 0, state)
        self.assertEqual(state["mode"], "explore")
        self.assertEqual(state["head"], self.base)
        self.assertEqual(state["tasks"][0]["result"]["reads"], ["base.py"])
        updated = io.StringIO()
        with contextlib.redirect_stdout(updated):
            self.assertEqual(main(["team", "status", state["run_id"], "--config", str(config),
                                   "--after", str(state["events"][-1]["seq"])]), 0)
        self.assertEqual(json.loads(updated.getvalue())["events"], [])
        self.assert_clean()

    def test_slash_team_routes_plain_text_and_searches_real_repository(self):
        from trina.interactive import Console
        self.replay(step("编程 Commander", tasks=[explore("locate")]),
                    action('"role": "explore"', "task", action="search", query="a = 1"),
                    step('"path": "base.py", "line": 1', summary="定义位于 base.py 第 1 行"),
                    step('"role": "review"', approved=True, summary="已核对"))
        output = []
        console = Console(self.cfg, output=output.append, autostart_lab=False)
        self.addCleanup(console._cleanup)
        console.handle("/team")
        self.assertTrue(console.team.enabled)
        console.handle("查找赋值语句 --check 这只是用户输入")
        console.team.thread.join(30)
        self.assertFalse(console.team.running)
        state = console.team.team.status()
        self.assertEqual(state["check"], [])
        self.assertEqual(state["metrics"]["accepted"], 1, output)
        self.assertIsNone(console.chat)
        console.handle("/team status")
        self.assertIn("base.py", output[-1])
        console.handle("/team off")
        self.assertFalse(console.team.enabled)
        self.assert_clean()

    def test_team_file_read_pagination_and_stale_edit(self):
        from trina.tools.team import Session
        board = self.team.board
        board.create([writer("a", files=["base.py"])], self.base, check=self.check)
        task = board.claim()
        with self.team._context("edits") as repo, repo.checkout(self.base):
            ctx = repo.ctx
            ctx.extra["team_session"] = Session(board, task, repo, ["base.py"])
            tools = registry("write", False)
            args = {"path": "base.py", "content": "overwritten"}
            self.assertFalse(tools.execute("write", args, ctx).ok)
            read = tools.execute("read", {"path": "base.py", "line_count": 1}, ctx)
            self.assertTrue(read.ok, read.error)
            self.assertIsNone(read.data["next_line"])
            path = repo.file("base.py", write=True)
            path.write_text("a = 2\nb = 3\n")
            self.assertFalse(tools.execute("write", args, ctx).ok)
            self.assertEqual(path.read_text(), "a = 2\nb = 3\n")
            read = tools.execute("read", {"path": "base.py", "line_count": 1}, ctx)
            self.assertEqual(read.data["next_line"], 2)
            path.write_text("a = 1\n")
        self.assert_clean()

    def test_outdated_read_does_not_promote_otherwise_clean_patch(self):
        board = self.team.board
        board.create([writer("a", files=["base.py"]), writer("b")], self.base, check=self.check)
        a, b = board.claim(), board.claim()
        self.assertEqual(board.context(b)["parallel_files"], {"a": ["base.py"]})
        self.replay(action('"id": "a"', "edit", path="base.py", old="a = 1", new="a = 2"),
                    step('"id": "a"', summary="修改基线"),
                    action('"id": "b"', "read", path="base.py"), *write_steps("b", "y = 1\n"))
        self.team._execute(a, self.check, False, True)
        self.team._execute(b, self.check, False, True)
        self.team._execute(board.claim(), self.check, False, True)
        head = board.snapshot()["head"]
        self.assertNotEqual(head, self.base)
        # 两份补丁改动的文件互不重叠，但 b 读取了 a 更新前的 base.py。
        self.assertEqual(board.snapshot()["tasks"][1]["result"]["reads"], ["base.py"])
        self.team._execute(board.claim(), self.check, False, True)
        state = board.snapshot()
        self.assertEqual(state["head"], head)
        self.assertEqual(state["tasks"][1]["status"], "changes_requested")
        self.assertTrue(state["events"][-1]["data"]["conflict"])
        # 原补丁不直接晋升。调度器再次取任务时必须使用新租约和已验收的基线。
        fresh = board.claim()
        self.assertEqual((fresh["id"], fresh["attempt"], fresh["base"]), ("b", 2, head))
        self.assertNotEqual(fresh["owner"], b["owner"])
        with self.assertRaises(StaleClaim):
            board.renew(b)
        self.team._execute(fresh, self.check, False, True)
        self.team._execute(board.claim(), self.check, False, True)
        after = board.snapshot()
        self.assertTrue(after["finished"])
        self.assertEqual(sum(e["data"].get("reason") == "retry_stale" for e in after["events"]), 1)
        self.assert_clean()

    def test_changed_patch_and_negative_independent_review_are_rejected(self):
        board = self.team.board
        board.create([writer("a")], self.base, check=self.check, review=True)
        self.replay(*write_steps("a", "x = 1\n"), step('"role": "review"', approved=False, summary="缺少用例"))
        self.team._execute(board.claim(), self.check, True, False)
        review = board.claim()
        Path(review["result"]["patch"]).write_text("changed")
        self.team._execute(review, self.check, True, False)
        self.assertIn("摘要", board.snapshot()["tasks"][0]["feedback"])
        final = self.team.resume(self.check, ["a"])
        self.assertEqual(final["head"], self.base)
        self.assertIn("缺少用例", final["tasks"][0]["feedback"])
        self.assertNotIn("patch", final)
        self.assertIsNone(board.claim())
        self.assert_clean()
