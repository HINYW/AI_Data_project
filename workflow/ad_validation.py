"""广告演练验证计划。仅检查本轮静态查询和前序版本，不产生执行结果。"""
from datetime import datetime
import json
import sqlglot
from sqlglot import exp
from sqlglot.optimizer.qualify import qualify
from sqlglot.optimizer.scope import traverse_scope

from scripts import ad_phase7
from validators.contracts import document
from . import ad_design, ad_development, ad_review, approval, artifacts
from .state import WorkflowError, ensure


PLAN_V2 = {
    "workflow/engine.py": "77d9b2fbc682198c5f76552ab4025142be99e6a0d88fca4992ca4ee98cf852f3",
    "workflow/artifacts.py": "381e35825e51b7ec37731b879f5c492d68615a4b96afefb00444ecd553d97e1e",
}
VALIDATION = {
    "workflow/engine.py": "08acb095e58d0b49678d45c56271653318c9969e7c1f6080d9979d2a1c1908b9",
    "workflow/artifacts.py": "6c9cb8481f3734c1b369f5ecca78e104c4520e6e10094997546865a244a66f03",
}


def compatible_upstream(stage, previous, current):
    """每阶段只接受该阶段存在时的完整旧版本对，其他规则不变。"""
    pairs = ad_development.UPGRADE
    versions = [{key: pair[i] for key, pair in pairs.items()} for i in (0, 1)] + [ad_review.REVIEW, PLAN_V2]
    first = {"model_design": 0, "model_development": 1, "quality_review": 2}.get(stage, len(versions))
    return (any(all(previous.get(k) == v for k, v in version.items()) for version in versions[first:])
            and previous | VALIDATION == artifacts.manifest(current))


def fingerprint(obj):
    return artifacts.digest(json.dumps(obj, ensure_ascii=False, sort_keys=True,
                                       separators=(",", ":"), allow_nan=False).encode())


def plan_scope(state, item, dev_files):
    """仅冻结虚构验证的范围。开发清单是静态预览，不能作为执行清单使用。"""
    contract = ad_design.contract(state)
    dev = state["stages"]["model_development"]
    final = contract["observations"][-1]
    run_id = "ads_" + item["run"]
    units = []
    for name, dependencies in sorted(ad_development.INPUTS.items()):
        for values in ad_development.bindings(state):
            if values["last"] != final["business_days"][-1]:
                continue
            sql = ad_development.render(dev_files[name + ".sql"], values | {"run": run_id})
            units.append(dict(name=name, dt=values["day"], reads=sorted(dependencies),
                              script_sha256=artifacts.digest(sql)))
    return {
        **final,
        "unit_plan": units,
        "analysis_sha256": fingerprint(state["stages"]["requirement_analysis"]["files"]),
        "design_sha256": fingerprint(state["stages"]["model_design"]["files"]),
        "requirement": state["id"],
        "analysis_run": contract["analysis_run"],
        "design_run": contract["design_run"],
        "development_run": dev["run"],
        "development_manifest_sha256": dev["files"]["manifest.json"],
        "script_sha256": fingerprint({name: dev["files"][name] for name in ad_development.SQL_FILES}),
        "source_sha256": item["rules"]["examples/ad_platform/input.json"],
        "rules_sha256": fingerprint(item["rules"]),
        "evidence_version": "ads-v1-" + item["run"],
        "run_id": run_id,
        "space_id": "isolated_" + item["run"],
        "engine_version": "3.1.2",
        "targets": sorted(ad_development.TARGETS),
        "results": sorted(contract["results"]),
    }


def binding(state, item, dev_files):
    plan = plan_scope(state, item, dev_files)
    return approval.binding(state, item) | plan | {"manifest_sha256": fingerprint(plan)}


def _typed_equal(a, b):
    if type(a) is not type(b):
        return False
    if isinstance(b, list):
        return len(a) == len(b) and all(_typed_equal(x, y) for x, y in zip(a, b))
    if isinstance(b, dict):
        return a.keys() == b.keys() and all(_typed_equal(a[k], v) for k, v in b.items())
    return a == b


