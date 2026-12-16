"""旧原生工具的下线契约。"""
from __future__ import annotations

import unittest

from trina.tools import LOAD_ERRORS, TOOL_MODULES, build_registry
from trina.tools.profile import visible_tool_names
from trina.tools.schema import tool_schemas


class RetiredToolsTests(unittest.TestCase):
    def test_retired_names_are_absent_from_registry_and_schemas(self):
        registry = build_registry()
        self.assertNotIn("binary", TOOL_MODULES)
        self.assertFalse(set(TOOL_MODULES).intersection(LOAD_ERRORS))
        self.assertNotIn("binary", registry.by_category())
        self.assertEqual([spec.name for spec in registry.by_category()["browser"]], ["browser"])
        self.assertIsNotNone(registry.get("shell"))
        self.assertIsNone(registry.get("api_recon_runtime"))
        self.assertFalse(any(n.startswith(("binary_", "debug_", "browser_")) for n in registry.names()))
        for route in ("general", "code", "binary", "web", "ctf"):
            visible = visible_tool_names(registry, route)
            names = [s["function"]["name"] for s in tool_schemas(registry, include=visible)]
            self.assertFalse(any(n.startswith(("binary_", "debug_", "browser_")) for n in names))
            self.assertEqual(names.count("browser"), int(route == "web"))
            self.assertEqual(names[-1], "finish")
