"""个人词根合成测试。所有审批只在内存或独立临时副本中模拟。"""
from datetime import date, timedelta
import json
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

from scripts import personal_knowledge as kb
from validators import word_roots as wr
from validators.artifact_checker import preview
from workflow import state as store
from workflow.engine import Workflow, WorkflowError
if __package__:
    from .test_personal import LocalFixture, decide
else:
    from test_personal import LocalFixture, decide

DAY = "2026-01-15"
TABLE = "ad_warehouse.dwd_ad_click_di"
DDL = f"CREATE TABLE {TABLE} (click_id STRING) PARTITIONED BY (dt STRING) STORED AS ORC"
ETL = f"INSERT OVERWRITE TABLE {TABLE} PARTITION(dt='{DAY}') SELECT a.clk_id AS click_id FROM ods_ad_click a"
BAD_BRANCH = "SELECT i.imp_id AS click_id FROM ods_ad_impression i"
TOPICS = ["model-designer:ad_naming", "model-developer:ad_naming"]
ROLES = {"model-designer", "model-developer"}
MARK = "hidden_fixture_marker"
BASE = kb.ROOT / "knowledge/templates/ad_roots.toml"


def candidate(**changes):
    return kb.parse(BASE)[0] | dict(expires=(date.today() + timedelta(days=60)).isoformat()) | changes


def active(book, **changes):
    item = candidate(source_kind="experience", source=MARK, id="fixture", **changes)
    key = kb.fingerprint(item)
    book.record("register", key, item=item)
    book.record("submit", key)
    decide(book, "approve", key)
    return key


