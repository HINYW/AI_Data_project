"""离线检查本机企业和个人知识目录和 Git 隔离。只在 --init 时创建空目录。"""
import argparse
import hashlib
import os
import re
from pathlib import Path
import stat
import subprocess
import sys
import tomllib

ROOT = Path(__file__).resolve().parents[1]
PRIVATE = "knowledge/enterprise"
CATALOG = "knowledge/catalog.toml"

# 离线广告材料随公开副本交接，固定内容防止误带本机替换件。不是业务审批。
AD_DIR = "examples/ad_platform"
AD_FILES = {
    f"{AD_DIR}/dictionary.json": "cdc5ff3ebbec074ab50fbaf194d546c19f19047a4d08004e5ecadf7894a715dd",
    f"{AD_DIR}/expected.json": "446003d62410ab5803ab1926e302287114acba6a3da9c73ab38ac1abb47979aa",
    f"{AD_DIR}/input.json": "275c94e56936d8f9cb428e00a6235a1a963cfc72c93fb3f86e151c56291f1996",
    f"{AD_DIR}/lineage.json": "6272a9619ff4fff7f99145912652b34ab91ce05271af7955b22a2641d18934fe",
    f"{AD_DIR}/metrics.json": "b8d81796342cd62188a7a7915953cdafd20b9bca4574a7d101253501cb5a988c",
    f"{AD_DIR}/README.md": "3f2bc39358b4c74ae095183e4a1f553e635ab7b476433ae36abb19fdf18020ca",
    f"{AD_DIR}/reuse.md": "9f1053b21d93a420802c1d491205cfc7128d08c2ce8bbbc2f5a3fc296a9b76a9",
    f"{AD_DIR}/sources.json": "17e6dad8487d46a9cb01ce0804097e8601d8361549807003622aebd60536d632",
    f"{AD_DIR}/validation.md": "f83dca325e8f605e04e3e30b2438e1ab70e0b4a6ebf5021606c8ce1b96b46495",
}


def verified_ad_bytes(name, data):
    require(name in AD_FILES and hashlib.sha256(data).hexdigest() == AD_FILES[name],
            "广告样例超出公开清单或版本不符。")
    return data


def read_ad_file(root, name):
    require(name in AD_FILES, "未知广告样例。")
    return verified_ad_bytes(name, check_path(root / name).read_bytes())


DECISIONS = "docs/技术决策记录.md"
FOLDERS = ("sources", "pending", "standards", "word_roots", "metadata",
           "metrics", "glossary", "models", "lineage", "dialects")


PERSONAL = "knowledge/personal"
PERSONAL_FOLDERS = (*FOLDERS, "environment", "cases", "reviews", "index")
AREAS = {PRIVATE: FOLDERS, PERSONAL: PERSONAL_FOLDERS}


CATEGORIES = {
    "分层", "维度建模", "表命名", "字段命名", "标准词根", "数据类型", "SQL 开发", "SQL 性能",
    "数据质量", "数据安全", "指标口径", "表元数据", "业务术语", "公共模型与维度", "数据血缘",
}


PUBLIC_ROLES = {"requirement-analyst", "model-designer", "model-developer",
                "quality-reviewer", "data-validator"}


class GuardError(ValueError):
    pass


def require(ok, message):
    if not ok:
        raise GuardError(message)


def inspect_node(path):
    """不跟随软链接或 Windows 重解析点，拒绝硬链接和特殊文件。"""
    info = path.lstat()
    require(not stat.S_ISLNK(info.st_mode)
            and not (getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT),
            "目录边界含链接或重解析点，请在本机核实。")
    if stat.S_ISDIR(info.st_mode):
        return True
    require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1,
            "发现硬链接或特殊文件，请在本机核实。")
    return False


def check_path(path, *, boundary=None):
    """读取前检查每一级，拒绝经目录联接、硬链接或别名取到受控文件。"""
    path = Path(path)
    require(".." not in path.parts, "路径无效。")
    absolute = path.absolute()
    # 同一次读取中已核实项目根目录时，仅逐层检查其下路径。
    if boundary is not None:
        boundary = Path(boundary).absolute()
        require(absolute.is_relative_to(boundary), "路径越界。")
    for node in (absolute, *absolute.parents):
        if node == boundary:
            break
        if node == node.parent or (sys.platform == "darwin" and node in (Path("/var"), Path("/tmp"))):
            break
        inspect_node(node)
    resolved = absolute.resolve(strict=True)
    blocked = {"personal", "enterprise"}
    parts = [part.casefold() for part in resolved.parts]
    for first, second in zip(parts, parts[1:]):
        require(first != "knowledge" or second not in blocked, "不能从受控目录读取公共材料。")
    return resolved


def check_export(path):
    parts = [part.casefold() for part in Path(path).resolve().parts]
    require(not any(a == "knowledge" and b in {"personal", "enterprise"}
                    for a, b in zip(parts, parts[1:])), "禁止向受控目录导出演练。")


