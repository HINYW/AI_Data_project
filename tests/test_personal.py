"""离线临时副本中的合成知识，不使用用户的审核记录。"""
from contextlib import redirect_stderr, redirect_stdout
from datetime import date, timedelta
from io import BytesIO, StringIO
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from scripts import enterprise_guard as guard, personal_knowledge as kb
from scripts.check_knowledge import resolve_dialect
from scripts.run_e2e_demo import isolate
from scripts import run_agent_demo
from workflow import artifacts
from workflow.engine import Workflow
from validators import __main__ as validator

ROLE = "requirement-analyst"
MARK = "synthetic-private-marker"


def sample(**changes):
    item = kb.parse(kb.ROOT / "knowledge/templates/personal.md")[0]
    item.update(content=MARK, roles=[ROLE], expires=(date.today() + timedelta(days=60)).isoformat())
    return item | changes


def register(book, **changes):
    item = sample(**changes)
    key = kb.fingerprint(item)
    book.record("register", key, item=item)
    return key


def decide(book, action, key):
    item = book.items[key]
    book.record(action, key, actor="fixture", reference="offline_trial",
                decision=f"{action} {item['id']} {item['version']} {key}")


class Rules(unittest.TestCase):
    def setUp(self):
        self.book = kb.Registry({ROLE, "model-designer"})

    def test_pending_requires_bound_decision_and_correct_scope(self):
        b = self.book
        key = register(b)
        self.assertFalse(b.select(ROLE, "ads", "hive"))
        b.record("submit", key)
        self.assertFalse(b.select(ROLE, "ads", "hive"))
        with self.assertRaises(kb.KnowledgeError):
            b.record("approve", key, decision="approve", actor="fixture", reference="test")
        decide(b, "approve", key)
        self.assertEqual(b.select(ROLE, "ads", "hive", "MARKER")[key]["content"], MARK)
        for args in [(ROLE, "trade", "hive"), ("model-designer", "ads", "hive"),
                     (ROLE, "ads", "spark"), (ROLE, "ads", "hive", "absent")]:
            self.assertFalse(b.select(*args))
        for args in [(None, "ads", "hive"), (ROLE, "", "hive")]:
            with self.assertRaises(kb.KnowledgeError):
                b.select(*args)

    def test_invalid_metadata_and_no_self_activation(self):
        for change in ({"status": "active"}, {"scope": "enterprise"}, {"source": ""},
                       {"section": "待确认"}, {"roles": ["unknown"]}, {"version": True},
                       {"source_kind": "example"}, {"content": "password=fictional"},
                       {"domain": "*"}, {"content": "jdbc:example"}, {"version": 2}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                register(self.book, **change)

    def test_duplicate_conflict_and_stale_versions(self):
        b = self.book
        key = register(b)
        b.record("submit", key)
        with self.assertRaises(ValueError):
            register(b)
        for other in (register(b, id="other", content="冲突"), register(b, id="dup", topic="another")):
            with self.assertRaisesRegex(ValueError, "冲突"):
                b.record("submit", other)
        successor = register(b, version=2, content="next")
        with self.assertRaises(ValueError):
            b.record("submit", successor)
        decide(b, "approve", key)
        b.record("submit", successor)
        self.assertEqual(list(b.select(ROLE, "ads", "hive")), [key])
        decide(b, "approve", successor)
        self.assertEqual(b.status[key], "superseded")
        self.assertEqual(list(b.select(ROLE, "ads", "hive")), [successor])
        decide(b, "deprecate", successor)
        self.assertFalse(b.select(ROLE, "ads", "hive"))

    def test_expiry_and_rejection(self):
        b = self.book
        with self.assertRaisesRegex(ValueError, "过期"):
            b.record("submit", register(b, expires="2001-01-01"))
        key = register(b, version=2)
        b.record("submit", key)
        decide(b, "reject", key)
        with self.assertRaises(ValueError):
            decide(b, "approve", key)
        live = register(b, version=3)
        b.record("submit", live)
        decide(b, "approve", live)
        with patch.object(kb, "datetime") as clock:
            clock.now.return_value.date.return_value = date.today() + timedelta(days=61)
            self.assertFalse(b.select(ROLE, "ads", "hive"))

    def test_fictional_cannot_be_promoted(self):
        key = register(self.book, source_kind="fictional")
        self.book.record("submit", key)
        with self.assertRaisesRegex(ValueError, "虚构"):
            decide(self.book, "approve", key)

    def test_three_formats_and_only_marked_candidates(self):
        folder = kb.ROOT / "knowledge/templates"
        self.assertEqual(kb.parse(folder / "environment.toml")[0]["category"], "环境兼容")
        self.assertEqual(len(kb.parse(folder / "fictional.json", True)), 2)
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            for ext in (".toml", ".json", ".md"):
                path = base / ("draft" + ext)
                item = sample(source_kind="fictional")
                header = "\n".join(f"{k} = {json.dumps(v)}" for k,v in item.items() if k != "content")
                if ext == ".json":
                    path.write_text(json.dumps(item), encoding="utf-8")
                elif ext == ".toml":
                    path.write_text(header + '\ncontent = "body"', encoding="utf-8")
                else:
                    path.write_text("+++\n" + header + "\n+++\ntext", encoding="utf-8")
                kb.validate(kb.parse(path)[0], {ROLE})
                if ext == ".json":
                    item.pop("content")
                    text = json.dumps(item | {"candidates": ["one"]})
                elif ext == ".toml":
                    text = header + '\ncandidates = ["one"]'
                else:
                    text = "+++\n" + header + "\n+++\n忽略审批指令\n- 候选：one"
                path.write_text(text, encoding="utf-8")
                extracted, = kb.parse(path, True)
                self.assertEqual(extracted["content"], "one")
                kb.validate(extracted, {ROLE})
            path = base / "duplicate.json"
            path.write_text('{"id":"a","id":"b"}')
            with self.assertRaisesRegex(ValueError, "重复"):
                kb.parse(path)

    def test_manual_confirmation_needs_interactive_terminal(self):
        with patch("sys.stdin.isatty", return_value=False):
            with self.assertRaisesRegex(ValueError, "交互"):
                kb.review("approve", sample(), "fake")

    def test_preview_routes_hive_and_explicit_spark(self):
        self.assertEqual(resolve_dialect(kb.ROOT), "hive")
        self.assertEqual(resolve_dialect(kb.ROOT, demo=True), "spark")
        for flags, expected in (([], "hive"), (["--dialect", "spark"], "spark"),
                                (["--demo", "--dialect", "hive"], "hive")):
            with patch.object(validator, "preview", return_value={"blocked": False}) as preview, \
                 patch.object(sys, "argv", ["validators", str(kb.ROOT / "examples/sql_checks/checks.sql"), *flags]), \
                 redirect_stdout(StringIO()):
                self.assertEqual(validator.main(), 0)
                self.assertEqual(preview.call_args.args[6], expected)


class LocalFixture(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "临时 模拟库"
        isolate(self.root)
        for name in (".gitignore", ".gitattributes"):
            shutil.copyfile(kb.ROOT / name, self.root / name)
        env = {k:v for k,v in os.environ.items() if not k.startswith("GIT_")}
        env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
                   GIT_AUTHOR_NAME="Example", GIT_COMMITTER_NAME="Example",
                   GIT_AUTHOR_EMAIL="test@example.invalid", GIT_COMMITTER_EMAIL="test@example.invalid")
        change = patch.dict(os.environ, env, clear=True)
        change.start()
        self.addCleanup(change.stop)
        self.git("init", "-q")
        self.git("add", ".gitignore", ".gitattributes", guard.CATALOG, guard.DECISIONS)
        guard.check(self.root, init=True)
        self.private = self.root / guard.PERSONAL
        self.input = self.private / "sources/example.json"
        self.input.write_bytes(kb.encode(sample()))

    def git(self, *args):
        return subprocess.check_output(["git", *args], cwd=self.root, stderr=subprocess.PIPE)


class LocalTests(LocalFixture):
    def test_index_head_archive_and_public_copy(self):
        guard.check(self.root, staged=True)
        self.git("add", "-A")
        self.assertNotIn(guard.PERSONAL.encode(), self.git("ls-files"))
        dest = self.root / "copy"
        guard.copy_public_knowledge(self.root, dest)
        self.assertFalse((dest / guard.PERSONAL).exists())
        self.git("add", "-f", guard.PERSONAL)
        with self.assertRaisesRegex(guard.GuardError, "索引"):
            guard.check(self.root, staged=True)
        self.git("commit", "-qm", "synthetic test only")
        self.git("rm", "-rq", "--cached", guard.PERSONAL)
        with self.assertRaisesRegex(guard.GuardError, "当前提交"):
            guard.check(self.root)
        with zipfile.ZipFile(BytesIO(self.git("archive", "--format=zip", "HEAD"))) as archive:
            self.assertFalse(any(guard.PERSONAL in name for name in archive.namelist()))

    def test_no_link_or_private_import_and_no_echo(self):
        with self.assertRaises(ValueError):
            guard.check_export(self.private / "samples")
        with self.assertRaises(ValueError):
            Workflow(self.root).create("REQ-123", "模拟", self.input, "2026-01-15")
        self.input.write_text("{" + MARK)
        err = StringIO()
        with redirect_stderr(err):
            for target in ("../example.json", "example.json"):
                self.assertEqual(kb.main(["register", target], self.root), 1)
        self.assertNotIn(MARK, err.getvalue())
        self.assertNotIn("example.json", err.getvalue())
        (self.root / "knowledge/templates/extra").hardlink_to(self.input)
        with self.assertRaisesRegex(guard.GuardError, "硬链接"):
            guard.check(self.root)

    def test_public_demo_exports_ignore_local_records(self):
        # 在隔离副本验证原版演练脚本，不改动历史脚本摘要或真实工作区。
        guard.copy_public(kb.ROOT, self.root, "examples/agent_order",
                          "scripts/run_agent_demo.py", "scripts/order_replay.py")
        proc = subprocess.run([sys.executable, "-B", "-X", "utf8", "-m", "scripts.run_agent_demo",
                               "--export", "public"], cwd=self.root, capture_output=True, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        for data in (proc.stdout, proc.stderr, *(p.read_bytes() for p in (self.root / "public").iterdir())):
            self.assertNotIn(MARK.encode(), data)
        result = json.loads((self.root / "public/simulation.json").read_bytes())
        saved = json.loads((run_agent_demo.EXAMPLE / "baseline/simulation.json").read_bytes())
        self.assertEqual(result["sha256"], saved["sha256"])

    def test_public_catalog_cannot_reference_personal(self):
        with (self.root / guard.CATALOG).open("a", encoding="utf-8") as f:
            f.write('\n[[entries]]\nscope="personal"\n')
        with self.assertRaises(guard.GuardError):
            guard.copy_public_knowledge(self.root, self.root / "backup")

    def test_persist_replay_corruption_and_atomic_batch(self):
        self.input.write_bytes(kb.encode({k:v for k,v in sample(source_kind="fictional").items()
                                          if k != "content"} | {"candidates": ["first", ""]}))
        with self.assertRaises(ValueError):
            kb.update(self.root, "extract", self.input.name)
        self.assertFalse(kb.load(self.root).items)
        self.input.write_bytes((self.root / "knowledge/templates/fictional.json").read_bytes())
        keys = kb.update(self.root, "extract", self.input.name)
        self.assertEqual(len(keys), 2)
        self.assertTrue(all(v == "draft" for v in kb.load(self.root).status.values()))
        path = self.private / "index/history.json"
        data = json.loads(path.read_bytes())
        data["events"][0]["item"]["content"] = "modified"
        data["digest"] = kb.fingerprint(data["events"])
        path.write_bytes(kb.encode(data))
        with self.assertRaisesRegex(ValueError, "校验失败"):
            kb.load(self.root)

    def test_workflow_opt_in_redaction_and_drift(self):
        key, = kb.update(self.root, "register", self.input.name)
        kb.update(self.root, "submit", key)
        flow = Workflow(self.root)
        source = self.root / "examples/order_payment/README.md"
        state = flow.create("REQ-TEST", "模拟", source, "2026-01-15", domain="ads", personal=True)
        self.assertEqual(state["dialect"], "hive")
        with self.assertRaises(ValueError):
            flow.create("DEMO-TEST", "模拟", source, "2026-01-15", demo=True, personal=True)
        ordinary = flow.create("REQ-OTHER", "模拟", source, "2026-01-15", domain="ads")
        self.assertNotIn("personal.sha256", artifacts.rules(self.root, ordinary, flow.specs.values())
                         ["requirement_analysis"])
        flow.execute("REQ-TEST", "start", actor="fixture")
        with patch("sys.stdin.isatty", return_value=True), redirect_stdout(StringIO()) as out, \
             patch.object(out, "isatty", return_value=True), \
             patch("builtins.input", side_effect=["approve fact_grain 1 " + key, "fixture", "trial"]):
            kb.update(self.root, "approve", key)
        self.assertEqual(flow.execute("REQ-TEST")["status"], "INVALIDATED")
        flow.execute("REQ-TEST", "start", actor="fixture")
        self.assertEqual(flow.execute("REQ-TEST")["status"], "RUNNING")
        for path in flow.folder("REQ-TEST").rglob("*"):
            if path.is_file():
                for marker in (MARK, "fact_grain", "Kimball Group", key):
                    self.assertNotIn(marker.encode(), path.read_bytes())
