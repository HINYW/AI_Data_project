"""离线检查配置与模板，核对订单样例，可选择导出草稿到新目录。"""
import argparse
import json
import sys
import tomllib
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.enterprise_guard import check_export, check_path

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = Path("examples/order_payment")
STAGES = (
    ("requirement_analysis", "requirement-analyst", "01_analysis"),
    ("model_design", "model-designer", "02_design"),
    ("model_development", "model-developer", "03_development"),
    ("quality_review", "quality-reviewer", "04_review"),
    ("data_validation", "data-validator", "05_validation"),
)


HIVE_TARGET = "3.1.2"


def check_profile(root, dialect):
    if dialect not in ("spark", "hive"):
        raise ValueError("未知目标方言")
    path = check_path(root / f"config/dialects/{dialect}.toml", boundary=root)
    profile = tomllib.loads(path.read_text(encoding="utf-8"))
    if dialect == "hive" and (profile.get("name") != "hive" or profile.get("engine_version") != HIVE_TARGET):
        raise ValueError(f"Hive 离线目标必须为 {HIVE_TARGET}，请核对版本和审核依据")
    if profile.get("name") != dialect or not profile.get("storage_format"):
        raise ValueError(f"方言配置不一致 {dialect}")


def load_templates(root, *, check_profiles=True):
    def config(name):
        return tomllib.loads(check_path(root / "config" / (name + ".toml"), boundary=root).read_text(encoding="utf-8"))

    project = config("project")
    security = project["security"]
    if (project["mode"] != "offline" or security["allow_database_connection"] is not False
            or security["allow_database_write"] is not False):
        raise ValueError("当前框架只接受离线且关闭数据库连接和写入的配置")
    if project["default_dialect"] not in {"spark", "hive"}:
        raise ValueError("未知目标方言")
    if project["layers"] != ["ods", "dim", "dwd", "dws", "ads"]:
        raise ValueError("分层清单与已批准的方案不符")
    if not project["partition_column"] or not project["partition_format"]:
        raise ValueError("分区字段或格式为空")
    if check_profiles:
        for dialect in ("spark", "hive"):
            check_profile(root, dialect)
    rules = config("quality_rules")
    mandatory = {"SQL001", "NAM001", "NAM002", "MOD001", "DEV001", "SEC001"}
    if (rules["mode"] != "offline_static" or project["require_registered_word_roots"] is not True
            or any(rules["rules"].get(code, {}).get("severity") != "block" for code in mandatory)):
        raise ValueError("离线阻断规则或词根要求不可关闭")
    if (set(rules["upstream"]) != set(project["layers"]) or
            any(not isinstance(sources, list) or not set(sources) <= set(project["layers"])
                for sources in rules["upstream"].values()) or
            set(rules["rules"]) != mandatory | {"SQL002", "SQL003", "SQL004", "MOD002", "MOD003",
                                               "DQ001", "DQ002", "DQ003"}):
        raise ValueError("分层依赖或规则清单不完整")
    levels = {"SQL002": "warning", "SQL003": "high", "SQL004": "high", "MOD003": "warning"}
    if (rules.get("manual") != ["MOD002", "MOD003"] or
            rules.get("evidence") != ["DQ001", "DQ002", "DQ003"] or
            any(rule.get("severity") != levels.get(code, "block") for code, rule in rules["rules"].items())):
        raise ValueError("检查等级、人工复核或执行证据清单与原 14 项规则不一致")
    for code, rule in rules["rules"].items():
        if not rule["name"] or rule["severity"] not in {"block", "high", "warning"}:
            raise ValueError(f"无效规则 {code}")

    workflow = config("workflow")
    if workflow["orchestrator"] != "main_session" or workflow["execution"] != "sequential":
        raise ValueError("仅支持主会话顺序交接")
    stages = workflow["stages"]
    if len(stages) != len(STAGES):
        raise ValueError("标准流程必须包含五个阶段")
    templates = {}
    sources = set()
    base = root / "templates"
    for stage, identity in zip(stages, STAGES):
        if (stage["id"], stage["role"], stage["directory"]) != identity:
            raise ValueError(f"阶段标识、角色或目录不符 {identity[0]}")
        if stage["human_approval"] is not True:
            raise ValueError(f"缺少人工审核 {identity[0]}")
        path = (base / stage["template"]).resolve()
        if not path.is_relative_to(base.resolve()) or path.suffix != ".md":
            raise ValueError("模板路径必须指向 templates 内的 Markdown")
        if path in sources:
            raise ValueError(f"多个阶段重复使用同一模板 {path.name}")
        sources.add(path)
        content = check_path(base / stage["template"]).read_text(encoding="utf-8")
        if "{{requirement_id}}" not in content or "{{version}}" not in content:
            raise ValueError(f"模板缺少需求编号或版本 {path.name}")
        templates[Path(stage["directory"]) / path.name] = content
    return templates


