import copy
import json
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

    def test_physical_dictionary_whitelist_and_model_ownership(self):
        from scripts.run_e2e_demo import design_dictionary
        source = SAMPLE / "e2e/dictionary.json"
        models = read(ROOT / "knowledge/models/order_payment.json")["models"]
        models.pop("dim_user")
        expected = copy.deepcopy(models)
        good = design_dictionary(source, models)["tables"]
        key = "dwd_trade_payment"
        for name, model in models.items():
            self.assertEqual({field: good[name][field] for field in model}, model)
            self.assertEqual(good[name]["partition"], "dt")
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "dictionary.json"
            for level, field in (("root", "extra"), ("table", "grain"), ("table", "review_note"),
                                 ("table", "key"), ("table", "fields"), ("table", "reuse"),
                                 ("column", "extra"), ("column", "name"), ("column", "type")):
                obj = read(source)
                record = obj["tables"][key]
                where = {"root": obj, "table": record, "column": record["columns"][0]}[level]
                where[field] = "LOCAL_FAKE_NOTE"
                target.write_bytes(json.dumps(obj).encode())
                with self.subTest(level=level, field=field), self.assertRaises(RuntimeError) as caught:
                    design_dictionary(target, models)
                self.assertNotIn("LOCAL_FAKE_NOTE", str(caught.exception))
            for token in (b'"tables":', b'"partition":', b'"name":', b'"type":'):
                target.write_bytes(source.read_bytes().replace(token, token + b'"wrong",' + token, 1))
                with self.assertRaisesRegex(RuntimeError, "重复键"):
                    design_dictionary(target, models)
        self.assertEqual(models, expected)

    def test_invalid_source_dictionary_cannot_reach_history_or_export(self):
        from scripts import run_e2e_demo as demo
        original = demo.Replay.design
        marker = b"LOCAL_FAKE_NOTE"
        for dialect in ("hive", "spark"):
            for bad in (b'"partition":"wrong","partition":"dt","grain":"x","review_note":"LOCAL_FAKE_NOTE"',
                        b'"partition":"dt","review_note":"LOCAL_FAKE_NOTE"'):
                observed = []

                def inject(replay):
                    path = replay.sql / "dictionary.json"
                    path.write_bytes(path.read_bytes().replace(b'"partition": "dt"', bad, 1))
                    before = replay.verified_history()
                    try:
                        original(replay)
                    finally:
                        observed.append(True)
                        self.assertEqual(replay.verified_history(), before)
                        for item in (replay.folder / "history").rglob("*"):
                            if item.is_file():
                                self.assertNotIn(marker, item.read_bytes())

                with self.subTest(dialect=dialect, bad=bad), tempfile.TemporaryDirectory() as tmp, \
                        patch.object(demo.Replay, "design", inject):
                    target = Path(tmp) / "export"
                    with self.assertRaisesRegex(RuntimeError, "源字典") as caught:
                        demo.run(dialect, target)
                    self.assertNotIn(marker.decode(), str(caught.exception))
                    self.assertEqual(observed, [True])
                    self.assertFalse(target.exists())
