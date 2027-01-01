"""检查当前机器和项目交接文件。只读，不加载凭据或连接远程服务。"""
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path

if __package__:
    from .enterprise_guard import AD_FILES, check_path, read_ad_file
else:
    from enterprise_guard import AD_FILES, check_path, read_ad_file

ROOT = Path(__file__).resolve().parents[1]
FILES = (
    *AD_FILES, "scripts/ad_replay.py", "scripts/ad_phase7.py", "tests/test_ad_phase7.py",
    "tests/test_ad_platform.py", "tests/test_role_knowledge.py",
    "Start-Windows.cmd", "scripts/bootstrap.py", ".codex/hooks.json",
    *(f"tests/test_{name}.py" for name in (
        "framework", "handoff", "knowledge", "roles", "validators", "workflow", "phase2_review")),
    "scripts/personal_knowledge.py", "tests/test_personal.py",
    "validators/contracts.py", "tests/test_sql_contracts.py", "docs/V1.2HiveSQL开发与检查指南.md",
    "examples/order_payment/e2e/dictionary.json", "templates/sql/dictionary.json",
    *(f"templates/sql/{dialect}/{name}" for dialect in ("hive", "spark")
      for name in ("schema.sql", "dwd_trade_payment.sql", "checks.sql", "assertions.json")),
    "validators/word_roots.py", "knowledge/templates/ad_roots.toml",
    "docs/V1.2广告词根与命名手册.md", "tests/test_word_roots.py",
    "docs/V1.2个人知识管理指南.md", "docs/V1.2个人标准与广告分类草案.md",
    "knowledge/templates/personal.md", "knowledge/templates/environment.toml",
    "knowledge/templates/fictional.json",
    "scripts/enterprise_guard.py", "tests/test_enterprise_guard.py",
    ".githooks/pre-commit", "docs/V1.2企业知识库隔离指南.md",
    "README.md", "AGENTS.md", "pyproject.toml", ".env.example",
    ".gitignore", ".gitattributes", "scripts/check_environment.py", "scripts/setup.py",
    "scripts/run_agent_demo.py", "tests/test_agent_demo.py", "docs/V1.1多Agent离线验收.md",
    *(f"examples/agent_order/{name}" for name in (
        "01_analysis/dependencies.json",
        "01_analysis/mapping.md",
        "01_analysis/metrics.json",
        "01_analysis/questions.md",
        "01_analysis/requirements.md",
        "02_design/design.md",
        "02_design/dictionary.json",
        "02_design/lineage.json",
        "02_design/reuse.md",
        "02_design/schema.sql",
        "03_development/ads_trade_overview_di.sql",
        "03_development/dwd_trade_payment.sql",
        "03_development/dws_trade_user_di.sql",
        "03_development/implementation.md",
        "03_development/init.sql",
        "03_development/schedule.md",
        "04_review/issues.json",
        "04_review/review.md",
        "05_validation/assertions.json",
        "05_validation/checks.sql",
        "05_validation/validation.md",
        "README.md",
        "baseline/report.md",
        "baseline/simulation.json",
    )),
    "docs/V1使用手册.md", "docs/V1离线验收.md",
    "docs/V1.2使用手册.md", "docs/V1.2离线验收.md",
    "docs/开发方案.md", "docs/开发进度.md", "docs/提示词手册.md",
    "docs/环境搭建指南.md", "docs/跨平台迁移指南.md", "docs/技术决策记录.md",
    "docs/项目交接说明.md", "docs/第一阶段架构评审.md",
    "scripts/run_e2e_demo.py", "scripts/order_replay.py", "scripts/order_queries.py",
    "examples/order_payment/e2e/README.md", "tests/test_e2e.py",
    *(f"examples/order_payment/e2e/{name}.sql" for name in (
        "schema", "init", "dwd", "dws", "ads", "checks",
    )),
    "scripts/check_framework.py", "config/project.toml", "config/workflow.toml",
    "config/quality_rules.toml", "config/dialects/spark.toml", "config/dialects/hive.toml",
    "examples/order_payment/README.md", "examples/order_payment/input.json",
    "examples/order_payment/expected.json", "templates/requirement/requirements.md",
    "templates/design/design.md", "templates/development/implementation.md",
    "templates/review/review.md", "templates/validation/validation.md",
    "docs/第三阶段角色与技能.md", "scripts/check_roles.py",
    ".codex/agents/requirement-analyst.toml", ".codex/agents/model-designer.toml",
    ".codex/agents/model-developer.toml", ".codex/agents/quality-reviewer.toml",
    ".codex/agents/data-validator.toml",
    ".agents/skills/workflow-management/SKILL.md", ".agents/skills/requirement-analysis/SKILL.md",
    ".agents/skills/dimensional-modeling/SKILL.md", ".agents/skills/sql-development/SKILL.md",
    ".agents/skills/sql-review/SKILL.md", ".agents/skills/data-validation/SKILL.md",
    "requirements.txt", "validators/README.md",
    *(f"validators/{name}.py" for name in (
        "__init__", "__main__", "hook", "sql_checker", "layer_checker",
        "naming_checker", "security_checker", "artifact_checker",
    )),
    "examples/sql_checks/schema.sql", "examples/sql_checks/payment.sql", "examples/sql_checks/checks.sql",
    "workflow/README.md", "workflow/__init__.py", "workflow/engine.py", "workflow/cli.py",
    "workflow/state.py", "workflow/artifacts.py", "workflow/approval.py", "workflow/ad_design.py",
    "workflow/ad_development.py",
    "workflow/ad_review.py",
    "workflow/ad_validation.py",
    "scripts/check_knowledge.py", "knowledge/README.md", "knowledge/catalog.toml",
    "knowledge/templates/entry.md", "knowledge/business/pending.md",
    "knowledge/dialects/hive.md", "knowledge/dialects/spark.md",
    *(f"knowledge/standards/{name}.md" for name in (
        "warehouse_layers", "dimensional_modeling", "table_naming", "column_naming",
        "data_types", "sql_development", "sql_performance", "data_quality", "data_security",
    )),
    *(f"knowledge/{name}/order_payment.json" for name in (
        "word_roots", "metadata", "metrics", "glossary", "models", "lineage",
    )),
)


