import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import ad_phase7
from scripts.enterprise_guard import copy_public
from workflow import state as store
from workflow import ad_design, ad_development, ad_review, ad_validation, artifacts, cli
from workflow.engine import ROOT, Workflow, WorkflowError

ID = "DEMO-005"
DDL = "CREATE TABLE dwd_trade_payment (payment_id STRING)"
ETL = "INSERT INTO dwd_trade_payment SELECT payment_id FROM ods_payment_info"


class AdAnalysisTests(unittest.TestCase):
    """仅用无远端临时副本，所有决定均为模拟。"""

    name = "DEMO-ADS-TEST"
    stage = "requirement_analysis"

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "ads"
        copy_public(ROOT, self.root)
        self.flow = Workflow(self.root)
        self.folder = self.flow.folder(self.name)
        guard = patch("scripts.personal_knowledge.load", side_effect=AssertionError)
        guard.start()
        self.addCleanup(guard.stop)
        with patch.object(cli, "Workflow", return_value=self.flow), patch("builtins.print"):
            self.assertEqual(cli.main(["create-ad-demo", self.name]), 0)

    def run_action(self, action, revision, **kwargs):
        return self.flow.execute(self.name, action, revision=revision, stage=self.stage, **kwargs)

    def draft(self, revision=1):
        state = self.run_action("start", revision, actor="requirement-analyst")
        self.assertTrue(state["demo"] and state["ad_demo"])
        self.assertEqual((state["dialect"], state["domain"]), ("hive", ""))
        path = self.folder / state["stages"][self.stage]["directory"]
        (path / "requirements.md").write_bytes(b"fictional")
        for name in self.flow.specs[self.stage]["companions"]:
            (path / name).write_bytes(b'{"fictional":true}')
        refs = self.run_action("references", revision + 1)["options"]
        self.assertEqual([r["id"] for r in refs if r["scope"] == "project"], ["data_security"])
        self.assertEqual({Path(r["source"]).name for r in refs if r["scope"] == "example:ads"},
                         {"README.md", "metrics.json", "sources.json"})
        self.assertEqual(len(refs), 4)
        return path, [r["code"] for r in refs]

    def test_only_fixed_input_and_role(self):
        for kwargs in (dict(personal=True), dict(domain="ads"), dict(dialect="spark"),
                       dict(source=self.root / "README.md"), dict(demo=False), dict(ad_demo=False)):
            args = dict(source=None, dialect="hive", ad_demo=True, demo=True)
            args.update(kwargs)
            with self.assertRaises(WorkflowError):
                self.flow.create("DEMO-ADS-OTHER", "test", partition="2026-01-01", **args)
        with self.assertRaises(WorkflowError):
            self.run_action("start", 1, actor="model-designer")
        (self.folder / "00_input/brief.md").write_bytes(b"changed")
        with self.assertRaises(WorkflowError):
            self.run_action("start", 1, actor="requirement-analyst")

    def test_no_extra_files_or_modified_sources(self):
        path, codes = self.draft()
        extra = path / "other.md"
        extra.write_bytes(b"extra")
        for action in ("submit", "fail"):
            with self.assertRaisesRegex(ValueError, "清单外"):
                self.run_action(action, 2, **(dict(cite=codes) if action == "submit" else dict(note="mock")))
        extra.unlink()
        (self.root / "examples/ad_platform/sources.json").write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "版本不符"):
            self.run_action("submit", 2, cite=codes)
        self.assertEqual(len(self.flow.execute(self.name, "history")), 2)

    def test_rejected_run_must_refresh_references(self):
        _, old = self.draft()
        with self.assertRaises(WorkflowError):
            self.run_action("submit", 2)
        self.run_action("submit", 2, cite=old)
        self.run_action("reject", 3, actor="mock", version=1, note="fixture")
        _, new = self.draft(4)
        with self.assertRaises(WorkflowError):
            self.run_action("submit", 5, cite=old)
        self.assertEqual(self.run_action("submit", 5, cite=new)["status"], "PENDING_APPROVAL")

    def test_no_unapproved_design_and_drift_revokes_mock_decision(self):
        path, codes = self.draft()
        self.run_action("submit", 2, cite=codes)
        with self.assertRaises(WorkflowError):
            self.flow.execute(self.name, "start", stage="model_design", revision=3, actor="model-designer")
        self.run_action("approve", 3, actor="mock", version=1, note="fixture")
        with self.assertRaisesRegex(WorkflowError, "当前角色"):
            self.flow.execute(self.name, "start", revision=4, actor="model-developer")
        self.flow.execute(self.name, "start", revision=4, actor="model-designer")
        (path / "questions.md").write_bytes(b"changed")
        state = self.flow.execute(self.name)
        self.assertEqual((state["current_stage"], state["status"]), (self.stage, "INVALIDATED"))
        self.assertNotIn("approval", state["stages"][self.stage])
        self.assertEqual(state["stages"]["model_design"]["status"], "INVALIDATED")

    def design_action(self, action, revision=5, **kwargs):
        return self.flow.execute(self.name, action, stage="model_design", revision=revision, **kwargs)

    def design_fixture(self):
        _, self.analysis_codes = self.draft()
        self.run_action("submit", 2, cite=self.analysis_codes)
        self.run_action("approve", 3, actor="mock", version=1, note="fixture")
        state = self.design_action("start", 4, actor="model-designer")
        item = state["stages"]["model_design"]
        self.assertEqual(item["upstream"][self.stage], state["stages"][self.stage]["run"])
        refs = self.design_action("references")["options"]
        self.assertEqual({Path(r["source"]).name for r in refs if r["scope"] == "example:ads"},
                         {"reuse.md", "sources.json", "dictionary.json", "lineage.json"})
        self.assertEqual(len(refs), 7)
        self.assertFalse(set(self.analysis_codes) & {r["code"] for r in refs})
        self.assertNotIn("order_payment", json.dumps(item))
        path = self.folder / item["directory"]
        for name in ("dictionary.json", "lineage.json", "reuse.md"):
            (path / name).write_bytes((self.root / "examples/ad_platform" / name).read_bytes())
        (path / "design.md").write_bytes(b"fictional fixture")
        dictionary = json.loads((path / "dictionary.json").read_bytes())
        lineage = json.loads((path / "lineage.json").read_bytes())
        lineage["contract"] = ad_design.contract(state)
        lineage["rules"].update(ad_design.FIELD_RULES)
        bridge = lineage["controls"]["dwd_ad_attribution_di"]
        bridge["rule"] = ad_design.BRIDGE_RULE
        bridge["sources"].extend(["dwd_ad_click_di.arrived", "dwd_ad_conversion_di.arrived"])
        for k, edges in ad_design.EXTRA_EDGES.items():
            lineage["columns"].setdefault(k, []).extend(edges)
        sql = []
        for table, row in dictionary["tables"].items():
            row["grain"] = ad_design.GRAINS[table]
            if table in {"dwd_ad_click_di", "dwd_ad_conversion_di", "dwd_ad_attribution_di"}:
                row["columns"].insert(-1, dict(name="arrived", type="TIMESTAMP", nullable=False,
                                                description="首次送达"))
            if table in {"dws_ad_creative_di", "ads_ad_performance_di"}:
                for c in row["columns"]:
                    if c["name"] in {"click_count", "impression_count", "invalid_click_count", "weight_ppm"}:
                        c["nullable"] = True
            cols = ", ".join(c["name"] + " " + c["type"] for c in row["columns"][:-1])
            sql.append(f"CREATE TABLE {table} ({cols}) PARTITIONED BY (dt STRING) STORED AS ORC;")
        (path / "schema.sql").write_text("\n".join(sql), encoding="utf8")
        (path / "dictionary.json").write_bytes(store.encode(dictionary))
        (path / "lineage.json").write_bytes(store.encode(lineage))
        return path, [r["code"] for r in refs]

    def test_design_bound_references_and_development_requires_approval(self):
        path, codes = self.design_fixture()
        for invalid in (None, self.analysis_codes, codes[:-1]):
            with self.assertRaises(WorkflowError):
                self.design_action("submit", cite=invalid)
        item = self.design_action("submit", cite=codes)["stages"]["model_design"]
        self.assertEqual(item["checks"]["pairing"], "checked")
        self.assertFalse(item["checks"]["executed"])
        self.assertEqual(item["checks"]["lineage_columns"], 77)
        self.assertEqual(len(item["files"]), 5)
        with self.assertRaises(WorkflowError):
            self.flow.execute(self.name, "start", stage="model_development", revision=6, actor="model-developer")
        self.design_action("approve", 6, actor="mock", version=1, note="fixture")
        self.flow.execute(self.name, "start", revision=7, actor="model-developer")
        (path / "reuse.md").write_bytes(b"changed")
        state = self.flow.execute(self.name)
        self.assertEqual(state["current_stage"], "model_design")
        self.assertEqual(state["stages"][self.stage]["status"], "APPROVED")
        self.assertNotIn("approval", state["stages"]["model_design"])
        self.assertEqual(state["stages"]["model_development"]["status"], "INVALIDATED")

    def dev_action(self, action, revision=8, **kwargs):
        return self.flow.execute(self.name, action, stage="model_development", revision=revision, **kwargs)

    def dev_fixture(self):
        """仅构造接口和 SQL 结构样本。空投影不作为业务正确性证明。"""
        self.design_path, self.design_codes = self.design_fixture()
        self.design_action("submit", cite=self.design_codes)
        self.design_action("approve", 6, actor="mock", version=1, note="fixture")
        state = self.dev_action("start", 7, actor="model-developer")
        item = state["stages"]["model_development"]
        self.assertEqual(set(item["upstream"]), {self.stage, "model_design"})
        path = self.folder / item["directory"]
        refs = self.dev_action("references")["options"]
        self.assertEqual({Path(r["source"]).name for r in refs if r["scope"] == "example:ads"},
                         {"sources.json", "dictionary.json", "lineage.json", "input.json"})
        self.assertTrue(all(r["scope"] in {"example:ads", "project"} for r in refs))
        contract = ad_design.contract(state)
        schemas = state["stages"]["model_design"]["checks"]["schemas"]
        sample = b"SELECT account_id FROM ods_ad_click WHERE dt <= '@last@' AND arrived < CAST('@cutoff@' AS TIMESTAMP)"
        all_sources = b";\n".join(sample.replace(b"ods_ad_click", t.encode()) for t in sorted(ad_development.ODS))
        files = {"init.sql": all_sources, "diagnostics.sql": all_sources,
                 "implementation.md": b"mock", "schedule.md": b"mock"}
        for name, sources in ad_development.INPUTS.items():
            selects = []
            for source in sorted(sources):
                predicate = "dt = '@day@'"
                if source.startswith("ods_"):
                    predicate = "dt <= '@last@' AND arrived < CAST('@cutoff@' AS TIMESTAMP)"
                elif source == ad_development.SCOPE:
                    predicate += f" AND run_id = '@run@' AND cutoff = '@cutoff@' AND result_name = '{name}'"
                elif name == ad_design.BRIDGE and source == "dwd_ad_click_di":
                    predicate = "dt BETWEEN '@prev@' AND '@day@'"
                elif name == ad_design.DWS and source == ad_design.BRIDGE:
                    predicate = "dt BETWEEN '@day@' AND '@bridge_end@'"
                selects.append(f"SELECT account_id FROM {source} WHERE {predicate}")
            query = "WITH src AS (" + " UNION ALL ".join(selects) + ") "
            if name in schemas:
                query += f"INSERT OVERWRITE TABLE {name} PARTITION(dt='@day@') "
                names = schemas[name]["columns"]
            else:
                names = contract["results"][name] + ad_development.OUTPUTS[name]
            query += "SELECT " + ", ".join("NULL AS " + x for x in names) + " FROM src"
            files[name + ".sql"] = query.encode()
        files["manifest.json"] = store.encode(ad_development.plan(state, files))
        for name, data in files.items():
            (path / name).write_bytes(data)
        return state, path, files, [r["code"] for r in refs]

    def test_ad_dev_manifest_and_review_boundary(self):
        state, path, files, codes = self.dev_fixture()
        plan = json.loads(files["manifest.json"])
        self.assertEqual(len(files), 18)
        self.assertEqual(len(plan["units"]), 54)
        self.assertEqual(len({(x["cutoff"], x["dt"], x["target"]) for x in plan["units"]}), 54)
        self.assertEqual([sum(x["cutoff"].startswith(day) for x in plan["units"])
                          for day in ("2026-01-02", "2026-01-03", "2026-01-04")], [9, 18, 27])
        self.assertEqual(plan["upstream"]["model_design"]["files"], state["stages"]["model_design"]["files"])
        for invalid in (None, self.design_codes, codes[:-1], codes + codes):
            with self.assertRaises(WorkflowError):
                self.dev_action("submit", cite=invalid)
        item = self.dev_action("submit", cite=codes)["stages"]["model_development"]
        self.assertEqual(item["status"], "PENDING_APPROVAL")
        self.assertEqual(item["checks"]["planned_units"], 54)
        self.assertFalse(item["checks"]["executed"])
        with self.assertRaisesRegex(WorkflowError, "跳过"):
            self.flow.execute(self.name, "start", revision=9, stage="quality_review", actor="quality-reviewer")
        self.dev_action("approve", 9, version=1, actor="mock", note="fixture")
        with self.assertRaisesRegex(WorkflowError, "角色"):
            self.flow.execute(self.name, "start", revision=10, stage="quality_review", actor="model-developer")
        self.flow.execute(self.name, "start", revision=10, stage="quality_review", actor="quality-reviewer")
        (path / "schedule.md").write_bytes(b"drift")
        state = self.flow.execute(self.name)
        self.assertEqual((state["current_stage"], state["status"]), ("model_development", "INVALIDATED"))
        self.assertEqual(state["stages"]["model_design"]["status"], "APPROVED")
        self.assertEqual(state["stages"]["quality_review"]["status"], "INVALIDATED")

    def review_fixture(self):
        _, _, _, codes = self.dev_fixture()
        self.dev_action("submit", cite=codes)
        self.dev_action("approve", 9, version=1, actor="mock", note="fixture")
        state = self.flow.execute(self.name, "start", revision=10, stage="quality_review", actor="quality-reviewer")
        item = state["stages"]["quality_review"]
        self.assertIn("workflow/ad_review.py", item["rules"])
        path = self.folder / item["directory"]
        refs = self.flow.execute(self.name, "references", revision=11, stage="quality_review")["options"]
        ads = [r for r in refs if r["scope"] == "example:ads"]
        self.assertEqual({Path(r["source"]).name for r in ads},
                         {"metrics.json", "sources.json", "dictionary.json", "lineage.json", "reuse.md"})
        (path / "review.md").write_bytes(b"fictional independent review")
        (path / "issues.json").write_bytes(b"[]")
        return path, [r["code"] for r in ads], codes

    def test_ad_review_evidence_and_stage_boundary(self):
        path, refs, dev = self.review_fixture()

        def submit(codes):
            return self.flow.execute(self.name, "submit", stage="quality_review", revision=11, cite=codes)

        for codes in [None, refs[:-1], dev, refs + refs]:
            with self.assertRaises(WorkflowError):
                submit(codes)
        extra = path / "extra.txt"
        extra.write_bytes(b"extra")
        with self.assertRaisesRegex(WorkflowError, "清单外"):
            submit(refs)
        extra.unlink()
        issue = dict(severity="high", status="open", rule="supplement", evidence="test", impact="test",
                     location="test.sql:1", retest="fixture", target="model_development")
        valid = store.encode([issue])
        for bad, msg in [(store.encode([issue | {"severity": "block"}]), "阻断"),
                         (valid.replace(b'{', b'{"severity":"block",'), "重复键"),
                         (store.encode([issue | {"target": "data_validation"}]), "返工阶段"),
                         (store.encode([issue | {"location": " "}]), "location")]:
            (path / "issues.json").write_bytes(bad)
            with self.assertRaisesRegex(WorkflowError, msg):
                submit(refs)
        (path / "issues.json").write_bytes(valid)
        state = submit(refs)
        self.assertEqual(state["status"], "PENDING_APPROVAL")
        self.assertEqual(state["stages"]["quality_review"]["open_issues"], [issue])
        self.flow.execute(self.name, "approve", revision=12, stage="quality_review", version=1,
                          actor="mock", note="fixture")
        with self.assertRaisesRegex(WorkflowError, "角色"):
            self.flow.execute(self.name, "start", revision=13, stage="data_validation", actor="quality-reviewer")

    def validation_fixture(self):
        _, codes, _ = self.review_fixture()
        self.flow.execute(self.name, "submit", stage="quality_review", revision=11, cite=codes)
        with self.assertRaisesRegex(WorkflowError, "跳过"):
            self.flow.execute(self.name, "start", revision=12, stage="data_validation", actor="data-validator")
        self.flow.execute(self.name, "approve", revision=12, stage="quality_review", version=1,
                          actor="mock", note="fixture")
        state = self.flow.execute(self.name, "start", revision=13, stage="data_validation", actor="data-validator")
        item = state["stages"]["data_validation"]
        self.assertEqual(len(item["upstream"]), 4)
        self.assertIn("workflow/ad_validation.py", item["rules"])
        path = self.folder / item["directory"]
        refs = self.flow.execute(self.name, "references", revision=14, stage="data_validation")["options"]
        ads = [r for r in refs if r["scope"] == "example:ads"]
        self.assertEqual({Path(r["source"]).name for r in ads}, {"metrics.json", "input.json", "sources.json"})
        self.assertTrue(all(r["scope"] in ("project", "example:ads") for r in refs))
        (path / "validation.md").write_bytes(b"offline fixture, no real results")
        (path / "checks.sql").write_bytes(b"SELECT count(1) AS n FROM ods_ad_click WHERE dt BETWEEN '2026-01-01' AND '2026-01-03'"
                                        b" AND arrived < CAST('2026-01-04 00:00:00' AS TIMESTAMP)")
        (path / "assertions.json").write_bytes(store.encode({"n": dict(
            purpose="count", basis="fixture", script="checks.sql", engine="hive", partition="2026-01-01",
            compare="eq", tolerance=0, expected=1)}))
        return path, [r["code"] for r in ads], codes

    def test_ad_validation_plan_and_wrong_result_recovery(self):
        path, refs, prior = self.validation_fixture()

        def submit(revision=14, cite=refs):
            return self.flow.execute(self.name, "submit", stage="data_validation", revision=revision, cite=cite)

        for codes in (None, prior, refs[:-1]):
            with self.assertRaises(WorkflowError):
                submit(cite=codes)
        result = path / "results.json"
        result.write_bytes(b"{}")
        with self.assertRaisesRegex(WorkflowError, "提前"):
            submit()
        result.unlink()
        state = submit()
        item = state["stages"]["data_validation"]
        self.assertEqual(item["status"], "WAITING_RESULT")
        self.assertEqual(item["plan_report"], artifacts.manifest({"validation.md": (path / "validation.md").read_bytes()}))
        with self.assertRaises(WorkflowError):
            self.flow.execute(self.name, "approve", revision=15, stage="data_validation",
                              actor="mock", note="fixture", version=1)
        with self.assertRaisesRegex(WorkflowError, "替换"):
            submit(15)
        # 仅在临时副本注入模拟回传，不能作为实际执行证据。
        binding = item["result_binding"]
        self.assertEqual(binding["cutoff"], "2026-01-04T00:00:00Z")
        self.assertEqual(binding["development_run"], item["upstream"]["model_development"])
        mock = binding | dict(source="simulation", executed_at="2026-01-04T00:00:00Z",
                              engine_version="3.1.2", actual={"n": 1})
        rows = ad_phase7.fixture("input")["rows"]
        snap = ad_phase7.replay(rows, binding["cutoff"])
        planned = {(u["name"], u["dt"]): u for u in binding["unit_plan"]}
        fields = ad_design.contract(state)["results"]
        common = {k: binding[k] for k in ("run_id", "space_id", "cutoff", "manifest_sha256",
                                          "evidence_version", "engine_version", "source_sha256")}
        common["status"] = "SUCCESS"
        units, outputs = [], []
        for dt in binding["business_days"]:
            for name in binding["targets"]:
                keys = ad_phase7.partition_keys(snap, name, dt)
                units.append(common | planned[name, dt] | dict(
                                           row_count=len(keys), partition_keys_sha256=ad_validation.fingerprint(keys)))
            for name in binding["results"]:
                data = ad_phase7.expected_output(snap, name, dt, fields[name])
                outputs.append(common | planned[name, dt] | dict( rows=data))
        self.assertEqual((len(units), len(outputs)), (27, 12))
        self.assertEqual(sum(x["row_count"] for x in units), 17)
        self.assertEqual(sum(len(x["rows"]) for x in outputs), 8)
        mock.update(units=units, consumption=outputs,
                    source_receipts={k: ad_validation.fingerprint(v) for k, v in rows.items()})
        rules = {"examples/ad_platform/input.json": (self.root / "examples/ad_platform/input.json").read_bytes()}

        def reject(change):
            with self.assertRaises(WorkflowError):
                ad_validation.check_receipts({"results.json": store.encode(mock | change)}, state, item, rules)

        for field in ("run_id", "space_id", "evidence_version", "source_sha256", "script_sha256",
                      "development_manifest_sha256", "analysis_run", "design_run", "rules_sha256"):
            reject({field: "old"})
        reject({"status": "FAILED"})
        reject({"executed_at": "2026-01-03T23:59:59Z"})
        for field in ("units", "consumption"):
            entries = mock[field]
            for key in ("name", "dt", "cutoff", "script_sha256", "run_id", "space_id", "evidence_version",
                        "status", "reads", "source_sha256", "engine_version", "unexpected"):
                reject({field: [entries[0] | {key: "old"}, *entries[1:]]})
        for data in outputs:
            if data["rows"]:
                metric = next(iter(data["rows"][0]["measures"].values()))
                for key, value in (("components", True), ("reason", "other"), ("status", "blocked"),
                                   ("completeness", 1), ("source_receipts", [])):
                    old, metric[key] = metric[key], value
                    reject({})
                    metric[key] = old
        invalid = ({"run": "old"}, {"checks_sha256": "0"*64}, {"cutoff": "2026-01-03T00:00:00Z"},
                   {"development_run": "old"}, {"manifest_sha256": "0"*64},
                   {"source_sha256": "0"*64}, {"evidence_version": "old"}, {"source_receipts": {}},
                   {"units": units[:-1]}, {"units": units[:-1] + units[:1]},
                   {"units": [units[0] | dict(partition_keys_sha256="0"*64)] + units[1:]},
                   {"consumption": outputs[:-1]}, {"consumption": outputs[:-1] + outputs[:1]},
                   {"engine_version": "other"}, {"actual": {"n": 2}})
        for rev, edit in enumerate(invalid, 15):
            result.write_bytes(store.encode(mock | edit))
            with self.assertRaises(ValueError):
                submit(rev, None)
            event = self.flow.execute(self.name, "history")[-1]
            self.assertEqual(event["action"], "result_rejected")
            self.assertEqual(event["state"]["stages"]["data_validation"]["result_binding"], binding)
        result.write_bytes(store.encode(mock))
        (path / "validation.md").write_bytes(b"fixture result report")
        revision = 15 + len(invalid)
        self.assertEqual(submit(revision, None)["status"], "PENDING_APPROVAL")
        self.flow.execute(self.name, "approve", revision=revision + 1, stage="data_validation",
                          actor="mock", note="fixture", version=1)
        blob = self.folder / "history/blobs" / item["plan_report"]["validation.md"]
        raw = blob.read_bytes()
        blob.write_bytes(b"damaged")
        with self.assertRaisesRegex(WorkflowError, "快照"):
            self.flow.execute(self.name, "archive", revision=revision + 2)
        blob.write_bytes(raw)
        self.assertEqual(self.flow.execute(self.name, "archive", revision=revision + 2)["status"], "ARCHIVED")

    def test_ad_validation_scope_snapshot_and_drift(self):
        path, refs, _ = self.validation_fixture()
        script = path / "checks.sql"
        good = script.read_bytes()
        extra = path / "extra.sql"
        extra.write_bytes(good)
        with self.assertRaisesRegex(WorkflowError, "清单外"):
            self.flow.execute(self.name, "submit", stage="data_validation", revision=14, cite=refs)
        extra.unlink()
        for bad in (good.replace(b"ods_ad_click", b"other_source"), good.split(b" WHERE")[0],
                    good.replace(b"01-03", b"01-02"), good.replace(b"01-04", b"01-05"),
                    good.replace(b"arrived <", b"arrived <="), good.split(b" AND arrived")[0],
                    good + b" AND dt = '2026-01-01'", good + b" OR dt = '2026-01-02'",
                    good.replace(b"ods_ad_click", b"external.ods_ad_click")):
            script.write_bytes(bad)
            with self.assertRaisesRegex(WorkflowError, "广告验证"):
                self.flow.execute(self.name, "submit", stage="data_validation", revision=14, cite=refs)
        script.write_bytes(good)
        item = self.flow.execute(self.name)["stages"]["data_validation"]
        blob = self.folder / "history/blobs" / item["rules"]["workflow/ad_validation.py"]
        raw = blob.read_bytes()
        blob.write_bytes(b"changed")
        with self.assertRaisesRegex(WorkflowError, "快照"):
            self.flow.execute(self.name, "submit", stage="data_validation", revision=14, cite=refs)
        blob.write_bytes(raw)
        self.flow.execute(self.name, "submit", stage="data_validation", revision=14, cite=refs)
        script.write_bytes(good + b" ")
        state = self.flow.execute(self.name)
        self.assertEqual(state["status"], "INVALIDATED")
        self.assertNotIn("result_binding", state["stages"]["data_validation"])
        self.assertEqual(state["stages"]["quality_review"]["status"], "APPROVED")

    def test_ad_validation_design_change_revokes_chain(self):
        _, refs, _ = self.validation_fixture()
        waiting = self.flow.execute(self.name, "submit", stage="data_validation", revision=14, cite=refs)
        self.assertEqual(waiting["status"], "WAITING_RESULT")
        original = waiting["stages"]["model_design"]
        schema = self.folder / original["directory"] / "schema.sql"
        schema.write_bytes(schema.read_bytes() + b"\n-- changed model fixture")
        state = self.flow.execute(self.name)
        self.assertEqual(state["current_stage"], "model_design")
        self.assertEqual(state["stages"][self.stage]["approval"], waiting["stages"][self.stage]["approval"])
        for key in ("model_design", "model_development", "quality_review", "data_validation"):
            self.assertEqual(state["stages"][key]["status"], "INVALIDATED")
            self.assertNotIn("approval", state["stages"][key])
        self.assertNotIn("result_binding", state["stages"]["data_validation"])
        history = self.flow.execute(self.name, "history")
        self.assertEqual(history[-2]["state"]["stages"]["model_design"]["approval"], original["approval"])

    def test_ad_review_rule_drift(self):
        path, refs, _ = self.review_fixture()
        self.flow.execute(self.name, "submit", stage="quality_review", revision=11, cite=refs)
        (self.root / "workflow/ad_review.py").write_bytes(b"changed")
        state = self.flow.execute(self.name)
        self.assertEqual((state["current_stage"], state["status"]), ("quality_review", "INVALIDATED"))
        self.assertEqual(state["stages"]["model_development"]["status"], "APPROVED")

    def test_ad_review_block_snapshot_and_recovery(self):
        path, refs, _ = self.review_fixture()
        issue = dict(severity="block", status="open", rule="supplement", evidence="test", impact="test",
                     location="test.sql:1", retest="fixture", target="model_development")
        evidence = store.encode([issue])
        (path / "issues.json").write_bytes(evidence)
        with self.assertRaisesRegex(WorkflowError, "阻断"):
            self.flow.execute(self.name, "submit", revision=11, stage="quality_review", cite=refs)
        failed = self.flow.execute(self.name, "fail", revision=11, stage="quality_review", note="fixture")
        item = failed["stages"]["quality_review"]
        self.assertEqual(item["status"], "FAILED")
        self.assertEqual(set(item["partial"]), {"issues.json", "review.md"})
        blob = self.folder / "history/blobs" / item["partial"]["issues.json"]
        self.assertEqual(blob.read_bytes(), evidence)
        self.assertEqual(failed["stages"]["model_development"]["status"], "APPROVED")
        self.assertEqual(failed["stages"]["data_validation"]["version"], 0)
        state = self.flow.execute(self.name, "rework", revision=12, target="model_development",
                                  actor="mock", note="fixture")
        self.assertEqual(state["stages"]["model_design"]["status"], "APPROVED")
        self.assertEqual(state["stages"]["model_development"]["status"], "INVALIDATED")
        self.assertEqual(state["stages"]["quality_review"]["status"], "INVALIDATED")
        self.assertEqual(blob.read_bytes(), evidence)

    def test_ad_dev_scope_and_manifest_recovery(self):
        _, path, files, codes = self.dev_fixture()
        extra = path / "extra.sql"
        extra.write_bytes(b"SELECT 1")
        for action, kwargs in [("submit", dict(cite=codes)), ("fail", dict(note="mock"))]:
            with self.assertRaisesRegex(WorkflowError, "清单外"):
                self.dev_action(action, **kwargs)
        extra.unlink()
        manifest = path / "manifest.json"
        for key in ("upstream", "development_run", "units", "scripts", "mode"):
            obj = json.loads(files[manifest.name])
            obj[key] = obj[key][:-1] if key == "units" else "wrong"
            manifest.write_bytes(store.encode(obj))
            with self.assertRaisesRegex(WorkflowError, "清单"):
                self.dev_action("submit", cite=codes)
        manifest.write_bytes(files[manifest.name])
        (path / "billing.sql").write_bytes(files["billing.sql"] + b" ")
        with self.assertRaisesRegex(WorkflowError, "清单"):
            self.dev_action("submit", cite=codes)
        (path / "billing.sql").write_bytes(files["billing.sql"])
        self.assertEqual(self.dev_action("submit", cite=codes)["status"], "PENDING_APPROVAL")

    def test_ad_dev_bad_writes_cutoff_and_cross_day(self):
        state, _, files, _ = self.dev_fixture()
        rules = artifacts.rules(self.root, state, self.flow.specs.values())["model_development"]
        for target, before, after in [
            ("dwd_ad_click_di", "dt='@day@'", "dt='2026-01-01'"),
            ("dwd_ad_click_di", "dt='@day@'", "dt"),
            ("dwd_ad_click_di", "OVERWRITE TABLE", "INTO TABLE"),
            ("dwd_ad_click_di", "AS click_id", "AS impression_id"),
            ("dwd_ad_click_di", "ods_ad_click", "ods_ad_other"),
            ("dwd_ad_click_di", "ods_ad_click", "other.ods_ad_click"),
            ("dwd_ad_click_di", "arrived <", "arrived <="),
            ("dwd_ad_click_di", "@cutoff@", "@other@"),
            ("dwd_ad_click_di", "FROM src", "FROM src; DROP TABLE ods_ad_click"),
            ("dwd_ad_click_di", "FROM src", "FROM src; INSERT OVERWRITE TABLE dwd_ad_click_di SELECT 1"),
            ("dwd_ad_attribution_di", "@prev@", "@day@"),
            ("dws_ad_creative_di", "@bridge_end@", "@day@"),
            ("performance", "AS cvr_den", "AS ctr_den"),
            ("billing", "@run@", "old"),
            ("billing", "result_name = 'billing'", "result_name = 'conversion'"),
            ("init", "SELECT account_id FROM ods_ad_click", "SELECT absent FROM ods_ad_click"),
            ("billing", "SELECT NULL AS dt", "INSERT OVERWRITE TABLE ads_ad_performance_di SELECT NULL AS dt"),
            ("diagnostics", "ods_ad_click", "ods_order_info"),
        ]:
            with self.subTest(target=target, after=after):
                key = target + ".sql"
                self.assertIn(before.encode(), files[key])
                bad = files | {key: files[key].replace(before.encode(), after.encode())}
                try:
                    bad["manifest.json"] = store.encode(ad_development.plan(state, bad))
                    checked = ad_development.check(bad, state, rules)
                except WorkflowError:
                    continue
                self.assertTrue(checked["blocked"])

    def test_ad_dev_each_physical_read_requires_its_own_filter(self):
        state, path, files, codes = self.dev_fixture()
        for name, table, other in [("init.sql", "ods_ad_click", "ods_ad_billing"),
                                   ("billing.sql", ad_development.SCOPE, ad_development.SCOPE)]:
            for join in ("LEFT SEMI", "LEFT ANTI"):
                with self.subTest(name=name, join=join):
                    original = f"SELECT account_id FROM {table} WHERE dt"
                    replacement = (f"SELECT a.account_id FROM {table} a {join} JOIN {other} b "
                                   "ON a.account_id = b.account_id WHERE a.dt")
                    self.assertIn(original.encode(), files[name])
                    bad = files[name].replace(original.encode(), replacement.encode())
                    (path / name).write_bytes(bad)
                    (path / "manifest.json").write_bytes(store.encode(
                        ad_development.plan(state, files | {name: bad})))
                    with self.assertRaisesRegex(WorkflowError, "未核实读取范围"):
                        self.dev_action("submit", cite=codes)
                    (path / name).write_bytes(files[name])
        self.assertEqual(len(self.flow.execute(self.name, "history")), 8)
        (path / "manifest.json").write_bytes(files["manifest.json"])
        self.assertEqual(self.dev_action("submit", cite=codes)["status"], "PENDING_APPROVAL")

    def test_ad_dev_snapshot_and_rules(self):
        state, _, _, codes = self.dev_fixture()
        digest = state["stages"]["model_design"]["files"]["lineage.json"]
        blob = self.folder / "history/blobs" / digest
        raw = blob.read_bytes()
        blob.write_bytes(b"changed")
        with self.assertRaisesRegex(WorkflowError, "快照损坏"):
            self.dev_action("submit", cite=codes)
        blob.write_bytes(raw)
        self.assertEqual(self.dev_action("submit", cite=codes)["status"], "PENDING_APPROVAL")
        checker = self.root / "workflow/ad_development.py"
        checker.write_bytes(checker.read_bytes() + b"\n")
        with self.assertRaisesRegex(WorkflowError, "失效"):
            self.dev_action("approve", 9, version=1, actor="mock", note="fixture")
        latest = self.flow.execute(self.name)
        self.assertEqual(latest["stages"]["model_design"]["status"], "APPROVED")
        self.assertEqual(latest["stages"]["model_development"]["status"], "INVALIDATED")

    def test_ad_dev_only_pinned_migration(self):
        rules = {k: (self.root / k).read_bytes() for k in ad_development.UPGRADE}
        rules["workflow/ad_design.py"] = b"same"
        previous = artifacts.manifest(rules) | {k: pair[0] for k, pair in ad_development.UPGRADE.items()}
        middle = previous | {k: pair[1] for k, pair in ad_development.UPGRADE.items()}
        mixed = previous | {"workflow/engine.py": middle["workflow/engine.py"]}
        with patch.object(artifacts, "manifest", return_value=middle):
            self.assertTrue(ad_development.compatible_design(previous, rules))
            self.assertFalse(ad_development.compatible_design(mixed, rules))
        review = previous | ad_review.REVIEW
        with patch.object(artifacts, "manifest", return_value=review):
            self.assertTrue(ad_review.compatible_upstream("model_design", previous, rules))
            self.assertTrue(ad_review.compatible_upstream("model_development", middle, rules))
            self.assertFalse(ad_review.compatible_upstream("model_design", mixed, rules))
        compatible = ad_validation.compatible_upstream
        plan = previous | ad_validation.PLAN_V2
        self.assertFalse(compatible("data_validation", plan, rules))
        self.assertFalse(compatible("quality_review", plan | {"workflow/engine.py": review["workflow/engine.py"]}, rules))
        self.assertFalse(compatible("model_development", previous, rules))
        self.assertFalse(compatible("quality_review", middle, rules))
        self.assertFalse(compatible("data_validation", review, rules))
        for stage, old in [("model_design", previous), ("model_design", middle), ("model_development", middle),
                           ("model_design", review), ("model_development", review), ("quality_review", review),
                           ("model_design", plan), ("model_development", plan), ("quality_review", plan)]:
            self.assertTrue(compatible(stage, old, rules))
            self.assertFalse(compatible(stage, mixed, rules))
            for key in rules:
                self.assertFalse(compatible(stage, old, rules | {key: rules[key] + b"\n"}))
                self.assertFalse(compatible(stage, old | {key: "0"*64}, rules))
            self.assertFalse(compatible(stage, old, rules | {"unexpected": b"extra"}))

    def test_design_extra_files_and_cross_scope(self):
        path, codes = self.design_fixture()
        extra = path / "extra.json"
        extra.write_bytes(b"{}")
        for action, options in (("submit", dict(cite=codes)), ("fail", dict(note="fixture"))):
            with self.assertRaisesRegex(ValueError, "清单外"):
                self.design_action(action, **options)
        extra.unlink()
        (self.root / "examples/ad_platform/reuse.md").write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "版本不符"):
            self.design_action("submit", cite=codes)
        self.assertEqual(len(self.flow.execute(self.name, "history")), 5)

    def assert_design_rejections(self, path, codes, name, cases):
        target = path / name
        raw = target.read_bytes()
        for keys, replacement, message in cases:
            with self.subTest(keys=keys, value=replacement):
                record = node = json.loads(raw)
                for key in keys[:-1]:
                    node = node[key]
                self.assertNotEqual(store.encode(node[keys[-1]]), store.encode(replacement))
                node[keys[-1]] = replacement
                target.write_bytes(store.encode(record))
                with self.assertRaisesRegex(WorkflowError, message):
                    self.design_action("submit", cite=codes)
        target.write_bytes(raw)
        self.assertEqual(len(self.flow.execute(self.name, "history")), 5)

    def test_ad_keys_grain_nullability_calendar(self):
        path, codes = self.design_fixture()
        click = ("tables", "dwd_ad_click_di")
        cases = [
            (click + ("grain",), "按计划日汇总", "粒度"),
            (click + ("calendar",), "送达日", "日期分区"),
            (click + ("columns", 1, "nullable"), True, "可空性"),
            (click + ("columns", -2, "nullable"), True, "可空性"),
            (("timezone",), "local", "时区"),
            (("version",), True, "版本"),
            (("tables", "dwd_ad_billing_di", "columns", 6, "type"), "DOUBLE", "固定范围"),
        ]
        for table in ("dws_ad_creative_di", "ads_ad_performance_di"):
            for pos in range(-5, -1):
                cases.append((("tables", table, "columns", pos, "nullable"), False, "可空性"))
        self.assert_design_rejections(path, codes, "dictionary.json", cases)
        self.assertEqual(self.design_action("submit", cite=codes)["status"], "PENDING_APPROVAL")

    def test_ad_lineage_semantics_and_control_dependencies(self):
        path, codes = self.design_fixture()
        bridge = ("controls", "dwd_ad_attribution_di")
        self.assert_design_rejections(path, codes, "lineage.json", [
            (("rules", "ads_ad_performance_di.click_count"), "统计曝光", "转换规则"),
            (("rules", "dws_ad_creative_di.click_count"), "统计曝光", "转换规则"),
            (("rules", "dwd_ad_attribution_di.weight_ppm"), "不校验窗口", "转换规则"),
            (("rules", "dwd_ad_click_di.arrived"), "取末次送达", "转换规则"),
            (bridge + ("rule",), "不校验窗口", "归因资格"),
            (bridge + ("sources", -1), "dwd_ad_conversion_di.dt", "直接来源"),
            (("columns", "dwd_ad_billing_di.action_micros"), ["ods_ad_billing.charge_no"], "直接来源"),
            (("columns", "ads_ad_performance_di.click_count"),
             ["dws_ad_creative_di.click_count", "dws_ad_creative_di.impression_count"], "直接来源"),
            (("columns", "dwd_ad_click_di.arrived"), ["ods_ad_click.event_time"], "直接来源"),
        ])

    def test_ad_no_coordinated_downgrade_to_74_columns(self):
        path, codes = self.design_fixture()
        ddl = path / "schema.sql"
        self.assertEqual(ddl.read_bytes().count(b", arrived TIMESTAMP"), 3)
        ddl.write_bytes(ddl.read_bytes().replace(b", arrived TIMESTAMP", b""))
        dictionary = path / "dictionary.json"
        data = json.loads(dictionary.read_bytes())
        for table in data["tables"].values():
            table["columns"] = [c for c in table["columns"] if c["name"] != "arrived"]
        dictionary.write_bytes(store.encode(data))
        lineage = path / "lineage.json"
        doc = json.loads(lineage.read_bytes())
        for key in list(doc["columns"]):
            if key.endswith(".arrived"):
                del doc["columns"][key], doc["rules"][key]
            else:
                doc["columns"][key] = [s for s in doc["columns"][key] if not s.endswith(".arrived")]
        bridge = doc["controls"]["dwd_ad_attribution_di"]
        bridge["sources"] = [s for s in bridge["sources"] if not (s.startswith("dwd_") and s.endswith(".arrived"))]
        self.assertEqual(len(doc["columns"]), 74)
        lineage.write_bytes(store.encode(doc))
        with self.assertRaisesRegex(WorkflowError, "固定范围"):
            self.design_action("submit", cite=codes)

    def test_ad_cutoff_evidence_and_result_contract(self):
        path, codes = self.design_fixture()
        doc = json.loads((path / "lineage.json").read_bytes())["contract"]
        days = ["2026-01-01", "2026-01-02", "2026-01-03"]
        self.assertEqual(doc["observations"], [
            {"cutoff": f"2026-01-0{i+1}T00:00:00Z", "business_days": days[:i]} for i in (1, 2, 3)])
        self.assertEqual(doc["results"]["billing"], ["dt", "account_id", "currency_code"])
        self.assert_design_rejections(path, codes, "lineage.json", [
            (("contract",) + keys, value, "契约") for keys, value in [
                (("analysis_run",), "previous"), (("design_run",), "previous"),
                (("mode",), "execute"), (("observations", 2, "business_days"), days[1:]),
                (("observations", 0, "cutoff"), "2026-01-03T00:00:00Z"),
                (("unit_key",), ["dt"]), (("binding",), ["requirement"]),
                (("backfill",), "overwrite"), (("evidence_key",), ["dt"]),
                (("evidence_fields",), ["status"]), (("attribution", "group_ppm"), 999999),
                (("attribution", "ready"), "T <= min(click_time + 48h)"),
                (("attribution", "bridge_days_for_click"), [0]), (("attribution", "click_days_for_action"), [0]),
                (("billing", "tolerance"), False), (("billing", "tolerance"), 0.01),
                (("results", "billing"), ["dt", "account_id", "creative_id"]),
            ]
        ])

    def test_ad_ddl_requires_orc(self):
        path, codes = self.design_fixture()
        ddl = path / "schema.sql"
        ddl.write_bytes(ddl.read_bytes().replace(b"ORC", b"PARQUET", 1))
        with self.assertRaisesRegex(WorkflowError, "ORC"):
            self.design_action("submit", cite=codes)

    def test_ad_approve_requires_all_frozen_blobs_and_recovers(self):
        _, codes = self.design_fixture()
        state = self.design_action("submit", cite=codes)
        item = state["stages"]["model_design"]
        for digest in (item["files"]["design.md"], item["rules"]["workflow/ad_design.py"],
                       item["inputs"]["brief.md"], state["stages"][self.stage]["files"]["metrics.json"]):
            blob = self.folder / "history/blobs" / digest
            raw = blob.read_bytes()
            blob.write_bytes(b"damaged")
            with self.assertRaisesRegex(WorkflowError, "快照损坏"):
                self.design_action("approve", 6, actor="mock", version=1, note="fixture")
            blob.write_bytes(raw)
        self.assertEqual(len(self.flow.execute(self.name, "history")), 6)
        self.assertEqual(self.flow.execute(self.name)["status"], "PENDING_APPROVAL")
        restored = self.design_action("approve", 6, actor="mock", version=1, note="fixture")
        self.assertEqual(restored["stages"]["model_design"]["status"], "APPROVED")

    def test_ad_submit_rechecks_current_snapshot_before_recording_event(self):
        _, codes = self.design_fixture()
        item = self.flow.execute(self.name)["stages"]["model_design"]
        blob = self.folder / "history/blobs" / item["rules"]["workflow/ad_design.py"]
        raw = blob.read_bytes()
        cache = self.folder / "state.json"
        before = cache.read_bytes()
        blob.write_bytes(b"damaged")
        with self.assertRaisesRegex(WorkflowError, "送审快照损坏"):
            self.design_action("submit", cite=codes)
        self.assertEqual(cache.read_bytes(), before)
        self.assertEqual(len(self.flow.execute(self.name, "history")), 5)
        blob.write_bytes(raw)
        self.assertEqual(self.design_action("submit", cite=codes)["status"], "PENDING_APPROVAL")

    def test_ad_decisions_reject_boolean_and_float_versions(self):
        _, codes = self.design_fixture()
        self.design_action("submit", cite=codes)
        for action in ("approve", "reject"):
            for version in (True, 1.0):
                with self.assertRaisesRegex(WorkflowError, "整数版本"):
                    self.design_action(action, 6, actor="mock", version=version, note="fixture")
        self.assertEqual(len(self.flow.execute(self.name, "history")), 6)
        self.assertEqual(self.flow.execute(self.name)["status"], "PENDING_APPROVAL")

    def test_design_frozen_analysis_blob_required(self):
        _, codes = self.design_fixture()
        state = self.flow.execute(self.name)
        digest = state["stages"][self.stage]["files"]["requirements.md"]
        blob = self.folder / "history/blobs" / digest
        raw = blob.read_bytes()
        blob.write_bytes(b"damaged")
        with self.assertRaisesRegex(WorkflowError, "快照损坏"):
            self.design_action("submit", cite=codes)
        blob.write_bytes(raw)
        self.assertEqual(self.design_action("submit", cite=codes)["status"], "PENDING_APPROVAL")

    def test_design_lineage_dictionary_and_rules(self):
        path, codes = self.design_fixture()
        for name, section, replacement in [
            ("dictionary.json", "scope", "active"),
            ("dictionary.json", "tables", {}),
            ("lineage.json", "rules", {}),
            ("lineage.json", "columns", {}),
        ]:
            target = path / name
            raw = target.read_bytes()
            target.write_bytes(store.encode(json.loads(raw) | {section: replacement}))
            with self.assertRaises(WorkflowError):
                self.design_action("submit", cite=codes)
            target.write_bytes(raw)
        lineage = path / "lineage.json"
        record = json.loads(lineage.read_bytes())
        edges = record["columns"]["dwd_ad_click_di.click_id"]
        for wrong in ("ods_ad_click.nonexistent", "ods_ad_billing.action", "dwd_ad_click_di.click_id"):
            edges.append(wrong)
            lineage.write_bytes(store.encode(record))
            with self.assertRaisesRegex(WorkflowError, "来源或引用越界"):
                self.design_action("submit", cite=codes)
            edges.pop()
        lineage.write_bytes(store.encode(record))
        self.design_action("submit", cite=codes)
        source = self.root / "workflow/ad_design.py"
        source.write_bytes(source.read_bytes() + b"\n")
        state = self.flow.execute(self.name)
        self.assertEqual((state["current_stage"], state["status"]), ("model_design", "INVALIDATED"))
        self.assertEqual(state["stages"][self.stage]["status"], "APPROVED")

    def test_design_ddl_and_attempted_self_registration(self):
        path, codes = self.design_fixture()
        ddl = path / "schema.sql"
        raw = ddl.read_bytes()
        dictionary = path / "dictionary.json"
        original = dictionary.read_bytes()
        for target in (ddl, dictionary):
            target.write_bytes(target.read_bytes().replace(b"budget_micros", b"new_field"))
        with self.assertRaisesRegex(WorkflowError, "固定范围"):
            self.design_action("submit", cite=codes)
        dictionary.write_bytes(original)
        for rev, sql, code in [(5, raw.replace(b"budget_micros BIGINT", b"budget_micros DOUBLE"), "DEV001"),
                               (6, raw + b"\nDROP TABLE dim_ad_campaign_df;", "SEC001")]:
            ddl.write_bytes(sql)
            with self.assertRaisesRegex(WorkflowError, code):
                self.design_action("submit", rev, cite=codes)
        ddl.write_bytes(raw)
        self.assertEqual(self.design_action("submit", 7, cite=codes)["status"], "PENDING_APPROVAL")


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "数仓 测试"
        copy_public(ROOT, self.root, "knowledge", "workflow", "validators", "config", "templates",
                    "scripts", "docs", ".codex/agents", ".agents/skills", "examples/order_payment")
        self.flow = Workflow(self.root)
        self.source = self.root / "examples/order_payment/README.md"
        self.folder = self.root / "requirements" / ID
        self.create(ID)

    def create(self, name):
        return self.flow.create(name, "离线测试", self.source, "2026-01-15", demo=True)

    def execute(self, action="status", **kwargs):
        return self.flow.execute(ID, action, **kwargs)

    def stage(self, state):
        return state["stages"][state["current_stage"]]

    def draft(self):
        state = self.execute("start", actor="执行者-" + self.execute()["current_stage"])
        item = self.stage(state)
        spec = self.flow.specs[state["current_stage"]]
        folder = self.folder / item["directory"]
        report = folder / Path(spec["template"]).name
        report.write_text("模拟阶段交付，无真实审批效力", encoding="utf-8")
        for name in spec["companions"]:
            value = '{"test":1}' if name.endswith(".json") else "模拟内容"
            if name == "dictionary.json":
                value = json.dumps({"tables": {"dwd_trade_payment": {
                    "columns": [{"name": "payment_id", "type": "STRING"}]}}})
            if name == "assertions.json":
                value = json.dumps({"test": {"expected": 1, "purpose": "行数", "basis": "模拟预期",
                                              "script": "checks.sql", "partition": state["partition"],
                                              "engine": state["dialect"], "compare": "eq", "tolerance": 0}})
            if name == "issues.json":
                value = "[]"
            if name.endswith(".sql"):
                value = DDL if name == "schema.sql" else "SELECT 1 AS test"
            (folder / name).write_text(value, encoding="utf-8")
        if spec["id"] == "model_development":
            (folder / "etl.sql").write_text(ETL, encoding="utf-8")
        return folder

    def approve(self, state):
        return self.execute("approve", stage=state["current_stage"], version=self.stage(state)["version"],
                            actor="模拟验收", note="仅用于测试")

    def advance(self, count):
        for _ in range(count):
            self.draft()
            self.approve(self.execute("submit"))

    def wait(self):
        self.advance(4)
        folder = self.draft()
        state = self.execute("submit")
        self.assertEqual(state["status"], "WAITING_RESULT")
        item = self.stage(state)
        result = dict(id=ID, run=item["run"], engine="spark", partition=state["partition"],
                      demo=True, source="合成测试", executed_at="2026-01-15T12:00:00+08:00",
                      engine_version="mock", actual={"test": 1},
                      checks_sha256=item["files"]["checks.sql"],
                      assertions_sha256=item["files"]["assertions.json"])
        return folder, result

    def complete(self):
        folder, result = self.wait()
        (folder / "results.json").write_bytes(store.encode(result))
        state = self.approve(self.execute("submit"))
        self.assertEqual(state["status"], "COMPLETED")
        return state

    def test_archive_after_five_approvals(self):
        self.complete()
        final = self.execute("archive")
        self.assertEqual(final["status"], "ARCHIVED")
        history = self.execute("history")
        approvals = [e for e in history if e["action"] == "approve"]
        self.assertEqual(len(approvals), 5)
        self.assertTrue(all(e["details"]["decision"]["demo"] for e in approvals))
        with self.assertRaises(WorkflowError):
            self.execute("rework", target="model_design", actor="a", note="b")

    def test_stale_approval_and_rejection(self):
        first = self.draft()
        pending = self.execute("submit")
        self.execute("reject", stage="requirement_analysis", version=1, actor="甲", note="口径待修改")
        second = self.draft()
        self.assertNotEqual(first, second)
        self.assertTrue((first / "metrics.json").is_file())
        self.assertEqual(self.stage(self.execute("submit"))["version"], 2)
        with self.assertRaisesRegex(WorkflowError, "版本"):
            self.approve(pending)
        self.assertEqual(self.execute("history")[3]["details"]["decision"]["note"], "口径待修改")

    def test_block_skip_duplicate_and_stale_revision(self):
        for action in ("submit", "approve", "archive", "resume"):
            with self.assertRaises(WorkflowError):
                self.execute(action)
        with self.assertRaises(WorkflowError):
            self.execute("start", stage="model_design", actor="甲")
        self.draft()
        pending = self.execute("submit")
        with self.assertRaisesRegex(WorkflowError, "状态已更新"):
            self.execute("pause", revision=1)
        self.approve(pending)
        with self.assertRaises(WorkflowError):
            self.approve(pending)

    def test_pause_resume_across_instances(self):
        self.draft()
        pending = self.execute("submit")
        self.execute("pause")
        with self.assertRaises(WorkflowError):
            self.approve(pending)
        resumed = Workflow(self.root).execute(ID, "resume")
        self.assertEqual(resumed["status"], "PENDING_APPROVAL")
        self.assertEqual(self.stage(resumed)["files"], self.stage(pending)["files"])

    def test_interrupted_cache_write_replays_committed_event(self):
        actual = store.atomic
        def crash(path, data):
            if path.name == "state.json":
                raise OSError("模拟中断")
            actual(path, data)
        with patch.object(store, "atomic", side_effect=crash), self.assertRaises(OSError):
            self.execute("start", actor="甲")
        state = Workflow(self.root).execute(ID)
        self.assertEqual((state["revision"], state["status"]), (2, "RUNNING"))
        self.assertEqual(len(self.execute("history")), 2)
        (self.folder / "state.json").write_bytes(b"{")
        self.assertEqual(self.execute(), state)

    def test_conflicting_cache_not_trusted(self):
        state = self.execute()
        state["status"] = "COMPLETED"
        (self.folder / "state.json").write_bytes(store.encode(state))
        with self.assertRaisesRegex(WorkflowError, "冲突"):
            self.execute("archive")

    def test_invalidated_upstream_while_paused(self):
        self.advance(3)
        self.draft()
        self.execute("pause")
        previous = self.execute()["stages"]["model_design"]
        (self.folder / previous["directory"] / "schema.sql").write_text("SELECT 2", encoding="utf-8")
        with self.assertRaisesRegex(WorkflowError, "失效"):
            self.execute("resume")
        state = self.execute()
        self.assertEqual(state["current_stage"], "model_design")
        self.assertEqual(state["stages"]["requirement_analysis"]["status"], "APPROVED")
        self.assertNotIn("approval", state["stages"]["model_development"])
        self.assertEqual(state["stages"]["quality_review"]["status"], "INVALIDATED")
        self.assertEqual((self.folder / "history/blobs" / previous["files"]["schema.sql"]).read_bytes(),
                         DDL.encode())
        self.assertEqual(self.stage(self.execute("start", actor="甲"))["version"], 2)

    def test_original_input_changed_before_archive(self):
        self.complete()
        (self.folder / "00_input/README.md").write_text("需求更新", encoding="utf-8")
        with self.assertRaisesRegex(WorkflowError, "原始输入"):
            self.execute("archive")
        state = self.execute()
        self.assertEqual(state["current_stage"], "requirement_analysis")
        self.assertTrue(all(s["status"] == "INVALIDATED" for s in state["stages"].values()))

    def test_rule_change_invalidates_only_dependent_stages(self):
        self.advance(4)
        with (self.root / "config/quality_rules.toml").open("a", encoding="utf-8") as f:
            f.write("\n# 改版\n")
        state = self.execute()
        self.assertEqual(state["current_stage"], "model_design")
        self.assertEqual(state["stages"]["requirement_analysis"]["status"], "APPROVED")
        self.assertEqual(state["stages"]["model_development"]["status"], "INVALIDATED")

    def test_missing_and_blank_artifacts(self):
        self.execute("start", actor="甲")
        with self.assertRaises(WorkflowError):
            self.execute("submit")
        self.execute("fail", note="输入不完整")
        path = self.draft()
        (path / "requirements.md").write_text("待填写", encoding="utf-8")
        with self.assertRaisesRegex(WorkflowError, "模板"):
            self.execute("submit")
        self.assertEqual(self.execute("history")[2]["details"]["note"], "输入不完整")

    def test_rework_only_started_stages(self):
        self.advance(3)
        with self.assertRaises(WorkflowError):
            self.execute("rework", target="data_validation", actor="甲", note="跳过质检")
        state = self.execute("rework", target="model_development", actor="甲", note="修复字段")
        self.assertEqual(state["current_stage"], "model_development")
        self.assertEqual(state["stages"]["model_design"]["status"], "APPROVED")
        self.assertEqual(self.stage(state)["status"], "INVALIDATED")

    def test_concurrent_process_and_independent_requirements(self):
        self.create("DEMO-006")
        with store.locked(self.flow.base, ID):
            result = subprocess.run([sys.executable, "-X", "utf8", "-m", "workflow.cli", "start", ID,
                                     "--actor", "甲"], cwd=self.root, capture_output=True, timeout=20)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("加锁", result.stderr.decode())
            self.flow.execute("DEMO-006", "start", actor="乙")
        self.assertEqual(self.execute()["revision"], 1)
        self.assertEqual(self.flow.execute("DEMO-006")["revision"], 2)

    def test_no_self_review_and_blocking_issue(self):
        self.advance(3)
        with self.assertRaisesRegex(WorkflowError, "复核"):
            self.execute("start", actor="执行者-model_development")
        path = self.draft()
        issues = [{"severity":"block", "status":"open", "evidence":"重复流水"}]
        (path / "issues.json").write_bytes(store.encode(issues))
        with self.assertRaisesRegex(WorkflowError, "阻断"):
            self.execute("submit")

    def test_no_missing_or_stale_evidence(self):
        path, valid = self.wait()
        with self.assertRaises(WorkflowError):
            self.approve(self.execute())
        for change in ({"actual": {}}, {"actual":{"test":True}}, {"actual":{"test":2}},
                       {"run":"old"}, {"demo":False}, {"checks_sha256":"old"}, {"source":""}):
            (path / "results.json").write_bytes(store.encode(valid | change))
            with self.assertRaises(WorkflowError):
                self.execute("submit")
        self.assertEqual(self.execute("history")[-1]["action"], "result_rejected")
        (path / "checks.sql").write_text("SELECT 3", encoding="utf-8")
        with self.assertRaisesRegex(WorkflowError, "失效"):
            self.execute("submit")

    def test_archive_refuses_lost_snapshot(self):
        state = self.complete()
        key = self.stage(state)["files"]["results.json"]
        (self.folder / "history/blobs" / key).unlink()
        with self.assertRaisesRegex(WorkflowError, "快照"):
            self.execute("archive")

    def test_old_spark_snapshot_survives_only_default_migration(self):
        project = self.root / "config/project.toml"
        current = project.read_bytes()
        previous = current.replace(b'default_dialect = "hive"', b'default_dialect = "spark"')
        self.assertNotEqual(current, previous)
        project.write_bytes(previous)
        name = "REQ-LEGACY"
        self.assertEqual(self.flow.create(name, "模拟旧需求", self.source, "2026-01-15")["dialect"], "spark")
        started = self.flow.execute(name, "start", actor="fixture")
        project.write_bytes(current)
        self.assertEqual(self.flow.execute(name), started)
        self.assertEqual(self.flow.create("REQ-HIVE", "模拟", self.source, "2026-01-15")["dialect"], "hive")
        self.assertEqual(self.flow.create("REQ-SPARK", "模拟", self.source, "2026-01-15",
                                          dialect="spark")["dialect"], "spark")
        project.write_bytes(current.replace(b'partition_column = "dt"', b'partition_column = "day"'))
        self.assertEqual(self.flow.execute(name)["status"], "INVALIDATED")

    def test_formal_does_not_use_demo_roots(self):
        name = "REQ-007"
        self.flow.create(name, "正式模式测试", self.source, "2026-01-15", domain="trade")
        with patch(__name__ + ".ID", name):
            self.folder = self.flow.folder(name)
            self.advance(1)
            self.draft()
            with self.assertRaisesRegex(WorkflowError, "标准词根"):
                self.execute("submit")
            self.assertEqual(self.execute()["current_stage"], "model_design")

    def test_new_input_after_approval_stops_downstream(self):
        self.advance(1)
        (self.folder / "00_input/new.md").write_bytes(b"new")
        with self.assertRaisesRegex(WorkflowError, "失效"):
            self.execute("start", actor="设计")
        self.assertEqual(self.execute()["current_stage"], "requirement_analysis")

    def test_id_isolation(self):
        for name in (ID, "../DEMO-001", "REQ-002", "DEMO-B/../../A"):
            with self.assertRaises(WorkflowError):
                self.create(name)

    def test_no_hook_blocks_extra_script_and_allows_correction(self):
        self.assertFalse((self.root / ".codex/hooks.json").exists())
        self.advance(2)
        folder = self.draft()
        extra = folder / "nested" / "hidden.SQL"
        extra.parent.mkdir()
        extra.write_bytes(b"SELECT 1; DROP TABLE ods_payment_info")
        with self.assertRaisesRegex(WorkflowError, "SEC001"):
            self.execute("submit")
        event = self.execute("history")[-1]
        self.assertEqual(event["action"], "checks_rejected")
        self.assertEqual(event["state"]["status"], "RUNNING")
        issue = event["details"]["checks"]["issues"][0]
        self.assertEqual((issue["file"], issue["statement"]), ("nested/hidden.SQL", 2))
        extra.write_bytes(b"SELECT COUNT(*) FROM ods_order_info")
        pending = self.execute("submit")
        self.assertEqual(pending["status"], "PENDING_APPROVAL")
        self.assertFalse(self.stage(pending)["checks"]["blocked"])

    def test_approval_rechecks_parser(self):
        self.advance(1)
        self.draft()
        pending = self.execute("submit")
        with patch("sqlglot.__version__", "different"), self.assertRaisesRegex(ValueError, "版本"):
            self.approve(pending)
        self.assertEqual(self.execute()["status"], "PENDING_APPROVAL")

    def test_read_only_validation_never_waits_for_writes(self):
        self.advance(4)
        folder = self.draft()
        (folder / "checks.sql").write_bytes(ETL.encode())
        with self.assertRaisesRegex(WorkflowError, "SEC001"):
            self.execute("submit")
        self.assertNotIn("result_binding", self.stage(self.execute()))

    def test_warnings_remain_visible(self):
        self.advance(2)
        folder = self.draft()
        (folder / "init.sql").write_bytes(b"SELECT * FROM ods_payment_info")
        state = self.approve(self.execute("submit"))
        checks = state["stages"]["model_development"]["checks"]
        self.assertEqual(checks["issues"][0]["code"], "SQL002")
        self.assertFalse(checks["executed"])

    def test_missing_parser_does_not_pass(self):
        self.advance(1)
        self.draft()
        with patch.dict(sys.modules, {"validators.sql_checker": None}):
            with self.assertRaisesRegex(WorkflowError, "解析器"):
                self.execute("submit")
        self.assertEqual(self.execute()["status"], "RUNNING")

    def test_rule_downgrade_rejected(self):
        path = self.root / "config/quality_rules.toml"
        text = path.read_text(encoding="utf-8")
        path.write_text(text.replace('severity = "block"', 'severity = "high"'), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "离线阻断规则"):
            Workflow(self.root)

    def test_init_cannot_replace_etl(self):
        self.advance(2)
        folder = self.draft()
        (folder / "init.sql").write_bytes(ETL.encode())
        (folder / "etl.sql").write_bytes(b"SELECT 1")
        with self.assertRaisesRegex(WorkflowError, "DEV001"):
            self.execute("submit")

    def test_dictionary_rejection_retry_and_rule_drift(self):
        self.advance(1)
        path = self.draft() / "dictionary.json"
        good = path.read_bytes()
        path.write_bytes(good.replace(b"STRING", b"BIGINT"))
        with self.assertRaisesRegex(WorkflowError, "DEV001"):
            self.execute("submit")
        self.assertEqual(self.execute("history")[-1]["action"], "checks_rejected")
        self.assertEqual(self.execute()["status"], "RUNNING")
        path.write_bytes(good)
        state = self.approve(self.execute("submit"))
        self.assertEqual(state["current_stage"], "model_development")
        rule = self.root / "validators/contracts.py"
        rule.write_bytes(rule.read_bytes() + b"\n# rule drift\n")
        state = self.execute()
        self.assertEqual(state["current_stage"], "model_design")
        self.assertEqual(state["status"], "INVALIDATED")
        self.assertNotIn("approval", self.stage(state))
        self.assertEqual(state["stages"]["requirement_analysis"]["status"], "APPROVED")

    def test_unbound_output_never_reaches_result_wait(self):
        self.advance(4)
        path = self.draft() / "checks.sql"
        good = path.read_bytes()
        path.write_bytes(b"SELECT 1 AS other")
        with self.assertRaisesRegex(WorkflowError, "DEV001"):
            self.execute("submit")
        self.assertNotIn("result_binding", self.stage(self.execute()))
        path.write_bytes(good)
        waiting = self.execute("submit")
        self.assertEqual(waiting["status"], "WAITING_RESULT")
        self.assertEqual(self.stage(waiting)["checks"]["pairing"], "checked")
        rule = self.root / "workflow/approval.py"
        rule.write_bytes(rule.read_bytes() + b"\n# updated validation\n")
        state = self.execute()
        self.assertEqual(state["current_stage"], "data_validation")
        self.assertEqual(state["status"], "INVALIDATED")
        self.assertNotIn("result_binding", self.stage(state))
        self.assertIn("result_binding", self.stage(self.execute("history")[-2]["state"]))
        self.draft()
        retry = self.execute("submit")
        self.assertNotEqual(self.stage(retry)["result_binding"], self.stage(waiting)["result_binding"])

    def test_duplicate_result_does_not_override_failure(self):
        path, valid = self.wait()
        raw = json.dumps(valid).replace('"test": 1', '"test": 2, "test": 1')
        self.assertIn('"test": 2', raw)
        (path / "results.json").write_bytes(raw.encode())
        with self.assertRaisesRegex(ValueError, "重复键"):
            self.execute("submit")
        self.assertEqual(self.execute("history")[-1]["action"], "result_rejected")
        (path / "results.json").write_bytes(store.encode(valid))
        self.assertEqual(self.execute("submit")["status"], "PENDING_APPROVAL")

    def test_frozen_decimal_amount_rejects_cent_difference_and_recovers(self):
        self.advance(4)
        path = self.draft()
        script = path / "checks.sql"
        script.write_bytes(b"SELECT CAST(100000000000000.10 AS DECIMAL(18,2)) AS test")
        spec = path / "assertions.json"
        good = spec.read_bytes().replace(b'"expected": 1', b'"expected": 100000000000000.10')
        spec.write_bytes(good.replace(b'"tolerance": 0', b'"tolerance": 1e-400'))
        with self.assertRaisesRegex(WorkflowError, "DEV001"):
            self.execute("submit")
        self.assertNotIn("result_binding", self.stage(self.execute()))
        spec.write_bytes(good)
        waiting = self.execute("submit")
        result = self.stage(waiting)["result_binding"] | dict(source="synthetic", engine_version="mock",
            executed_at="2026-01-15T12:00:00Z", actual={"test": 0})
        raw = store.encode(result)
        for amount in (b"100000000000000.09", b"100000000000000.50"):
            (path / "results.json").write_bytes(raw.replace(b'"test": 0', b'"test": ' + amount))
            with self.assertRaisesRegex(WorkflowError, "断言未通过"):
                self.execute("submit")
            self.assertEqual(self.execute("history")[-1]["action"], "result_rejected")
            self.assertEqual(self.execute()["status"], "WAITING_RESULT")
        (path / "results.json").write_bytes(raw.replace(b'"test": 0', b'"test": 100000000000000.10'))
        self.assertEqual(self.approve(self.execute("submit"))["status"], "COMPLETED")
        self.assertEqual(self.execute("archive")["status"], "ARCHIVED")

    def test_failed_and_rejected_bindings_only_remain_in_history(self):
        path, old = self.wait()
        for action, status in (("fail", "FAILED"), ("reject", "REJECTED")):
            before = self.execute()
            with self.subTest(action=action):
                if action == "fail":
                    ended = self.execute(action, note="synthetic failure")
                else:
                    ended = self.execute(action, stage=before["current_stage"],
                                         version=self.stage(before)["version"], actor="fixture", note="retry")
                self.assertEqual(ended["status"], status)
                self.assertNotIn("result_binding", self.stage(ended))
                self.assertNotIn("result_binding", self.stage(self.execute()))
                self.assertEqual(self.stage(self.execute("history")[-2]["state"])["result_binding"],
                                 self.stage(before)["result_binding"])
                path = self.draft()
                waiting = self.execute("submit")
                self.assertNotEqual(self.stage(waiting)["run"], old["run"])
                (path / "results.json").write_bytes(store.encode(old))
                with self.assertRaisesRegex(WorkflowError, "run"):
                    self.execute("submit")
                self.assertEqual(self.execute("history")[-1]["action"], "result_rejected")
                old.update(self.stage(waiting)["result_binding"])
                (path / "results.json").write_bytes(store.encode(old))
                self.assertEqual(self.execute("submit")["status"], "PENDING_APPROVAL")

    def test_legacy_failed_binding_hidden_without_rewriting_events(self):
        self.wait()
        binding = self.stage(self.execute())["result_binding"]
        legacy = self.execute("fail", note="old version")
        self.stage(legacy)["result_binding"] = binding
        cached = self.folder / "state.json"
        event = self.folder / "history" / f"{legacy['revision']:08d}.json"
        previous = json.loads(event.read_bytes())
        raw = store.encode(previous | {"state": legacy})
        event.write_bytes(raw)
        cached.write_bytes(store.encode(legacy))
        self.assertNotIn("result_binding", self.stage(self.execute()))
        self.assertEqual(event.read_bytes(), raw)
        self.assertEqual(self.execute("history")[-1]["state"], legacy)

    def test_extra_validation_sql_before_and_after_binding(self):
        self.advance(4)
        path = self.draft()
        extra = path / "other.sql"
        extra.write_bytes(b"SELECT 2 AS x")
        with self.assertRaisesRegex(WorkflowError, "validation_scope"):
            self.execute("submit")
        self.assertNotIn("result_binding", self.stage(self.execute()))
        extra.unlink()
        waiting = self.execute("submit")
        binding = self.stage(waiting)["result_binding"]
        result = binding | dict(source="synthetic", engine_version="mock",
                                executed_at="2026-01-15T12:00:00Z", actual={"test": 1})
        (path / "results.json").write_bytes(store.encode(result))
        for sql, reason in ((b"SELECT 2 AS x", "validation_scope"), (ETL.encode(), "SEC001")):
            extra.write_bytes(sql)
            with self.assertRaisesRegex(WorkflowError, reason):
                self.execute("submit")
            self.assertEqual(self.execute("history")[-1]["action"], "checks_rejected")
            self.assertEqual(self.execute()["status"], "WAITING_RESULT")
        extra.unlink()
        self.assertEqual(self.execute("submit")["status"], "PENDING_APPROVAL")
