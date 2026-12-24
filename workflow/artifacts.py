"""版本快照与交付清单。无数据库连接和 SQL 执行逻辑。"""
import hashlib
import json
from pathlib import Path

from scripts.check_knowledge import read_catalog, select
from .state import atomic, ensure


def digest(data):
    return hashlib.sha256(data).hexdigest()


def capture(folder):
    ensure(folder.is_dir() and not folder.is_symlink(), f"目录缺失或为链接 {folder.name}")
    result = {}
    for path in sorted(folder.rglob("*")):
        ensure(not path.is_symlink(), f"不接受链接 {path.name}")
        if path.is_dir() or path.name in {".DS_Store", "Thumbs.db", "Desktop.ini"}:
            continue
        ensure(path.is_file(), "交付目录只能包含普通文件")
        result[path.relative_to(folder).as_posix()] = path.read_bytes()
    return result


def manifest(files):
    return {name: digest(data) for name, data in files.items()}


def save(folder, files):
    blobs = folder / "history/blobs"
    ensure(not blobs.is_symlink(), "快照目录不能是链接")
    for data in files.values():
        key = digest(data)
        path = blobs / key
        if not path.exists():
            atomic(path, data)
        ensure(not path.is_symlink() and digest(path.read_bytes()) == key, "快照损坏")
    return manifest(files)


def rules(root, state, stages):
    entries, _ = read_catalog(root)
    result = {}
    for spec in stages:
        role = spec["role"]
        chosen = select(entries, role, state["demo"], state["dialect"], state["domain"])
        paths = ["config/workflow.toml", "config/project.toml",
                 f"config/dialects/{state['dialect']}.toml", "templates/" + spec["template"]]
        if spec["id"] != "requirement_analysis":
            paths.append("config/quality_rules.toml")
            paths.extend("validators/" + name + ".py" for name in (
                "artifact_checker", "sql_checker", "layer_checker", "naming_checker", "security_checker"))
        material = {name: (root / name).read_bytes() for name in paths}
        for e in chosen:
            material[f"knowledge/{e['id']}@{e['version']}"] = (root / "knowledge" / e["path"]).read_bytes()
            material[f"catalog/{e['id']}"] = json.dumps(e, sort_keys=True).encode()
            if e["scope"] == "enterprise" and e["category"] == "标准词根":
                material[f"enterprise-word-roots/{e['id']}"] = e["version"].encode()
        result[spec["id"]] = material
    return result


def json_file(files, name):
    obj = json.loads(files[name].decode("utf-8"))
    ensure(isinstance(obj, (list, dict)), f"{name} 需为 JSON 数组或对象")
    return obj


def check_delivery(files, spec, template):
    report = Path(spec["template"]).name
    required = [report, *spec["companions"]]
    if spec["id"] == "model_development":
        scripts = [p for p in files if p.endswith(".sql") and p != "init.sql"]
        ensure(scripts, "需要独立的 ETL SQL")
        required.extend(scripts)
    for name in required:
        ensure(files.get(name, b"").strip(), f"缺少有效交付 {name}")
        if name.endswith(".json"):
            obj = json_file(files, name)
            ensure(obj or name == "issues.json", f"{name} 不能为空")
    text = files[report].decode("utf-8")
    ensure(text.strip() != template.strip() and "待填写" not in text and "{{" not in text,
           "主报告仍为空白模板")
    if spec["id"] == "quality_review":
        issues = json_file(files, "issues.json")
        ensure(isinstance(issues, list), "issues.json 必须是问题数组")
        for item in issues:
            ensure(isinstance(item, dict) and item.get("severity") in ("block", "high", "warning")
                   and item.get("status") in ("open", "resolved") and item.get("evidence"),
                   "问题必须带严重度、状态和证据")
            ensure(item["severity"] != "block" or item["status"] == "resolved", "仍有未解决的阻断项")
        return [i for i in issues if i["status"] == "open"]
    return []
