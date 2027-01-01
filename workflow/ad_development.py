"""固定虚构广告演练的开发交付。只在内存展开静态检查单元，不提供执行入口。"""
import json
from datetime import date, timedelta

import sqlglot
from sqlglot import exp
from sqlglot.optimizer.qualify import qualify
from sqlglot.optimizer.scope import traverse_scope

from validators import artifact_checker, layer_checker
from validators.contracts import document
from . import ad_design, artifacts
from .state import WorkflowError, ensure


# 仅兼容由设计入口升级到开发入口这一对文件版本。其他规则逐字节核对，
# 仍由工作流检查已审版本、全部快照、冻结文件并重算设计报告。
UPGRADE = {
    "workflow/engine.py": ("e08c882154998aa9c450f943099633d4b98fa9d42b4385ff843aada4aa617a2c",
                           "08d7f48776cc76f7d535fdddd6d7a8443a7662f9712bae1f6f425dc804963520"),
    "workflow/artifacts.py": ("4d4f3e7660630b431afa1cbe5feffb9e66f10bbe81f2fc12a0a3a4405d0a8be7",
                              "d2bf90d8f94d0a7e722d777984232a20e83a0d995e5ee8c9c17632c38d3a7667"),
}


def compatible_design(previous, current):
    actual = artifacts.manifest(current)
    return (all((previous.get(k), actual.get(k)) == pair for k, pair in UPGRADE.items())
            and previous | {k: pair[1] for k, pair in UPGRADE.items()} == actual)


SCOPE = "dwd_ad_evidence_scope"  # 同版回执与异常范围的只读逻辑投影，不建表
TARGETS = tuple(ad_design.GRAINS)
ODS = {"ods_ad_" + k for k in ("campaign", "creative", "impression", "click", "conversion",
                               "attribution", "billing")}
INPUTS = {
    "dim_ad_campaign_df": {"ods_ad_campaign"},
    "dim_ad_creative_df": {"ods_ad_creative"},
    "dwd_ad_impression_di": {"ods_ad_impression"},
    "dwd_ad_click_di": {"ods_ad_click"},
    "dwd_ad_conversion_di": {"ods_ad_conversion"},
    "dwd_ad_billing_di": {"ods_ad_billing"},
    ad_design.BRIDGE: {"dwd_ad_click_di", "dwd_ad_conversion_di", "ods_ad_attribution", "ods_ad_click"},
    ad_design.DWS: {"dwd_ad_impression_di", "dwd_ad_click_di", ad_design.BRIDGE, SCOPE},
    ad_design.ADS: {ad_design.DWS},
    "performance": {ad_design.ADS, SCOPE},
    "conversion": {"dwd_ad_conversion_di", SCOPE},
    "budget": {"dim_ad_campaign_df", SCOPE},
    "billing": {"dwd_ad_billing_di", SCOPE},
}
OUTPUTS = {
    "performance": ["impression_count", "click_count", "invalid_click_count", "weight_ppm",
                    "ctr_num", "ctr_den", "cvr_num", "cvr_den", "cvr_status"],
    "conversion": ["conversion_count"],
    "budget": ["budget_micros"],
    "billing": ["charge_micros", "refund_micros", "reversal_micros", "spend_micros"],
}
SQL_FILES = {k + ".sql" for k in INPUTS} | {"init.sql", "diagnostics.sql"}
DELIVERIES = SQL_FILES | {"implementation.md", "schedule.md", "manifest.json"}


def bindings(state):
    for row in ad_design.contract(state)["observations"]:
        last = row["business_days"][-1]
        for day in row["business_days"]:
            d = date.fromisoformat(day)
            yield {"day": day, "last": last, "cutoff": row["cutoff"][:10] + " 00:00:00",
                   "prev": (d - timedelta(days=1)).isoformat(),
                   "bridge_end": min(last, (d + timedelta(days=1)).isoformat()),
                   "run": "preview_" + last.replace("-", "")}


def render(raw, values):
    text = raw.decode("utf-8-sig")
    for key, value in values.items():
        text = text.replace("'@" + key + "@'", "'" + value + "'")
    ensure("@" not in text and "$" not in text and "\x00" not in text, "仅允许约定的整串静态参数")
    return text.encode()


