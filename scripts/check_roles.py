"""核对项目角色、技能和交接目录。离线预览不会运行 Agent 或写入审批。"""
import argparse
import json
import sys
import tomllib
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


def preview(stages, stage_id, *, approvals, developer=None, reviewer=None, evidence=False):
    """仅用于模拟角色交接。实务审批与版本核对由主会话负责。"""
    index = next(i for i, item in enumerate(stages) if item["id"] == stage_id)
    stage = stages[index]
    missing = [s["id"] for s in stages[:index] if s["id"] not in approvals]
    if missing:
        return {"action": "wait_for_approval", "missing": missing}
    if stage_id in {"quality_review", "data_validation"}:
        if not developer or not reviewer or developer == reviewer:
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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--demo", action="store_true", help="显示模拟交接，不读取真实审批")
    args = parser.parse_args()
    try:
        stages = catalog(ROOT, check_profiles=True)
        for stage in stages:
            print(f"{stage['directory']}  {stage['role']} → {stage['skill']}")
        print("[通过] 五个角色与六项技能的文件引用匹配。尚未调用模型。")
        if args.demo:
            for i, stage in enumerate(stages):
                plan = preview(stages, stage["id"], approvals={s["id"] for s in stages[:i]},
                               developer="demo-dev", reviewer="demo-qa")
                print("[模拟]", json.dumps(plan, ensure_ascii=False))
    except (OSError, ValueError, TypeError, KeyError) as exc:
        print(f"[错误] {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
