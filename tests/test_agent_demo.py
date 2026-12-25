import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import run_agent_demo as demo
from validators.artifact_checker import preview


class AgentDemoTests(unittest.TestCase):
    def test_baseline(self):
        evidence = demo.simulate()
        baseline = demo.EXAMPLE / "baseline"
        saved = json.loads((baseline / "simulation.json").read_bytes())
        for key in ("comparisons", "scenarios", "sha256", "mode", "version"):
            self.assertEqual(evidence[key], saved[key])
        self.assertEqual(len(evidence["comparisons"]), 40)
        self.assertEqual(len(evidence["scenarios"]), 12)
        self.assertFalse(evidence["sql_executed"] or evidence["database_connected"])
        summary, report, ok = demo.report(evidence)
        self.assertTrue(ok, summary)
        self.assertEqual(report, (baseline / "report.md").read_text(encoding="utf-8"))
        self.assertFalse(list(demo.EXAMPLE.rglob("results.json")))

    def test_fails_on_input_drift(self):
        with patch.dict(demo.PINS, {demo.INPUT: "0" * 64}):
            with self.assertRaisesRegex(ValueError, "input.json"):
                demo.simulate()

    def test_type_sensitive_comparison(self):
        reference = demo.reference

        def wrong_type(data, layers):
            return dict(reference(data, layers), ads_rows=True)

        with patch.object(demo, "reference", wrong_type):
            result = demo.simulate()
        self.assertEqual([r["key"] for r in result["comparisons"] if not r["ok"]], ["ads_rows"])
        self.assertFalse(demo.report(result)[2])

    def test_sql_static(self):
        ddl = (demo.EXAMPLE / "02_design/schema.sql").read_bytes()
        for folder, stage in (("03_development", "model_development"),
                              ("05_validation", "data_validation")):
            files = {p.name: p.read_bytes() for p in (demo.EXAMPLE / folder).glob("*.sql")}
            result = preview(demo.ROOT, files, stage, True, "", "2026-01-15", "spark", ddl)
            self.assertEqual(result["checked"], sorted(files))
            self.assertFalse(result["executed"])
            self.assertEqual(result["issues"], [])
            self.assertEqual(result["partition_metadata_missing"], ["ods_order_info", "ods_payment_info"])

    def test_export_no_overwrite(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp) / "本地 报告"
            args = [sys.executable, "-X", "utf8", "-m", "scripts.run_agent_demo", "--export", str(folder)]
            subprocess.run(args, cwd=demo.ROOT, check=True, capture_output=True)
            self.assertEqual({p.name for p in folder.iterdir()}, {"report.md", "simulation.json"})
            report = folder / "report.md"
            report.write_bytes(b"preserve")
            second = subprocess.run(args, cwd=demo.ROOT, capture_output=True)
            self.assertNotEqual(second.returncode, 0)
            self.assertEqual(report.read_bytes(), b"preserve")
