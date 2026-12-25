import json
import subprocess
import sys
import tomllib
import unittest
from unittest.mock import patch

from validators import artifact_checker as gate
from validators import hook
from workflow.engine import ROOT

SAMPLE = ROOT / "examples/sql_checks"
DDL = (SAMPLE / "schema.sql").read_bytes()
ETL = (SAMPLE / "payment.sql").read_bytes()
DAY = "2026-01-15"


def check(sql, stage="data_validation", dialect="spark", demo=True, schema=None):
    filename = "schema.sql" if stage == "model_design" else "test.sql"
    return gate.preview(ROOT, {filename: sql.encode() if isinstance(sql, str) else sql},
                        stage, demo, "", DAY, dialect, schema)


def codes(result):
    return {issue["code"] for issue in result["issues"]}


class StaticTests(unittest.TestCase):
    def test_both_dialects(self):
        for engine in ("hive", "spark"):
            result = check(ETL, "model_development", engine, schema=DDL)
            self.assertEqual(result["issues"], [])
            self.assertFalse(result["executed"])
            self.assertEqual(len(result["execution_required"]), 3)
            self.assertEqual(check((SAMPLE / "checks.sql").read_bytes(), dialect=engine,
                                   schema=DDL)["issues"], [])

    def test_spark_storage_and_hive_mismatch(self):
        sql = "CREATE TABLE dim_user (user_id STRING) USING PARQUET"
        self.assertFalse(check(sql, "model_design")["blocked"])
        self.assertIn("SQL001", codes(check(sql, "model_design", "hive")))

    def test_syntax_and_comments(self):
        for dialect in ("spark", "hive"):
            for sql in ("-- empty", "SELECT FROM t", "SELECT a, FROM t", "SELECT (",
                        "SELECT payment_id FROM", "SELECT 1; SELECT * FROM x WHERE"):
                self.assertIn("SQL001", codes(check(sql, dialect=dialect)), sql)
            self.assertEqual(codes(check("SELECT 'DROP TABLE x' AS msg; -- DELETE FROM t", dialect=dialect)), set())

    def test_read_only_and_no_command_fallback(self):
        for sql in ("DROP TABLE ods_payment_info", "TRUNCATE TABLE t", "SET x=1", "ADD JAR 'file'",
                    "SELECT 1; DELETE FROM t", "ALTER TABLE x RENAME TO y", "LOAD DATA INPATH 'a' INTO TABLE t",
                    "SELECT reflect('demo','x')", "SELECT TRANSFORM(a) USING 'mock' FROM t",
                    "SELECT * FROM parquet.`/file`", "INSERT OVERWRITE DIRECTORY '/test' SELECT 1",
                    "INSERT INTO dwd_trade_payment SELECT payment_id FROM ods_payment_info"):
            self.assertTrue(check(sql)["blocked"], sql)

    def test_diagnostics_no_literal(self):
        for sql in ("SELECT 'private-example' FROM", "ADD JAR 'private-example'"):
            result = check(sql)
            self.assertTrue(result["blocked"])
            self.assertNotIn("private-example", json.dumps(result))

    def test_table_columns_and_roots(self):
        for text, code in (("CREATE TABLE foo (user_id STRING)", "NAM001"),
                           ("CREATE TABLE dim_user (user__id STRING)", "NAM002"),
                           ("CREATE TABLE dim_user (unknown_code STRING)", "NAM002"),
                           ("CREATE TABLE dim_user (user_id STRING, USER_ID INT)", "NAM002"),
                           ("CREATE TABLE dim_user (user_id STRING) LOCATION '/x'", "SEC001")):
            self.assertIn(code, codes(check(text, "model_design")), text)
        self.assertIn("NAM002", codes(check(DDL, "model_design", demo=False)))

    def test_no_full_or_dynamic_overwrite(self):
        for part in ("", "PARTITION(dt)", "PARTITION(dt='2026-01-16')", "PARTITION(dt='2026-01-15',x='1')"):
            sql = f"INSERT OVERWRITE TABLE dwd_trade_payment {part} SELECT payment_id, amount_cents FROM ods_payment_info"
            self.assertIn("SEC001", codes(check(sql, "model_development", schema=DDL)))

    def test_design_alignment(self):
        for sql in (ETL.replace(b"payment_id, amount_cents", b"amount_cents, payment_id"),
                    ETL.replace(b"dwd_trade_payment", b"dim_user"),
                    ETL.replace(b"payment_id, amount_cents", b"*"),
                    ETL.rstrip(b";\n") + b" UNION ALL SELECT amount_cents, payment_id FROM ods_order_info"):
            self.assertIn("DEV001", codes(check(sql, "model_development", schema=DDL)))

    def test_cte_and_reversed_layer(self):
        sql = "WITH t AS (SELECT payment_id, amount_cents FROM {}) " + ETL.decode().replace("ods_payment_info", "t")
        good = check(sql.format("ods_payment_info"), "model_development", schema=DDL)
        self.assertFalse(good["blocked"], good)
        for table in ("ads_trade_overview_di", "dwd_trade_payment", "unclassified"):
            self.assertIn("MOD001", codes(check(sql.format(table), "model_development", schema=DDL)))

    def test_cycle(self):
        ddl = b"CREATE TABLE dwd_trade_order (user_id STRING); CREATE TABLE dwd_trade_payment (user_id STRING)"
        sql = ("INSERT INTO dwd_trade_order SELECT user_id FROM dwd_trade_payment; "
               "INSERT INTO dwd_trade_payment SELECT user_id FROM dwd_trade_order")
        self.assertIn("MOD001", codes(check(sql, "model_development", schema=ddl)))

    def test_order_example_dependency(self):
        sql = "INSERT INTO dws_trade_user_di SELECT user_id FROM ods_order_info"
        ddl = b"CREATE TABLE dws_trade_user_di (user_id STRING)"
        self.assertFalse(check(sql, "model_development", schema=ddl)["blocked"])
        self.assertIn("MOD001", codes(check(sql.replace("ods_order_info", "ods_payment_info"),
                                             "model_development", schema=ddl)))

    def test_filters_are_scoped(self):
        self.assertIn("SQL003", codes(check("SELECT COUNT(*) FROM dwd_trade_payment", schema=DDL)))
        sql = "SELECT p.* FROM dwd_trade_payment p JOIN ods_order_info o ON p.payment_id=o.order_id WHERE o.dt='x'"
        self.assertEqual(codes(check(sql, schema=DDL)), {"SQL002", "SQL003"})
        self.assertEqual(codes(check(sql.replace("o.dt", "p.dt"), schema=DDL)), {"SQL002"})
        self.assertEqual(codes(check("SELECT COUNT(*) FROM ods_payment_info")), set())

    def test_cartesian_risk(self):
        for join in ("CROSS JOIN b", "JOIN b", "JOIN b ON 1=1", "JOIN b ON a.id=a.id", ", b"):
            result = check("SELECT * FROM a " + join)
            self.assertIn("SQL004", codes(result))
            self.assertFalse(result["blocked"])
        self.assertFalse(codes(check("SELECT COUNT(*) FROM a JOIN b ON a.id=b.id")))

    def test_join_must_link_sides_in_one_predicate(self):
        for dialect in ("hive", "spark"):
            for on in ("a.id=a.id AND b.id=b.id", "a.id=1 AND b.id=1", "a.id=c.id AND b.id=1"):
                sql = "SELECT COUNT(*) FROM a JOIN b ON " + on
                self.assertIn("SQL004", codes(check(sql, dialect=dialect)))
            sql = "SELECT COUNT(*) FROM a JOIN b ON b.id=a.id JOIN c ON (b.id=c.id AND c.id>0)"
            self.assertFalse(codes(check(sql, dialect=dialect)))

    def test_partition_literal_must_belong_to_outer_filter(self):
        prefix = "SELECT COUNT(*) FROM dwd_trade_payment p WHERE "
        for term in ("p.dt IN (SELECT dt FROM x WHERE x.id=1)", "NOT (p.dt='x')",
                     "p.dt = COALESCE(p.dt, 'x')"):
            self.assertIn("SQL003", codes(check(prefix + term, schema=DDL)))
        for term in ("p.dt IN ('x','y')", "p.dt BETWEEN 'x' AND 'y'", "(p.dt='x' AND p.id=1)"):
            self.assertFalse(codes(check(prefix + term, schema=DDL)))

    def test_file_completeness(self):
        for files in ({"test.py": b"pass"}, {"file.json": b"{"}, {"a.sql": b"SELECT 1", "A.SQL": b"SELECT 2"},
                      {"a.md": b"\x00"}, {"a.md": b"  "}, {"a.md": b"\xff"}):
            with self.assertRaises(ValueError):
                gate.check_files(files)

    def test_version_lock(self):
        expected = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["dependencies"][0]
        self.assertEqual((ROOT / "requirements.txt").read_text(encoding="utf-8").split()[0], expected)
        with patch("sqlglot.__version__", "other"), self.assertRaisesRegex(ValueError, "版本"):
            check("SELECT 1")

    def test_cli_exit_codes(self):
        for args, code in ((["checks.sql"], 0), (["schema.sql"], 1), (["absent.sql"], 2)):
            proc = subprocess.run([sys.executable, "-m", "validators", str(SAMPLE / args[0])],
                                  cwd=ROOT, capture_output=True, timeout=20)
            self.assertEqual(proc.returncode, code, proc.stderr)


