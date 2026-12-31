"""核对项目角色、技能和交接目录。离线预览不会运行 Agent 或写入审批。"""
import argparse
import json
import re
import sys
import tomllib
import unicodedata
from contextlib import ExitStack
from pathlib import Path

if __package__:
    from .check_framework import ROOT, load_templates
else:
    from check_framework import ROOT, load_templates


def read_skill(root, name):
    """项目统一使用两行简单的 YAML 字段，完整格式另用官方校验器检查。"""
    path = root / ".agents" / "skills" / name / "SKILL.md"
    header, fields, body = path.read_text(encoding="utf-8").split("---\n", 2)
    metadata = dict(line.split(": ", 1) for line in fields.strip().splitlines())
    if header or metadata["name"] != name or not metadata["description"].strip() or not body.strip():
        raise ValueError(f"技能声明不完整或名称不匹配 {name}")


def catalog(root, *, check_profiles=False):
    # 工作流还未读取本次需求。实际方言由建档、预检和重载规则时分别核验。
    load_templates(root, check_profiles=check_profiles)
    workflow = tomllib.loads((root / "config/workflow.toml").read_text(encoding="utf-8"))
    main = workflow["orchestrator_skill"]
    if main != "workflow-management":
        raise ValueError("主会话技能不符")
    read_skill(root, main)
    skills = {main}
    stages = workflow["stages"]
    for stage in stages:
        role, skill = stage["role"], stage["skill"]
        if not skill or any(c not in "abcdefghijklmnopqrstuvwxyz0123456789-" for c in skill):
            raise ValueError(f"技能名称无效 {role}")
        if skill in skills:
            raise ValueError(f"主技能重复 {skill}")
        skills.add(skill)
        read_skill(root, skill)
        path = root / ".codex/agents" / (role + ".toml")
        spec = tomllib.loads(path.read_text(encoding="utf-8"))
        if spec["name"] != role or not spec["description"].strip():
            raise ValueError(f"角色配置不符 {role}")
        for ref in (f".agents/skills/{skill}/SKILL.md", "templates/" + stage["template"],
                    stage["directory"], stage["id"]):
            if ref not in spec["developer_instructions"]:
                raise ValueError(f"{role} 未引用 {ref}")
        for file in stage["companions"]:
            if not file or "/" in file or "\\" in file or file in {".", ".."}:
                raise ValueError(f"交付文件名无效 {role}")
    return stages


class SafeParser(argparse.ArgumentParser):
    """输入可能含受控标识，参数失败时不回显原文。"""
    def __init__(self, *args, **kwargs):
        super().__init__(*args, allow_abbrev=False, **kwargs)

    def error(self, message):
        self.exit(2, "参数无效，请用 --help 核对完整参数名称、类型和用法。\n")


def valid_digests(values):
    return (isinstance(values, (list, tuple)) and bool(values)
            and all(isinstance(v, str) and re.fullmatch("[a-f0-9]{64}", v) for v in values)
            and len(values) == len(set(values)))


def independent(developer, reviewer):
    def identity(value):
        if not isinstance(value, str):
            return ""
        normalized = unicodedata.normalize("NFKC", value).casefold()
        return "".join(c for c in normalized if not c.isspace()
                       and unicodedata.category(c) not in {"Cc", "Cf", "Mn", "Me", "Cs"}
                       and c not in "\u115f\u1160\u2800")
    a, b = identity(developer), identity(reviewer)
    return bool(a and b and a != b)


def preview(stages, stage_id, *, approvals, developer=None, reviewer=None, evidence=False):
    """仅用于模拟角色交接。实务审批与版本核对由主会话负责。"""
    index = next(i for i, item in enumerate(stages) if item["id"] == stage_id)
    stage = stages[index]
    missing = [s["id"] for s in stages[:index] if s["id"] not in approvals]
    if missing:
        return {"action": "wait_for_approval", "missing": missing}
    if stage_id in {"quality_review", "data_validation"}:
        if not independent(developer, reviewer):
            return {"action": "independent_review_required"}
    action = "draft"
    if stage_id == "data_validation" and not evidence:
        action = "checks_only_wait_for_result"
    return {
        "action": action, "role": stage["role"], "skill": stage["skill"],
        "inputs": ["00_input"] + [s["directory"] for s in stages[:index]],
        "output": stage["directory"], "template": stage["template"],
        "companions": stage["companions"], "handoff": "main_session",
    }


