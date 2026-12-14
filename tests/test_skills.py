"""轻量级 SKILL.md 发现、渐进加载、路径护栏、工具注册与控制台命令测试。"""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from trina.audit import AuditLog
from trina.config import TrinaConfig
from trina.interactive import Console
from trina.scope import ScopeGuard
from trina.skills import discover_skills, load_skill_doc, skills_index_block
from trina.state import RunState
from trina.tools import build_registry
from trina.tools.registry import ToolContext


class SkillModuleTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.config = TrinaConfig().with_overrides(
            run__workspace=str(self.root / "runs"),
            audit__dir=str(self.root / "logs"),
        )

    def test_builtin_ctf_skills_are_discovered_with_subdocs(self) -> None:
        entries = discover_skills(project_dir=self.root)
        by_name = {item.name: item for item in entries}
        for required in ("ctf-web", "ctf-pwn", "ctf-crypto", "ctf-reverse", "ctf-forensics", "solve-challenge"):
            self.assertIn(required, by_name)
            self.assertTrue(by_name[required].description)
        self.assertIn("rsa-attacks.md", by_name["ctf-crypto"].docs)
        entry, content, truncated = load_skill_doc("ctf-crypto", "rsa-attacks.md", project_dir=self.root)
        self.assertEqual(entry.name, "ctf-crypto")
        self.assertIn("RSA", content)
        self.assertIsInstance(truncated, bool)
        index = skills_index_block(entries)
        self.assertIn("`ctf-web`", index)

    def test_env_and_project_skills_override_builtin_and_reject_traversal(self) -> None:
        custom_dir = self.root / "env_skills"
        override = custom_dir / "ctf-web"
        override.mkdir(parents=True)
        (override / "SKILL.md").write_text(
            "---\nname: ctf-web\ndescription: Custom Web Override\n---\n\n# Custom Web Guide\n",
            encoding="utf-8",
        )
        with patch.dict("os.environ", {"TRINA_SKILL_DIRS": str(custom_dir)}):
            entry, content, _ = load_skill_doc("ctf-web", project_dir=self.root)
            self.assertEqual(entry.source, "env")
            self.assertEqual(entry.description, "Custom Web Override")
            self.assertIn("Custom Web Guide", content)
            with self.assertRaises(ValueError):
                load_skill_doc("ctf-web", "../ctf-web/SKILL.md", project_dir=self.root)
            with self.assertRaises(ValueError):
                load_skill_doc("ctf-web", "../../outside.md", project_dir=self.root)

    def test_registry_skill_tools_are_readonly_and_console_command_works(self) -> None:
        registry = build_registry(["skills"])
        self.assertTrue(registry.get("list_skills").spec.read_only)
        self.assertTrue(registry.get("read_skill").spec.read_only)
        ctx = ToolContext(
            config=self.config,
            guard=ScopeGuard(self.config.scope),
            audit=AuditLog.open(self.root / "logs", run_id="skill-test"),
            state=RunState(run_id="skill-test", target="127.0.0.1"),
            http=None,
            workspace=self.root,
            tools=registry,
        )
        self.addCleanup(ctx.extra["background_jobs"].close)

        listed = registry.execute("list_skills", {"query": "crypto"}, ctx)
        self.assertTrue(listed.ok, listed.error)
        self.assertTrue(any(item["name"] == "ctf-crypto" for item in listed.data["skills"]))

        loaded = registry.execute("read_skill", {"name": "ctf-web"}, ctx)
        self.assertTrue(loaded.ok, loaded.error)
        self.assertIn("CTF Web Exploitation", loaded.data["content"])
        self.assertTrue(loaded.data["available_docs"])

        bad = registry.execute("read_skill", {"name": "ctf-web", "doc": "../CTF_SKILLS_SOURCE.md"}, ctx)
        self.assertFalse(bad.ok)

        output: list[str] = []
        console = Console(self.config, registry=build_registry(), output=output.append, autostart_lab=False)
        self.addCleanup(console._cleanup)
        console.handle("/skill")
        self.assertTrue(any("ctf-web" in chunk for chunk in output))
        output.clear()
        console.handle("/skill ctf-pwn")
        self.assertTrue(any("Skill: ctf-pwn" in chunk for chunk in output))


if __name__ == "__main__":
    unittest.main()
