"""第四阶段双引擎静态反例。仅使用公开虚构模板。"""
from copy import deepcopy
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from scripts import check_framework, enterprise_guard
from validators.artifact_checker import preview, run
from workflow.engine import ROOT

BASE = ROOT / "templates/sql"
DAY = "2026-01-15"
TABLE = "dwd_trade_payment"
DICT = json.loads((BASE / "dictionary.json").read_bytes())
ENGINES = ("hive", "spark")


def data(obj):
    return obj if isinstance(obj, bytes) else json.dumps(obj).encode()


def design(dialect, doc=DICT, ddl=None):
    files = {"schema.sql": ddl or (BASE / dialect / "schema.sql").read_bytes(),
             "dictionary.json": data(doc)}
    return preview(ROOT, files, "model_design", True, "", DAY, dialect)


def development(dialect, sql, ddl=None, **extra):
    files = {TABLE + ".sql": sql, **extra}
    return preview(ROOT, files, "model_development", True, "", DAY, dialect,
                   ddl or (BASE / dialect / "schema.sql").read_bytes())


def validation(dialect, sql, plan):
    files = {"checks.sql": sql, "assertions.json": data(plan)}
    return preview(ROOT, files, "data_validation", True, "", DAY, dialect)


class Contracts(unittest.TestCase):
    def test_design_database_collisions_and_distinct_databases(self):
        for d in ENGINES:
            schema = (BASE / d / "schema.sql").read_bytes()
            etl = (BASE / d / (TABLE + ".sql")).read_bytes()
            for left, right, conflict in (("db.", "DB.", True), ("", "default.", True),
                                          ("other.", "", True), ("one.", "two.", False)):
                with self.subTest(d=d, left=left, right=right):
                    names = [left + TABLE, right + TABLE]
                    ddl = b"\n".join(schema.replace(TABLE.encode(), s.encode()) for s in names)
                    doc = {"tables": {s: DICT["tables"][TABLE] for s in names}}
                    result = design(d, doc, ddl)
                    if conflict:
                        self.rejected(result, "DEV001")
                    else:
                        self.assertFalse(result["blocked"], result)
                        writes = b"\n".join(etl.replace(TABLE.encode(), s.encode()) for s in names)
                        self.assertFalse(development(d, writes, ddl)["blocked"])

    def test_physical_write_collision_even_without_new_design(self):
        for d in ENGINES:
            etl = (BASE / d / (TABLE + ".sql")).read_bytes()
            for left, right in (("db.", "DB."), ("default.", ""), ("", "default."), ("", "another.")):
                a, b = [etl.replace(TABLE.encode(), (db + TABLE).encode()) for db in (left, right)]
                for x, y in ((a, b), (a.replace(b"OVERWRITE", b"INTO"), b),
                             (a, b.replace(b"OVERWRITE", b"INTO"))):
                    with self.subTest(d=d, left=left, right=right):
                        self.rejected(development(d, x, **{"second.sql": y}), "write_scope")

    def test_exact_tolerance_and_extreme_exponents(self):
        for d in ENGINES:
            raw = (BASE / d / "assertions.json").read_bytes()
            sql = (BASE / d / "checks.sql").read_bytes()
            for value in (b"1e-400", b"-1e-400", b"1e-99999999999999999999999", b"true", b"NaN", b"Infinity"):
                self.rejected(validation(d, sql, raw.replace(b'"tolerance": 0', b'"tolerance": ' + value)),
                              "assertions")
            for value in (b"0.00", b"-0.0", b"0e-400"):
                result = validation(d, sql, raw.replace(b'"tolerance": 0', b'"tolerance": ' + value))
                self.assertFalse(result["blocked"], result)

    def test_exact_decimal_evidence_in_both_dialects(self):
        from workflow.approval import binding, check_evidence
        from workflow.artifacts import manifest
        for d in ENGINES:
            for expected, mismatch, equivalent in (
                ("100000000000000.10", "100000000000000.09", "100000000000000.100"),
                ("9999999999999999.01", "9999999999999999.02", "999999999999999901e-2"),
                ("9007199254740992.00", "9007199254740993.00", "9007199254740992.0"),
                ("0.00000000000000000000000000000000000001", "0.0", "1e-38"),
                ("1.0", "1", "1e0"), ("0.0", "1e-400", "0e-9"),
                ("1.0000000000000000000000000000000000001", "1.0", "1.00000000000000000000000000000000000010")
            ):
                with self.subTest(d=d, expected=expected):
                    raw = (BASE / d / "assertions.json").read_bytes()
                    files = {"checks.sql": (BASE / d / "checks.sql").read_bytes(),
                             "assertions.json": raw.replace(b'"expected": 0', ('"expected": ' + expected).encode())}
                    state = dict(id="DEMO-DECIMAL", dialect=d, partition=DAY, demo=True)
                    item = dict(run="fixture", files=manifest(files))
                    result = binding(state, item) | dict(source="fixture", engine_version="mock",
                        executed_at="2026-01-15T00:00:00Z", actual={"invalid_keys": 0})

                    def evidence(number):
                        return files | {"results.json": data(result).replace(
                            b'"invalid_keys": 0', ('"invalid_keys": ' + number).encode())}

                    for value in (mismatch, "true", "NaN", "Infinity"):
                        with self.assertRaises(ValueError):
                            check_evidence(evidence(value), state, item)
                    check_evidence(evidence(equivalent), state, item)

    def test_validation_rejects_extra_scripts_without_losing_security_findings(self):
        for d in ENGINES:
            files = {n: (BASE / d / n).read_bytes() for n in ("checks.sql", "assertions.json")}
            for name, sql in (("other.sql", b"SELECT 2 AS x"), ("nested/CHECKS.SQL", b"SELECT 3 AS y"),
                              ("nested/write.SQL", b"INSERT INTO t SELECT 2 AS x")):
                result = preview(ROOT, files | {name: sql}, "data_validation", True, "", DAY, d)
                self.rejected(result, "validation_scope")
                self.assertEqual(result["pairing"], "rejected")
                if b"INSERT" in sql:
                    self.assertIn("SEC001", {i["code"] for i in result["issues"]})

    def rejected(self, result, check):
        self.assertTrue(result["blocked"], result)
        self.assertFalse(result["executed"])
        issues = [i for i in result["issues"] if i["check"] == check]
        self.assertTrue(issues, result)
        for issue in issues:
            self.assertTrue(all(issue[k] for k in ("file", "evidence", "impact", "suggestion")))
            self.assertEqual(issue["severity"], "block")
            if check in {"dictionary", "assertions"}:
                self.assertTrue(issue["position"])
                self.assertEqual(result["pairing"], "rejected")

    def test_dual_templates(self):
        for d in ENGINES:
            folder = BASE / d
            for result in (design(d), development(d, (folder / (TABLE + ".sql")).read_bytes()),
                           validation(d, (folder / "checks.sql").read_bytes(),
                                      (folder / "assertions.json").read_bytes())):
                self.assertEqual(result["issues"], [])
                self.assertEqual(result["manual"], ["MOD002", "MOD003"])
                self.assertEqual(result["execution_required"], ["DQ001", "DQ002", "DQ003"])
                self.assertFalse(result["executed"])

    def test_v11_typed_dictionary_and_forty_outputs(self):
        root = ROOT / "examples/agent_order"
        ds, val = root / "02_design", root / "05_validation"
        plan = json.loads((val / "assertions.json").read_bytes())
        self.assertEqual(len(plan), 40)
        for result in (design("spark", (ds / "dictionary.json").read_bytes(), (ds / "schema.sql").read_bytes()),
                       validation("spark", (val / "checks.sql").read_bytes(), plan)):
            self.assertEqual(result["pairing"], "checked")
            self.assertFalse(result["blocked"], result)

    def test_dictionary_coverage_order_and_partition(self):
        table = DICT["tables"][TABLE]
        cols = table["columns"]
        for bad in ({"tables": {}}, {"tables": {TABLE: table, "extra": table}},
                    {"tables": {TABLE: []}}, {"tables": {TABLE: dict(table, partition="other")}},
                    *({"tables": {TABLE: dict(table, columns=c)}} for c in
                      [cols[:-1], cols + cols, cols[::-1], [cols[0]] * 3, [None] * 3])):
            self.rejected(design("hive", bad), "dictionary")

    def test_precision_type_and_size(self):
        for d in ENGINES:
            schema = (BASE / d / "schema.sql").read_bytes()
            for kind, label, valid in (("DECIMAL(18,0)", "decimal(18, 0)", True),
                                       ("DECIMAL(18,0)", "DECIMAL(17,0)", False),
                                       ("DECIMAL(18,0)", "DECIMAL(18,1)", False),
                                       ("DECIMAL(39,0)", "DECIMAL(39,0)", False),
                                       ("DECIMAL(2,3)", "DECIMAL(2,3)", False),
                                       ("BIGINT", "INT", False), ("CHAR(4)", "CHAR(4)", True),
                                       ("VARCHAR(10)", "VARCHAR(11)", False),
                                       ("BIGINT", "BIGINT /* hidden_marker */", False)):
                doc = deepcopy(DICT)
                doc["tables"][TABLE]["columns"][1]["type"] = label
                result = design(d, doc, schema.replace(b"DECIMAL(18,0)", kind.encode()))
                if valid:
                    self.assertFalse(result["blocked"], result)
                else:
                    self.rejected(result, "dictionary")
                    issue = result["issues"][-1]
                    self.assertEqual((issue["sql_file"], issue["statement"], issue["position"]),
                                     ("schema.sql", 1, "columns[1].type"))
                    self.assertNotIn("hidden_marker", json.dumps(result))

    def test_duplicate_keys_not_last_wins(self):
        raw = data(DICT).replace(b'"tables":', b'"tables": {}, "tables":')
        self.rejected(design("hive", raw), "dictionary")
        plan = (BASE / "spark/assertions.json").read_bytes().replace(
            b'"expected":', b'"expected": 99, "expected":')
        self.rejected(validation("spark", b"SELECT 0 AS invalid_keys", plan), "assertions")

    def test_projection_scope_and_sets(self):
        for d in ENGINES:
            plan = (BASE / d / "assertions.json").read_bytes()
            sql = b"WITH t AS (SELECT 0 AS n) SELECT n AS invalid_keys FROM t"
            self.assertFalse(validation(d, sql + b" UNION ALL (SELECT 0 AS invalid_keys)", plan)["blocked"])
            for bad in (b"SELECT * FROM t", b"SELECT t.* AS invalid_keys FROM t", b"SELECT 0",
                        b"SELECT 0 AS bad", sql + b" UNION ALL (SELECT 0 AS other)",
                        sql + b"; SELECT 0 AS INVALID_KEYS", b"SELECT 0 AS invalid_keys, 1 AS extra",
                        b"SELECT 0 AS invalid_keys, 1 AS invalid_keys"):
                self.rejected(validation(d, bad, plan), "assertions")

    def test_multiple_queries_and_metadata(self):
        sql = b"SELECT 0 AS invalid_keys; SELECT 1 AS n"
        plan = json.loads((BASE / "hive/assertions.json").read_bytes())
        plan["n"] = dict(plan["invalid_keys"], query="Q02", expected=1)
        self.assertFalse(validation("hive", sql, plan)["blocked"])
        self.rejected(validation("hive", sql.split(b";")[0], plan), "assertions")
        for change in (dict(query="Q01"), dict(engine="spark"), dict(partition="wrong"),
                       dict(tolerance=False), dict(tolerance=1), dict(compare="ne"),
                       dict(expected=[]), dict(script="other.sql"), dict(purpose="")):
            bad = dict(plan, n=plan["n"] | change)
            self.rejected(validation("hive", sql, bad), "assertions")

    def test_scope_modifiers_and_init(self):
        for d in ENGINES:
            etl = (BASE / d / (TABLE + ".sql")).read_bytes()
            for name in ("init.sql", "nested/INIT.SQL", "second.sql"):
                self.rejected(development(d, etl, **{name: etl}), "write_scope")
            self.rejected(development(d, etl + b"\n" + etl), "write_scope")
            for target in (b"x.db.dwd_trade_payment", b"`x.db`.dwd_trade_payment"):
                schema = (BASE / d / "schema.sql").read_bytes().replace(TABLE.encode(), target)
                self.rejected(design(d, ddl=schema), "write_scope")
            self.rejected(development(d, etl.replace(TABLE.encode(), b"other.dwd_trade_payment")), "DEV001")
            self.rejected(development(d, etl.replace(b"payment_id,", b"* AS payment_id,")), "DEV001")
            self.rejected(development(d, b"INSERT INTO dwd_trade_payment REPLACE WHERE dt='x' "
                                         b"SELECT payment_id FROM ods_payment_info",
                                      b"CREATE TABLE dwd_trade_payment (payment_id STRING)"), "write_scope")

    def test_partial_is_explicit_and_submit_needs_pair(self):
        files = {"schema.sql": (BASE / "hive/schema.sql").read_bytes()}
        result = preview(ROOT, files, "model_design", True, "", DAY, "hive")
        self.assertEqual(result["pairing"], "not_provided")
        with self.assertRaisesRegex(ValueError, "附件"):
            run(files, {"current_stage": "model_design"}, {})
        with self.assertRaisesRegex(ValueError, "附件"):
            run({"checks.sql": b"SELECT 1"}, {"current_stage": "data_validation"}, {})

    def test_manual_and_evidence_cannot_disappear(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            enterprise_guard.copy_public(ROOT, root, "config", "templates", "examples/order_payment")
            path = root / "config/quality_rules.toml"
            raw = path.read_bytes()
            for old, new in ((b'"MOD002", ', b""), (b'"DQ001", ', b""),
                             (b'"high"', b'"warning"')):
                path.write_bytes(raw.replace(old, new, 1))
                with self.assertRaisesRegex(ValueError, "14"):
                    check_framework.check(root)

    def test_cli_paired(self):
        base = BASE / "hive"
        for args, expected in (([base / "schema.sql", "--stage", "model_design", "--dictionary",
                                 BASE / "dictionary.json"], 0),
                               ([base / "checks.sql", "--assertions", base / "assertions.json"], 0),
                               ([base / "checks.sql", "--assertions", BASE / "spark/assertions.json"], 1)):
            proc = subprocess.run([sys.executable, "-m", "validators", *args, "--dialect", "hive",
                                   "--demo", "--partition", DAY], cwd=ROOT, capture_output=True, timeout=30)
            self.assertEqual(proc.returncode, expected, proc.stderr)
            self.assertFalse(json.loads(proc.stdout)["executed"])
