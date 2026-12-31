"""版本快照与交付清单。无数据库连接和 SQL 执行逻辑。"""
import hashlib
import json
from pathlib import Path

from scripts.check_knowledge import read_catalog, select, resolve_dialect
from scripts.enterprise_guard import check_path, inspect_node
from .state import atomic, ensure


def digest(data):
    return hashlib.sha256(data).hexdigest()


def capture(folder, allowed=None):
    ensure(folder.is_dir() and not folder.is_symlink(), f"目录缺失或为链接 {folder.name}")
    check_path(folder)
    result = {}
    pending = [folder]
    while pending:
        for path in sorted(pending.pop().iterdir()):
            directory = inspect_node(path)
            if allowed is not None:
                ensure(path.name in allowed and not directory, "演练目录含清单外文件或目录")
            if directory:
                pending.append(path)
            elif path.name not in {".DS_Store", "Thumbs.db", "Desktop.ini"}:
                result[path.relative_to(folder).as_posix()] = path.read_bytes()
    return result


def manifest(files):
    return {name: digest(data) for name, data in files.items()}


# 1679e43 到第二阶段的两处配置迁移。只兼容已保存方言的旧快照，逐字核对其他内容。
def same_rules(previous, files):
    current = manifest(files)
    if current == previous:
        return True
    migrations = {
        "config/project.toml": (b'default_dialect = "hive"', b'default_dialect = "spark"'),
        "config/dialects/hive.toml": (
            'engine_version = "3.1.2"  # 离线兼容目标，未连接集群验证'.encode(),
            'engine_version = ""  # 实际集群版本待确认'.encode()),
    }
    for name, (after, before) in migrations.items():
        if name in files and current[name] != previous.get(name):
            current[name] = digest(files[name].replace(after, before, 1))
    return current == previous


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


def rules(root, state, stages, *, vocabularies=None, hold=None, personal_keys=None):
    entries, _ = read_catalog(root)
    resolve_dialect(root, state["dialect"], state["demo"])
    personal = None
    if state.get("personal"):
        from scripts.personal_knowledge import load
        ensure(not state["demo"] and state["domain"].strip(), "个人知识需要明确正式业务域")
        personal = load(root, hold=hold)
    result = {}
    shared = {}
    for spec in stages:
        role = spec["role"]
        chosen = select(entries, role, state["demo"], state["dialect"], state["domain"])
        paths = ["config/workflow.toml", "config/project.toml",
                 f"config/dialects/{state['dialect']}.toml", "templates/" + spec["template"]]
        if spec["id"] != "requirement_analysis":
            paths.append("config/quality_rules.toml")
            paths.extend("validators/" + name + ".py" for name in (
                "artifact_checker", "sql_checker", "contracts", "layer_checker", "naming_checker", "security_checker"))
        if spec["id"] == "data_validation":
            paths.append("workflow/approval.py")
        for name in paths:
            if name not in shared:
                shared[name] = check_path(root / name, boundary=root).read_bytes()
        material = {name: shared[name] for name in paths}
        if personal is not None:
            from scripts.personal_knowledge import binding
            bound = {}
            summary, missing = binding(personal, state, role, bound=bound)
            if personal_keys is not None and spec["id"] == state["current_stage"]:
                personal_keys.extend(sorted(bound))
            if spec["id"] in {"model_design", "model_development"}:
                from validators.word_roots import select as select_roots
                vocabulary = select_roots(bound)
                name = "validators/word_roots.py"
                material[name] = check_path(root / name, boundary=root).read_bytes()
                if vocabulary is not None:
                    material["personal.roots.sha256"] = vocabulary.digest.encode()
                    if vocabularies is not None:
                        vocabularies[spec["id"]] = vocabulary
            material["personal.sha256"] = summary.encode()
            if missing:
                material["personal.required_missing"] = b"1"
        for e in chosen:
            ensure(e["scope"] == "project" or (state["demo"] and e["scope"] == "example:order_payment"),
                   "快照禁止收录受控知识正文")
            material[f"knowledge/{e['id']}@{e['version']}"] = (root / "knowledge" / e["path"]).read_bytes()
            material[f"catalog/{e['id']}"] = json.dumps(e, sort_keys=True).encode()
        result[spec["id"]] = material
    return result


def reference_options(state, spec, material, personal_keys, *, match=None):
    """从同次规则核对结果生成本轮引用码。个人原始摘要只在锁内匹配。"""
    stage = spec["id"]
    run = state["stages"][stage]["run"]
    context = [state["id"], stage, run, spec["role"], state["domain"], state["dialect"]]
    options = []

    def code(scope, key):
        return digest(json.dumps([*context, scope, key], ensure_ascii=True).encode())

    if match is not None:
        ensure(match in personal_keys, "该版本不是本轮已绑定的有效个人依据")
        return [dict(scope="personal", code=code("personal", match))]
    for name, raw in sorted(material.items()):
        if name.startswith("catalog/"):
            entry = json.loads(raw)
            ref = {k: entry[k] for k in ("id", "scope", "version", "source")}
            content = material[f"knowledge/{entry['id']}@{entry['version']}"]
            options.append(dict(**ref, code=code(entry["scope"], [digest(raw), digest(content)])))
    options.extend(dict(scope="personal", code=code("personal", key)) for key in personal_keys)
    return options


def cited(options, codes):
    ensure(isinstance(codes, (list, tuple)) and codes and all(isinstance(c, str) for c in codes)
           and len(codes) == len(set(codes)), "引用码不能为空或重复")
    indexed = {r["code"]: r for r in options}
    ensure(set(codes) <= indexed.keys(), "引用不属于本轮角色和有效规则版本")
    return [indexed[c] for c in sorted(codes)]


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
