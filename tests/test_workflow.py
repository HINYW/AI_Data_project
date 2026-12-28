import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts.enterprise_guard import copy_public
from workflow import state as store
from workflow.engine import ROOT, Workflow, WorkflowError

ID = "DEMO-005"
DDL = "CREATE TABLE dwd_trade_payment (payment_id STRING)"
ETL = "INSERT INTO dwd_trade_payment SELECT payment_id FROM ods_payment_info"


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
            if name == "assertions.json":
                value = json.dumps({"test": {"expected": 1, "purpose": "行数", "basis": "模拟预期",
                                              "script": "checks.sql", "partition": state["partition"],
                                              "engine": state["dialect"], "compare": "eq", "tolerance": 0}})
            if name == "issues.json":
                value = "[]"
            if name.endswith(".sql"):
                value = DDL if name == "schema.sql" else "SELECT 1"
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
