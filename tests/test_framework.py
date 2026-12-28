import json
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path

from scripts.enterprise_guard import copy_public
from scripts import check_framework as framework


class FrameworkTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "离线 验收"
        copy_public(framework.ROOT, self.root, "config", "templates", "examples/order_payment")
        self.sample = self.root / framework.EXAMPLE
        self.data = json.loads((self.sample / "input.json").read_text(encoding="utf-8"))

    def change(self, name, old, new):
        file = self.root / name
        text = file.read_text(encoding="utf-8")
        self.assertIn(old, text)
        file.write_text(text.replace(old, new, 1), encoding="utf-8")

    def test_approved_defaults(self):
        config = self.root / "config"
        project = tomllib.loads((config / "project.toml").read_text(encoding="utf-8"))
        self.assertEqual(project["default_dialect"], "hive")
        hive = tomllib.loads((config / "dialects/hive.toml").read_text(encoding="utf-8"))
        self.assertEqual(hive["engine_version"], "3.1.2")
        self.assertEqual(tomllib.loads((config / "dialects/spark.toml").read_text(encoding="utf-8"))["name"], "spark")
        self.assertEqual(project["layers"], ["ods", "dim", "dwd", "dws", "ads"])
        self.assertEqual(project["partition_column"], "dt")
        self.assertEqual(project["partition_format"], "yyyy-MM-dd")
        rules = tomllib.loads((config / "quality_rules.toml").read_text(encoding="utf-8"))
        self.assertEqual(len(rules["rules"]), 14)

    def test_duplicate_and_late_payments(self):
        summary = framework.check(self.root)
        self.assertEqual((summary["raw_pay_cents"], summary["pay_cents"]), (21000, 15000))
        self.assertEqual(summary["conversion_pct"], "66.67")
        self.data["dt"] = "2026-01-16"
        next_day = framework.calculate(self.data)
        self.assertEqual(next_day["pay_cents"], 2000)
        self.assertIsNone(next_day["conversion_pct"])

    def test_conflicting_duplicate(self):
        self.data["ods_payment_info"][2]["amount_cents"] += 1
        with self.assertRaisesRegex(ValueError, "冲突"):
            framework.calculate(self.data)

    def test_wrong_expected_result_prevents_export(self):
        self.change(framework.EXAMPLE / "expected.json", "15000", "21000")
        with self.assertRaisesRegex(ValueError, "预期不符"):
            framework.check(self.root, self.root / "out")
        self.assertFalse((self.root / "out").exists())

    def test_no_bypassing_approval(self):
        self.change("config/workflow.toml", "human_approval = true", "human_approval = false")
        with self.assertRaisesRegex(ValueError, "人工审核"):
            framework.check(self.root)

    def test_no_connection(self):
        self.change("config/project.toml", "allow_database_connection = false",
                    "allow_database_connection = true")
        with self.assertRaisesRegex(ValueError, "离线"):
            framework.check(self.root)

    def test_no_template_escape(self):
        self.change("config/workflow.toml", "design/design.md", "../README.md")
        with self.assertRaisesRegex(ValueError, "模板路径"):
            framework.check(self.root)

    def test_distinct_templates(self):
        self.change("config/workflow.toml", "design/design.md", "review/review.md")
        with self.assertRaisesRegex(ValueError, "重复使用"):
            framework.check(self.root)

    def test_export_preserves_drafts(self):
        target = self.root / "需求 样例"
        framework.check(self.root, target)
        drafts = list(target.glob("0[1-5]*/*.md"))
        self.assertEqual(len(drafts), 5)
        self.assertFalse((target / "state.json").exists())
        for draft in drafts:
            content = draft.read_text(encoding="utf-8")
            self.assertIn("DEMO-001", content)
            self.assertIn("待人工审核", content)
            self.assertNotIn("{{", content)
        drafts[0].write_text("手工补充", encoding="utf-8")
        with self.assertRaises(FileExistsError):
            framework.check(self.root, target)
        self.assertEqual(drafts[0].read_text(encoding="utf-8"), "手工补充")

    def test_cli_is_read_only_by_default(self):
        command = [sys.executable, "-B", str(framework.ROOT / "scripts/check_framework.py")]
        proc = subprocess.run(command, cwd=self.root.parent, capture_output=True, timeout=20)
        self.assertEqual(proc.returncode, 0, proc)
        self.assertEqual(list(self.root.parent.iterdir()), [self.root])


if __name__ == "__main__":
    unittest.main()