def plan(state, files):
    """可重算的开发清单，预览 ID 永远不是受权运行 ID。"""
    stages = state["stages"]
    dev = stages["model_development"]
    return {
        "mode": "offline_static", "requirement": state["id"], "development_run": dev["run"],
        "upstream": {k: {"run": stages[k]["run"], "files": stages[k]["files"]}
                     for k in ("requirement_analysis", "model_design")},
        "scripts": {name: artifacts.digest(files[name]) for name in sorted(SQL_FILES)},
        "units": [{"preview": v["run"], "cutoff": v["cutoff"][:10] + "T00:00:00Z",
                   "target": t, "dt": v["day"],
                   "sha256": artifacts.digest(render(files[t + ".sql"], v))}
                  for v in bindings(state) for t in INPUTS if t in TARGETS],
    }


def source_columns(material, design):
    # 读取工作流已按固定摘要验证的源契约和已审目标列名。只使用字段存在性。
    sources = document(material["examples/ad_platform/sources.json"])["tables"]
    columns = {t: {c["name"]: c["type"] for c in item["columns"]} for t, item in sources.items()}
    for table, schema in design["checks"]["schemas"].items():
        columns[table] = {c: "UNKNOWN" for c in schema["columns"] + ["dt"]}
    columns[SCOPE] = {k: "STRING" for k in (
        "dt", "run_id", "cutoff", "result_name", "account_id", "campaign_id", "creative_id",
        "media_id", "placement_id", "currency_code")}
    columns[SCOPE].update({k: "INT" for k in (
        "physical_expected", "impression_count_ok", "click_count_ok", "invalid_click_count_ok",
        "weight_ppm_ok", "charge_micros_ok", "refund_micros_ok", "reversal_micros_ok",
        "budget_micros_ok", "conversion_count_ok")})
    return columns


def inspect_scope(name, raw, values, contract, columns=None):
    trees = [t for t in sqlglot.parse(raw.decode(), read="hive") if t is not None]
    ensure(trees and (name in {"init", "diagnostics"} or len(trees) == 1), "脚本语句数量不符")
    found = set()
    for tree in trees:
        allowed = INPUTS.get(name, ODS if name == "init" else ODS | set(TARGETS) | {SCOPE})
        aliases = {cte.alias for cte in tree.find_all(exp.CTE)}
        ensure(not aliases & (ODS | set(TARGETS) | {SCOPE}), "禁止临时别名遮蔽固定表")
        if name in TARGETS:
            ensure(isinstance(tree, exp.Insert) and tree.args.get("overwrite")
                   and isinstance(tree.this, exp.Table) and layer_checker.key(tree.this) == name,
                   "必须按文件名逐表覆盖唯一已审目标")
        else:
            ensure(isinstance(tree, (exp.Select, exp.SetOperation)), "辅助或结果脚本仅允许只读查询")
        if name in OUTPUTS:
            ensure(isinstance(tree, exp.Select) and [c.output_name for c in tree.expressions]
                   == contract["results"][name] + OUTPUTS[name], "结果键或分量不符")
        # selected_sources 不含半连接右表。逐节点核对，不能靠同名来源的另一处检查补位。
        unread = set()
        for table in tree.find_all(exp.Table):
            ensure(not table.db and not table.catalog, "禁止跨库或跨空间引用")
            ensure(table is tree.this or table.name in allowed | aliases, "存在未声明来源")
            if table is not tree.this:
                unread.add(id(table))
        for scope in traverse_scope(tree):
            if not isinstance(scope.expression, exp.Select):
                continue
            selected = scope.selected_sources
            for alias, (ref, source) in selected.items():
                unread.discard(id(ref))
                if not isinstance(source, exp.Table):
                    continue
                found.add(source.name)
                ensure(not layer_checker.lacks_filter(scope.expression, alias, "dt", len(selected) == 1),
                       "广告来源必须直接限定日期")
                def date_filter(p):
                    col = p.this
                    if not (isinstance(col, exp.Column) and col.name == "dt"
                            and (col.table == alias or (not col.table and len(selected) == 1))):
                        return False
                    if source.name in ODS:
                        return isinstance(p, exp.LTE) and p.expression == exp.Literal.string(values["last"])
                    if name == ad_design.DWS and source.name == ad_design.BRIDGE:
                        limits = ("day", "bridge_end")
                    elif name == ad_design.BRIDGE and source.name == "dwd_ad_click_di":
                        limits = ("prev", "day")
                    else:
                        return isinstance(p, exp.EQ) and p.expression == exp.Literal.string(values["day"])
                    return isinstance(p, exp.Between) and all(
                        p.args[k] == exp.Literal.string(values[v]) for k, v in zip(("low", "high"), limits))

                ensure(any(date_filter(p) for p in layer_checker.conjuncts(scope.expression.args["where"].this)),
                       "分区读取边界与截止或跨日依赖不符")
                if source.name in ODS:
                    ensure(any(isinstance(p, exp.LT) and isinstance(p.this, exp.Column)
                               and p.this.name == "arrived" and (p.this.table == alias or
                               (not p.this.table and len(selected) == 1))
                               and (p.expression == exp.Literal.string(values["cutoff"]) or
                                    p.expression == sqlglot.parse_one(
                                        "CAST('" + values["cutoff"] + "' AS TIMESTAMP)", read="hive"))
                               for p in layer_checker.conjuncts(scope.expression.args["where"].this)),
                           "每个 ODS 来源必须直接核验排他截止")
                if source.name == SCOPE:
                    checks = {"dt": values["day"], "run_id": values["run"], "cutoff": values["cutoff"]}
                    if name != "diagnostics":
                        checks["result_name"] = name
                    for field, value in checks.items():
                        ensure(any(isinstance(p, exp.EQ) and isinstance(p.this, exp.Column)
                                   and p.this.name == field and (p.this.table == alias or
                                   (not p.this.table and len(selected) == 1))
                                   and p.expression == exp.Literal.string(value)
                                   for p in layer_checker.conjuncts(scope.expression.args["where"].this)),
                               "证据须绑定运行、日期、截止及结果")
        ensure(not unread, "存在未核实读取范围的表引用，请先用独立查询过滤")
        if columns is not None:
            qualify(tree, dialect="hive", schema=columns, validate_qualify_columns=True)
    if name in INPUTS:
        ensure(found == INPUTS[name], "广告脚本依赖与固定范围不符")
    else:
        ensure(ODS <= found <= (ODS if name == "init" else ODS | set(TARGETS) | {SCOPE}),
               "辅助查询来源越界")
    return found


