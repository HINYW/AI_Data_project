"""在项目根目录执行 python -m workflow.cli --help。"""
import json
import sys
from scripts.check_roles import SafeParser
from .engine import Workflow


def main(argv=None):
    parser = SafeParser(description="AI 数仓离线工作流，不连接数据库")
    sub = parser.add_subparsers(dest="action", required=True)
    ad = sub.add_parser("create-ad-demo", help="固定虚构广告日报，开放 Hive 需求分析及审批后的模型设计")
    ad.add_argument("name", metavar="DEMO-ADS-ID")
    ad.set_defaults(action="create", title="虚构投放效果与消耗日报", source=None,
                    partition="2026-01-01", dialect="hive", demo=True, ad_demo=True)
    for action in ("create", "status", "start", "submit", "approve", "reject", "pause",
                   "resume", "fail", "rework", "rebind", "archive", "history", "references"):
        cmd = sub.add_parser(action)
        cmd.add_argument("name", metavar="ID")
        if action in ("create", "rebind"):
            cmd.add_argument("--require-topic", action="append", metavar="ROLE:TOPIC")
        if action == "create":
            cmd.add_argument("--title", required=True)
            cmd.add_argument("--source", required=True)
            cmd.add_argument("--partition", required=True)
            cmd.add_argument("--dialect", choices=("spark", "hive"))
            cmd.add_argument("--personal", action="store_true")
            cmd.add_argument("--domain", default="")
            cmd.add_argument("--demo", action="store_true")
        elif action == "references":
            cmd.add_argument("--revision", type=int, required=True)
            cmd.add_argument("--stage", required=True)
            cmd.add_argument("--match", help="仅核对指定的个人条目完整摘要")
        elif action == "rebind":
            cmd.add_argument("--revision", type=int, required=True)
            cmd.add_argument("--actor", required=True)
            cmd.add_argument("--reference", required=True)
            cmd.add_argument("--no-dependencies", action="store_true")
        elif action not in ("status", "history"):
            cmd.add_argument("--revision", type=int, help="预期需求修订号")
            cmd.add_argument("--stage", required=action in ("approve", "reject"), default="")
            cmd.add_argument("--actor", required=action in ("start", "approve", "reject", "rework"), default="")
            cmd.add_argument("--note", required=action in ("fail", "approve", "reject", "rework"), default="")
            if action in ("approve", "reject"):
                cmd.add_argument("--version", type=int, required=True)
            if action == "rework":
                cmd.add_argument("--target", required=True)
        if action == "submit":
            cmd.add_argument("--cite", action="append", help="本轮实际引用码，可重复。须同时给出阶段和修订号")
        if action not in {"history", "references"}:
            cmd.add_argument("--full", action="store_true", help="显示完整状态与摘要")
    args = vars(parser.parse_args(argv))
    action = args.pop("action")
    full = args.pop("full", False)
    try:
        flow = Workflow()
        result = flow.create(**args) if action == "create" else flow.execute(action=action, **args)
        if action not in {"history", "references"} and not full:
            key = result["current_stage"]
            item = result["stages"][key]
            result = {k: result[k] for k in ("id", "demo", "revision", "status", "current_stage")}
            result.update({k: item[k] for k in ("version", "run", "directory", "files", "result_binding", "checks") if k in item})
        print(json.dumps(result, ensure_ascii=False, indent=2))
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print("[阻断] 请核对当前阶段、修订号和有效引用。" if action == "references"
              else f"[未执行或需核对状态] {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
