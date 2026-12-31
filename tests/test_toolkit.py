import csv
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from sysadmin_toolkit.core import (
    InputError, INVENTORY_COLUMNS, inventory_diff, load_csv, load_policy, plan_ou,
)
from sysadmin_toolkit.__main__ import csv_text

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples"


class PlannerTests(unittest.TestCase):
    def setUp(self):
        self.policy, self.pattern = load_policy(EXAMPLES / "policy.json")

    def plan(self, name, current="CN=Computers,DC=example,DC=test"):
        return plan_ou([dict(name=name, current_ou=current)], self.policy, self.pattern)[0]

    def test_move(self):
        result = self.plan("PC-HQ-001-S")
        self.assertEqual(result["status"], "move_candidate")
        self.assertEqual(result["target_ou"], "OU=Staff,OU=Headquarters,OU=Workstations,DC=example,DC=test")

    def test_keep_case_insensitive(self):
        target = self.plan("PC-HQ-001-S")["target_ou"]
        self.assertEqual(self.plan("pc-hq-001-s", target.lower())["status"], "keep")

    def test_unknown_site(self):
        self.assertEqual(self.plan("PC-ZZ-001-S")["status"], "review")

    def test_unknown_role(self):
        self.assertEqual(self.plan("PC-HQ-001-X")["status"], "review")

    def test_bad_name(self):
        for name in ("LEGACY", "PC-HQ-001-S-extra", "PC-HQ-001-S\n", "PC-HQ-００１-S"):
            with self.subTest(name=name):
                self.assertEqual(self.plan(name)["status"], "review")

    def test_missing_current_ou(self):
        self.assertEqual(self.plan("PC-HQ-001-S", "")["status"], "review")

    def test_duplicate_names(self):
        with self.assertRaises(InputError):
            plan_ou([dict(name=n, current_ou="") for n in ("PC-HQ-001-S", "pc-hq-001-s")],
                    self.policy, self.pattern)

    def test_examples(self):
        rows = plan_ou(load_csv(EXAMPLES / "computers.csv", ("name", "current_ou")),
                       self.policy, self.pattern)
        self.assertCountEqual([row["status"] for row in rows],
                              ["keep", "move_candidate", "review", "review", "review"])

    def test_formula_escape(self):
        data = dict(name="=1+1", current_ou="", target_ou="", status="review", reason="invalid")
        self.assertEqual(next(csv.DictReader(csv_text([data]).splitlines()))["name"], "'=1+1")


class InputTests(unittest.TestCase):
    def check_csv(self, content, should_fail):
        with tempfile.TemporaryDirectory() as directory:
            p = Path(directory) / "data.csv"
            p.write_text(content, encoding="utf-8-sig")
            if should_fail:
                with self.assertRaises(InputError):
                    load_csv(p, ("name", "current_ou"))
            else:
                self.assertEqual(load_csv(p, ("name", "current_ou"))[0]["name"], "PC")

    def test_bom(self):
        self.check_csv('name,current_ou\nPC,"OU=Test,DC=example"\n', False)

    def test_missing_header(self):
        self.check_csv("name\nPC\n", True)

    def test_duplicate_header(self):
        self.check_csv("name,name,current_ou\nPC,PC,OU=Test\n", True)

    def test_extra_field(self):
        self.check_csv("name,current_ou\nPC,OU=Test,extra\n", True)

    def test_short_row(self):
        self.check_csv("name,current_ou\nPC\n", True)

    def test_policy_requires_groups(self):
        with tempfile.TemporaryDirectory() as directory:
            p = Path(directory) / "policy.json"
            p.write_text(json.dumps({"hostname_pattern": ".*", "sites": {"HQ": "x"}, "roles": {"S": "y"}}))
            with self.assertRaises(InputError):
                load_policy(p)

    def test_policy_duplicate_keys(self):
        with tempfile.TemporaryDirectory() as directory:
            p = Path(directory) / "policy.json"
            p.write_text('{"roles": {}, "roles": {}}')
            with self.assertRaises(InputError):
                load_policy(p)


class InventoryTests(unittest.TestCase):
    def setUp(self):
        self.before = load_csv(EXAMPLES / "inventory-before.csv", INVENTORY_COLUMNS)
        self.after = load_csv(EXAMPLES / "inventory-after.csv", INVENTORY_COLUMNS)

    def test_example_diff(self):
        rows = {r["asset_id"]: r for r in inventory_diff(self.before, self.after)}
        self.assertEqual(set(rows), {"PRN-001", "PC-002", "TC-001"})
        self.assertEqual(rows["PRN-001"]["fields"], ["location", "address"])
        self.assertEqual(rows["PC-002"]["status"], "missing")
        self.assertIsNone(rows["PC-002"]["after"])
        self.assertEqual(rows["TC-001"]["status"], "added")
        self.assertIsNone(rows["TC-001"]["before"])

    def test_equal_snapshots(self):
        self.assertEqual(inventory_diff(self.before, self.before), [])

    def test_case_insensitive_identity(self):
        a = dict(self.before[0], asset_id=self.before[0]["asset_id"].lower())
        self.assertEqual(inventory_diff([self.before[0]], [a]), [])

    def test_duplicate_assets(self):
        with self.assertRaises(InputError):
            inventory_diff(self.before + [self.before[0]], self.after)

    def test_empty_asset_id(self):
        with self.assertRaises(InputError):
            inventory_diff([dict(self.before[0], asset_id="")], [])


class CLITests(unittest.TestCase):
    def run_cli(self, *args):
        return subprocess.run([sys.executable, "-m", "sysadmin_toolkit", *args],
                              cwd=ROOT, capture_output=True, text=True)

    def test_plan_json(self):
        result = self.run_cli("ad-plan", "--computers", str(EXAMPLES / "computers.csv"),
                              "--policy", str(EXAMPLES / "policy.json"))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(json.loads(result.stdout)), 5)

    def test_diff_json(self):
        result = self.run_cli("inventory-diff", "--before", str(EXAMPLES / "inventory-before.csv"),
                              "--after", str(EXAMPLES / "inventory-after.csv"))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(json.loads(result.stdout)), 3)

    def test_missing_file(self):
        result = self.run_cli("inventory-diff", "--before", "nonexistent.csv",
                              "--after", str(EXAMPLES / "inventory-after.csv"))
        self.assertEqual(result.returncode, 1)
        self.assertIn("Error:", result.stderr)

    def test_no_overwrite(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "output.json"
            args = ("inventory-diff", "--before", str(EXAMPLES / "inventory-before.csv"),
                    "--after", str(EXAMPLES / "inventory-after.csv"), "--output", str(target))
            first = self.run_cli(*args)
            self.assertEqual(first.returncode, 0, first.stderr)
            previous = target.read_bytes()
            second = self.run_cli(*args)
            self.assertEqual(second.returncode, 1)
            self.assertEqual(target.read_bytes(), previous)


if __name__ == "__main__":
    unittest.main()
