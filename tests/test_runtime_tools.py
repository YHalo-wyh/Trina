"""基础工具名与运行时：bash、ssh、持久化 IPython/Bun 内核。"""
from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path

from trina.audit import AuditLog
from trina.config import TrinaConfig
from trina.scope import ScopeGuard
from trina.state import RunState
from trina.tools import build_registry
from trina.tools.http import HttpClient
from trina.tools.registry import ToolContext


class RuntimeToolTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.config = TrinaConfig().with_overrides(run__workspace=str(root / "runs"), audit__dir=str(root / "logs"))
        self.registry = build_registry()
        guard = ScopeGuard(self.config.scope)
        self.ctx = ToolContext(
            config=self.config, guard=guard, audit=AuditLog.open(self.config.audit_dir, "runtime"),
            state=RunState("runtime", "", "general"), http=HttpClient(guard),
            workspace=self.config.workspace_dir / "runtime", tools=self.registry,
        )
        self.addCleanup(self.ctx.extra["kernel_sessions"].close_all)

    def test_four_base_tools_are_registered_publicly(self):
        for name in ("read", "write", "edit", "bash"):
            self.assertIsNotNone(self.registry.get(name), name)
        self.assertIs(self.registry.get("edit"), self.registry.get("workspace_edit"))

    @unittest.skipUnless(shutil.which("bash"), "bash 未安装")
    def test_bash_runs_shell_command(self):
        result = self.registry.execute("bash", {"command": "echo trina-bash-ok", "cwd": "project"}, self.ctx)
        self.assertTrue(result.ok, result.error)
        self.assertIn("trina-bash-ok", result.data.get("stdout", ""))

    def test_eval_python_is_persistent_and_can_call_tools(self):
        first = self.registry.execute("eval", {"language": "python", "code": "x = 41\nprint('py', x)"}, self.ctx)
        self.assertTrue(first.ok, first.error)
        self.assertIn("py 41", first.data.get("stdout", ""))
        second = self.registry.execute(
            "eval",
            {"language": "python",
             "code": "r = call_tool('list_goals', {})\nprint('x', x, 'tool', r.get('ok'))"},
            self.ctx,
        )
        self.assertTrue(second.ok, second.error)
        self.assertIn("x 41 tool True", second.data.get("stdout", ""))

    @unittest.skipUnless(shutil.which("bun"), "bun 未安装")
    def test_eval_bun_is_persistent_and_can_call_tools(self):
        first = self.registry.execute("eval", {"language": "bun", "code": "var n = 40; console.log('bun', n)"}, self.ctx)
        self.assertTrue(first.ok, first.error)
        self.assertIn("bun 40", first.data.get("stdout", ""))
        second = self.registry.execute(
            "eval",
            {"language": "bun",
             "code": "const r = await callTool('list_goals', {}); console.log('n', n, 'tool', r.ok)"},
            self.ctx,
        )
        self.assertTrue(second.ok, second.error)
        self.assertIn("n 40 tool true", second.data.get("stdout", ""))

    def test_ssh_spec_exposes_sshfs_actions(self):
        tool = self.registry.get("ssh")
        self.assertIsNotNone(tool)
        actions = tool.spec.params["action"].enum or []
        self.assertIn("exec", actions)
        self.assertIn("mount", actions)
        self.assertIn("unmount", actions)


if __name__ == "__main__":
    unittest.main()
