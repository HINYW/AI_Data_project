import json
import shutil
import tempfile
import unittest
from collections import Counter
from pathlib import Path
from scripts import check_roles as roles


class RoleTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "角色 演练"
        for folder in (".codex/agents", ".agents/skills", "templates", "config"):
            shutil.copytree(roles.ROOT / folder, self.root / folder)
        self.stages = roles.catalog(self.root)
        self.ids = [s["id"] for s in self.stages]

    def test_sequential_handoff(self):
        for index, stage in enumerate(self.stages):
            plan = roles.preview(self.stages, stage["id"], approvals=self.ids[:index],
                                 developer="dev", reviewer="qa")
            self.assertEqual(plan["inputs"], ["00_input"] + [
                s["directory"] for s in self.stages[:index]])
            self.assertNotIn(plan["output"], plan["inputs"])
            self.assertEqual(plan["handoff"], "main_session")
            for prior in self.ids[:index]:
                invalid = set(self.ids[:index]) - {prior}
                blocked = roles.preview(self.stages, stage["id"], approvals=invalid)
                self.assertEqual(blocked, {"action": "wait_for_approval", "missing": [prior]})

    def test_no_self_review_or_unknown_identity(self):
        for stage in ("quality_review", "data_validation"):
            for reviewer in ("dev", None):
                plan = roles.preview(self.stages, stage, approvals=self.ids,
                                     developer="dev", reviewer=reviewer)
                self.assertEqual(plan["action"], "independent_review_required")

    def test_expected_not_execution_evidence(self):
        plan = roles.preview(self.stages, "data_validation", approvals=self.ids[:4],
                             developer="dev", reviewer="qa")
        self.assertEqual(plan["action"], "checks_only_wait_for_result")
        self.assertNotIn("results.json", plan["companions"])

    def test_missing_skill(self):
        (self.root / ".agents/skills/data-validation/SKILL.md").unlink()
        with self.assertRaises(FileNotFoundError):
            roles.catalog(self.root)

    def test_wrong_reviewer(self):
        agents = self.root / ".codex/agents"
        shutil.copyfile(agents / "model-developer.toml", agents / "quality-reviewer.toml")
        with self.assertRaisesRegex(ValueError, "角色配置不符"):
            roles.catalog(self.root)

    def test_review_counterexample(self):
        """已去重的支付按订单关联明细仍会放大。"""
        sample = roles.ROOT / "examples/order_payment"
        data = json.loads((sample / "input.json").read_text(encoding="utf-8"))
        details = Counter(r["order_id"] for r in data["ods_order_detail"])
        paid = {p["payment_id"]: p for p in data["ods_payment_info"]
                if p["pay_dt"] == data["dt"] and p["status"] == "success"}
        total = sum(p["amount_cents"] for p in paid.values())
        joined = sum(p["amount_cents"] * details[p["order_id"]] for p in paid.values())
        self.assertEqual((total, joined), (15000, 25000))
