"""仅用于虚构广告 Hive 设计。固定材料给出命名边界，交付文件不能自授词根。"""
import json
from datetime import date, timedelta

from scripts.enterprise_guard import AD_DIR, verified_ad_bytes
from validators import artifact_checker
from validators.contracts import document
from .state import ensure

# 只限定本演练的可判定语义。业务说明、设计取舍和执行证据仍须人工审核。
BRIDGE = "dwd_ad_attribution_di"
DWS = "dws_ad_creative_di"
ADS = "ads_ad_performance_di"
ARRIVALS = {f"dwd_ad_{k}_di": f"ods_ad_{k}.arrived" for k in ("click", "conversion", "attribution")}
GRAINS = {
    "dim_ad_campaign_df": "每账户、计划、快照日一条日末唯一有效版本",
    "dim_ad_creative_df": "每账户、创意、快照日一条日末唯一有效版本",
    "dwd_ad_impression_di": "每账户、曝光事件号一条去重曝光",
    "dwd_ad_click_di": "每账户、点击事件号一条去重点击",
    "dwd_ad_conversion_di": "每账户、行动号一条截止可见的最新修订",
    BRIDGE: "每账户、行动号、最新修订、规则、点击触点一条合格份额",
    "dwd_ad_billing_di": "每账户、动作流水号一条独立记账动作",
    DWS: "每账户、计划、创意、媒体、广告位、效果日一条效果分量记录",
    ADS: "每账户、计划、创意、效果日一条效果分量记录",
}
MEASURES = {
    "impression_count": "独立计数 q1/valid 去重曝光",
    "click_count": "独立计数 q1/valid 去重点击，保留孤立点击",
    "invalid_click_count": "独立计数 q1/invalid 去重点击",
    "weight_ppm": "按账户及点击键关联合格份额，按点击日累加原始 ppm，不限制汇总为百万",
}
BRIDGE_RULE = (
    "仅 arrived < C，按账户、行动、修订、规则、触点跨批去重。只取同账户最新行动修订 r1，"
    "每触点唯一匹配 q1/valid 点击 t，t ≤ 行动 < t+24h。整组正整数份额恰合计 1000000 ppm。"
    "行动修订、所有点击和份额首次送达的最大值 T 须小于每个 t+48h，达界整组待授权。"
    "冲突、残缺或资格异常整组隔离，不归一。按行动日存，按点击日贡献。"
)
FIELD_RULES = {
    **{t + ".arrived": "完整业务键同载荷跨批跨日取最早 arrived，异值隔离，参与整组首次齐备时间 T"
       for t in ARRIVALS},
    BRIDGE + ".weight_ppm": "整组通过 r1 窗口、资格、送达和权重核验后保留触点原始正整数 ppm",
    BRIDGE + ".dt": "按对应最新行动的 UTC 行动日分区",
    **{DWS + "." + k: v + "，缺证、阻断或越界置 NULL" for k, v in MEASURES.items()},
    **{ADS + "." + k: f"逐分量核齐互斥子组后合计 {DWS}.{k}，缺证、阻断或越界置 NULL"
       for k in MEASURES},
}
EXTRA_EDGES = {
    **{t + ".arrived": [source] for t, source in ARRIVALS.items()},
    BRIDGE + ".weight_ppm": [
        "ods_ad_attribution.arrived", "dwd_ad_conversion_di.arrived", "dwd_ad_click_di.arrived",
        "dwd_ad_conversion_di.event_time", "dwd_ad_click_di.event_time",
        "dwd_ad_click_di.quality", "dwd_ad_click_di.quality_version"],
    DWS + ".impression_count": ["dwd_ad_impression_di.quality_version"],
    DWS + ".click_count": ["dwd_ad_click_di.quality_version"],
    DWS + ".invalid_click_count": ["dwd_ad_click_di.quality_version"],
    DWS + ".weight_ppm": [BRIDGE + ".account_id", "dwd_ad_click_di.account_id",
                         "dwd_ad_click_di.quality", "dwd_ad_click_di.quality_version", "dwd_ad_click_di.dt"],
}


