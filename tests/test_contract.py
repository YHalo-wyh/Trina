"""当前产品机器规约的自检与防回归测试。"""

from __future__ import annotations

import copy
import unittest
from pathlib import Path

from scripts.verify_contract import ALLOWED_COMMANDS, check, load_contract


ROOT = Path(__file__).resolve().parents[1]


class MachineContractTests(unittest.TestCase):
    def test_current_contract_is_machine_verifiable(self) -> None:
        report = check(ROOT)
        self.assertTrue(report.ok, "\n".join(report.errors))
        self.assertEqual(report.deliverables, 6)
        self.assertEqual(report.requirements, 23)

    def test_contract_cannot_replace_whitelisted_commands(self) -> None:
        data = copy.deepcopy(load_contract(ROOT))
        data["verification_commands"]["V-TESTS"]["argv"] = ["sh", "arbitrary.sh"]
        report = check(ROOT, data=data)
        self.assertTrue(any("V-TESTS argv" in error for error in report.errors))
        self.assertEqual(ALLOWED_COMMANDS["V-TESTS"][1:4], ("-X", "utf8", "-m"))

    def test_unknown_test_reference_is_rejected(self) -> None:
        data = copy.deepcopy(load_contract(ROOT))
        data["requirements"][0]["rules"][0]["tests"] = ["tests.missing.Unknown.test_absent"]
        report = check(ROOT, data=data)
        self.assertTrue(any("引用不存在的测试" in error for error in report.errors))


if __name__ == "__main__":
    unittest.main()
