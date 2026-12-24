"""工作流和命令行共用同一检查入口。"""
import json
import tomllib
from pathlib import Path


def check_files(files):
    normalized = set()
    for name, data in files.items():
        if name.casefold() in normalized or Path(name).suffix.lower() not in {".md", ".json", ".sql"}:
            raise ValueError("仅接受文件名无大小写冲突的 Markdown、JSON 和 SQL")
        normalized.add(name.casefold())
        value = data.decode("utf-8-sig")
        if not value.strip() or "\x00" in value:
            raise ValueError(f"文件为空或含无效字符 {name}")
        if name.lower().endswith(".json"):
            json.loads(value)


def read_roots(material):
    roots = set()
    for name, raw in material.items():
        if name.startswith("catalog/"):
            entry = json.loads(raw)
            if entry["category"] != "标准词根" or entry["scope"] == "project":
                continue
            key = f"knowledge/{entry['id']}@{entry['version']}"
            if not entry["path"].endswith(".json"):
                continue
            source = json.loads(material[key])
            values = source.get("roots")
            if (source.get("scope") != entry["scope"] or not isinstance(values, dict)
                    or not all(k.strip() and isinstance(v, str) and v.strip() for k, v in values.items())):
                raise ValueError("适用标准词根结构异常")
            roots.update(values)
    return roots


def run(files, state, material):
    check_files(files)
    stage = state["current_stage"]
    if stage == "requirement_analysis":
        if any(name.lower().endswith(".sql") for name in files):
            raise ValueError("原始 SQL 请保留在 00_input，分析交付只接受文档和 JSON")
        return None
    try:
        from .sql_checker import inspect
    except ImportError:
        raise ValueError("SQL 解析器不可用，请按环境搭建指南安装锁定依赖") from None
    project = tomllib.loads(material["config/project.toml"].decode())
    policy = tomllib.loads(material["config/quality_rules.toml"].decode())
    if not state["demo"]:
        policy.pop("demo_sources", None)
    approved = state["stages"].get("model_design", {}).get("checks", {}).get("schemas")
    if stage == "model_design":
        approved = None
    if policy["mode"] != "offline_static" or any(
            policy["rules"][code]["severity"] != "block"
            for code in ("SQL001", "NAM001", "NAM002", "MOD001", "DEV001", "SEC001")):
        raise ValueError("离线阻断规则不可关闭")
    if (project["mode"] != "offline" or project["security"]["allow_database_connection"] is not False
            or project["security"]["allow_database_write"] is not False):
        raise ValueError("仅支持离线检查")
    return inspect(files, stage, state["dialect"], state["partition"], policy,
                   project["partition_column"], read_roots(material), approved)


def preview(root, files, stage, demo, domain, day, dialect, schema=None):
    from scripts.check_roles import catalog
    from workflow.artifacts import rules
    specs = {s["id"]: s for s in catalog(root)}
    state = dict(demo=demo, domain=domain, dialect=dialect, partition=day, stages={}, current_stage=stage)
    if demo and domain:
        raise ValueError("演示和企业业务域不可混用")
    if stage == "model_development" and schema is None:
        raise ValueError("开发预检需要 --schema 指定设计文件")
    materials = rules(root, state, specs.values())
    if schema is not None:
        design = run({"schema.sql": schema}, state | {"current_stage": "model_design"},
                     materials["model_design"])
        if design["blocked"]:
            return design
        state["stages"]["model_design"] = {"checks": design}
    return run(files, state, materials[stage])
