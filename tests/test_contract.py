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
        self.assertEqual(report.requirements, 27)

    def test_coding_contract_covers_runtime_and_recovery(self) -> None:
        data = load_contract(ROOT)
        items = {item["id"]: item for item in data["requirements"]}
        for number, module in [(25, "console_panels"), (26, "team_board"),
                               (27, "team_git"), (28, "project_verification")]:
            spec = items[f"TR-{number}"]
            self.assertTrue(any(path.endswith(f"/{module}.py") for path in spec["implementation"]))
            self.assertTrue(all(rule["tests"] for rule in spec["rules"]))

    def test_missing_team_decision_is_reported(self) -> None:
        data = load_contract(ROOT)
        adr = next(item for item in data["deliverables"] if item["id"] == "D-ADR")
        path = "ADR/0056-worktree-and-acceptance.md"
        self.assertIn(path, adr["required_paths"])
        adr["required_paths"][adr["required_paths"].index(path)] = "ADR/0056-missing.md"
        self.assertTrue(any("0056-missing.md" in err for err in check(ROOT, data=data).errors))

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
