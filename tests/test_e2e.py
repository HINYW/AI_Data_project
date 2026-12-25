import copy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts.order_queries import APPROVED, evaluate
from scripts.order_replay import materialize, diagnostics
from scripts.run_e2e_demo import DAY, DEV, ID, ROOT, VALID, read, run

SAMPLE = ROOT / "examples/order_payment"


class OrderReplayTests(unittest.TestCase):
    def setUp(self):
        self.data = read(SAMPLE / "input.json")
        self.scripts = {name: (SAMPLE / "e2e" / name).read_text(encoding="utf-8").encode()
                        for name in APPROVED}

    def test_payment_and_fanout(self):
        self.assertEqual(materialize(self.data)["actual"]["pay_cents"], 15000)
        self.assertEqual(materialize(self.data, deduplicate=False)["actual"]["pay_cents"], 21000)
        self.assertEqual(diagnostics(self.data),
                         dict(exploded_cents=25000, refund_cents=1000, cash_flow_cents=14000))
        segments = materialize(self.data)["segments"]
        self.assertEqual(sum(r["pay_cents"] for r in segments), 15000)
        self.assertEqual(len(segments), 3)

    def test_replay_responds_to_input_and_rejects_wrong_total(self):
        self.data["ods_payment_info"][0]["amount_cents"] += 123
        for dialect in ("hive", "spark"):
            actual = evaluate(self.data, self.scripts, dialect)
            self.assertEqual(actual["pay_cents"], 15123)
            self.assertEqual(actual, materialize(self.data)["actual"])
        with patch("scripts.run_e2e_demo.evaluate", return_value={"pay_cents": 15000}):
            with self.assertRaisesRegex(RuntimeError, "交叉|复算"):
                run()

    def test_payment_conflict_and_missing(self):
        self.data["ods_payment_info"][2]["amount_cents"] += 1
        with self.assertRaisesRegex(ValueError, "冲突"):
            materialize(self.data)
        with self.assertRaisesRegex(ValueError, "冲突"):
            evaluate(self.data, self.scripts, "hive")
        self.data["ods_payment_info"][0]["amount_cents"] = None
        with self.assertRaisesRegex(ValueError, "缺失"):
            materialize(self.data)

    def test_unapproved_script_rejected(self):
        self.scripts["checks.sql"] += b" SELECT 1;"
        with self.assertRaisesRegex(ValueError, "未审核"):
            evaluate(self.data, self.scripts, "spark")

    def test_late_payment_rebuild_and_rerun(self):
        revised = copy.deepcopy(self.data)
        late = revised["ods_payment_info"].pop()
        self.assertEqual(materialize(revised), materialize(self.data))
        revised["dt"] = "2026-01-16"
        self.assertEqual(materialize(revised)["actual"]["pay_cents"], 0)
        revised["ods_payment_info"].extend([late, late])
        rebuilt = materialize(revised)
        self.assertEqual(rebuilt["actual"]["pay_cents"], 2000)
        self.assertIsNone(rebuilt["actual"]["conversion_pct"])
        self.assertEqual(rebuilt, materialize(revised))

    def test_conversion_uses_intersection(self):
        self.data["ods_order_info"][-1]["order_dt"] = "2026-01-14"
        for dialect in ("hive", "spark"):
            actual = evaluate(self.data, self.scripts, dialect)
            self.assertEqual(actual["conversion_pct"], "50.00")
            self.assertEqual(actual, materialize(self.data)["actual"])

    def test_approved_design_drift(self):
        from scripts.run_e2e_demo import Replay, isolate, DESIGN
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            isolate(root)
            demo = Replay(root, "spark")
            demo.state = demo.flow.create(ID, "失效测试", demo.sample / "input.json", DAY, demo=True)
            demo.analysis()
            demo.design()
            original = demo.out / "schema.sql"
            demo.develop(False)
            original.write_bytes(original.read_bytes() + b"\n-- drift\n")
            state = demo.flow.execute(ID)
            self.assertEqual(state["current_stage"], DESIGN)
            for stage in (DESIGN, DEV):
                self.assertEqual(state["stages"][stage]["status"], "INVALIDATED")
                self.assertNotIn("approval", state["stages"][stage])

    def test_spark_and_hive_archive_evidence(self):
        for dialect in ("spark", "hive"):
            with self.subTest(dialect=dialect), tempfile.TemporaryDirectory() as temp:
                out = Path(temp) / "独立 归档"
                result = run(dialect, out)
                self.assertEqual(result, read(out / "summary.json"))
                self.assertEqual(result["status"], "ARCHIVED")
                self.assertFalse(result["target_engine_executed"])
                self.assertFalse(result["independent_review"])
                self.assertTrue(result["paused_other_unchanged"])
                self.assertEqual(result["failed"]["pay_cents"], 21000)
                self.assertEqual(result["final"]["pay_cents"], 15000)
                self.assertEqual(result["final"]["conversion_pct"], "66.67")
                actions = result["events"]
                self.assertEqual(actions.count("wait_for_result"), 2)
                self.assertLess(actions.index("reject"), actions.index("approve"))
                self.assertLess(actions.index("pause"), actions.index("resume"))
                self.assertLess(actions.index("result_rejected"), actions.index("rework"))
                folder = out / ID
                versions = sorted((folder / "05_validation").iterdir())
                self.assertEqual(len(versions), 2)
                self.assertEqual(read(versions[0] / "differences.json")["rework"], DEV)
                self.assertEqual(read(versions[1] / "differences.json")["differences"], {})
                state = read(folder / "state.json")
                self.assertEqual(len(state["archive"]["versions"]), 5)
                for key, item in state["stages"].items():
                    self.assertTrue(item["approval"]["demo"])
                    self.assertEqual(item["approval"]["run"], state["archive"]["versions"][key])
                self.assertEqual(state["stages"][VALID]["version"], 2)
                self.assertTrue((folder / result["active_versions"][DEV] / "dwd.sql").exists())

    def test_export_protection(self):
        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaises(FileExistsError):
                run(export=Path(temp))
        with self.assertRaises(ValueError):
            run(export=ROOT / "requirements" / ID)
