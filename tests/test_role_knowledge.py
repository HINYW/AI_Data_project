"""五角色知识交接。测试身份、知识和决定只来自内存或无远端临时副本。"""
from contextlib import redirect_stderr, redirect_stdout
from datetime import date, timedelta
from io import StringIO
import json
import unittest
from unittest.mock import patch

from scripts import check_roles as roles, personal_knowledge as kb
from scripts.enterprise_guard import copy_public
from workflow import cli
from workflow.engine import WorkflowError
if __package__:
    from .test_personal import register, decide, MARK
    from .test_word_roots import WorkflowFixture
else:
    from test_personal import register, decide, MARK
    from test_word_roots import WorkflowFixture


class AdSelection(unittest.TestCase):
    def setUp(self):
        self.stages = roles.catalog(kb.ROOT)
        self.book = kb.Registry({s["role"] for s in self.stages})

    def add(self, **changes):
        key = register(self.book, **changes)
        self.book.record("submit", key)
        decide(self.book, "approve", key)
        return key

    def test_five_roles_and_six_skills(self):
        skills = ["workflow-management"] + [s["skill"] for s in self.stages]
        for name in skills:
            body = (kb.ROOT / ".agents/skills" / name / "SKILL.md").read_text("utf8")
            self.assertIn("V1.2 角色知识交接", body)
            self.assertIn("references", body)
        with patch.object(kb, "load", side_effect=AssertionError):
            for stage in self.stages:
                result = roles.ad_preview(kb.ROOT, stage["role"])
                self.assertEqual(result["scenario"], "fictional_ad_preview")
                self.assertEqual(result["dialect"], "hive")
                self.assertTrue(result["project"])
                self.assertFalse(result["standards"])
                self.assertFalse({"expected.json", "validation.md"} & result["example_only"].keys())
                self.assertNotIn("order_payment", json.dumps(result))
            with self.assertRaises(ValueError):
                roles.ad_preview(kb.ROOT, "unlisted")

    def test_only_explicit_public_standard(self):
        key = self.add()
        with patch.object(kb, "load", return_value=self.book):
            role = "requirement-analyst"
            result = roles.ad_preview(kb.ROOT, role, [key])
            self.assertEqual(len(result["standards"]), 1)
            for text in (MARK, key, "fact_grain", "Kimball"):
                self.assertNotIn(text, json.dumps(result))
            for other, keys in ((role, [key, key]), ("model-developer", [key]), (role, ["0"*64])):
                with self.assertRaises(ValueError):
                    roles.ad_preview(kb.ROOT, other, keys)
            decide(self.book, "flag", key)
            with self.assertRaises(ValueError):
                roles.ad_preview(kb.ROOT, role, [key])

    def test_cross_scope_and_unapproved_blocked(self):
        for change in (dict(source_kind="experience"), dict(category="指标口径"),
                       dict(domain="trade"), dict(dialect="spark"), dict(roles=["model-designer"]),
                       dict(source_kind="fictional")):
            with self.subTest(change=change):
                book = kb.Registry(self.book.roles)
                key = register(book, **change)
                book.record("submit", key)
                if change.get("source_kind") != "fictional":
                    decide(book, "approve", key)
                with patch.object(kb, "load", return_value=book), self.assertRaises(ValueError):
                    roles.ad_preview(kb.ROOT, "requirement-analyst", [key])

    def test_expiry_and_cross_midnight(self):
        key = self.add()
        today = date.today()
        with patch.object(kb, "load", return_value=self.book):
            for days in ((61, 61, 61), (0, 0, 1)):
                with patch.object(kb, "utc_day", side_effect=[today+timedelta(days=d) for d in days]):
                    with self.assertRaises(ValueError):
                        roles.ad_preview(kb.ROOT, "requirement-analyst", [key])

    def test_independent_operator(self):
        for reviewer in ("ＤＥＶ", " DeV ", "d\u200bev", "", None, "  ",
                         "Dev\ufe0f", "Dev\u034f", "Dev\u0001", "Dev\u2800"):
            plan = roles.preview(self.stages, "quality_review",
                                 approvals=[s["id"] for s in self.stages],
                                 developer="dev", reviewer=reviewer)
            self.assertEqual(plan["action"], "independent_review_required")
        self.assertTrue(roles.independent("dev", "reviewer"))

    def test_private_argument_errors_do_not_echo_or_load(self):
        with patch.object(kb, "load", side_effect=AssertionError):
            for args in (["--ad-example", MARK], ["--ad-example", "model-designer",
                          "--standard", MARK, MARK], ["--ad-ex", "model-designer"]):
                with patch("sys.argv", ["roles", *args]), redirect_stderr(StringIO()) as err:
                    with self.assertRaises(SystemExit):
                        roles.main()
                    self.assertNotIn(MARK, err.getvalue())
            with self.assertRaises(ValueError):
                roles.ad_preview(kb.ROOT, "model-designer", [MARK])
            for action, arg in (("references", "--match"), ("submit", "--cite")):
                with redirect_stderr(StringIO()) as err, self.assertRaises(SystemExit):
                    cli.main([action, "REQ-ID", "--stage", "model_design", "--revision",
                              "2", arg, MARK, MARK])
                self.assertNotIn(MARK, err.getvalue())


