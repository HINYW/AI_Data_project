import json
import tempfile
import unittest
from pathlib import Path

from scripts.enterprise_guard import copy_public
from scripts import check_knowledge as kb
from scripts.check_framework import calculate


class KnowledgeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "知识库 演练"
        copy_public(kb.ROOT, self.root, "knowledge", "config", "examples/order_payment", "docs")
        self.items, self.roles = kb.read_catalog(self.root)
        self.catalog = self.root / "knowledge/catalog.toml"

    def change(self, file, before, after):
        path = self.root / "knowledge" / file
        text = path.read_text(encoding="utf-8")
        self.assertIn(before, text)
        path.write_text(text.replace(before, after, 1), encoding="utf-8")

    def test_formal_roles_cannot_fall_back_to_example(self):
        for role in self.roles:
            selected = list(kb.select(self.items, role, domain="trade"))
            self.assertTrue(selected)
            self.assertTrue(all((e["status"], e["scope"]) == ("active", "project")
                                for e in selected))
        self.assertEqual(len(kb.CATEGORIES), 15)

    def test_roles_and_dialects(self):
        def ids(role):
            return {e["id"] for e in kb.select(self.items, role, True, "hive")}
        self.assertIn("hive", ids("model-developer"))
        self.assertNotIn("spark", ids("model-developer"))
        self.assertNotIn("hive", ids("requirement-analyst"))
        self.assertIn("metrics", ids("data-validator"))
        self.assertNotIn("pending", ids("data-validator"))

    def test_enterprise_domain_requires_exact_match(self):
        enterprise = self.root / "knowledge/enterprise"
        enterprise.mkdir()
        (enterprise / "rule.md").write_text("仅用于测试", encoding="utf-8")
        (enterprise / "source.md").write_text("模拟审批记录", encoding="utf-8")
        with self.catalog.open("a", encoding="utf-8") as f:
            f.write('''
[[entries]]
id = "test"
category = "指标口径"
scope = "enterprise"
status = "active"
domain = "trade"
dialect = "spark"
source = "knowledge/enterprise/source.md"
approval_ref = "TEST"
version = "1"
path = "enterprise/rule.md"
roles = ["data-validator"]
''')
        # 公共入口必须拒绝实际企业登记。独立内存条目仍验证原域、角色和引擎过滤。
        with self.assertRaisesRegex(ValueError, "公共知识目录"):
            kb.read_catalog(self.root)
        entries = [*self.items, dict(id="test", scope="enterprise", status="active",
                                     domain="trade", dialect="spark", roles=["data-validator"])]
        def contains(**kwargs):
            return any(e["id"] == "test" for e in kb.select(entries, **kwargs))
        self.assertTrue(contains(domain="trade", role="data-validator", dialect="spark"))
        self.assertFalse(contains(domain="trade", role="data-validator"))
        self.assertFalse(contains(domain="billing", dialect="spark"))
        self.assertFalse(contains(domain="trade", role="model-designer", dialect="spark"))
        self.assertFalse(contains(domain="billing"))
        self.assertFalse(contains(domain="trade", dialect="hive"))
        self.assertFalse(contains(domain="trade", role="model-designer"))
        self.assertFalse(contains(demo=True))
        self.assertFalse(contains())

    def test_example_cannot_be_promoted_by_status(self):
        self.change("catalog.toml", 'status = "example"', 'status = "active"')
        with self.assertRaisesRegex(ValueError, "范围"):
            kb.read_catalog(self.root)

    def test_source_must_be_local(self):
        self.change("catalog.toml", "docs/技术决策记录.md#007", "../outside.md")
        with self.assertRaisesRegex(ValueError, "路径无效"):
            kb.read_catalog(self.root)

    def test_missing_provenance(self):
        self.change("catalog.toml", "md#007", "md#999")
        with self.assertRaisesRegex(ValueError, "决策依据"):
            kb.read_catalog(self.root)

    def test_missing_category(self):
        self.change("catalog.toml", 'category = "表元数据"', 'category = "指标口径"')
        with self.assertRaisesRegex(ValueError, "表元数据"):
            kb.read_catalog(self.root)

    def test_lineage_sources(self):
        metrics, columns = kb.check_example(self.root, self.items)
        self.assertEqual(len(metrics), 5)
        leaves = kb.trace(columns, "ads_trade_overview_di.pay_cents")
        self.assertIn("ods_payment_info.amount_cents", leaves)
        self.assertIn("ods_payment_info.status", leaves)
        self.assertNotIn("ods_order_info.order_dt", leaves)
        self.assertIn("ods_order_info.order_dt", kb.trace(columns, "ads_trade_overview_di.conversion_pct"))
        self.assertFalse(any("detail" in col or "refund" in col for col in leaves))

    def test_missing_field_and_cycle(self):
        path = "lineage/order_payment.json"
        self.change(path, "ods_payment_info.amount_cents", "ods_payment_info.unknown")
        with self.assertRaisesRegex(ValueError, "来源无效"):
            kb.check_example(self.root, self.items)
        self.change(path, "ods_payment_info.unknown", "ads_trade_overview_di.pay_cents")
        with self.assertRaisesRegex(ValueError, "循环"):
            kb.check_example(self.root, self.items)

    def test_unregistered_root(self):
        self.change("word_roots/order_payment.json", '"cents"', '"currency"')
        with self.assertRaisesRegex(ValueError, "词根缺失"):
            kb.check_example(self.root, self.items)

    def test_conversion_uses_intersection(self):
        data = json.loads((self.root / "examples/order_payment/input.json").read_text(encoding="utf-8"))
        data["ods_order_info"][3]["order_dt"] = "2026-01-14"
        result = calculate(data)
        self.assertEqual(result["pay_users"], 2)
        self.assertEqual(result["order_users"], 2)
        self.assertEqual(result["conversion_pct"], "50.00")


if __name__ == "__main__":
    unittest.main()
