"""合成广告包的断言、异常恢复、血缘和公开边界。"""
from contextlib import redirect_stdout
from copy import deepcopy
from fractions import Fraction
from io import BytesIO, StringIO
import json
import os
from pathlib import Path
import subprocess
import tempfile
import tomllib
import unittest
from unittest.mock import patch
import zipfile

from scripts import ad_replay as ad, check_knowledge
from scripts import enterprise_guard as guard, run_e2e_demo


DAY = "2026-01-01"
NEXT = "2026-01-02"
END = "2026-01-03T23:59:59Z"
MARK = "fictional-unlisted-material"


class ReferenceTests(unittest.TestCase):
    def setUp(self):
        self.rows = ad.fixture("input")["rows"]

    def run_rows(self):
        return ad.replay(self.rows, END)

    def extra(self, name, index=0, **changes):
        group = self.rows[name]
        group.append(dict(group[index], seq=len(group) + 100) | changes)
        return group[-1]

    def test_baseline_and_raw_independent_controls(self):
        expected = ad.fixture("expected")
        state = self.run_rows()
        ad.reconcile(ad.summary(state), expected["checks"])
        self.assertEqual((expected["cutoff"], expected["tolerance"]), (END, 0))
        self.assertEqual(len(expected["checks"]), 19)
        # 直接从原始动作集合按笔重算，独立于汇总和原单余额算法。
        unique = {(r["charge_no"], r["action"], r["debit_micros"]) for r in self.rows["billing"]}
        self.assertEqual(len(unique), 3)
        for _, action, amount in unique:
            self.assertEqual(sum(x[action + "_count"] for x in state["daily"].values()), 1)
            self.assertEqual(sum(x[action + "_micros"] for x in state["daily"].values()), amount)
        self.assertEqual(state["retries"], dict(impression=1, click=1, conversion=1, billing=1))
        self.assertEqual({k[-1]: v[1] for k, v in state["assigned"].items()},
                         {"K1": 600000, "K2": 400000})

    def test_ad01_ad02_cross_partition_retry_and_conflict(self):
        for table, field in (("click", "asset_id"), ("impression", "media_id"),
                             ("conversion", "event_time"), ("billing", "debit_micros")):
            with self.subTest(table=table):
                self.setUp()
                self.run_rows()
                self.rows[table][-1 if table != "billing" else 1][field] = {
                    "conversion": NEXT + "T08:00:00Z", "billing": 1}.get(table, "other")
                with self.assertRaisesRegex(ValueError, "同键异值"):
                    self.run_rows()

    def test_missing_key_unknown_column_and_duplicate_position(self):
        for edit in (lambda r: r.pop("clk_id"), lambda r: r.update(note=MARK),
                     lambda r: r.update(clk_id=""), lambda r: r.update(seq=1),
                     lambda r: r.update(seq=True)):
            rows = deepcopy(self.rows)
            edit(rows["click"][1])
            with self.assertRaisesRegex(ValueError, "click"):
                ad.replay(rows, END)

    def test_ad03_naive_join_and_type_drift_rejected(self):
        actual = ad.summary(self.run_rows())
        joins = {(i["imp_id"], c["clk_id"]) for i in self.rows["impression"]
                 for c in self.rows["click"] if i["imp_id"] == c["imp_id"]}
        self.assertEqual(len(joins), 2)
        for bad in (len(joins), True, 1.0):
            with self.assertRaisesRegex(ValueError, "impression_count"):
                ad.reconcile(actual | {"impression_count": bad}, ad.fixture("expected")["checks"])

    def test_ad04_arrival_boundary_and_unattributed(self):
        early = ad.replay(self.rows, NEXT + "T23:59:59Z")
        self.assertFalse(early["conversions"])
        at = ad.replay(self.rows, "2026-01-03T01:00:00Z")
        self.assertEqual(at["unattributed"], 1)
        self.assertFalse(at["assigned"])
        self.assertEqual(len(self.run_rows()["conversions"]), 1)

    def test_ad05_window_and_missing_touch(self):
        for r in self.rows["conversion"]:
            r.update(event_time="2026-01-03T11:00:00Z", arrived=END)
        for r in self.rows["attribution"]:
            r["arrived"] = END
        self.run_rows()
        for r in self.rows["conversion"]:
            r["event_time"] = "2026-01-03T11:00:01Z"
        with self.assertRaisesRegex(ValueError, "窗口"):
            self.run_rows()
        self.rows["attribution"][0]["touch_no"] = "missing"
        with self.assertRaisesRegex(ValueError, "有效点击"):
            self.run_rows()

    def test_ad06_fraction_and_version(self):
        for amount in (500000, 399999, -1, 0, True):
            self.rows["attribution"][1]["weight_ppm"] = amount
            with self.assertRaises(ValueError):
                self.run_rows()
        self.rows["attribution"][1]["weight_ppm"] = 400000
        self.extra("attribution", rule="r2", weight_ppm=1000000)
        before = self.run_rows()
        after = ad.replay(self.rows, END, "r2")
        self.assertEqual(len(before["assigned"]), 2)
        self.assertEqual(len(after["assigned"]), 1)
        self.assertEqual(ad.changes(before, after)["assigned"], {DAY})

    def test_ad07_ad08_refund_retry_overdraft_recovery(self):
        snapshot = self.run_rows()
        self.extra("billing", 2)
        self.assertEqual(self.run_rows()["daily"], snapshot["daily"])
        self.extra("billing", 2, charge_no="F2", debit_micros=1)
        with self.assertRaisesRegex(ValueError, "超额"):
            self.run_rows()
        self.rows["billing"].pop()
        self.rows["billing"].pop()
        self.assertEqual(snapshot, self.run_rows())

    def test_adjustment_binding_and_distinct_partial_refunds(self):
        refund = self.rows["billing"][2]
        for edit in ({"currency_code": "USD"}, {"original": "F"}, {"original": None},
                     {"account_id": "Z"}, {"event_time": DAY + "T12:00:00Z"}):
            self.rows["billing"][2] = refund | edit
            with self.assertRaisesRegex(ValueError, "原"):
                self.run_rows()
        self.rows["billing"][2] = refund | {"debit_micros": 100000}
        self.extra("billing", 2, charge_no="F2")
        self.assertEqual(self.run_rows()["daily"][NEXT, "A", "CNY"]["refund_count"], 2)

    def test_ad09_integer_precision_and_units(self):
        for edit in ({"unit": "cents"}, {"debit_micros": 1.0}, {"debit_micros": -1},
                     {"debit_micros": True}, {"debit_micros": 2**63}):
            rows = deepcopy(self.rows)
            rows["billing"][2].update(edit)
            with self.assertRaises(ValueError):
                ad.replay(rows, END)
        self.extra("billing", charge_no="large", debit_micros=2**53 + 1)
        self.assertEqual(ad.summary(self.run_rows())["spend_micros"], 2**53 + 1)

    def test_hold_release_no_allocation_or_currency_mixing(self):
        for action in ("hold", "release"):
            self.extra("billing", action=action, charge_no=action)
        self.assertEqual(ad.summary(self.run_rows())["spend_micros"], 0)
        self.extra("billing", charge_no="usd", currency_code="USD")
        state = self.run_rows()
        self.assertIn((DAY, "A", "USD"), state["daily"])
        self.assertEqual(len(state["effects"]), 1)
        with self.assertRaisesRegex(ValueError, "账务键集"):
            ad.summary(state)

    def test_ad10_ad11_reaggregate_and_zero(self):
        rows = [dict(click_count=1, impression_count=1), dict(click_count=1, impression_count=9)]
        self.assertEqual(ad.rollup(rows)[1], Fraction(1, 5))
        self.assertNotEqual(ad.rollup(rows)[1], (Fraction(1) + Fraction(1, 9)) / 2)
        self.assertEqual(ad.rollup([])[1:], (None, None))
        self.rows["impression"] = []
        state = self.run_rows()
        self.assertEqual(state["issues"]["orphan"], 2)
        self.assertIsNone(ad.rollup(state["effects"].values())[1])
        self.assertEqual(state["undefined"][(DAY, "A", "P", "X"), "ctr"], "impression_count 为零")

    def test_ad12_interval_boundary_overlap_and_unknown(self):
        p = self.rows["campaign"][0]
        p.update(valid_to=DAY + "T11:00:00Z")
        later = self.extra("campaign", valid_from=p["valid_to"], valid_to=END, budget_micros=42)
        self.assertEqual(ad.summary(self.run_rows())["budget_micros"], 42)
        later.update(valid_from=DAY + "T10:59:59Z")
        with self.assertRaisesRegex(ValueError, "历史重叠"):
            self.run_rows()
        self.rows["attribution"] = []
        later.update(valid_from=DAY + "T13:00:00Z")
        self.assertEqual(self.run_rows()["issues"]["missing_history"], 2)

    def test_one_creative_two_plans_and_unknown_quality(self):
        self.extra("campaign", plan_id="Q")
        self.extra("click", plan_id="Q", clk_id="K3", imp_id=None, placement_id=None)
        row = self.extra("click", clk_id="K4", quality="unknown")
        state = self.run_rows()
        self.assertEqual(state["issues"]["unknown_quality"], 1)
        self.assertEqual(state["effects"][DAY,"A","Q","X"]["click_count"], 1)
        self.assertEqual(state["effects"][DAY,"A","P","X"]["click_count"], 2)
        row["quality"] = "invalid"
        self.assertEqual(self.run_rows()["effects"][DAY,"A","P","X"]["invalid_click_count"], 1)

    def test_snapshot_day_and_unchanged_amount_key_change(self):
        before = self.run_rows()
        self.assertEqual(len(before["snapshots"]), 6)
        self.rows["campaign"][0]["budget_micros"] += 1
        self.rows["billing"][2]["charge_no"] = "F2"
        after = self.run_rows()
        delta = ad.changes(before, after)
        self.assertEqual(delta["snapshots"], {DAY, NEXT, END[:10]})
        self.assertEqual(delta["effects"], {DAY})
        self.assertEqual(delta["billing"], {NEXT})
        self.assertEqual(delta["daily"], {NEXT})
        self.assertEqual(before["daily"], after["daily"])
        self.assertFalse(ad.changes(before, before))

    def test_cutoff_isolates_future_conflicts_but_requires_arrival(self):
        row = self.extra("billing", arrived=END)
        row.pop("action")
        ad.replay(self.rows, NEXT + "T23:59:59Z")
        with self.assertRaisesRegex(ValueError, "字段"):
            self.run_rows()
        row.pop("arrived")
        with self.assertRaisesRegex(ValueError, "到达"):
            ad.replay(self.rows, NEXT + "T23:59:59Z")

    def test_ad13_old_and_new_days_and_idempotence(self):
        early = ad.replay(self.rows, NEXT + "T23:59:59Z")
        current = self.run_rows()
        self.assertEqual(ad.changes(early, current)["effects"], {DAY})
        self.extra("conversion", revision=2, event_time=DAY + "T22:00:00Z")
        after = self.run_rows()
        self.assertEqual(after["unattributed"], 1)
        self.assertEqual(ad.changes(current, after)["conversions"], {DAY, NEXT})
        for rows in self.rows.values():
            rows.reverse()
        self.assertEqual(self.run_rows(), after)


