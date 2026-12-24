"""离线校验知识目录，按角色列出适用条目，或追溯虚构指标的来源。"""
import argparse
import json
import re
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEMO = "example:order_payment"
CATEGORIES = {
    "分层", "维度建模", "表命名", "字段命名", "标准词根", "数据类型", "SQL 开发", "SQL 性能",
    "数据质量", "数据安全", "指标口径", "表元数据", "业务术语", "公共模型与维度", "数据血缘",
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def local_file(base, name):
    require(not Path(name).is_absolute() and ".." not in Path(name).parts, f"路径无效 {name}")
    path = (base / name).resolve()
    require(path.is_relative_to(base.resolve()) and path.is_file(), f"路径无效 {name}")
    return path


def read_catalog(root):
    base = (root / "knowledge").resolve()
    config = tomllib.loads((root / "config/workflow.toml").read_text(encoding="utf-8"))
    roles = {s["role"] for s in config["stages"]}
    entries = tomllib.loads((base / "catalog.toml").read_text(encoding="utf-8"))["entries"]
    ids, paths = set(), set()
    decisions = (root / "docs/技术决策记录.md").read_text(encoding="utf-8")
    for entry in entries:
        key = entry["id"]
        require(key.strip() and key not in ids, f"条目标识重复或为空 {key}")
        ids.add(key)
        require(entry["version"].strip() and entry["category"] in CATEGORIES, f"版本或类别无效 {key}")
        require(entry["roles"] and set(entry["roles"]) <= roles, f"角色映射无效 {key}")
        file = local_file(base, entry["path"])
        require(file not in paths and file.read_text(encoding="utf-8").strip(), f"文件重复或为空 {key}")
        paths.add(file)
        source, _, refs = entry["source"].partition("#")
        origin = local_file(root, source)
        status, scope = entry["status"], entry["scope"]
        if status == "active" and scope == "project":
            require(source == "docs/技术决策记录.md" and refs and
                    all(f"| {r} |" in decisions for r in refs.split("、")), f"缺少项目决策依据 {key}")
            require(entry["path"].startswith("standards/") and "项目约定" in
                    file.read_text(encoding="utf-8").splitlines()[0], f"非项目规范 {key}")
        elif status == "active" and scope == "enterprise":
            require(file.is_relative_to(base / "enterprise") and origin.is_relative_to(base / "enterprise")
                    and origin != file and origin.stat().st_size and entry.get("domain", "").strip()
                    and entry.get("approval_ref", "").strip(), f"缺少独立的企业依据或批准记录 {key}")
        else:
            require((status, scope) in {("example", DEMO), ("pending", "enterprise"),
                                        ("template", "template")}, f"状态与范围不匹配 {key}")
        if file.suffix == ".json":
            require(json.loads(file.read_text(encoding="utf-8"))["scope"] == scope,
                    f"文件与目录范围不一致 {key}")
    covered = {e["category"] for e in entries if e["status"] in {"example", "active"}}
    require(covered == CATEGORIES, f"缺少知识类别 {sorted(CATEGORIES - covered)}")
    return entries, roles


def select(entries, role=None, demo=False, dialect="spark", domain=None):
    """项目约定供两种场景参考，企业与演示数据不混用。"""
    for e in entries:
        if role and role not in e["roles"]:
            continue
        if e["id"] in {"spark", "hive"} and e["id"] != dialect:
            continue
        if e["scope"] == "project" and e["status"] == "active":
            yield e
        elif demo and (e["scope"], e["status"]) == (DEMO, "example"):
            yield e
        elif (not demo and domain and e["scope"] == "enterprise" and e["status"] == "active"
              and e["domain"] == domain and e.get("dialect", dialect) == dialect):
            yield e


def trace(columns, target, stack=()):
    require(target not in stack, f"血缘循环 {' → '.join((*stack, target))}")
    if target not in columns:
        return {target}
    return set().union(*(trace(columns, src, (*stack, target)) for src in columns[target]))


def check_example(root, entries):
    files = {e["id"]: root / "knowledge" / e["path"] for e in entries if e["scope"] == DEMO}

    def data(key, field):
        result = json.loads(files[key].read_text(encoding="utf-8"))[field]
        require(isinstance(result, dict) and result, f"缺少样例数据 {key}")
        return result

    sources = data("metadata", "tables")
    models = data("models", "models")
    metrics = data("metrics", "metrics")
    columns = data("lineage", "columns")
    roots = data("word_roots", "roots")
    data("glossary", "terms")
    sample = root / "examples/order_payment"
    raw = json.loads((sample / "input.json").read_text(encoding="utf-8"))
    expected = json.loads((sample / "expected.json").read_text(encoding="utf-8"))
    require(set(sources) == set(raw) - {"dt"}, "样例表清单与元数据不一致")
    require(set(metrics) == set(expected) - {"dt", "raw_pay_cents"}, "指标与预期清单不符")
    for table, spec in sources.items():
        seen = {}
        require(spec["key"] in spec["fields"] and raw[table], f"源表键或样本缺失 {table}")
        for row in raw[table]:
            require(set(row) == set(spec["fields"]), f"源表字段不符 {table}")
            key = row[spec["key"]]
            if key in seen:
                require(spec.get("duplicate_policy") == "identical_only" and seen[key] == row,
                        f"源表键冲突 {table}.{key}")
            seen[key] = row
        for field, ref in spec.get("references", {}).items():
            parent, pk = ref.split(".")
            require(field in spec["fields"] and sources[parent]["key"] == pk, f"关联键错误 {ref}")
            keys = {row[pk] for row in raw[parent]}
            require(all(row[field] in keys for row in raw[table]), f"孤立外键 {table}.{field}")
    for table, spec in models.items():
        require(spec["key"] and set(spec["key"]) <= set(spec["fields"]), f"模型键无效 {table}")
    for table, spec in (sources | models).items():
        for name in [table, *spec["fields"]]:
            require(re.fullmatch(r"[a-z][a-z0-9]*(?:_[a-z0-9]+)*", name), f"命名无效 {name}")
            require(set(name.split("_")) <= roots.keys(), f"样例词根缺失 {name}")
    leaves = {f"{t}.{c}" for t, s in sources.items() for c in s["fields"]}
    targets = {f"{t}.{c}" for t, s in models.items() for c in s["fields"]}
    require(set(columns) == targets, f"缺失或多余的血缘目标 {sorted(targets ^ columns.keys())}")
    for field, refs in columns.items():
        require(isinstance(refs, list) and refs and set(refs) <= leaves | targets, f"血缘来源无效 {field}")
        trace(columns, field)
    require(set(metrics) == set(models["ads_trade_overview_di"]["fields"]) - {"dt"}, "指标映射不符")
    return metrics, columns


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--role", help="使用 config/workflow.toml 中的角色名")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--domain", help="仅选择完全匹配此业务域的已生效企业条目")
    mode.add_argument("--demo", action="store_true", help="显式纳入虚构订单示例")
    parser.add_argument("--dialect", choices=("spark", "hive"), default="spark")
    parser.add_argument("--metric", help="查询样例指标的口径和完整来源，仅在 --demo 下可用")
    args = parser.parse_args()
    try:
        entries, roles = read_catalog(ROOT)
        if args.role and args.role not in roles:
            raise ValueError(f"未知角色 {args.role}")
        if args.metric and not args.demo:
            raise ValueError("样例指标查询需要 --demo")
        selected = list(select(entries, args.role, args.demo, args.dialect, args.domain))
        if args.demo:
            metrics, columns = check_example(ROOT, entries)
            print(f"[虚构演练] {len(metrics)} 项指标，{len(columns)} 个目标字段。")
            if args.metric:
                require(args.metric in metrics, "未知样例指标")
                metric = metrics[args.metric]
                print(metric["name"], metric["unit"], metric["formula"])
                for field in sorted(trace(columns, "ads_trade_overview_di." + args.metric)):
                    print("  ←", field)
        elif not any(e["scope"] == "enterprise" for e in selected):
            print("[待确认] 无适用的已生效企业条目，不能据此进行企业合规验收。")
        print(f"目录覆盖 {len(CATEGORIES)} 类，当前选择 {len(selected)} 份资料")
        for e in selected:
            print(e["scope"], e["id"], e["version"], "knowledge/" + e["path"], "依据", e["source"])
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
        print(f"[错误] {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
