"""第二阶段复审反例。仅使用无远端的临时 Git 副本和虚构审核事件。"""
from contextlib import redirect_stdout
from datetime import datetime, timezone, timedelta
from io import StringIO
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts import check_environment, check_framework, check_knowledge, run_e2e_demo
from scripts import enterprise_guard as guard, personal_knowledge as kb
from validators.artifact_checker import preview
from workflow.engine import Workflow, WorkflowError

if __package__:
    from .test_personal import LocalFixture, MARK, ROLE, sample, register, decide
else:
    from test_personal import LocalFixture, MARK, ROLE, sample, register, decide

REQ = "REQ-REVIEW"
TOPIC = ROLE + ":fact_grain"


class PublicReview(unittest.TestCase):
    def test_clean_copy_has_complete_retest_inputs(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            guard.copy_public(kb.ROOT, root)
            self.assertFalse(check_environment.project_errors(root))
            self.assertTrue((root / ".codex/hooks.json").is_file())
            self.assertEqual({p.name for p in (root / "tests").glob("test_*.py")},
                             {p.name for p in (kb.ROOT / "tests").glob("test_*.py")})
            self.assertFalse((root / guard.PERSONAL).exists())
            (root / "tests/test_framework.py").unlink()
            self.assertTrue(check_environment.project_errors(root))

    def test_isolate_excludes_all_extras(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t) / "source"
            dest = Path(t) / "output"
            guard.copy_public(kb.ROOT, root)
            for group in ("templates", "config", "docs", ".codex/agents", ".agents/skills",
                          "examples/order_payment", "validators", "knowledge"):
                for name in ("ignored.local.json", "notes.md", "sample.bak"):
                    (root / group / name).write_text(MARK)
            with patch.object(run_e2e_demo, "ROOT", root):
                run_e2e_demo.isolate(dest)
            for f in dest.rglob("*"):
                if f.is_file():
                    self.assertIn(f.relative_to(dest).as_posix(), check_environment.FILES)
                    self.assertNotIn(MARK.encode(), f.read_bytes())

    def test_export_whitelists_only_simulation_deliveries(self):
        original = run_e2e_demo.export_run

        def inject(demo, destination):
            for directory in (demo.folder, demo.folder / "history/blobs",
                              demo.folder / demo.state["stages"]["model_design"]["directory"]):
                (directory / "unlisted.local.json").write_text(MARK)
            original(demo, destination)

        with tempfile.TemporaryDirectory() as tmp, patch.object(run_e2e_demo, "export_run", inject):
            target = Path(tmp) / "export"
            result = run_e2e_demo.run("hive", target)
            self.assertEqual(result["status"], "ARCHIVED")
            self.assertFalse(list(target.rglob("unlisted.local.json")))
            self.assertTrue(all(MARK.encode() not in f.read_bytes()
                                for f in target.rglob("*") if f.is_file()))

    def test_punctuation_and_blank_sources(self):
        for text in ("?", " ？？ ", "ＴＯＤＯ", "n.a.", "----", "未知。", "\u200b"):
            for key in ("source", "section"):
                with self.subTest(field=key, value=text), self.assertRaises(kb.KnowledgeError):
                    kb.validate(sample(**{key: text}), {ROLE})

    def test_expired_history_does_not_reserve_topic(self):
        b = kb.Registry({ROLE})
        day = datetime.now(timezone.utc).date()
        first = register(b, expires=day.isoformat())
        b.record("submit", first)
        decide(b, "approve", first)
        with patch.object(kb, "now", return_value=(datetime.now(timezone.utc) + timedelta(days=1)).isoformat()), \
                patch.object(kb, "datetime", wraps=datetime) as clock:
            clock.now.return_value = datetime.now(timezone.utc) + timedelta(days=1)
            successor = register(b, id="replacement", content="revised")
            b.record("submit", successor)
            decide(b, "approve", successor)
            self.assertEqual(list(b.select(ROLE, "ads", "hive")), [successor])


class Review(LocalFixture):
    def setUp(self):
        super().setUp()
        self.flow = Workflow(self.root)
        self.source = self.root / "examples/order_payment/README.md"

    def create(self, **options):
        return self.flow.create(REQ, "fixture", self.source, "2026-01-15",
                                **({"personal": True, "domain": "ads"} | options))

    def action(self, name="status", **args):
        return self.flow.execute(REQ, name, **args)

    def draft(self):
        state = self.action("start", actor="fixture")
        folder = self.flow.folder(REQ) / state["stages"]["requirement_analysis"]["directory"]
        (folder / "requirements.md").write_text("synthetic review")
        for name in self.flow.specs["requirement_analysis"]["companions"]:
            (folder / name).write_text('{"test":1}' if name.endswith(".json") else "synthetic")
        return state

    def authorize_fixture(self, action, key):
        item = kb.load(self.root).items[key]
        choice = f"{action} {item['id']} {item['version']} {key}"
        with redirect_stdout(StringIO()) as out, patch.object(out, "isatty", return_value=True), \
                patch("sys.stdin.isatty", return_value=True), \
                patch("builtins.input", side_effect=[choice, "fixture", "test_only"]):
            kb.update(self.root, action, key)

    def active(self, **changes):
        self.input.write_bytes(kb.encode(sample(**changes)))
        key, = kb.update(self.root, "register", self.input.name)
        kb.update(self.root, "submit", key)
        self.authorize_fixture("approve", key)
        return key

    def test_enterprise_error_rejected_everywhere(self):
        self.create(personal=False)
        private = self.root / guard.PRIVATE
        for file in ["basis.md", "rule.md"]:
            (private / file).write_text(MARK)
        with (self.root / guard.CATALOG).open("a", encoding="utf-8") as f:
            f.write("""
[[entries]]
id="org"
scope="enterprise"
category="指标口径"
status="active"
version="1"
domain="ads"
dialect="hive"
approval_ref="synthetic"
source="knowledge/enterprise/basis.md"
path="enterprise/rule.md"
roles=["requirement-analyst"]
""")
        for attempt in (lambda: guard.check(self.root),
                        lambda: check_knowledge.read_catalog(self.root),
                        lambda: self.action("start", actor="test"),
                        lambda: self.flow.create("REQ-OTHER", "t", self.source, "2026-01-15"),
                        lambda: preview(self.root, {"q.sql": b"SELECT 1"}, "data_validation",
                                        False, "ads", None, "hive")):
            with self.assertRaisesRegex(ValueError, "公共知识目录"):
                attempt()
        self.assertFalse(self.flow.folder("REQ-OTHER").exists())
        self.assertEqual(len(self.action("history")), 1)
        self.assertFalse(any(MARK.encode() in p.read_bytes()
                             for p in self.flow.folder(REQ).rglob("*") if p.is_file()))

    def test_unknown_metadata_denied_in_index_and_copy(self):
        path = self.root / guard.CATALOG
        raw = path.read_bytes()
        path.write_bytes(raw.replace(b"[[entries]]", b'[[entries]]\nreview_note="hidden"', 1))
        self.git("add", guard.CATALOG)
        with self.assertRaises(guard.GuardError):
            guard.copy_public_knowledge(self.root, self.root / "out")
        self.assertFalse((self.root / "out").exists())
        path.write_bytes(raw)
        with self.assertRaises(guard.GuardError):
            guard.check(self.root, staged=True)

    def test_invalid_domain_or_role_precedes_create_and_lock(self):
        for opts in (dict(domain="Ads CN"), dict(domain="A"), dict(domain="*"),
                     dict(domain=" "), dict(require_topic=["analyst:abc"])):
            with self.assertRaises(ValueError):
                self.create(**opts)
            self.assertFalse(self.flow.base.exists())
        self.assertEqual(self.create(require_topic=[TOPIC])["status"], "CREATED")

    def test_wrong_hive_version_rejected_at_entry(self):
        path = self.root / "config/dialects/hive.toml"
        path.write_bytes(path.read_bytes().replace(b"3.1.2", b"9.9.9"))
        for command in (lambda: self.create(personal=False), lambda: check_framework.check(self.root),
                        lambda: check_knowledge.resolve_dialect(self.root),
                        lambda: preview(self.root, {}, "data_validation", False, "", None, "hive")):
            with self.assertRaisesRegex(ValueError, "3.1.2"):
                command()
        self.assertFalse(self.flow.folder(REQ).exists())

    def test_history_loss_and_rollback_cannot_be_empty_library(self):
        key, = kb.update(self.root, "register", self.input.name)
        path = self.private / "index/history.json"
        old = path.read_bytes()
        kb.update(self.root, "submit", key)
        backup = path.read_bytes()
        path.unlink()
        guard.check(self.root, init=True)
        for option in (lambda: kb.load(self.root), lambda: kb.update(self.root, "register", self.input.name)):
            with self.assertRaises(ValueError):
                option()
        self.assertFalse(path.exists())
        path.write_bytes(old)
        with self.assertRaises(kb.KnowledgeError):
            kb.load(self.root)
        path.write_bytes(backup)
        self.assertEqual(kb.load(self.root).status[key], "pending")

    def test_legacy_history_preserved_and_role_replay(self):
        book = kb.Registry({ROLE})
        key = register(book)
        event = book.events[0]
        event.pop("roles_at_registration")
        event.pop("format")
        path = self.private / "index/history.json"
        path.write_bytes(kb.encode(dict(events=[event], digest=kb.fingerprint([event]))))
        (self.private / ".registry.lock").touch()
        kb.update(self.root, "submit", key)
        self.assertEqual(kb.load(self.root).events[0], event)
        cfg = self.root / "config/workflow.toml"
        cfg.write_bytes(cfg.read_bytes().replace(ROLE.encode(), b"other-role"))
        old = kb.load(self.root)
        self.assertEqual(old.status[key], "pending")
        with self.assertRaises(ValueError):
            decide(old, "approve", key)
        path.unlink()
        with self.assertRaises(ValueError):
            kb.load(self.root)

    def test_expiry_stops_resubmission_until_replacement(self):
        self.active(expires=datetime.now(timezone.utc).date().isoformat())
        self.create()
        self.draft()
        self.assertEqual(self.action("submit")["status"], "PENDING_APPROVAL")

        class Tomorrow(datetime):
            @classmethod
            def now(cls, tz=None):
                return datetime.now(tz) + timedelta(days=1)

        # 词根选择、登记事件与工作流提交使用同一个模拟日。
        def tomorrow():
            return Tomorrow.now(timezone.utc).isoformat()

        with patch.object(kb, "datetime", Tomorrow), patch.object(
                kb, "now", side_effect=tomorrow), patch("workflow.state.now", side_effect=tomorrow):
            self.assertEqual(self.action()["status"], "INVALIDATED")
            self.draft()
            with self.assertRaisesRegex(WorkflowError, "必要知识"):
                self.action("submit")
            self.active(version=2, content="new edition")
            self.assertEqual(self.action()["status"], "INVALIDATED")
            self.draft()
            self.assertEqual(self.action("submit")["status"], "PENDING_APPROVAL")

    def test_cross_role_conflict_suspended_until_dismissed(self):
        key = self.active()
        self.create()
        self.draft()
        self.input.write_bytes(kb.encode(sample(id="other", roles=["model-designer"], content="different")))
        other, = kb.update(self.root, "register", self.input.name)
        self.assertEqual(self.action()["status"], "RUNNING")
        with self.assertRaisesRegex(ValueError, "冲突"):
            kb.update(self.root, "submit", other)
        book = kb.load(self.root)
        self.assertEqual(book.status[other], "conflict")
        self.assertFalse(book.select(ROLE, "ads", "hive"))
        self.assertEqual(self.action()["status"], "INVALIDATED")
        self.draft()
        with self.assertRaisesRegex(ValueError, "必要知识"):
            self.action("submit")
        self.authorize_fixture("dismiss", other)
        self.assertEqual(list(kb.load(self.root).select(ROLE, "ads", "hive")), [key])
        self.assertEqual(self.action()["status"], "INVALIDATED")
        self.draft()
        self.assertEqual(self.action("submit")["status"], "PENDING_APPROVAL")

    def test_pending_missing_scope_and_unrelated_topics(self):
        self.create(require_topic=[TOPIC])
        self.draft()
        with self.assertRaisesRegex(ValueError, "必要知识"):
            self.action("submit")
        self.active(domain="billing")
        self.assertEqual(self.action()["status"], "RUNNING")
        with self.assertRaisesRegex(ValueError, "必要知识"):
            self.action("submit")
        self.active(id="right_domain")
        self.assertEqual(self.action()["status"], "INVALIDATED")
        self.draft()
        self.active(id="extra", topic="unrelated", content="another case")
        self.assertEqual(self.action()["status"], "RUNNING")
        self.assertEqual(self.action("submit")["status"], "PENDING_APPROVAL")

    def test_dispute_and_dependency_removal_require_user(self):
        key = self.active()
        self.create()
        self.draft()
        self.authorize_fixture("flag", key)
        self.assertEqual(self.action()["status"], "INVALIDATED")
        self.authorize_fixture("resolve", key)
        self.draft()
        self.authorize_fixture("deprecate", key)
        state = self.action()
        self.assertEqual(state["status"], "INVALIDATED")
        opts = dict(no_dependencies=True, actor="fixture", reference="trial", revision=state["revision"])
        with patch("sys.stdin.isatty", return_value=False), self.assertRaises(ValueError):
            self.action("rebind", **opts)
        self.assertEqual(self.action(), state)
        with redirect_stdout(StringIO()) as out, patch.object(out, "isatty", return_value=True), \
                patch("sys.stdin.isatty", return_value=True), \
                patch("builtins.input", side_effect=lambda _: out.getvalue().splitlines()[-1].split(" ", 1)[1]):
            updated = self.action("rebind", **opts)
        self.assertEqual(updated["required_topics"], {})
        self.draft()
        self.assertEqual(self.action("submit")["status"], "PENDING_APPROVAL")
        for value in ("fact_grain", MARK, key):
            self.assertNotIn(value, json.dumps(self.action("history")))

    def test_checkpoint_interruption_recovers_only_verified_append(self):
        key, = kb.update(self.root, "register", self.input.name)
        original = kb.atomic

        def interrupted(path, data):
            if path.name == ".history-required":
                raise OSError("temporary failure")
            original(path, data)

        with patch.object(kb, "atomic", interrupted), self.assertRaises(OSError):
            kb.update(self.root, "submit", key)
        self.assertEqual(kb.load(self.root).status[key], "pending")
        with self.assertRaisesRegex(ValueError, "状态"):
            kb.update(self.root, "submit", key)
        self.authorize_fixture("reject", key)
        self.assertEqual(kb.load(self.root).status[key], "rejected")

    def test_earliest_affected_stage_preserves_prior_analysis(self):
        self.active(roles=["model-designer"])
        self.create(require_topic=["model-designer:fact_grain"])
        self.draft()
        self.action("submit")
        self.action("approve", stage="requirement_analysis", version=1, actor="fixture", note="test only")
        started = self.action("start", actor="designer")
        self.active(version=2, roles=["model-designer"], content="new design")
        after = self.action()
        self.assertEqual(after["current_stage"], "model_design")
        self.assertEqual(after["status"], "INVALIDATED")
        self.assertEqual(started["stages"]["requirement_analysis"], after["stages"]["requirement_analysis"])

    def test_dispute_between_polls_invalidates_approved_upstream(self):
        key = self.active()
        self.create(require_topic=[TOPIC])
        self.draft()
        self.action("submit")
        self.action("approve", stage="requirement_analysis", version=1, actor="fixture", note="synthetic")
        self.action("start", actor="design")
        self.action("pause")
        self.authorize_fixture("flag", key)
        self.assertFalse(kb.load(self.root).select(ROLE, "ads", "hive"))
        self.authorize_fixture("resolve", key)
        self.flow = Workflow(self.root)
        with self.assertRaisesRegex(WorkflowError, "失效"):
            self.action("resume")
        state = self.action()
        self.assertEqual(state["current_stage"], "requirement_analysis")
        for stage in ("requirement_analysis", "model_design"):
            self.assertEqual(state["stages"][stage]["status"], "INVALIDATED")
            self.assertNotIn("approval", state["stages"][stage])
        self.assertTrue(any(e["action"] == "approve" for e in self.action("history")))
        self.draft()
        self.assertEqual(self.action("submit")["status"], "PENDING_APPROVAL")

    def test_dispute_with_and_without_poll_and_unrelated_event(self):
        key = self.active()
        self.create(require_topic=[TOPIC])
        other = self.active(id="other", topic="separate", content="separate")
        for poll in (True, False):
            self.draft()
            submitted = self.action("submit")
            for action in ("flag", "resolve"):
                self.authorize_fixture(action, other)
            self.assertEqual(self.action(), submitted)
            self.authorize_fixture("flag", key)
            if poll:
                self.assertEqual(self.action()["status"], "INVALIDATED")
            self.authorize_fixture("resolve", key)
            self.assertEqual(self.action()["status"], "INVALIDATED")
        self.assertNotIn(key, json.dumps(self.action("history")))

    def test_resolved_conflict_does_not_restore_pending_version(self):
        self.active()
        self.create(require_topic=[TOPIC])
        for paused in (False, True):
            self.draft()
            state = self.action("submit")
            if paused:
                self.action("pause")
            self.input.write_bytes(kb.encode(sample(id="new" + str(int(paused)),
                                                    roles=["model-designer"], content="fictional change")))
            k, = kb.update(self.root, "register", self.input.name)
            with self.assertRaisesRegex(ValueError, "冲突"):
                kb.update(self.root, "submit", k)
            self.authorize_fixture("dismiss", k)
            with self.assertRaisesRegex(WorkflowError, "失效"):
                if paused:
                    self.action("resume")
                else:
                    self.action("approve", stage="requirement_analysis", actor="fixture", note="test",
                                version=state["stages"]["requirement_analysis"]["version"])
            self.assertEqual(self.action()["status"], "INVALIDATED")

    def test_partial_write_recovery_advances_checkpoint_before_use(self):
        key = self.active()
        self.create(require_topic=[TOPIC])
        self.draft()
        history = self.private / "index/history.json"
        old = history.read_bytes()
        anchor = self.private / ".history-required"
        original = kb.atomic

        def cut(path, data):
            if path == anchor:
                raise OSError("before checkpoint")
            original(path, data)

        with patch.object(kb, "atomic", cut):
            with self.assertRaises(OSError):
                self.authorize_fixture("deprecate", key)
            with self.assertRaises(kb.KnowledgeError):
                kb.load(self.root)
        self.assertEqual(json.loads(anchor.read_bytes())["count"], 3)
        for _ in range(2):
            self.assertEqual(kb.load(self.root).status[key], "deprecated")
            self.assertEqual(json.loads(anchor.read_bytes())["count"], 4)
        self.assertFalse((self.private / ".history-pending").exists())
        history.write_bytes(old)
        with self.assertRaises(kb.KnowledgeError):
            kb.load(self.root)
        with self.assertRaises(kb.KnowledgeError):
            self.action("submit")
        self.assertEqual(self.action("history")[-1]["action"], "start")

    def test_first_write_and_pre_history_interruption(self):
        original = kb.atomic
        for action, filename, expected in (("register", ".history-required", "draft"),
                                            ("submit", "history.json", "pending"),
                                            ("reject", ".history-required", "rejected")):
            def cut(path, data):
                if path.name == filename and action != "reject":
                    raise OSError("before")
                original(path, data)
                if path.name == filename:
                    raise OSError("after")

            with patch.object(kb, "atomic", cut), self.assertRaises(OSError):
                if action == "register":
                    kb.update(self.root, action, self.input.name)
                elif action == "submit":
                    kb.update(self.root, action, key)
                else:
                    self.authorize_fixture(action, key)
            book = kb.load(self.root)
            key, = book.items
            self.assertEqual(book.status[key], expected)
            self.assertEqual(kb.load(self.root).events, book.events)
            self.assertEqual(json.loads((self.private / ".history-required").read_bytes())["count"],
                             len(book.events))
        self.assertEqual(len(book.events), 3)

    def test_pending_corruption_cannot_advance_checkpoint(self):
        key = self.active()
        original = kb.atomic
        anchor = self.private / ".history-required"
        before = anchor.read_bytes()

        def cut(path, data):
            if path.name == "history.json":
                raise OSError("before history")
            original(path, data)

        with patch.object(kb, "atomic", cut), self.assertRaises(OSError):
            self.authorize_fixture("deprecate", key)
        path = self.private / ".history-pending"
        intent = json.loads(path.read_bytes())
        intent["append"][0]["actor"] = "modified"
        path.write_bytes(kb.encode(intent))
        with self.assertRaises(kb.KnowledgeError):
            kb.load(self.root)
        self.assertEqual(before, anchor.read_bytes())

    def test_recovery_rejects_non_integer_receipt_before_publication(self):
        key = self.active()
        original = kb.atomic
        path = self.private / "index/history.json"
        anchor = self.private / ".history-required"
        record = self.private / ".history-pending"
        old = (path.read_bytes(), anchor.read_bytes())

        def cut(dest, data):
            if dest == path:
                raise OSError("before history")
            original(dest, data)

        with patch.object(kb, "atomic", cut), self.assertRaises(OSError):
            self.authorize_fixture("deprecate", key)
        valid = record.read_bytes()
        for group, value in (("prior", 3.0), ("target", 4.0), ("format", True), ("format", 1.0)):
            intent = json.loads(valid)
            if group == "format":
                intent[group] = value
            else:
                intent[group]["count"] = value
            record.write_bytes(kb.encode(intent))
            with self.subTest(group=group, value=value), self.assertRaises(kb.KnowledgeError):
                kb.load(self.root)
            self.assertTrue(record.exists())
            self.assertEqual(old, (path.read_bytes(), anchor.read_bytes()))
        record.write_bytes(valid)
        self.assertEqual(kb.load(self.root).status[key], "deprecated")
        self.assertEqual(kb.load(self.root).status[key], "deprecated")

    def test_modern_registration_requires_role_snapshot(self):
        book = kb.Registry({ROLE})
        register(book)
        for value in (None, [], [ROLE, ROLE], ["model-designer"], "bad"):
            event = dict(book.events[0], roles_at_registration=value)
            if value is None:
                event.pop("roles_at_registration")
            with self.subTest(value=value), self.assertRaises(kb.KnowledgeError):
                kb.Registry({ROLE}).apply(event, replay=True)

    def test_expiry_filters_only_new_implicit_dependencies(self):
        today = datetime.now(timezone.utc)
        self.active(expires=today.date().isoformat())
        self.create()
        self.draft()
        self.active(id="fresh", topic="valid", content="different")

        class Tomorrow(datetime):
            @classmethod
            def now(cls, tz=None):
                return datetime.now(tz) + timedelta(days=1)

        # 同一天新建需求的提交时间也须跟随模拟时钟。
        with patch.object(kb, "datetime", Tomorrow), patch(
                "workflow.state.now", side_effect=lambda: Tomorrow.now(timezone.utc).isoformat()):
            self.assertEqual(self.action()["status"], "INVALIDATED")
            self.draft()
            with self.assertRaisesRegex(WorkflowError, "必要知识"):
                self.action("submit")
            new = self.flow.create("REQ-FRESH", "test", self.source, "2026-01-15",
                                   personal=True, domain="ads")
            self.assertEqual(new["required_topics"], {ROLE: [kb.topic_key("ads", "hive", ROLE, "valid")]})
            self.assertFalse(kb.binding(kb.load(self.root), new, ROLE)[1])
            with patch(__name__ + ".REQ", "REQ-FRESH"):
                self.draft()
                self.assertEqual(self.action("submit")["status"], "PENDING_APPROVAL")

    def test_expired_conflict_needs_explicit_resolution(self):
        key = self.active()
        self.input.write_bytes(kb.encode(sample(id="other", content="dispute",
                                                expires=datetime.now(timezone.utc).date().isoformat())))
        k, = kb.update(self.root, "register", self.input.name)
        with self.assertRaisesRegex(kb.KnowledgeError, "冲突"):
            kb.update(self.root, "submit", k)
        with patch.object(kb, "datetime", wraps=datetime) as clock:
            clock.now.return_value = datetime.now(timezone.utc) + timedelta(days=1)
            self.assertFalse(kb.load(self.root).select(ROLE, "ads", "hive"))
            self.authorize_fixture("dismiss", k)
            self.assertEqual(list(kb.load(self.root).select(ROLE, "ads", "hive")), [key])

    def test_expired_conflict_target_keeps_original_role_bound(self):
        self.active(expires=datetime.now(timezone.utc).date().isoformat())
        self.input.write_bytes(kb.encode(sample(id="other", content="dispute", roles=["model-designer"])))
        k, = kb.update(self.root, "register", self.input.name)
        with self.assertRaisesRegex(ValueError, "冲突"):
            kb.update(self.root, "submit", k)
        with patch.object(kb, "datetime", wraps=datetime) as clock:
            clock.now.return_value = datetime.now(timezone.utc) + timedelta(days=1)
            state = self.create()
            self.assertEqual(set(state["required_topics"]), {ROLE, "model-designer"})
            self.draft()
            with self.assertRaisesRegex(WorkflowError, "必要知识"):
                self.action("submit")
            self.assertEqual(self.action()["status"], "RUNNING")

    def test_source_missing_rejected_before_registration(self):
        for title in ("无出处", "未提供", "待定", "暂无来源", "№", "℡"):
            for field in ("source", "section"):
                self.input.write_bytes(kb.encode(sample(**{field: title})))
                with self.subTest(field=field, title=title), self.assertRaises(kb.KnowledgeError):
                    kb.update(self.root, "register", self.input.name)
        self.assertFalse(kb.load(self.root).items)

    def test_invalid_reference_rejected_by_all_catalog_paths(self):
        path = self.root / guard.CATALOG
        old = path.read_bytes()
        self.create(personal=False)
        path.write_bytes(old.replace(b"#007", b"#999", 1))
        for check in (lambda: guard.check(self.root),
                      lambda: guard.copy_public_knowledge(self.root, self.root / "out"),
                      lambda: check_knowledge.read_catalog(self.root),
                      lambda: self.action("start", actor="test"),
                      lambda: self.flow.create("REQ-NEW", "test", self.source, "2026-01-15"),
                      lambda: preview(self.root, {}, "data_validation", False, "ads", None, "hive")):
            with self.assertRaisesRegex(ValueError, "决策依据"):
                check()
        self.assertFalse((self.root / "out").exists())
        self.git("add", guard.CATALOG)
        path.write_bytes(old)
        with self.assertRaisesRegex(ValueError, "决策依据"):
            guard.check(self.root, staged=True)
        self.git("add", guard.CATALOG)
        decisions = self.root / guard.DECISIONS
        prior = decisions.read_bytes()
        decisions.write_bytes(prior.replace(b"| 007 |", b"| 999 |"))
        self.git("add", guard.DECISIONS)
        decisions.write_bytes(prior)
        with self.assertRaisesRegex(ValueError, "决策依据"):
            guard.check(self.root, staged=True)
        self.git("add", guard.DECISIONS)
        guard.check(self.root, staged=True)
        self.assertEqual(self.action("start", actor="test")["status"], "RUNNING")

    def test_spark_isolated_from_bad_hive_target(self):
        self.create(personal=False, dialect="spark")
        started = self.draft()
        hive = self.root / "config/dialects/hive.toml"
        hive.write_bytes(hive.read_bytes().replace(b"3.1.2", b"9.9.9"))
        self.flow = Workflow(self.root)
        self.assertEqual(self.action(), started)
        self.assertEqual(check_knowledge.resolve_dialect(self.root, demo=True), "spark")
        for name, options in (("REQ-NEW", {"dialect": "spark"}), ("DEMO-NEW", {"demo": True})):
            state = self.flow.create(name, "test", self.source, "2026-01-15", **options)
            self.assertEqual(state["dialect"], "spark")
        result = preview(self.root, {"checks.sql": b"SELECT 1"}, "data_validation", True, "", None, "spark")
        self.assertFalse(result["executed"])
        with self.assertRaisesRegex(ValueError, "3.1.2"):
            check_framework.check(self.root)
        with self.assertRaisesRegex(ValueError, "3.1.2"):
            self.flow.create("REQ-HIVE", "test", self.source, "2026-01-15")
        spark = self.root / "config/dialects/spark.toml"
        spark.write_bytes(spark.read_bytes().replace(b'parquet', b''))
        with self.assertRaisesRegex(ValueError, "spark"):
            self.action()

class ExportReview(unittest.TestCase):
    def test_unlisted_input_and_submission_never_reach_history(self):
        demo = run_e2e_demo
        original = demo.Replay.step
        for location, version in (("input", 1), ("notes.local.md", 1), ("extra.local.json", 2)):
            name = "input.local.md" if location == "input" else location
            hit = []

            def inject(replay, action, **kwargs):
                stage = replay.state["current_stage"]
                if action == "submit" and stage == demo.ANALYSIS and replay.state["stages"][stage]["version"] == version:
                    directory = replay.folder / "00_input" if location == "input" else replay.out
                    (directory / name).write_bytes(kb.encode({"private": MARK}))
                    hit.append(True)
                    try:
                        return original(replay, action, **kwargs)
                    finally:
                        for path in (replay.folder / "history").rglob("*"):
                            if path.is_file():
                                raw = path.read_bytes()
                                self.assertNotIn(name.encode(), raw)
                                self.assertNotIn(MARK.encode(), raw)
                return original(replay, action, **kwargs)

            with self.subTest(location=location), tempfile.TemporaryDirectory() as t, \
                    patch.object(demo.Replay, "step", inject), redirect_stdout(StringIO()) as log:
                target = Path(t) / "export"
                with self.assertRaisesRegex(WorkflowError, "清单外") as error:
                    demo.run("hive", target)
                self.assertEqual(hit, [True])
                self.assertFalse(target.exists())
                for text in (name, MARK):
                    self.assertNotIn(text, str(error.exception) + log.getvalue())

    def test_archive_replacement_and_blob_damage_publish_nothing(self):
        demo = run_e2e_demo
        original = demo.export_run

        def inject(replay, destination):
            delivered = replay.state["stages"][demo.ANALYSIS]
            failure = sorted((replay.folder / "05_validation").iterdir())[0]
            paths = (replay.folder / "00_input/README.md",
                     replay.folder / delivered["directory"] / "requirements.md",
                     sorted((replay.folder / "01_analysis").iterdir())[0] / "requirements.md",
                     failure / "differences.json",
                     replay.folder / "history/blobs" / delivered["files"]["requirements.md"],
                     replay.folder / "history/00000001.json")
            for path in paths:
                with self.subTest(file=path.name):
                    before = path.read_bytes()
                    try:
                        if path.name == "00000001.json":
                            path.write_bytes(kb.encode(json.loads(before) | {"extra": MARK}))
                        else:
                            path.write_bytes(MARK.encode())
                        with self.assertRaisesRegex(RuntimeError, "快照|历史"):
                            original(replay, destination)
                        self.assertFalse(destination.exists())
                    finally:
                        path.write_bytes(before)
            # 验证外层发布失败不会留下半份导出。
            paths[1].write_bytes(MARK.encode())
            original(replay, destination)

        with tempfile.TemporaryDirectory() as t, patch.object(demo, "export_run", inject):
            target = Path(t) / "archive"
            with self.assertRaisesRegex(RuntimeError, "不一致"):
                demo.run("hive", target)
            self.assertEqual(list(Path(t).iterdir()), [])

    def test_failed_round_reconstructed_from_snapshot(self):
        with tempfile.TemporaryDirectory() as t:
            d = run_e2e_demo
            target = Path(t) / "archive"
            d.run("spark", target)
            root = target / d.ID
            events = [d.read(p) for p in (root / "history").glob("*.json")]
            failure, = [e for e in events if e["action"] == "result_rejected"]
            evidence = failure["details"]["invalid_result"]
            self.assertEqual(set(evidence), d.DEMO_FILES[d.VALID])
            folder = root / failure["state"]["stages"][d.VALID]["directory"]
            for name, digest in evidence.items():
                self.assertEqual((folder / name).read_bytes(), (root / "history/blobs" / digest).read_bytes())
    def test_incomplete_failure_and_final_results_blocked(self):
        d = run_e2e_demo
        original = d.Replay.step
        for attempt, filename in ((1, "differences.json"), (2, "rows.json")):
            def omit(replay, action, **kwargs):
                if (action == "submit" and replay.state["status"] == "WAITING_RESULT"
                        and replay.state["stages"][d.VALID]["version"] == attempt):
                    (replay.out / filename).unlink()
                return original(replay, action, **kwargs)

            with self.subTest(attempt=attempt), tempfile.TemporaryDirectory() as t, \
                    patch.object(d.Replay, "step", omit):
                target = Path(t) / "archive"
                # 首轮原本要求捕获金额断言失败，演练器会包装其他阻断原因。
                error = RuntimeError if attempt == 1 else WorkflowError
                with self.assertRaisesRegex(error, "演练交付清单不完整") as caught:
                    d.run("hive", target)
                if attempt == 1:
                    self.assertIsInstance(caught.exception.__context__, WorkflowError)
                self.assertFalse(target.exists())

    def test_history_changed_before_first_archive_read(self):
        d = run_e2e_demo
        original = d.Replay.step

        def alter(replay, action, **kwargs):
            state = original(replay, action, **kwargs)
            if action == "archive":
                path = replay.folder / "history/00000001.json"
                path.write_bytes(kb.encode(d.read(path) | {"local_note": MARK}))
            return state

        with tempfile.TemporaryDirectory() as t, patch.object(d.Replay, "step", alter):
            target = Path(t) / "archive"
            with self.assertRaisesRegex(RuntimeError, "历史"):
                d.run("hive", target)
            self.assertFalse(target.exists())

    def test_foreign_file_in_staging_blocks_publication(self):
        d = run_e2e_demo
        original = d.export_run

        def inject(replay, destination):
            original(replay, destination)
            (destination / "history/blobs" / "extra.local.md").write_text(MARK)

        with tempfile.TemporaryDirectory() as t, patch.object(d, "export_run", inject):
            target = Path(t) / "archive"
            with self.assertRaisesRegex(RuntimeError, "清单"):
                d.run("hive", target)
            self.assertEqual(list(Path(t).iterdir()), [])