def check(files, state, material):
    ensure(state.get("ad_demo") is True and state["demo"] is True and not state.get("personal")
           and not state["domain"] and state["dialect"] == "hive" and state["partition"] == "2026-01-01"
           and state["current_stage"] == "model_development", "非广告演练开发范围")
    ensure(files.keys() == DELIVERIES, "广告开发交付清单不完整")
    artifact_checker.check_files(files)
    expected = plan(state, files)
    ensure(document(files["manifest.json"]) == expected, "开发清单与本轮依据、脚本或日期不一致")
    contract = ad_design.contract(state)
    design = state["stages"]["model_design"]
    ensure(design["checks"]["schemas"].keys() == set(TARGETS) and design["checks"]["lineage_columns"] == 77,
           "开发需要完整广告设计")
    # 仅从已核实的固定目标生成临时命名依据。保留共用检查的层次、分区、列序和安全限制。
    scope = "example:ads"
    local = dict(material)
    roots = {part: "虚构广告目标" for t in TARGETS for part in t.split("_")}
    local["catalog/ad_demo_names"] = json.dumps(dict(id="ad_demo_names", category="标准词根",
        version="1", scope=scope, path="ad_demo_names.json")).encode()
    local["knowledge/ad_demo_names@1"] = json.dumps(dict(scope=scope, roots=roots)).encode()
    reports = []
    columns = source_columns(material, design)
    for values in bindings(state):
        batch = {name: render(files[name], values) for name in sorted(SQL_FILES)}
        report = artifact_checker.run(batch, state | {"partition": values["day"]}, local)
        if report["blocked"]:
            return report
        ensure(not report["issues"], "广告开发静态检查存在未解决提醒")
        try:
            for name, raw in batch.items():
                inspect_scope(name[:-4], raw, values, contract, columns)
        except (sqlglot.errors.SqlglotError, RecursionError):
            raise WorkflowError("广告脚本无法可靠识别列或读取范围") from None
        reports.append(report)
    return reports[0] | {"naming_scope": scope, "checked_batches": len(reports),
                         "planned_units": len(expected["units"]), "executed": False,
                         "manifest_sha256": artifacts.digest(files["manifest.json"])}
