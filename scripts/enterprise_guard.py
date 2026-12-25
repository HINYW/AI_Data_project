"""离线检查本机企业知识目录和 Git 隔离。只在 --init 时创建空目录。"""
import argparse
import os
from pathlib import Path
import stat
import subprocess
import sys
import tomllib

ROOT = Path(__file__).resolve().parents[1]
PRIVATE = "knowledge/enterprise"
CATALOG = "knowledge/catalog.toml"
FOLDERS = ("sources", "pending", "standards", "word_roots", "metadata",
           "metrics", "glossary", "models", "lineage", "dialects")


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


def inspect_tree(root):
    require(inspect_node(root / "knowledge"), "缺少知识库根目录。")
    private = root / PRIVATE
    try:
        require(inspect_node(private), "企业目录被同名文件占用。")
    except FileNotFoundError:
        return [private, *(private / name for name in FOLDERS)]
    # 只看元数据。目录内的文件名和内容均不写入输出。
    stack = [private]
    while stack:
        current = stack.pop()
        for child in current.iterdir():
            if inspect_node(child):
                stack.append(child)
    missing = []
    for name in FOLDERS:
        try:
            require(inspect_node(private / name), "预留子目录被同名文件占用。")
        except FileNotFoundError:
            missing.append(private / name)
    return missing


def public_catalog(raw):
    """公共目录仅保留 V1 的通用未决问题占位条目。"""
    entries = tomllib.loads(raw.decode("utf-8"))["entries"]
    for item in entries:
        if item.get("scope") == "enterprise":
            require(item.get("id") == "pending" and item.get("status") == "pending"
                    and item.get("path") == "business/pending.md"
                    and item.get("source") == "docs/技术决策记录.md",
                    "公共知识目录含企业登记，请移出待提交内容。")
        for key in ("path", "source"):
            parts = item[key].replace("\\", "/").casefold().split("/")
            require("enterprise" not in parts, "公共目录引用了受控路径。")
        require("approval_ref" not in item and "domain" not in item,
                "公共目录含业务域或审批引用，需人工核对。")


def copy_public_knowledge(root, destination):
    """只复制环境清单中列出的通用知识，不遍历企业目录。"""
    from scripts.check_environment import FILES

    source = root / "knowledge"
    require(inspect_node(source), "知识根目录无效。")
    paths = [Path(name).relative_to("knowledge") for name in FILES if name.startswith("knowledge/")]
    for relative in paths:
        require(relative.parts[0].casefold() != "enterprise" and ".." not in relative.parts,
                "公开文件清单含受控目录。")
        for parent in relative.parents:
            require(inspect_node(source / parent), "知识路径无效。")
        require(not inspect_node(source / relative), "知识文件无效。")
    public_catalog((root / CATALOG).read_bytes())
    for relative in paths:
        target = destination / "knowledge" / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("xb") as out:
            out.write((source / relative).read_bytes())


def git(root, *args, allow=(0,)):
    proc = subprocess.run(["git", *args], cwd=root, capture_output=True, timeout=20,
                          env=dict(os.environ, GIT_NO_LAZY_FETCH="1", GIT_TERMINAL_PROMPT="0"))
    require(proc.returncode in allow, "Git 检查未完成，请核实仓库、索引和本机权限。")
    return proc.stdout


def check_git(root, staged=False):
    require((root / ".git").exists() and not git(root, "rev-parse", "--show-prefix").strip(),
            "当前副本缺少项目 Git 信息，不能确认隔离。请使用完整的 Git 副本。")
    for paths in (git(root, "ls-files", "--cached", "-z"),
                  git(root, "ls-tree", "-rz", "--name-only", "HEAD")
                  if git(root, "rev-parse", "--verify", "--quiet", "HEAD", allow=(0, 1)) else b""):
        for path in paths.lower().split(b"\0"):
            require(path != PRIVATE.encode() and not path.startswith(PRIVATE.encode() + b"/"),
                    "索引或当前提交含企业目录。请停止提交、推送与打包，按指南人工处理。")
    rule = "/" + PRIVATE
    require(rule in (root / ".gitignore").read_text(encoding="utf-8").splitlines(),
            "缺少项目企业目录忽略规则。")
    for probe in (PRIVATE, PRIVATE + "/catalog.toml", PRIVATE + "/sources/example.txt"):
        output = git(root, "check-ignore", "-v", "--no-index", "--", probe, allow=(0, 1))
        require(output.startswith(b".gitignore:") and output.rstrip().endswith(
                f":{rule}\t{probe}".encode()),
                "项目忽略规则未生效，可能被其他规则覆盖。")
    if staged:
        require(git(root, "show", ":.gitignore").splitlines()
                == (root / ".gitignore").read_bytes().splitlines(),
                "暂存的 .gitignore 与当前已检查的规则不同。")
        public_catalog(git(root, "show", ":" + CATALOG))


def check(root, *, init=False, staged=False):
    missing = inspect_tree(root)
    for file in (root / CATALOG, root / ".gitignore"):
        require(not inspect_node(file), "项目配置必须是普通文件。")
    public_catalog((root / CATALOG).read_bytes())
    check_git(root, staged)
    if init:
        for path in missing:
            path.mkdir(mode=0o700)
        missing = inspect_tree(root)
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
              f"[通过] 本机 Git 隔离检查完成，{len(FOLDERS)} 个企业子目录就绪。")
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