# 仅用于广告材料预览。真实需求仍按工作流、必要主题和知识条目角色选择。
AD_MATERIAL = {
    "requirement-analyst": ("README.md", "sources.json", "metrics.json"),
    "model-designer": ("sources.json", "reuse.md", "dictionary.json", "lineage.json"),
    "model-developer": ("sources.json", "dictionary.json", "lineage.json", "input.json"),
    "quality-reviewer": ("sources.json", "metrics.json", "dictionary.json", "lineage.json", "reuse.md"),
    "data-validator": ("sources.json", "input.json", "metrics.json"),
}
GENERAL = {
    "requirement-analyst": {"维度建模", "数据安全"},
    "model-designer": {"分层", "维度建模", "字段命名", "表命名", "数据类型", "数据血缘"},
    "model-developer": {"SQL 开发", "SQL 性能", "数据类型", "加载与回补", "环境兼容"},
    "quality-reviewer": {"数据质量", "数据安全", "维度建模", "SQL 性能", "SQL 开发"},
    "data-validator": {"数据质量", "数据安全", "数据类型", "数据血缘"},
}


def ad_preview(root, role, standards=()):
    """指定角色的固定样例索引，不创建需求，不向订单演练注入个人库。"""
    from scripts import enterprise_guard as guard, personal_knowledge as kb
    from scripts.check_knowledge import read_catalog, resolve_dialect, select
    entries, roles = read_catalog(root)
    guard.require(role in roles and role in AD_MATERIAL, "角色不匹配。")
    dialect = resolve_dialect(root, "hive")
    files = {}
    for name in AD_MATERIAL[role]:
        path = f"{guard.AD_DIR}/{name}"
        guard.read_ad_file(root, path)
        files[name] = guard.AD_FILES[path]
    result = dict(scenario="fictional_ad_preview", role=role, dialect=dialect,
                  domain="ads", example_only=files, standards=[],
                  project=[dict(id=e["id"], version=e["version"], source=e["source"])
                           for e in select(entries, role, False, dialect, "ads")
                           if e["scope"] == "project"])
    if standards:
        guard.require(valid_digests(standards), "规范摘要格式无效或重复。")
        with ExitStack() as locks:
            day = kb.utc_day()
            book = kb.load(root, hold=locks)
            eligible = book.select(role, "ads", dialect)
            for key in standards:
                item = eligible.get(key)
                guard.require(item and item["source_kind"] == "public"
                              and item["category"] in GENERAL[role],
                              "指定规范不适用，需核实来源、角色和生效版本。")
                result["standards"].append(kb.fingerprint(["ad-preview", role, key]))
            guard.require(day == kb.utc_day(), "知识核验跨日，需重查。")
    return result


def main():
    parser = SafeParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--demo", action="store_true", help="显示模拟交接，不读取真实审批")
    mode.add_argument("--ad-example", choices=tuple(AD_MATERIAL), help="仅预览指定广告角色的离线材料")
    parser.add_argument("--standard", action="append", help="另行授权后显式选择已审个人公开来源通用规范摘要")
    args = parser.parse_args()
    if args.standard and not args.ad_example:
        parser.error("--standard 只适用于 --ad-example")
    try:
        stages = catalog(ROOT, check_profiles=not args.ad_example)
        if args.ad_example:
            if not __package__:
                sys.path.insert(0, str(ROOT))
            print(json.dumps(ad_preview(ROOT, args.ad_example, args.standard), ensure_ascii=False))
            return 0
        for stage in stages:
            print(f"{stage['directory']}  {stage['role']} → {stage['skill']}")
        print("[通过] 五个角色与六项技能的文件引用匹配。尚未调用模型。")
        if args.demo:
            for i, stage in enumerate(stages):
                plan = preview(stages, stage["id"], approvals={s["id"] for s in stages[:i]},
                               developer="demo-dev", reviewer="demo-qa")
                print("[模拟]", json.dumps(plan, ensure_ascii=False))
    except (OSError, ValueError, TypeError, KeyError) as exc:
        print("[阻断] 请核实广告材料、角色或已审规范。" if args.ad_example else f"[错误] {exc}",
              file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