def contract(state):
    """设计期声明，不能用作已执行清单、质量实测或回补许可。"""
    analysis = state["stages"]["requirement_analysis"]
    design = state["stages"]["model_design"]
    day = date.fromisoformat(state["partition"])
    days = [(day + timedelta(days=i)).isoformat() for i in range(4)]
    return {
        "requirement": state["id"], "analysis_run": analysis["run"], "design_run": design["run"],
        "mode": "design_only", "timezone": "UTC", "visibility": "arrived < cutoff",
        "observations": [{"cutoff": days[i] + "T00:00:00Z", "business_days": days[:i]} for i in range(1, 4)],
        "unit_key": ["run_id", "cutoff", "target", "dt"],
        "binding": ["requirement", "analysis_run", "design_run", "script_sha256", "manifest_sha256",
                    "source_sha256", "evidence_version"],
        "backfill": "authorized_new_run_replace_old_and_new_days",
        "attribution": {"rule": "r1", "window": "[0h,24h)", "ready": "T < min(click_time + 48h)",
                        "day_close": "cutoff >= next_midnight + 48h AND complete AND unblocked",
                        "group_ppm": 1000000, "bridge_days_for_click": [0, 1], "click_days_for_action": [-1, 0]},
        "evidence_key": ["run_id", "cutoff", "result", "dt", "grain_key", "measure"],
        "evidence_fields": ["source_receipts", "completeness", "window", "status", "reason",
                            "components", "evidence_version", "manifest_sha256"],
        "results": {
            "performance": ["dt", "account_id", "campaign_id", "creative_id"],
            "conversion": ["dt", "account_id"],
            "budget": ["dt", "account_id", "campaign_id", "currency_code"],
            "billing": ["dt", "account_id", "currency_code"],
        },
        "billing": {"unit": "micros", "tolerance": 0, "net": "charge - refund - reversal",
                    "allocation": "none", "storage": "logical"},
    }


def check_ddl(raw, tables):
    # 共用检查已验证类型、列序与安全策略。额外比对 AST，拒绝非 ORC 和额外约束等结构漂移。
    import sqlglot
    trees = [tree for tree in sqlglot.parse(raw.decode("utf-8-sig"), read="hive") if tree is not None]
    ensure(len(trees) == len(tables), "广告 DDL 数量不符")
    for tree in trees:
        name = tree.this.this.name
        ensure(name in tables, "广告 DDL 表名不符")
        columns = ", ".join(c["name"] + " " + c["type"] for c in tables[name]["columns"][:-1])
        expected = f"CREATE TABLE {name} ({columns}) PARTITIONED BY (dt STRING) STORED AS ORC"
        ensure(tree == sqlglot.parse_one(expected, read="hive"), "广告 DDL 须为固定 ORC 日期分区结构")


def text(value):
    return isinstance(value, str) and bool(value.strip())