def calculate(data):
    """独立复算虚构样例。分母和分子均为用户集合。"""
    day = data["dt"]
    orders = {}
    buyers = set()
    users = {row["user_id"] for row in data["ods_user_info"]}
    count = 0
    for row in data["ods_order_info"]:
        key, user = row["order_id"], row["user_id"]
        if key in orders or user not in users:
            raise ValueError(f"订单重复或用户未知 {key}")
        orders[key] = user
        if row["order_dt"] == day:
            buyers.add(user)
            count += 1
    for row in data["ods_order_detail"]:
        if row["order_id"] not in orders:
            raise ValueError("明细引用了未知订单")

    seen = {}
    payers = set()
    raw = amount = 0
    for row in data["ods_payment_info"]:
        key = row["payment_id"]
        if key in seen and seen[key] != row:
            raise ValueError(f"同一支付流水存在冲突 {key}")
        duplicate = key in seen
        seen[key] = row
        user = orders[row["order_id"]]
        if row["status"] != "success" or row["pay_dt"] != day:
            continue
        raw += row["amount_cents"]
        if not duplicate:
            amount += row["amount_cents"]
            payers.add(user)
    for row in data["ods_refund_info"]:
        if row["payment_id"] not in seen:
            raise ValueError("退款引用了未知流水")

    pct = None
    if buyers:
        value = Decimal(100 * len(buyers & payers)) / len(buyers)
        pct = str(value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
    return dict(dt=day, order_count=count, order_users=len(buyers), pay_users=len(payers),
                raw_pay_cents=raw, pay_cents=amount, conversion_pct=pct)


def check(root, export=None):
    drafts = load_templates(root)
    sample = root / EXAMPLE
    readme = check_path(sample / "README.md").read_text(encoding="utf-8")
    source = check_path(sample / "input.json").read_text(encoding="utf-8")
    expected = json.loads(check_path(sample / "expected.json").read_text(encoding="utf-8"))
    actual = calculate(json.loads(source))
    if actual != expected:
        raise ValueError(f"订单样例与预期不符，实际为 {actual}")
    if export is not None:
        # 任何既有目录都保留，样例不生成真实需求状态或审批记录。
        check_export(export)
        export.mkdir(parents=True, exist_ok=False)
        drafts[Path("00_input/input.json")] = source
        drafts[Path("00_input/README.md")] = readme
        drafts[Path("00_input/expected.json")] = json.dumps(expected, indent=2) + "\n"
        for rel, content in drafts.items():
            target = export / rel
            target.parent.mkdir(exist_ok=True)
            with target.open("x", encoding="utf-8", newline="\n") as handle:
                handle.write(content.replace("{{requirement_id}}", "DEMO-001")
                             .replace("{{version}}", "v1"))
    return actual


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--export", type=Path, help="导出 DEMO-001 草稿到一个不存在的目录")
    args = parser.parse_args()
    try:
        result = check(ROOT, args.export)
    except FileExistsError as exc:
        print(f"[错误] 输出位置已存在，未覆盖 {exc.filename}", file=sys.stderr)
        return 1
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"[错误] 框架检查未通过 {exc}", file=sys.stderr)
        return 1
    print("[通过] 离线配置、五阶段模板、虚构订单样例。未执行 Hive / Spark SQL。")
    print(json.dumps(result, ensure_ascii=False))
    if args.export:
        print(f"[草稿] {args.export}，未生成审批记录。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
