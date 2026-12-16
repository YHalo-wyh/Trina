"""编程沙箱的边界、交互入口与可选的真实后端回放。"""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from trina.config import TrinaConfig
from trina.interactive import Console
from trina.scope import ScopeViolation
from trina.sandbox import SandboxSession, _copy_files, _launcher
from trina.team import CodeTeam
from trina.tools.external import ExternalRun, run_external


FIXTURES = Path(__file__).resolve().parents[1] / "harness/fixtures/team"


class SandboxTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.source = self.root / "原项目"
        self.source.mkdir()
        self.copy = self.root / "sandbox/project"
        self.copy.mkdir(parents=True)
        cwd = patch("pathlib.Path.cwd", return_value=self.source)
        cwd.start()
        self.addCleanup(cwd.stop)
        self.config = TrinaConfig(path=self.root / "test.yaml").with_overrides(
            llm__backend="replay", llm__replay_script=str(FIXTURES / "first.json"), scope__max_qps=1000)
        self.session = SandboxSession("bwrap", self.copy)
        self.output = []
        self.console = Console(self.config, output=self.output.append, plain=True)
        self.addCleanup(self.console._cleanup)

    def enter(self):
        with patch.object(SandboxSession, "start", return_value=self.session):
            self.console.handle("/sandbox on")
        self.assertIs(self.console.config.sandbox_session, self.session, self.output)
        return self.console._ensure_chat()

    def test_switch_and_catalog(self):
        self.assertIsNone(self.config.sandbox_session)
        with (patch.object(self.console, "_page", return_value="on docker") as page,
              patch.object(SandboxSession, "start", return_value=self.session) as start):
            self.console.handle("/sandbox")
            page.assert_called_once()
            start.assert_called_once_with(self.config, "docker")
        self.assertNotIn("sandbox_session", self.console.config.to_dict())
        self.assertNotEqual(self.console.config.workspace_dir, self.config.workspace_dir)
        self.assertIn("沙箱", self.console._footer_context().status)
        self.assertEqual(self.console._footer_context().directory, str(self.copy))
        self.assertEqual(len(self.console.registry.names()), 8)
        self.assertIsNotNone(self.console.registry.get("shell"))
        with patch.object(self.console, "_delegate") as delegate, patch.object(self.console, "_cmd_subworker") as swarm:
            for command in ["/tools", "/tools run browser", "/tool terminal_start", "/repo", "/subworker start",
                            "/schedule", "/resume", "/team plan ../other.json"]:
                self.console.handle(command)
            delegate.assert_not_called()
            swarm.assert_not_called()
        self.console.handle("/team")
        self.console.handle("/sandbox off")
        self.assertIs(self.console.config, self.config)
        self.assertFalse(self.console.team.enabled)
        self.assertTrue(self.copy.is_dir())

    def test_failure_is_blocking_and_busy_switch_refused(self):
        with (patch.object(SandboxSession, "start", side_effect=ValueError("probe failed")),
              patch.object(self.console, "_start_chat_turn") as chat):
            self.console.handle("/sandbox on")
            self.console.handle("check")
            self.console.handle("/tools run shell")
            self.assertTrue(self.console._sandbox_blocked)
            chat.assert_not_called()
            self.console.handle("/sandbox off")
            self.assertFalse(self.console._sandbox_blocked)
        with patch.object(SandboxSession, "start") as start:
            with patch.object(self.console.team, "thread") as worker:
                worker.is_alive.return_value = True
                self.console.handle("/sandbox on")
                start.assert_not_called()
            self.console.handle("/queue add pending")
            self.console.handle("/sandbox on")
            start.assert_not_called()

    def test_invalid_probe_never_copies_source(self):
        (self.source / "example.py").write_text("private")
        with patch.object(SandboxSession, "execute", return_value=ExternalRun(ok=True, stdout="unexpected")):
            self.console.handle("/sandbox on")
        self.assertTrue(self.console._sandbox_blocked)
        self.assertFalse(list(self.config.workspace_dir.rglob("example.py")))
        self.assertIsNone(self.config.sandbox_session)

    def test_restricted_level_applies_before_isolation(self):
        self.config.scope.trust_mode = "restricted"
        self.config.scope.exploit_level = "detect"
        chat = self.enter()
        with patch("trina.sandbox.run_external") as launch:
            with self.assertRaises(ScopeViolation):
                run_external(["python3", "-V"], chat.ctx, tool="terminal_exec",
                             required_level="exploit", cwd=str(self.copy))
            launch.assert_not_called()

    def test_file_tools_and_manual_entry(self):
        (self.source / "example.txt").write_text("old")
        chat = self.enter()
        self.console.handle("/tools run write --param path=example.txt --param content=new")
        self.assertEqual((self.copy / "example.txt").read_text(), "new", self.output)
        self.assertEqual((self.source / "example.txt").read_text(), "old")
        run = lambda name, **args: chat.registry.execute(name, args, chat.ctx)
        self.assertTrue(run("read", path="example.txt").ok)
        self.assertTrue(run("workspace_search", query="new").data["matches"])
        self.assertEqual(len(run("workspace_find").data["files"]), 1)
        for bad in ("../outside", ".git/config", ".env", "test:stream", str(self.source / "example.txt")):
            self.assertFalse(run("write", path=bad, content="bad").ok)
            self.assertFalse(run("read", path=bad).ok)
        self.assertFalse(run("write", path="artifact", root="run", content="bad").ok)
        self.assertFalse(run("workspace_search", path=str(self.source), query="old").ok)
        self.assertEqual((self.source / "example.txt").read_text(), "old")
        self.assertFalse(run("write", path=".", content="bad").ok)
        self.assertFalse(self.copy.with_name("project.trina-tmp").exists())
        self.console.handle("/new")
        self.assertIs(self.console.config.sandbox_session, self.session)
        self.assertEqual((self.copy / "example.txt").read_text(), "new")

    def test_links_and_exclusions(self):
        for name in (".env", ".env.dev", "example.key", "plain", "untracked"):
            (self.source / name).write_text("text")
        self.assertEqual(_copy_files(self.source, self.copy, tracked={".env", ".env.dev", "example.key", "plain"}), 1)
        try:
            (self.copy / "external").symlink_to(self.source, target_is_directory=True)
        except OSError:
            self.skipTest("当前账户不可创建目录链接")
        with self.assertRaises(ValueError):
            self.session.file("external/plain")
        self.assertEqual(_copy_files(self.copy, self.root / "staging"), 1)

    def test_launcher_and_no_host_fallback(self):
        argv = ["python3", "-c", "print('quoted $value')"]
        for engine in ("bwrap", "docker"):
            with patch("trina.sandbox.host_program", return_value="docker"):
                command = _launcher(engine, self.copy, ".", argv, 7)
            self.assertEqual(command[-3:], argv)
            self.assertEqual(command[-4], "7")
            for flag in (["--network=none", "--read-only", "--pull=never", "--cap-drop=ALL", "--user=65534:65534"]
                         if engine == "docker" else ["--unshare-all", "--clearenv", "--disable-userns", "--ro-bind"]):
                self.assertIn(flag, command)
        chat = self.enter()
        with (patch("trina.sandbox.run_external", return_value=ExternalRun(ok=False, error="offline")) as launch,
              patch("trina.tools.external.which", side_effect=AssertionError("不能在宿主解析命令"))):
            result = chat.registry.execute("shell", {"argv": argv}, chat.ctx)
            self.assertFalse(result.ok)
            self.assertIn("offline", result.error)
            launch.assert_called_once()
            for options in ({"background": True}, {"allow_detached_children": True}, {"target": "external"}):
                self.assertFalse(run_external(argv, chat.ctx, tool="terminal_exec", cwd=str(self.copy), **options).ok)
            self.assertFalse(run_external(argv, chat.ctx, tool="unknown").ok)
            launch.assert_called_once()

    @unittest.skipUnless(os.getenv("TRINA_TEST_SANDBOX") in {"bwrap", "docker"}, "需显式选择本机沙箱后端")
    def test_live_console_and_team(self):
        engine = os.environ["TRINA_TEST_SANDBOX"]
        team = CodeTeam(self.config)
        with team._context("setup") as repo:
            repo.git("init", "-b", "main", write=True)
            (self.source / "base.py").write_text("a = 1\n")
            (self.source / "check.py").write_text(
                "from core import default\nimport os, socket\n"
                "assert os.getcwd() == '/tmp/project'\n"
                "assert [i[1] for i in socket.if_nameindex()] == ['lo']\n"
                "assert default() == 1\nprint('PASS')\n")
            repo.git("add", "--", "base.py", "check.py", write=True)
            repo.git("commit", "-m", "base", write=True)
            (self.source / "base.py").write_text("a = 1  # local\n")
            (self.source / "private.txt").write_text("host only")
        self.console.handle("/sandbox on " + engine)
        config = self.console.config
        self.assertIsNotNone(config.sandbox_session, self.output)
        chat = self.console._ensure_chat()
        script = ("import os, socket, sys, pathlib; p = pathlib.Path; "
                  "assert 'TRINA_TEST_MARKER' not in os.environ; "
                  "assert not any(p(f).exists() for f in ('.git','private.txt','/mnt/c')); "
                  "assert 'local' in p('base.py').read_text(); "
                  "assert sys.argv[1] == 'two words $HOME'; "
                  "assert sys.stdin.read().strip() == 'input'; "
                  "assert [i[1] for i in socket.if_nameindex()] == ['lo']; "
                  "p('base.py').write_text('discard'); print(os.getcwd())")
        with patch.dict(os.environ, TRINA_TEST_MARKER="host-only"):
            result = chat.registry.execute("shell", {"argv": ["python3", "-c", script, "two words $HOME"],
                                                     "input": "input\n"}, chat.ctx)
        self.assertTrue(result.ok, (result.error, result.data))
        self.assertEqual(result.data["stdout"].strip(), "/tmp/project")
        self.assertEqual(result.data["cwd"], "/tmp/project")
        self.assertEqual(result.data["sandbox"], engine)
        self.assertTrue(result.data["ephemeral"])
        self.assertEqual((config.sandbox_session.project / "base.py").read_text(), "a = 1  # local\n")
        team = CodeTeam(config)
        check = ["python3", "-B", "check.py"]
        state = team.start(tasks=json.loads((FIXTURES / "plan.json").read_text(encoding="utf-8")), check=check)
        self.assertEqual([t["status"] for t in state["tasks"]], ["accepted", "changes_requested", "blocked", "blocked"],
                         [t["feedback"] for t in state["tasks"]])
        retry = config.with_overrides(llm__replay_script=str(FIXTURES / "retry.json"))
        final = CodeTeam(retry, team.run_id).resume(check, ["core"])
        self.assertEqual(final["metrics"]["accepted"], 4, [t["feedback"] for t in final["tasks"]])
        self.assertTrue(Path(final["patch"]).is_file())
        self.assertTrue(all(t["receipt"]["sandbox"] == engine for t in final["tasks"] if t["kind"] == "write"))
        self.assertFalse((self.source / "core.py").exists())
        self.console.handle("/sandbox off")
        self.assertIsNone(self.console.config.sandbox_session)