def check(files, state, material):
    ensure(state.get("ad_demo") is True and state["demo"] is True and not state.get("personal")
           and not state["domain"] and state["dialect"] == "hive"
           and state["current_stage"] == "model_design", "非广告演练设计范围")

    def fixed(name):
        path = f"{AD_DIR}/{name}"
        return document(verified_ad_bytes(path, material[path]))

    fixed("sources.json")
    basis = fixed("dictionary.json")["tables"]
    prior = fixed("lineage.json")
    verified_ad_bytes(f"{AD_DIR}/reuse.md", material[f"{AD_DIR}/reuse.md"])
    design = document(files["dictionary.json"])
    lineage = document(files["lineage.json"])
    for doc in (design, lineage):
        ensure(isinstance(doc, dict) and doc.get("scope") == "fictional" and doc.get("status") == "pending"
               and doc.get("domain") == "ads" and doc.get("dialect") == "hive",
               "广告附件须明确为待审的虚构 Hive 广告设计")
        ensure(type(doc.get("version")) is int and doc["version"] == state["stages"]["model_design"]["version"],
               "广告附件版本与当前设计不符")
    header = {"scope", "status", "domain", "dialect", "version"}
    ensure(design.keys() == header | {"timezone", "constraints", "tables"}
           and design.get("timezone") == "UTC" and text(design["constraints"]), "广告字典范围或时区异常")
    ensure(lineage.keys() == header | {"parameter", "notation", "columns", "rules", "controls", "contract"}
           and text(lineage["notation"]) and isinstance(lineage["parameter"], dict)
           and lineage["parameter"].keys() == {"$.snapshot_day"} and text(lineage["parameter"]["$.snapshot_day"]),
           "广告血缘附件范围或参数异常")
    # 防止 JSON true/false 或小数与整数相等，也不允许额外的执行、审批字段。
    try:
        matched = json.dumps(lineage.get("contract"), sort_keys=True) == json.dumps(contract(state), sort_keys=True)
    except TypeError:
        matched = False
    ensure(matched, "广告运行、证据或消费契约与本轮不符")
    tables = design.get("tables")
    ensure(isinstance(tables, dict) and tables.keys() == basis.keys(), "广告演练目标表集合不符")
    names = set(basis)
    expected = prior["columns"]
    for target, edges in EXTRA_EDGES.items():
        expected.setdefault(target, []).extend(edges)
    for table, ref in basis.items():
        entry = tables[table]
        ensure(isinstance(entry, dict) and entry.keys() == ref.keys() and entry.get("key") == ref["key"]
               and entry.get("grain") == GRAINS[table] and entry.get("calendar") == ref["calendar"]
               and entry.get("partition") == "dt", "广告表缺少粒度、业务键或日期分区")
        cols = entry.get("columns")
        baseline = [(c["name"], c["type"]) for c in ref["columns"]]
        ensure(isinstance(cols, list) and all(isinstance(c, dict) and c.keys() == ref["columns"][0].keys()
               and type(c.get("nullable")) is bool
               and text(c.get("description")) for c in cols), "广告字段需声明可空性和含义")
        nullable = {c["name"] for c in ref["columns"] if c["nullable"]}
        if table in (DWS, ADS):
            nullable.update(MEASURES)
        if table in ARRIVALS:
            baseline.insert(-1, ("arrived", "TIMESTAMP"))
        ensure([(c.get("name"), c.get("type")) for c in cols] == baseline,
               "广告演练目标列名、列序或类型超出固定范围")
        ensure(all(c["nullable"] == (c["name"] in nullable) for c in cols), "广告字段可空性不符")
        names.update(k for k, _ in baseline)

    columns, rules, controls = (lineage.get(k) for k in ("columns", "rules", "controls"))
    ensure(all(isinstance(v, dict) for v in (columns, rules, controls))
           and columns.keys() == rules.keys() == expected.keys() and controls.keys() == basis.keys(),
           "广告字段血缘、转换和表控制范围须完整")
    ensure(all(rules[k] == rule for k, rule in FIELD_RULES.items()), "广告关键字段转换规则不符")
    for table, ref in prior["controls"].items():
        control = controls[table]
        ensure(isinstance(control, dict) and control.keys() == {"sources", "rule"}
               and text(control.get("rule")), "缺少表级控制规则")
        if table == BRIDGE:
            ensure(control["rule"] == BRIDGE_RULE, "归因资格、窗口或整组约束不符")
            ref["sources"].extend(["dwd_ad_click_di.arrived", "dwd_ad_conversion_di.arrived"])
        check_sources(control.get("sources"), ref["sources"])
        for target, direct in expected.items():
            if target.startswith(table + "."):
                ensure(text(rules[target]), "缺少字段转换规则")
                check_sources(columns[target], direct)

    # 适配共用检查器的只读内存输入。绝不写入目录、知识库或正式规则快照。
    roots = {token: "限本次虚构广告设计" for name in names for token in name.split("_")}
    scope = "example:ads"
    local = dict(material)
    local["catalog/ad_demo_names"] = json.dumps(dict(id="ad_demo_names", category="标准词根",
        version="1", scope=scope, path="ad_demo_names.json")).encode()
    local["knowledge/ad_demo_names@1"] = json.dumps(dict(scope=scope, roots=roots)).encode()
    result = artifact_checker.run(files, state, local)
    if not result["blocked"]:
        check_ddl(files["schema.sql"], tables)
    result["naming_scope"] = scope
    result["lineage_columns"] = len(expected)
    return result


def check_sources(actual, required):
    ensure(isinstance(actual, list) and all(text(v) for v in actual) and len(set(actual)) == len(actual)
           and set(required) == set(actual), "广告血缘缺失直接来源或引用越界")