def short_temp_parent(default, venv, windows):
    """为 Windows 首次建档、临时需求目录及 64 字符快照名预留空间。"""
    suffix = Path("ai-dw-e2e-XXXXXXXX/离线 订单演练/requirements/tmpXXXXXXXX/DEMO-E2E-001/history/blobs") / ("0" * 64)

    def fits(base):
        return len(str(Path(base) / suffix).encode("utf-16-le")) // 2 < 260

    if not windows or fits(default):
        return None
    if venv and fits(venv):
        return check_path(Path(venv))
    raise ValueError("演练临时路径过长，请为当前进程设置较短的 TEMP 和 TMP 后重试")


def venv_python(root, windows):
    return root / ".venv" / ("Scripts/python.exe" if windows else "bin/python")


def project_errors(root):
    if __package__:
        from .enterprise_guard import check_path, read_public_catalog, CATALOG
    else:
        from enterprise_guard import check_path, read_public_catalog, CATALOG
    errors = []
    for name in FILES:
        try:
            path = check_path(root / name, boundary=root)
            if name == CATALOG:
                read_public_catalog(root)
            if name in AD_FILES:
                read_ad_file(root, name)
            if not path.read_text(encoding="utf-8").strip():
                errors.append(f"空文件 {name}")
        except (OSError, ValueError):
            errors.append(f"缺失、不可读或非 UTF-8 文件 {name}")
    return errors


def probe_venv(root):
    directory = root / ".venv"
    python = venv_python(root, os.name == "nt")
    if not (directory / "pyvenv.cfg").is_file() or not python.is_file():
        return False
    try:
        result = subprocess.run(
            [str(python), "-I", "-B", "-c",
             "import sys, pathlib; sys.exit(not (sys.version_info >= (3, 11) "
             "and sys.prefix != sys.base_prefix and "
             "pathlib.Path(sys.prefix).samefile(sys.argv[1])))", str(directory)],
            timeout=15, capture_output=True,
        )
        return result.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def main():
    print(f"系统 {platform.system()} / Python {platform.python_version()}")
    if sys.version_info < (3, 11):
        print("[错误] 需要 Python 3.11 或更高版本。")
        return 1
    errors = project_errors(ROOT)
    if not errors:
        print("[通过] 交接文档和基础文件可按 UTF-8 读取。")
    if not probe_venv(ROOT):
        errors.append("本机 .venv 缺失或不可用，请按环境搭建指南运行 scripts/setup.py。")
    else:
        print("[通过] 项目虚拟环境可运行。")
        check = subprocess.run(
            [str(venv_python(ROOT, os.name == "nt")), "-I", "-B", "-c",
             "import sqlglot; print(sqlglot.__version__)"], capture_output=True, timeout=15,
        )
        if check.returncode or check.stdout.strip() != b"30.41.0":
            print("[提示] SQL 检查尚不可用，请按环境搭建指南安装 requirements.txt。")
        else:
            print("[通过] 项目环境可加载 SQLGlot 30.41.0。")
    if shutil.which("git") and (ROOT / ".git").exists():
        print("[信息] 已找到 Git 和项目仓库。请通过 git status 核对分支和同步状态。")
    else:
        print("[提示] 未发现 Git 工具或项目仓库。离线副本可用，但无法在此直接同步版本。")
    if shutil.which("codex"):
        print("[信息] 已找到 Codex CLI。登录、桌面端和项目权限需另行核实。")
    else:
        print("[提示] 未找到 Codex CLI。如使用桌面端，请直接打开项目根目录。")
    for message in errors:
        print(f"[错误] {message}")
    return int(bool(errors))


if __name__ == "__main__":
    sys.exit(main())
