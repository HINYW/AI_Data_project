"""只读预检，不更新需求、证据或审批。"""
import argparse
from datetime import date
import json
from pathlib import Path
import sys

from .artifact_checker import preview
from workflow.engine import ROOT
from scripts.check_knowledge import resolve_dialect
from scripts.enterprise_guard import check_path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path)
    parser.add_argument("--stage", choices=["model_design", "model_development", "data_validation"],
                        default="data_validation")
    parser.add_argument("--dialect", choices=["spark", "hive"])
    parser.add_argument("--schema", type=Path)
    parser.add_argument("--dictionary", type=Path, help="设计字典 dictionary.json")
    parser.add_argument("--assertions", type=Path, help="校验断言 assertions.json")
    parser.add_argument("--partition", type=date.fromisoformat)
    parser.add_argument("--domain", default="")
    parser.add_argument("--demo", action="store_true")
    parser.add_argument("--personal", action="store_true")
    parser.add_argument("--require-topic", action="append", metavar="ROLE:TOPIC")
    parser.add_argument("--names", type=Path, help="个人设计的指标及目录清单 naming.json")
    args = parser.parse_args()
    try:
        if args.file.suffix.lower() != ".sql":
            raise ValueError("预检仅接受 .sql 文件")
        name = "schema.sql" if args.stage == "model_design" else args.file.name
        files = {name: check_path(args.file).read_bytes()}
        if args.dictionary:
            files["dictionary.json"] = check_path(args.dictionary).read_bytes()
        if args.assertions:
            if name != "checks.sql":
                raise ValueError("--assertions 仅与 checks.sql 配对")
            files["assertions.json"] = check_path(args.assertions).read_bytes()
        if args.names:
            if args.stage != "model_design" or not args.personal:
                raise ValueError("--names 仅用于个人模型设计")
            files["naming.json"] = check_path(args.names).read_bytes()
        result = preview(ROOT, files, args.stage, args.demo, args.domain,
                         args.partition.isoformat() if args.partition else None,
                         resolve_dialect(ROOT, args.dialect, args.demo),
                         check_path(args.schema).read_bytes() if args.schema else None,
                         personal=args.personal, require_topic=args.require_topic)
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return int(result["blocked"])
    except (ValueError, KeyError, TypeError, OSError) as exc:
        print(f"无法完成检查 {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