def inspect_tree(root, area=PRIVATE):
    folders = AREAS[area]
    require(inspect_node(root / "knowledge"), "缺少知识库根目录。")
    private = root / area
    try:
        require(inspect_node(private), "受控目录被同名文件占用。")
    except FileNotFoundError:
        return [private, *(private / name for name in folders)]
    # 只看元数据。目录内的文件名和内容均不写入输出。
    stack = [private]
    while stack:
        current = stack.pop()
        for child in current.iterdir():
            if inspect_node(child):
                stack.append(child)
    missing = []
    for name in folders:
        try:
            require(inspect_node(private / name), "预留子目录被同名文件占用。")
        except FileNotFoundError:
            missing.append(private / name)
    return missing


def public_catalog(raw, decisions):
    """公共目录仅保留 V1 的通用未决问题占位条目。"""
    try:
        data = tomllib.loads(raw.decode("utf-8"))
    except ValueError:
        raise GuardError("公共知识目录解析失败。") from None
    require(set(data) == {"entries"} and isinstance(data["entries"], list) and data["entries"],
            "公共知识目录结构无效。")
    fields = {"id", "category", "status", "scope", "source", "version", "path", "roles"}
    refs = set(re.findall(r"^\| (\d{3}) \|", decisions.decode("utf-8"), flags=re.MULTILINE))
    for item in data["entries"]:
        require(isinstance(item, dict) and item.keys() == fields
                and all(isinstance(item[k], str) and item[k].strip() for k in fields - {"roles"})
                and isinstance(item["roles"], list) and item["roles"]
                and all(isinstance(r, str) and r in PUBLIC_ROLES for r in item["roles"])
                and len(item["roles"]) == len(set(item["roles"]))
                and item["category"] in CATEGORIES,
                "公共知识目录含缺失或未允许字段。")
        scope = item["scope"]
        require((scope, item["status"]) in {
            ("enterprise", "pending"), ("project", "active"),
            ("template", "template"), ("example:order_payment", "example")},
            "公共知识目录范围与状态不匹配。")
        if scope == "enterprise":
            require(item["id"] == "pending" and item["path"] == "business/pending.md"
                    and item["source"] == "docs/技术决策记录.md",
                    "公共知识目录含企业登记。")
        require(re.fullmatch(r"[a-z][a-z0-9_]*", item["id"]) and
                re.fullmatch(r"\d+(?:\.\d+)*", item["version"]), "公共知识目录标识或版本异常。")
        require(re.fullmatch(r"(?:business|standards|templates|dialects|word_roots|metadata|metrics|glossary|models|lineage)/[a-z0-9_]+\.(?:md|json)", item["path"])
                and re.fullmatch(r"docs/(?:技术决策记录|开发方案)\.md(?:#\d{3}(?:、\d{3})*)?|examples/order_payment/(?:README\.md|input\.json)|config/dialects/(?:hive|spark)\.toml", item["source"]),
                "公共知识目录路径无效。")
        source, _, codes = item["source"].partition("#")
        if scope == "project" or codes:
            require(source == DECISIONS and codes and set(codes.split("、")) <= refs,
                    "公共知识目录缺少项目决策依据。")
    return data["entries"]


def read_public_catalog(root):
    catalog = check_path(root / CATALOG, boundary=root)
    decisions = check_path(root / DECISIONS, boundary=root)
    return public_catalog(catalog.read_bytes(), decisions.read_bytes())


def copy_public(root, destination, *groups):
    """按清单选文件，逐级检查，未知目录与临时文件从不参与复制。"""
    from scripts.check_environment import FILES

    allowed = [p for p in FILES if not groups or any(p == g or p.startswith(g + "/") for g in groups)]
    require(allowed and all(any(p == g or p.startswith(g + "/") for p in allowed) for g in groups),
            "未知公开交接分组。")
    check_export(destination)
    require(inspect_node(root), "源目录无效。")
    for name in allowed:
        relative = Path(name)
        require(not relative.is_absolute() and ".." not in relative.parts
                and not any(name.casefold().startswith(a + "/") for a in AREAS),
                "公开清单路径异常。")
        for parent in reversed(relative.parents):
            require(inspect_node(root / parent), "公开文件路径异常。")
        require(not inspect_node(root / name), "公开文件异常。")
    if CATALOG in allowed:
        read_public_catalog(root)
    # 校验后复制同一份字节，全部通过前不创建目标。
    fixed = {name: read_ad_file(root, name) for name in allowed if name in AD_FILES}
    parents = set()
    for name in allowed:
        target = destination / name
        if target.parent not in parents:
            existing = target.parent
            while not existing.exists():
                require(existing.parent != existing and not existing.is_symlink(), "公开副本目标无效。")
                existing = existing.parent
            check_path(existing)
            target.parent.mkdir(parents=True, exist_ok=True)
            parents.add(target.parent)
        with target.open("xb") as out:
            out.write(fixed[name] if name in fixed else (root / name).read_bytes())


def copy_public_knowledge(root, destination):
    copy_public(root, destination, "knowledge")