class DictionaryTests(unittest.TestCase):
    def setUp(self):
        self.obj = json.loads(candidate()["content"])

    def test_public_template_is_never_authority(self):
        b = kb.Registry(ROLES)
        item = candidate()
        key = kb.fingerprint(item)
        b.record("register", key, item=item)
        b.record("submit", key)
        with self.assertRaisesRegex(ValueError, "虚构"):
            decide(b, "approve", key)
        self.assertFalse(b.select("model-designer", "ads", "hive"))

    def test_duplicate_keys_aliases_categories_and_exceptions(self):
        for change in ({"aliases":{"plan":"missing"}}, {"aliases":{"ad":"id"}},
                       {"aliases":{"plan":"clk","clk":"plan"}}, {"fields":["click_id"]*2},
                       {"metrics":["click_id"]}, {"metrics":["click_click_count"]},
                       {"tables":["foo_ad"]}, {"partitions":["date"]},
                       {"sources":{"clk_id":"click_id"}}, {"sources":{"ods_a.a":"no_such_id"}},
                       {"exceptions":{"plan_id":"fixture"}}, {"exceptions":{"legacy_id":"待确认"}},
                       {"exceptions":{"click_id":"fixture"}}, {"exceptions":{"*":"fixture"}},
                       {"exceptions":{"click_click_id":"synthetic historical exception"}},
                       {"allow_all":True}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                wr.parse(json.dumps(self.obj | change), "mock")
        with self.assertRaises(ValueError):
            wr.parse('{"aliases":{},' + json.dumps(self.obj)[1:], "mock")

    def test_invalid_submission_and_old_history_fail_closed(self):
        b = kb.Registry(ROLES)
        item = candidate(content="not-structured", source_kind="experience")
        key = kb.fingerprint(item)
        b.record("register", key, item=item)
        with self.assertRaisesRegex(ValueError, "标准词根"):
            b.record("submit", key)
        self.assertIsNone(wr.select({key:item}))

    def test_manifest_strict_target_date_and_metrics(self):
        v = wr.parse(candidate()["content"], "mock")
        path = "/warehouse/ad_warehouse/dwd_ad_click_di/dt=" + DAY
        schemas = {TABLE:{"partitioned":True}}
        wr.inspect_manifest(json.dumps(dict(metrics=["ctr"], directories=[path])), v, schemas, DAY)
        for obj in (dict(metrics=["clk_count"]), dict(metrics=["click_id"]), dict(metrics=["ctr"]*2),
                    dict(directories=[path.replace("click", "impression")]),
                    dict(directories=[path.replace("dt=", "date=")]),
                    dict(directories=[path + "/.."]), dict(directories=[path.replace(DAY, "2026-01-16")]),
                    dict(exceptions=["legacy_campaign_id"]), {}):
            with self.subTest(obj=obj), self.assertRaises(ValueError):
                wr.inspect_manifest(json.dumps(obj), v, schemas, DAY)


class PersonalPreview(unittest.TestCase):
    def setUp(self):
        self.book = kb.Registry(ROLES)
        self.key = active(self.book)
        mock = patch.object(kb, "load", return_value=self.book)
        self.load = mock.start()
        self.addCleanup(mock.stop)

    def check(self, sql=DDL, **options):
        args = dict(personal=True, require_topic=TOPICS) | options
        return preview(kb.ROOT, {"schema.sql":sql.encode()}, "model_design", False, "ads", DAY, "hive", **args)

    def develop(self, sql=ETL, name="dwd_ad_click_di.sql", ddl=DDL):
        return preview(kb.ROOT, {name:sql.encode()}, "model_development", False, "ads", DAY, "hive",
                       ddl.encode(), personal=True, require_topic=TOPICS)

    def test_bound_digest_and_role_scope(self):
        result = self.check()
        self.assertFalse(result["blocked"], result["issues"])
        self.assertEqual(result["roots_sha256"], self.key)
        self.assertNotIn(MARK, json.dumps(result))
        for topics in (TOPICS[1:], ["model-designer:other"], TOPICS+["model-designer:missing"]):
            with self.assertRaises(ValueError):
                self.check(require_topic=topics)
        for domain, dialect in (("other", "hive"),("ads", "spark")):
            with self.assertRaises(ValueError):
                preview(kb.ROOT, {"schema.sql":DDL.encode()}, "model_design", False, domain, DAY,
                        dialect, personal=True, require_topic=TOPICS)
        spark = kb.Registry(ROLES)
        active(spark, dialect="spark")
        self.load.return_value = spark
        self.assertFalse(preview(kb.ROOT, {"schema.sql":DDL.encode()}, "model_design", False, "ads",
                                 DAY, "spark", personal=True)["blocked"])

    def test_enterprise_demo_isolation_and_no_fallback(self):
        with self.assertRaises(ValueError):
            preview(kb.ROOT, {}, "model_design", True, "", DAY, "spark", personal=True)
        self.assertTrue(self.check(personal=False, require_topic=None)["blocked"])
        self.load.assert_not_called()
        self.assertTrue(self.check(DDL.replace("click_id", "payment_id"))["blocked"])

    def test_approved_names_and_legacy_exception_only(self):
        for name in ("click_id", "legacy_campaign_id", "ctr"):
            self.assertFalse(self.check(DDL.replace("click_id", name))["blocked"])
        for sql in (DDL.replace("click_id", n) for n in (
                "clk_id", "id_click", "legacy_click_id", "dt", "click_id STRING, click_id")):
            self.assertTrue(self.check(sql)["blocked"], sql)
        for sql in (DDL.replace("ad_warehouse", "ad"), DDL.replace("click_di", "click_df"),
                    DDL.replace("dt ", "event_date "), DDL.replace(TABLE, "a."+TABLE)):
            self.assertTrue(self.check(sql)["blocked"], sql)

    def test_target_file_and_direct_source_mapping(self):
        self.assertFalse(self.develop()["blocked"])
        for name in ("job.sql", "dwd_ad_impression_di.sql", "x/dwd_ad_click_di.sql", "INIT.SQL"):
            self.assertTrue(self.develop(name=name)["blocked"])
        mismatch = self.develop(ETL.replace("AS click_id", "AS campaign_id"),
                                ddl=DDL.replace("click_id", "campaign_id"))
        self.assertIn("NAM002", {i["code"] for i in mismatch["issues"]})

    def test_source_case_cannot_hide_wrong_mapping(self):
        result = self.develop(ETL.replace("a.clk_id AS click_id", "A.CLK_ID AS campaign_id")
                              .replace("ods_ad_click", "ODS_AD_CLICK"),
                              ddl=DDL.replace("click_id", "campaign_id"))
        self.assertIn("NAM002", {issue["code"] for issue in result["issues"]})

    def test_parentheses_and_every_set_branch_in_both_dialects(self):
        prefix, query = ETL.split("SELECT ", 1)
        good = "SELECT " + query
        renamed = BAD_BRANCH.replace("AS click_id", "AS not_approved")
        for dialect in ("hive", "spark"):
            book = kb.Registry(ROLES)
            active(book, dialect=dialect)
            self.load.return_value = book
            for statement, error in (
                (good + " UNION ALL ((" + good + "))", None),
                (good.replace("a.clk_id", "((a.clk_id))"), None),
                (BAD_BRANCH, "NAM002"),
                (BAD_BRANCH.replace("i.imp_id", "(i.imp_id)"), "NAM002"),
                (BAD_BRANCH.replace("i.imp_id", "(((i.imp_id)))"), "NAM002"),
                (BAD_BRANCH.replace("i.imp_id", "(i).imp_id"), "NAM002"),
                (BAD_BRANCH.replace("i.imp_id", "typo.imp_id"), "NAM002"),
                (BAD_BRANCH.replace("i.imp_id", "ods_ad_impression.imp_id"), "NAM002"),
                (good.replace("a.clk_id", "((a)).clk_id"), None),
                (BAD_BRANCH.replace("ods_ad_impression", "(ods_ad_impression)"), "NAM002"),
                ("SELECT i.imp_id AS click_id FROM (ods_ad_click c JOIN ods_ad_impression i "
                 "ON c.clk_id = i.imp_id)", "NAM002"),
                ("SELECT imp_id AS click_id FROM ods_ad_click c JOIN ods_ad_impression i "
                 "ON c.clk_id = i.imp_id", "NAM002"),
                (good + " UNION ALL " + BAD_BRANCH, "NAM002"),
                (good + " UNION ALL (" + BAD_BRANCH + ")", "NAM002"),
                ("(" + BAD_BRANCH + ") UNION ALL " + good, "NAM002"),
                (good + " UNION ALL ((" + good + " UNION ALL (" + BAD_BRANCH + ")))", "NAM002"),
                (good + " UNION ALL (" + renamed + ")", "DEV001"),
                (good + " UNION ALL (" + good + ") x", "DEV001"),
            ):
                with self.subTest(dialect=dialect, statement=statement):
                    result = preview(kb.ROOT, {"dwd_ad_click_di.sql": (prefix + statement).encode()},
                                     "model_development", False, "ads", DAY, dialect,
                                     DDL.encode(), personal=True, require_topic=TOPICS)
                    self.assertEqual(result["blocked"], bool(error), result["issues"])
                    if error:
                        self.assertIn(error, {i["code"] for i in result["issues"]})

    def test_manifest_name_and_location(self):
        for name in ("Naming.JSON", "other/naming.json"):
            with self.assertRaisesRegex(ValueError, "命名清单"):
                preview(kb.ROOT, {"schema.sql":DDL.encode(), name:b'{"metrics":["clk_count"]}'},
                        "model_design", False, "ads", DAY, "hive", personal=True)

    def test_full_candidate_table_coverage_and_alias_diagnostic(self):
        data = json.loads(candidate()["content"])
        for table in data["tables"]:
            self.assertFalse(self.check(DDL.replace(TABLE, table))["blocked"])
        bad = self.check(DDL.replace("click_id", "clk_id"))
        self.assertTrue(any("来源别名" in i["evidence"] for i in bad["issues"]))
        self.assertNotIn(MARK, json.dumps(bad))

    def test_conflicting_bound_packages_and_unrelated_topic(self):
        item = candidate(id="other", topic="other", source_kind="experience",
                         content=candidate()["content"].replace("曝光", "展示"))
        key = kb.fingerprint(item)
        self.book.record("register", key, item=item)
        self.book.record("submit", key)
        decide(self.book, "approve", key)
        self.assertFalse(self.check()["blocked"])
        with self.assertRaises(ValueError):
            self.check(require_topic=TOPICS + ["model-designer:other"])
        with self.assertRaisesRegex(ValueError, "版本不一致"):
            preview(kb.ROOT, {"dwd_ad_click_di.sql":ETL.encode()}, "model_development", False, "ads",
                    DAY, "hive", DDL.encode(), personal=True,
                    require_topic=[TOPICS[0], "model-developer:other"])

    def test_pending_disputed_and_expired(self):
        decide(self.book, "flag", self.key)
        with self.assertRaises(ValueError):
            self.check()
        decide(self.book, "resolve", self.key)
        self.assertFalse(self.check()["blocked"])
        with patch.object(kb, "datetime") as clock:
            clock.now.return_value.date.return_value = date.today()+timedelta(days=65)
            with self.assertRaises(ValueError):
                self.check()
        self.load.return_value = kb.Registry(ROLES)
        item = candidate(source_kind="experience")
        key = kb.fingerprint(item)
        self.load.return_value.record("register", key, item=item)
        self.load.return_value.record("submit", key)
        with self.assertRaises(ValueError):
            self.check()


class WorkflowFixture(LocalFixture):
    def setUp(self):
        super().setUp()
        self.flow = Workflow(self.root)
        self.book = kb.Registry({s["role"] for s in self.flow.specs.values()})
        self.key = active(self.book)
        self.name = "REQ-ROOTS"
        kb._persist(self.private, self.book)
        self.book = kb.load(self.root)
        self.flow.create(self.name, "fixture", self.root / "examples/order_payment/README.md",
                         DAY, domain="ads", personal=True, require_topic=TOPICS)
        self.folder = self.flow.folder(self.name)

    def action(self, action="status", **kwargs):
        return self.flow.execute(self.name, action, **kwargs)

    def draft(self, actor="fixture"):
        state = self.action("start", actor=actor)
        stage = state["current_stage"]
        spec = self.flow.specs[stage]
        out = self.folder / state["stages"][stage]["directory"]
        (out / Path(spec["template"]).name).write_bytes(b"fictional")
        for name in spec["companions"]:
            data = {"schema.sql":DDL, "init.sql":"SELECT 1", "issues.json":"[]",
                    "dictionary.json":json.dumps({"tables":{TABLE:{"partition":"dt", "columns":[
                        {"name":"click_id","type":"STRING"}, {"name":"dt","type":"STRING"}]}}}),
                    "checks.sql":"SELECT 1 AS num",
                    "assertions.json":json.dumps(dict(num=dict(expected=1, purpose="synthetic",
                        basis="demo", script="checks.sql", partition=DAY, engine="hive",
                        compare="eq", tolerance=0)))}.get(name, '{"fixture":1}')
            (out / name).write_bytes(data.encode())
        if stage == "model_development":
            (out / "dwd_ad_click_di.sql").write_bytes(ETL.encode())
        return out

    def approve(self):
        state = self.action("submit")
        stage = state["current_stage"]
        if state["status"] == "WAITING_RESULT":
            item = state["stages"][stage]
            result = item["result_binding"] | dict(source="fixture", executed_at="2026-01-15T12:00:00+08:00",
                                                   engine_version="synthetic", actual={"num":1})
            (self.folder / item["directory"] / "results.json").write_bytes(store.encode(result))
            state = self.action("submit")
        return self.action("approve", stage=stage, version=state["stages"][stage]["version"],
                           actor="fixture", note="synthetic only")


class WorkflowTests(WorkflowFixture):
    def setUp(self):
        super().setUp()
        # 仅内存场景模拟查询。并发测试单独使用真实文件登记簿。
        mock = patch.object(kb, "load", return_value=self.book)
        mock.start()
        self.addCleanup(mock.stop)

    def test_bad_union_cannot_reach_approval_and_corrected_file_can(self):
        for _ in range(2):
            self.draft()
            self.approve()
        file = self.draft() / "dwd_ad_click_di.sql"
        file.write_bytes((ETL + " UNION ALL (" + BAD_BRANCH + ")").encode())
        with self.assertRaisesRegex(WorkflowError, "NAM002"):
            self.action("submit")
        self.assertEqual(self.action("history")[-1]["action"], "checks_rejected")
        with self.assertRaisesRegex(WorkflowError, "待审批"):
            self.action("approve", stage="model_development", version=1, actor="x", note="test")
        file.write_bytes(ETL.encode())
        self.assertEqual(self.approve()["current_stage"], "quality_review")

    def test_design_development_and_redaction(self):
        self.draft()
        self.approve()
        out = self.draft()
        manifest = out / "naming.json"
        manifest.write_bytes(b'{"metrics":["clk_count"]}')
        with self.assertRaisesRegex(WorkflowError, "指标"):
            self.action("submit")
        manifest.write_bytes(b'{"metrics":["click_count"]}')
        self.approve()
        dev = self.draft()
        target = dev / "dwd_ad_click_di.sql"
        target.rename(dev / "bad.sql")
        with self.assertRaisesRegex(WorkflowError, "阻断"):
            self.action("submit")
        (dev / "bad.sql").rename(target)
        after = self.approve()
        self.assertEqual(after["current_stage"], "quality_review")
        for stage in ("model_design", "model_development"):
            self.assertEqual(after["stages"][stage]["checks"]["roots_sha256"], self.key)
        for path in self.folder.rglob("*"):
            if path.is_file():
                for marker in (MARK, "ods_ad_billing.debit_micros", "EX01", "ad_naming"):
                    self.assertNotIn(marker.encode(), path.read_bytes(), path.name)

    def test_dispute_and_version_invalidate_design(self):
        self.draft()
        self.approve()
        self.draft()
        self.approve()
        for change in ("dispute", "replace"):
            if change == "dispute":
                decide(self.book, "flag", self.key)
                decide(self.book, "resolve", self.key)
            else:
                active(self.book, version=2)
            state = self.action()
            self.assertEqual(state["current_stage"], "model_design")
            self.assertEqual(state["status"], "INVALIDATED")
            self.assertNotIn("approval", state["stages"]["model_design"])
            self.assertEqual(state["stages"]["requirement_analysis"]["status"], "APPROVED")
            self.draft()
            self.approve()


class ConcurrentTests(WorkflowFixture):
    """独立进程按真实登记入口争锁，只有交互确认使用虚构替身。"""

    def setUp(self):
        super().setUp()
        kb.guard.copy_public(kb.ROOT, self.root, "scripts")  # isolate 已复制 workflow

    def writer(self, expected):
        code = """
import sys
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0, str(Path.cwd()))
from scripts import personal_knowledge as kb
from workflow.state import WorkflowError
def review(action, item, key):
    return dict(decision=f"{action} {item['id']} {item['version']} {key}",
                actor="fixture", reference="test_only")
try:
    with patch.object(kb, "review", review):
        kb.update(Path.cwd(), "deprecate", sys.argv[1])
except WorkflowError as exc:
    if "加锁" not in str(exc):
        raise
    print("busy")
else:
    print("updated")
"""
        proc = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", "-c", code, self.key],
                              cwd=self.root, capture_output=True, timeout=45)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout.strip(), expected)

    def test_registry_locked_until_submit_approve_and_archive_commit(self):
        calls = []
        atomic = store.atomic
        drift = self.flow._drift

        def after_drift(folder, state, inputs, rules):
            result = drift(folder, state, inputs, rules)
            if state["status"] == "COMPLETED":
                self.writer(b"busy")
                calls.append("archive_drift")
            return result

        def competing_write(path, data):
            if path.parent == self.folder / "history":
                event = json.loads(data)
                stage, action = event["state"]["current_stage"], event["action"]
                if (action == "submit" and stage == "model_design" or
                        action == "approve" and stage == "model_development" or action == "archive"):
                    self.writer(b"busy")
                    calls.append(action)
            atomic(path, data)

        with patch.object(store, "atomic", competing_write), patch.object(self.flow, "_drift", after_drift):
            for i in range(5):
                self.draft("reviewer" if i == 3 else "fixture")
                self.approve()
            state = self.action("archive")
        self.assertEqual(state["status"], "ARCHIVED")
        self.assertEqual(state["archive"]["at"], state["updated_at"])
        self.assertEqual(calls, ["submit", "approve", "archive_drift", "archive"])
        self.assertEqual(kb.load(self.root).status[self.key], "active")
        self.writer(b"updated")
        self.assertEqual(kb.load(self.root).status[self.key], "deprecated")
        self.assertEqual(self.action(), state)  # 归档完成后发生的变更不追改历史

    def test_writer_first_invalidates_on_archive_after_interrupted_write(self):
        for i in range(5):
            self.draft("reviewer" if i == 3 else "fixture")
            state = self.approve()
        self.assertEqual(state["status"], "COMPLETED")
        with patch.object(store, "atomic", side_effect=OSError("fixture")), self.assertRaises(OSError):
            self.action("archive")
        self.assertEqual(self.action("history")[-1]["state"], state)
        self.writer(b"updated")
        with self.assertRaisesRegex(WorkflowError, "失效"):
            self.action("archive")
        after = self.action()
        self.assertEqual((after["status"], after["current_stage"]), ("INVALIDATED", "model_design"))
        self.assertNotIn("archive", after)
        self.assertNotIn("approval", after["stages"]["model_design"])

    def test_busy_registry_and_cross_day_leave_approval_pending(self):
        self.draft()
        self.approve()
        self.draft()
        before = self.action("submit")
        options = dict(stage="model_design", version=1, actor="fixture", note="synthetic")
        with store.locked(self.private, "registry-v2"), self.assertRaisesRegex(kb.KnowledgeError, "加锁"):
            self.action("approve", **options)
        self.cross_day("approve", before, **options)
        self.assertEqual(self.action(), before)
        self.writer(b"updated")
        with self.assertRaisesRegex(WorkflowError, "失效"):
            self.action("approve", **options)
        self.assertEqual(self.action()["status"], "INVALIDATED")

    def cross_day(self, action, before, **options):
        # 精确模拟最后有效日核对成功、进入事件提交时已是次日。
        last = date.fromisoformat(self.book.items[self.key]["expires"])
        midnight = (last + timedelta(days=1)).isoformat() + "T00:00:00.000001+00:00"
        with patch.object(kb, "utc_day", return_value=last), patch.object(store, "now", return_value=midnight):
            with self.assertRaisesRegex(WorkflowError, "UTC"):
                self.action(action, **options)
        self.assertEqual(self.action("history")[-1]["state"], before)
        self.assertEqual(json.loads((self.folder / "state.json").read_bytes()), before)

    def test_midnight_at_submit_and_archive_commit_and_cache_recovery(self):
        for i in range(5):
            self.draft("reviewer" if i == 3 else "fixture")
            if i == 1:
                self.cross_day("submit", self.action())
            before = self.approve()
        self.cross_day("archive", before)
        atomic = store.atomic

        def interrupt_cache(path, data):
            if path.name == "state.json":
                self.writer(b"busy")
                raise OSError("fixture")
            atomic(path, data)

        with patch.object(store, "atomic", interrupt_cache), self.assertRaises(OSError):
            self.action("archive")
        self.writer(b"updated")
        recovered = self.action()
        self.assertEqual(recovered["status"], "ARCHIVED")
        self.assertEqual(recovered["revision"], before["revision"] + 1)
        self.assertEqual(recovered["archive"]["at"], recovered["updated_at"])
        self.assertEqual(self.action(), recovered)