class HookTests(unittest.TestCase):
    def test_client_and_normal_commands(self):
        for command in ("hive -e query", "echo hi | mysql", "cd dir && /bin/beeline -u private-example",
                        r'& "C:\Program Files\spark-sql.cmd" -e demo', 'spark-submit job.py'):
            event = dict(hook_event_name="PreToolUse", tool_name="Bash", tool_input={"command": command})
            action = hook.response(event)["hookSpecificOutput"]
            self.assertEqual(action["permissionDecision"], "deny")
            self.assertNotIn("private-example", str(action))
        for command in ("git status", "python -m validators checks.sql", "cat docs/hive.md", "echo /bin/hive"):
            event["tool_input"]["command"] = command
            self.assertEqual(hook.response(event), {})

    def test_hook_json_and_stdio(self):
        path = ROOT / ".codex/hooks.json"
        if not path.exists():
            self.skipTest("当前副本未安装可选 Hook")
        config = json.loads(path.read_bytes())
        entry = config["hooks"]["PreToolUse"][0]["hooks"][0]
        for field in ["command", "commandWindows"]:
            self.assertIn("validators/hook.py", entry[field])
        event = dict(hook_event_name="PreToolUse", tool_name="Bash", tool_input={"command": "hive -e test"})
        proc = subprocess.run([sys.executable, "-I", str(ROOT / "validators/hook.py")],
                              input=json.dumps(event).encode(), capture_output=True, timeout=10)
        self.assertEqual(json.loads(proc.stdout)["hookSpecificOutput"]["permissionDecision"], "deny")