def git(root, *args, allow=(0,)):
    proc = subprocess.run(["git", *args], cwd=root, capture_output=True, timeout=20,
                          env=dict(os.environ, GIT_NO_LAZY_FETCH="1", GIT_TERMINAL_PROMPT="0"))
    require(proc.returncode in allow, "Git 检查未完成，请核实仓库、索引和本机权限。")
    return proc.stdout


def check_rules(root, area):
    rule = "/" + area
    require(rule in (root / ".gitignore").read_text(encoding="utf-8").splitlines(),
            "缺少项目受控目录忽略规则。")
    probes = (area, area + "/catalog.toml", area + "/sources/example.txt")
    for probe in probes:
        output = git(root, "check-ignore", "-v", "--no-index", "--", probe, allow=(0, 1))
        require(output.startswith(b".gitignore:") and output.rstrip().endswith(
                f":{rule}\t{probe}".encode()),
                "项目忽略规则未生效，可能被其他规则覆盖。")
    attrs = git(root, "check-attr", "-z", "export-ignore", "--", *probes)
    require(attrs.split(b"\0")[2::3] == [b"set"] * len(probes), "归档排除未生效。")
    lines = (root / ".gitattributes").read_text(encoding="utf-8").splitlines()
    require(all(pattern + " export-ignore" in lines for pattern in (area, area + "/**")),
            "缺少项目归档排除规则。")


def check_ad_index(root, *, required=False):
    # 只读取索引。拒绝额外文件、大小写变体、冲突项及链接。
    prefix = AD_DIR.encode()
    found = set()
    for item in git(root, "ls-files", "--stage", "-z").split(b"\0"):
        if not item:
            continue
        info, raw = item.split(b"\t", 1)
        if raw.lower() == prefix or raw.lower().startswith(prefix + b"/"):
            mode, oid, stage = info.split()
            name = raw.decode("utf-8", "replace")
            require(name in AD_FILES and mode == b"100644" and stage == b"0",
                    "广告样例索引含非清单项或异常文件。")
            verified_ad_bytes(name, git(root, "cat-file", "blob", oid.decode("ascii")))
            found.add(name)
    if required or found:
        require(found == AD_FILES.keys(), "暂存广告样例不完整。")


def check_git(root, staged=False):
    require((root / ".git").exists() and not git(root, "rev-parse", "--show-prefix").strip(),
            "当前副本缺少项目 Git 信息，不能确认隔离。请使用完整的 Git 副本。")
    head = (git(root, "ls-tree", "-rz", "--name-only", "HEAD")
            if git(root, "rev-parse", "--verify", "--quiet", "HEAD", allow=(0, 1)) else b"")
    for paths in (git(root, "ls-files", "--cached", "-z"), head):
        for path in paths.lower().split(b"\0"):
            for area in AREAS:
                require(path != area.encode() and not path.startswith(area.encode() + b"/"),
                        "索引或当前提交含受控目录。请停止提交、推送与打包，按指南人工处理。")
    for area in AREAS:
        check_rules(root, area)
    if staged:
        previously_present = any(p.startswith(AD_DIR.encode() + b"/") for p in head.split(b"\0"))
        check_ad_index(root, required=previously_present)
        for name in (".gitignore", ".gitattributes"):
            require(git(root, "show", ":" + name).splitlines() == (root / name).read_bytes().splitlines(),
                    "暂存隔离规则与当前已检查的规则不同。")
        public_catalog(git(root, "show", ":" + CATALOG), git(root, "show", ":" + DECISIONS))


def check(root, *, init=False, staged=False):
    missing = [path for area in AREAS for path in inspect_tree(root, area)]
    for file in (root / CATALOG, root / ".gitignore", root / ".gitattributes"):
        require(not inspect_node(file), "项目配置必须是普通文件。")
    read_public_catalog(root)
    check_git(root, staged)
    if init:
        for path in missing:
            path.mkdir(mode=0o700)
        missing = [path for area in AREAS for path in inspect_tree(root, area)]
    if not staged:
        require(not missing, "本机目录不完整，请在可信 Git 副本中运行 --init。")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--init", action="store_true", help="先检查隔离，再补齐空目录")
    mode.add_argument("--staged", action="store_true", help="提交前另查暂存配置，允许未初始化")
    args = parser.parse_args()
    try:
        check(ROOT, init=args.init, staged=args.staged)
    except GuardError as exc:
        print(f"[阻断] {exc}", file=sys.stderr)
    except (OSError, subprocess.SubprocessError, ValueError, TypeError, KeyError, AttributeError):
        print("[阻断] 无法核实隔离，请检查本机 Git、路径、权限和目录格式。", file=sys.stderr)
    else:
        print("[通过] 本机 Git 隔离及暂存配置检查完成。" if args.staged else
              f"[通过] 本机 Git 隔离检查完成，{len(FOLDERS)} 个企业、{len(PERSONAL_FOLDERS)} 个个人子目录就绪。")
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
