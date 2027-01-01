"""DEMO-ADS-001 独立手算锚点，仅使用虚构输入。"""
from pathlib import Path
import unittest
import sqlglot

from scripts import ad_phase7 as ref
from scripts.check_environment import short_temp_parent
from workflow.ad_validation import check_dates

END = "2026-01-04T00:00:00Z"
DAY = "2026-01-01"
KEY = (DAY, "A", "P", "X")
GROUP = ("A", "V", 1, "r1")


class Phase7Tests(unittest.TestCase):
    def setUp(self):
        self.rows = ref.fixture("input")["rows"]

    def test_cutoffs_backfill_and_exact_components(self):
        for day, retries, ppm, count in ((2, 0, 0, 0), (3, 3, 0, 0), (4, 4, 1000000, 1)):
            snap = ref.replay(self.rows, f"2026-01-0{day}T00:00:00Z")
            self.assertEqual(snap["retries"], retries)
            self.assertEqual(len(snap["conversion"]), count)
            perf = ref.consume(snap, "performance", KEY, set(self.rows))
            self.assertEqual(perf["ctr"], ([2, 1], "verified", "above_one"))
            self.assertEqual(perf["cvr"], ([ppm, 2000000], "verified", "") if count else
                             ([0, 2000000], "provisional", "window_open"))
            self.assertEqual(len(snap["budget"]), day-1)
            self.assertEqual(snap["budget"][KEY[:3] + ("CNY",)]["budget_micros"], 5000000)
            for i, net in enumerate((1000000, -200000, -800000)[:day-1], 1):
                grain = (f"2026-01-0{i}", "A", "CNY")
                self.assertEqual(ref.consume(snap, "billing", grain, self.rows)["spend_micros"][0], net)

    def test_ad15_one_to_many_and_rerun(self):
        snap = ref.replay(self.rows, END)
        imp = list(snap["facts"]["impression"].values())
        bad = [i for i in imp for c in snap["facts"]["click"].values() if i["imp_id"] == c["imp_id"]]
        self.assertEqual((len(bad), snap["performance"][KEY]["impression_count"]), (2, 1))
        self.assertEqual(snap, ref.replay({k: v[::-1] for k, v in self.rows.items()}, END))

    def test_exclusive_cutoff_and_late_revision(self):
        action = self.rows["conversion"][0]
        self.rows["conversion"].append(action | dict(seq=99, arrived=END, revision=2, event_time="2026-01-03T00:00:00Z"))
        first = ref.replay(self.rows, END)
        self.assertEqual(list(first["conversion"]), [("2026-01-02", "A")])
        later = ref.replay(self.rows, "2026-01-04T00:00:01Z")
        self.assertEqual(list(later["conversion"]), [("2026-01-03", "A")])
        self.assertEqual(later["groups"], {("A", "V", 2, "r1"): "unattributed"})
        self.assertEqual(later["performance"][KEY]["weight_ppm"], 0)

    def test_touch_window_and_ready_time(self):
        for time, reason in (("10:59:59", "ok"), ("11:00:00", "outside_window"), ("11:00:01", "outside_window")):
            for row in self.rows["conversion"]:
                row["event_time"] = "2026-01-02T" + time + "Z"
            snap = ref.replay(self.rows, END)
            self.assertEqual(snap["groups"][GROUP], reason)
            self.assertEqual(snap["conversion"]["2026-01-02", "A"]["conversion_count"], 1)
            if reason != "ok":
                self.assertEqual(ref.consume(snap, "performance", KEY, self.rows)["weight_ppm"], (None, "blocked", reason))
        self.setUp()
        part = self.rows["attribution"][1]
        self.rows["attribution"].append(part | dict(seq=97, arrived="2026-01-03T13:00:00Z"))
        for time, reason in (("10:59:59", "ok"), ("11:00:00", "authorization_required"), ("11:00:01", "authorization_required")):
            part["arrived"] = "2026-01-03T" + time + "Z"
            self.assertEqual(ref.replay(self.rows, END)["groups"][GROUP], reason)

    def test_conflicts_and_incomplete_weight(self):
        part = self.rows["attribution"][1]
        self.rows["attribution"].append(part | dict(seq=99, weight_ppm=1))
        self.assertEqual(ref.replay(self.rows, END)["groups"][GROUP], "share_conflict")
        self.rows["attribution"] = [part]
        self.assertEqual(ref.replay(self.rows, END)["groups"][GROUP], "weight_mismatch")
        self.rows["conversion"][1]["event_time"] = "2026-01-02T08:00:00Z"
        snap = ref.replay(self.rows, END)
        self.assertEqual(snap["groups"][GROUP], "latest_conflict")
        self.assertFalse(snap["conversion"])

    def test_balance_and_order(self):
        charge, _, refund, reversal = self.rows["billing"]
        for edit, reason, after in ((dict(event_time=charge["event_time"]), "order_unproven", "balance_unproven"),
                                    (dict(debit_micros=1000001), "over_limit", "balance_unproven"),
                                    (dict(currency_code="USD"), "original_mismatch", "ok"),
                                    (dict(unit="cents"), "invalid_amount_or_unit", "ok")):
            self.rows["billing"] = [charge, refund | edit, reversal]
            snap = ref.replay(self.rows, END)
            self.assertEqual((snap["ledger"]["A", "F"], snap["ledger"]["A", "R"]), (reason, after))
        self.rows["billing"] = [charge, refund, refund | dict(seq=98, debit_micros=1), reversal]
        snap = ref.replay(self.rows, END)
        self.assertEqual(snap["ledger"]["A", "F"], "conflict")
        self.assertIsNone(snap["remaining"]["A", "B"])

    def test_missing_version_zero_denominator_and_evidence(self):
        snap = ref.replay({k: [] for k in self.rows}, END, [KEY[1:], ("A", "P", "Y")])
        self.assertEqual(len(snap["points"]), 9)
        self.assertEqual(set(snap["points"].values()), {0})
        self.assertFalse(snap["budget"])
        self.assertEqual(ref.consume(snap, "budget", KEY[:3]+("CNY",), self.rows)["budget_micros"],
                         (None, "blocked", "missing_version"))
        zero = ref.consume(snap, "performance", KEY, self.rows)
        self.assertEqual(zero["click_count"][0], 0)
        self.assertEqual(zero["ctr"], (None, "undefined", "zero_denominator"))
        missing = ref.consume(snap, "performance", KEY, {"impression"})
        self.assertEqual(missing["click_count"], (None, "blocked", "missing_receipt"))
        self.assertEqual(missing["ctr"][1], "blocked")
        with self.assertRaises(ValueError):
            ref.consume(snap, "performance", KEY, ["click", "click"])

    def test_win32_utf16_path_budget(self):
        long_path = "𠮷" * 70
        root = Path.cwd()
        self.assertIsNone(short_temp_parent("tmp", root, True))
        self.assertIsNone(short_temp_parent(long_path, None, False))
        self.assertEqual(short_temp_parent(long_path, root, True), root.resolve())
        with self.assertRaisesRegex(ValueError, "TEMP"):
            short_temp_parent(long_path, long_path, True)

    def test_effect_query_only_accepts_declared_day_and_grain(self):
        predicate = "dt = '2026-01-01' AND account_id = 'A' AND campaign_id = 'P' AND creative_id = 'X'"

        def check(where, effect=True):
            tree = sqlglot.parse_one("SELECT click_count FROM ads_ad_performance_di WHERE " + where, read="hive")
            check_dates(tree, "ads_ad_performance_di", [DAY, "2026-01-02", "2026-01-03"], END, effect)

        check(predicate)
        for bad in (predicate.replace(DAY, "2026-01-02"), predicate.replace("'X'", "'Y'"),
                    "dt BETWEEN '2026-01-01' AND '2026-01-03'"):
            with self.assertRaises(ValueError):
                check(bad)
        with self.assertRaises(ValueError):
            check(predicate, False)

    def test_partition_keys_and_nullable_placement(self):
        for row in self.rows["click"][1:]:
            row["placement_id"] = None
        snap = ref.replay(self.rows, END)
        self.assertEqual(ref.partition_keys(snap, "dwd_ad_conversion_di", "2026-01-02"), [("A", "V")])
        self.assertEqual(ref.partition_keys(snap, "dws_ad_creative_di", DAY),
                         [("A", "P", "X", "M", None), ("A", "P", "X", "M", "S")])

    def test_blocked_grains_and_window(self):
        self.rows["billing"][2]["unit"] = "cents"
        self.rows["billing"][3]["action"] = "unknown"
        self.rows["attribution"][1]["arrived"] = "2026-01-03T11:00:00Z"
        snap = ref.replay(self.rows, END)
        for dt in ("2026-01-02", "2026-01-03"):
            row, = ref.expected_output(snap, "billing", dt, ["dt", "account_id", "currency_code"])
            self.assertEqual(row["measures"]["spend_micros"]["status"], "blocked")
        row, = ref.expected_output(snap, "performance", DAY, ["dt", "account_id", "campaign_id", "creative_id"])
        self.assertEqual(row["measures"]["cvr"]["window"], "blocked")
        self.assertFalse(row["measures"]["weight_ppm"]["completeness"])