class RoleReferences(WorkflowFixture):
    def setUp(self):
        super().setUp()
        # 仅在临时合成 registry 内构造停用、跨日与争议事件。
        loader = patch.object(kb, "load", return_value=self.book)
        self.mock_load = loader.start()
        self.addCleanup(loader.stop)

    def current(self):
        state = self.action()
        return dict(stage=state["current_stage"], revision=state["revision"])

    def options(self, **kwargs):
        return self.action("references", **self.current(), **kwargs)["options"]

    def design(self):
        self.draft()
        self.approve()
        self.draft()

    def test_role_and_bound_topics_only(self):
        unused = register(self.book, roles=["model-designer"])
        self.book.record("submit", unused)
        decide(self.book, "approve", unused)
        self.draft()
        self.assertEqual([o["id"] for o in self.options()], ["data_security"])
        self.approve()
        self.draft()
        all_options = self.options()
        private, = self.options(match=self.key)
        self.assertEqual(set(private), {"scope", "code"})
        self.assertEqual([x for x in all_options if x["scope"] == "personal"], [private])
        with self.assertRaises(ValueError):
            self.options(match=unused)
        state = self.action("submit", cite=[private["code"]], **self.current())
        self.assertEqual(state["stages"]["model_design"]["citations"], [private])
        self.assertIsNotNone(self.mock_load.call_args.kwargs["hold"])
        evidence = json.dumps([all_options, self.action("history")])
        for raw in ("hidden_fixture_marker", "ad_naming", MARK, unused):
            self.assertNotIn(raw, evidence)
        self.assertNotIn(self.key, json.dumps(all_options))

    def test_stale_revision_role_and_unknown_codes(self):
        self.design()
        args = self.current()
        code = self.options()[0]["code"]
        for bad in ([code, code], [], [MARK], ["f"*64]):
            with self.assertRaises(ValueError):
                self.action("submit", **args, cite=bad)
        for bad in ({"stage": "model_development"}, {"revision": args["revision"]-1}):
            with self.assertRaises(ValueError):
                self.action("references", **(args | bad))
        self.assertEqual(self.current(), args)
        self.action("fail", note="fixture")
        self.draft()
        with self.assertRaises(ValueError):
            self.action("submit", **self.current(), cite=[code])

    def test_missing_clarification_and_no_disclosure(self):
        self.draft()
        self.approve()
        decide(self.book, "flag", self.key)
        self.draft()
        result = self.action("references", **self.current())
        self.assertEqual((result["action"], result["earliest"], result["options"]),
                         ("clarify", "model_design", []))
        with self.assertRaises(WorkflowError):
            self.action("submit")

    def test_impact_preview_does_not_write_or_restore(self):
        self.design()
        code = self.options(match=self.key)[0]["code"]
        args = self.current()
        state = self.action("submit", **args, cite=[code])
        self.action("approve", stage="model_design", version=1, actor="tester", note="fixture")
        self.draft()
        current = self.current()
        before = self.action("history")
        decide(self.book, "flag", self.key)
        decide(self.book, "resolve", self.key)
        plan = self.action("references", **current)
        self.assertEqual((plan["action"], plan["earliest"], plan["options"]),
                         ("refresh_status", "model_design", []))
        self.assertEqual(self.action("history"), before)
        invalidated = self.action()
        self.assertEqual(invalidated["stages"]["requirement_analysis"]["status"], "APPROVED")
        self.assertNotIn("citations", invalidated["stages"]["model_design"])
        self.assertIn("citations", state["stages"]["model_design"])

    def test_new_role_cannot_reuse_identical_personal_binding(self):
        self.design()
        code = self.options(match=self.key)[0]["code"]
        self.approve()
        self.draft()
        next_code = self.options(match=self.key)[0]["code"]
        self.assertNotEqual(code, next_code)
        with self.assertRaises(WorkflowError):
            self.action("submit", **self.current(), cite=[code])

    def test_validation_citations_frozen_with_plan(self):
        for actor in ("analyst", "designer", "Dev"):
            self.draft(actor)
            self.approve()
        with self.assertRaises(WorkflowError):
            self.action("start", actor=" ＤＥＶ ")
        self.draft("qa")
        self.approve()
        self.draft("validator")
        ref = self.options()[0]
        state = self.action("submit", **self.current(), cite=[ref["code"]])
        self.assertEqual(state["status"], "WAITING_RESULT")
        self.assertEqual(self.action("references", **self.current())["cited"], [ref])
        with self.assertRaises(WorkflowError):
            self.action("submit", **self.current(), cite=[ref["code"]])
        self.action("fail", note="fixture")
        self.assertNotIn("citations", self.action()["stages"]["data_validation"])

    def test_ordinary_and_order_do_not_read_personal(self):
        source = self.root / "examples/order_payment/README.md"
        with patch.object(kb, "load", side_effect=AssertionError):
            for name, demo in (("DEMO-ORDER", True), ("REQ-TRADE", False)):
                self.flow.create(name, "fixture", source, "2026-01-15", demo=demo,
                                 domain="" if demo else "trade")
                state = self.flow.execute(name, "start", actor="fixture")
                with patch.object(cli, "Workflow", return_value=self.flow), redirect_stdout(StringIO()) as out:
                    self.assertEqual(cli.main(["references", name, "--stage", "requirement_analysis",
                                               "--revision", str(state["revision"])]), 0)
                view = json.loads(out.getvalue())
                scopes = {e["scope"] for e in view["options"]}
                self.assertEqual(view["dialect"], "spark" if demo else "hive")
                self.assertEqual(scopes, {"project", "example:order_payment"} if demo else {"project"})
                self.assertNotIn("personal", out.getvalue())

    def test_preview_rejects_replaced_listed_material(self):
        copy_public(kb.ROOT, self.root, "examples/ad_platform")
        path = self.root / "examples/ad_platform/sources.json"
        path.write_text(MARK)
        with self.assertRaises(ValueError):
            roles.ad_preview(self.root, "model-designer")

    def test_legacy_review_drift_previews_then_invalidates_only_review(self):
        for who in ("analyst", "designer", "Dev"):
            self.draft(who)
            self.approve()
        with patch("workflow.engine.independent", return_value=True):
            self.draft("Dev\ufe0f")
            state = self.approve()
            self.draft("validator")
            args = self.current()
        before = self.action("history")
        plan = self.action("references", **args)
        self.assertEqual((plan["earliest"], plan["options"]), ("quality_review", []))
        self.assertEqual(self.action("history"), before)
        with self.assertRaisesRegex(WorkflowError, "独立身份"):
            self.action("submit")
        current = self.action()
        self.assertEqual(current["current_stage"], "quality_review")
        self.assertEqual(current["stages"]["model_development"], state["stages"]["model_development"])
        self.assertNotIn("approval", current["stages"]["quality_review"])

    def test_malformed_codes_blocked_before_private_read(self):
        with patch.object(kb, "load", side_effect=AssertionError):
            for action, kw in (("references", {"match": MARK}), ("submit", {"cite": [MARK]})):
                with self.assertRaises(WorkflowError):
                    self.action(action, stage="requirement_analysis", revision=1, **kw)