def check_receipts(files, state, item, rules):
    """按受控计划核对七源、末截止所有单元及四类逐键输出。没有远程执行入口。"""
    try:
        result = document(files["results.json"])
    except RecursionError:
        raise WorkflowError("广告回传嵌套过深") from None
    # engine 在进入回传分支前已按当前批准的交付原件重新计算并核对本轮绑定。
    bound = item["result_binding"]
    extra = {"source", "executed_at", "actual", "source_receipts", "units", "consumption"}
    ensure(isinstance(result, dict) and result.keys() == bound.keys() | extra
           and all(_typed_equal(result.get(k), v) for k, v in bound.items()),
           "广告回传与冻结计划不符")
    ensure(isinstance(result["executed_at"], str), "广告回传时间不符")
    stamp = datetime.fromisoformat(result["executed_at"])
    ensure(stamp.tzinfo and stamp >= datetime.fromisoformat(bound["cutoff"]), "回传时间早于统计截止或缺时区")
    raw = rules["examples/ad_platform/input.json"]
    ensure(artifacts.digest(raw) == bound["source_sha256"], "输入快照不符")
    rows = document(raw)["rows"]
    expected_sources = {k: fingerprint(v) for k, v in rows.items()}
    ensure(result.get("source_receipts") == expected_sources, "七源回执缺失或错版")
    snapshot = ad_phase7.replay(rows, bound["cutoff"])
    planned = {(u["name"], u["dt"]): u for u in bound["unit_plan"]}
    common = {k: bound[k] for k in ("run_id", "space_id", "cutoff", "manifest_sha256",
                                     "evidence_version", "source_sha256", "engine_version")}
    for field, category in (("units", "targets"), ("consumption", "results")):
        remaining = {(name, dt) for name in bound[category] for dt in bound["business_days"]}
        entries = result.get(field)
        ensure(isinstance(entries, list) and len(entries) == len(remaining), "回传单元数量不完整")
        for entry in entries:
            ensure(isinstance(entry, dict), "单元回执格式不符")
            name, dt = entry.get("name"), entry.get("dt")
            ensure(isinstance(name, str) and isinstance(dt, str) and (name, dt) in remaining,
                   "单元重复、目标或日期越界")
            remaining.remove((name, dt))
            header = planned[name, dt] | common | {"status": "SUCCESS"}
            payload = {"row_count", "partition_keys_sha256"} if field == "units" else {"rows"}
            ensure(entry.keys() == header.keys() | payload and all(_typed_equal(entry[k], v) for k, v in header.items()),
                   "回传混入失败单元、其他来源、脚本、读取范围或批次")
            if field == "units":
                count = entry.get("row_count")
                keys = ad_phase7.partition_keys(snapshot, name, dt)
                ensure(type(count) is int and count == len(keys)
                       and entry.get("partition_keys_sha256") == fingerprint(keys),
                       "分区回执行数或逻辑键摘要不符")
            else:
                fields = ad_design.contract(state)["results"][name]
                wanted = ad_phase7.expected_output(snapshot, name, dt, fields)
                ensure(_typed_equal(entry.get("rows"), wanted), "消费结果键、精确分量或状态不符")


EFFECT_COLUMNS = ["performance_" + s for s in ("impressions", "clicks", "invalid", "credit",
                                               "ctr_above_one", "cvr_den")]


def check_dates(query, name, days, cutoff, effect_day):
    """固定样本只允许已声明的读表谓词。按 Hive AST 比较，不按文本匹配。"""
    if effect_day:
        ensure(name == ad_design.ADS, "广告验证单日范围仅用于效果键")
        predicate = (f"dt = '{days[0]}' AND account_id = 'A' "
                     "AND campaign_id = 'P' AND creative_id = 'X'")
    else:
        predicate = f"dt BETWEEN '{days[0]}' AND '{days[-1]}'"
        if name in ad_development.ODS:
            predicate += f" AND arrived < CAST('{cutoff[:10]} 00:00:00' AS TIMESTAMP)"
    where = query.args.get("where")
    ensure(where and where.this == sqlglot.parse_one(predicate, read="hive"),
           "广告验证日期范围、效果键或排他截止不符")


def check_sources(raw, state, rules):
    """每个物理读表节点必须来自七源或九表，不能由其他分支代替分区检查。"""
    columns = ad_development.source_columns(rules, state["stages"]["model_design"])
    columns.pop(ad_development.SCOPE)
    final = ad_design.contract(state)["observations"][-1]
    try:
        for tree in sqlglot.parse(raw.decode("utf-8-sig"), read="hive"):
            if tree is None:
                continue
            pending = {id(t) for t in tree.find_all(exp.Table)}
            ensure(pending, "广告验证须读取实际来源")
            effect_day = tree.named_selects == EFFECT_COLUMNS
            ensure(not any(c.alias.lower() in columns for c in tree.find_all(exp.CTE)), "临时别名遮蔽广告表")
            for scope in traverse_scope(tree):
                if not isinstance(scope.expression, exp.Select):
                    continue
                for alias, (ref, source) in scope.selected_sources.items():
                    pending.discard(id(ref))
                    if isinstance(source, exp.Table):
                        ensure(not source.db and not source.catalog and source.name in columns,
                               "广告验证来源超出七源九表")
                        check_dates(scope.expression, source.name, final["business_days"], final["cutoff"], effect_day)
            ensure(not pending, "广告验证有未核实的物理来源")
            qualify(tree, dialect="hive", schema=columns, validate_qualify_columns=True)
    except (sqlglot.errors.SqlglotError, RecursionError) as exc:
        raise WorkflowError("广告验证列或读取范围无法可靠识别") from exc