class ContractTests(unittest.TestCase):
    def test_ad_metadata_not_selectable(self):
        entries, _ = check_knowledge.read_catalog(guard.ROOT)
        self.assertTrue(all(e["scope"] == "project" for e in
                            check_knowledge.select(entries, domain="ads", dialect="hive")))
        self.assertFalse(any("ad_platform" in e["path"] for e in entries))
        for name in guard.AD_FILES:
            if name.endswith(".json"):
                data = json.loads(guard.read_ad_file(guard.ROOT, name))
                self.assertEqual((data["scope"], data["status"], data["version"]),
                                 ("fictional", "pending", 1))

    def test_coverage_and_lineage(self):
        roots = tomllib.loads((guard.ROOT / "knowledge/templates/ad_roots.toml").read_text("utf8"))
        template = json.loads(roots["content"])
        raw = ad.fixture("sources")["tables"]
        target = ad.fixture("dictionary")["tables"]
        metrics = ad.fixture("metrics")["metrics"]
        self.assertEqual((len(raw), len(target), len(metrics)), (7, 9, 22))
        self.assertEqual(set(template["tables"]), raw.keys() | target.keys())
        self.assertEqual(set(template["metrics"]), metrics.keys())
        lineage = ad.fixture("lineage")
        columns = lineage["columns"]
        self.assertEqual(set(columns["dws_ad_creative_di.dt"]),
                         {"dwd_ad_impression_di.dt", "dwd_ad_click_di.dt"})
        self.assertIn("dwd_ad_attribution_di.dt", lineage["controls"]["dws_ad_creative_di"]["sources"])
        known = {"$.snapshot_day"}
        self.assertEqual(lineage["controls"].keys(), target.keys())
        for table, spec in (raw | target).items():
            names = [c["name"] for c in spec["columns"]]
            self.assertEqual(len(names), len(set(names)))
            self.assertEqual(names[-1], "dt")
            self.assertTrue(set(spec["key"]) <= set(names))
            if table in target:
                if table.startswith("dim_"):
                    self.assertIn("dt", spec["key"])
                self.assertTrue(set(lineage["controls"][table]["sources"]) <= known)
                for col in names:
                    refs = columns[table + "." + col]
                    self.assertTrue(refs and set(refs) <= known)
            known.update(table + "." + col for col in names)
        self.assertTrue(template["sources"].keys() <= known)
        self.assertEqual(columns.keys(), lineage["rules"].keys())
        self.assertEqual(len(columns), 74)
        available = set(columns)
        for metric, spec in metrics.items():
            self.assertTrue(set(spec["sources"]) <= available)
            if spec["status"] == "样例":
                self.assertTrue(spec["sources"])
                self.assertIn(metric, ad.fixture("expected")["checks"])
            else:
                self.assertTrue(spec["status"].startswith("缺"))
            available.add("@" + metric)

    def test_no_extra_copy_snapshot_log_or_export(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "copy"
            guard.copy_public(guard.ROOT, root)
            (root / guard.AD_DIR / "unlisted.local.json").write_text(MARK)
            dest = Path(temp) / "clean"
            guard.copy_public(root, dest, guard.AD_DIR)
            self.assertEqual({p.relative_to(dest).as_posix() for p in dest.rglob("*") if p.is_file()},
                             set(guard.AD_FILES))
            text = StringIO()
            target = Path(temp) / "demo"
            with patch.object(ad, "ROOT", root), patch.object(run_e2e_demo, "ROOT", root), redirect_stdout(text):
                self.assertEqual(ad.main(), 0)
                run_e2e_demo.run("hive", target)
            self.assertNotIn(MARK, text.getvalue())
            for path in target.rglob("*"):
                if path.is_file():
                    self.assertNotIn(MARK.encode(), path.read_bytes())
                    self.assertNotIn("ad_platform", path.as_posix().split("/demo/")[-1])

    def test_replaced_input_blocked_before_copy_or_logging(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "copy"
            guard.copy_public(guard.ROOT, root, guard.AD_DIR)
            (root / guard.AD_DIR / "input.json").write_text(MARK)
            dest = Path(temp) / "other"
            with self.assertRaises(guard.GuardError):
                guard.copy_public(root, dest, guard.AD_DIR)
            self.assertFalse(dest.exists())
            text = StringIO()
            with patch.object(ad, "ROOT", root), redirect_stdout(text):
                self.assertEqual(ad.main(), 1)
            self.assertNotIn(MARK, text.getvalue())
            with self.assertRaises(guard.GuardError):
                ad.fixture("../order_payment/input")

    def test_archive_and_index_use_exact_whitelist(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            guard.copy_public(guard.ROOT, root, guard.AD_DIR, ".gitattributes")
            env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
            env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
            with patch.dict(os.environ, env, clear=True):
                def git(*args):
                    return subprocess.check_output(["git", *args], cwd=root, stderr=subprocess.PIPE)
                git("init", "-q")
                guard.check_ad_index(root)
                with self.assertRaisesRegex(guard.GuardError, "不完整"):
                    guard.check_ad_index(root, required=True)
                git("add", guard.AD_DIR + "/input.json")
                with self.assertRaisesRegex(guard.GuardError, "不完整"):
                    guard.check_ad_index(root)
                git("add", ".")
                guard.check_ad_index(root)
                p = root / guard.AD_DIR / "input.json"
                p.write_text(MARK)
                guard.check_ad_index(root)
                git("add", guard.AD_DIR)
                p.write_bytes(guard.read_ad_file(guard.ROOT, guard.AD_DIR + "/input.json"))
                with self.assertRaises(guard.GuardError):
                    guard.check_ad_index(root)
                (p.parent / "extra.txt").write_text(MARK)
                git("add", guard.AD_DIR)
                with self.assertRaises(guard.GuardError):
                    guard.check_ad_index(root)
                tree = git("write-tree").decode().strip()
                with zipfile.ZipFile(BytesIO(git("archive", "--format=zip", tree))) as z:
                    self.assertEqual({n for n in z.namelist() if n.startswith(guard.AD_DIR + "/")
                                      and not n.endswith("/")}, set(guard.AD_FILES))
                    self.assertFalse(any(MARK.encode() in z.read(n) for n in z.namelist()))
