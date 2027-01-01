"""在可信项目副本创建本机环境，安装锁定依赖并运行交接检查。"""
import os
import subprocess
import sys

from check_environment import ROOT, short_temp_parent, venv_python
from setup import main as setup


def main():
    if setup():
        return 1
    sys.stdout.flush()
    python = venv_python(ROOT, os.name == "nt")
    env = dict(os.environ, PYTHONUTF8="1", PIP_DISABLE_PIP_VERSION_CHECK="1")
    if os.name == "nt":
        import tempfile
        parent = short_temp_parent(tempfile.gettempdir(), ROOT / ".venv", True)
        if parent:
            print("Windows 临时目录过长，仅本轮子进程使用项目虚拟环境内的临时目录。")
            env.update(TEMP=str(parent), TMP=str(parent), TMPDIR=str(parent))

    def run(*args):
        subprocess.run([str(python), "-X", "utf8", *args], cwd=ROOT, env=env, check=True)

    wheels = ROOT / "transfer" / "wheels"
    source = ["--no-index", "--find-links", str(wheels)] if wheels.is_dir() else []
    try:
        run("-m", "pip", "install", "--require-virtualenv", "--only-binary=:all:",
            "--require-hashes", *source, "-r", "requirements.txt")
        run("-m", "pip", "check")
        run("scripts/check_environment.py")
        run("scripts/check_framework.py")
        run("scripts/check_roles.py")
        run("scripts/check_knowledge.py", "--demo")
        for name in ("test_handoff", "test_framework", "test_roles", "test_knowledge",
                     "test_workflow", "test_validators", "test_e2e", "test_agent_demo",
                     "test_enterprise_guard", "test_personal", "test_phase2_review", "test_word_roots",
                     "test_sql_contracts", "test_ad_platform", "test_ad_phase7", "test_role_knowledge"):
            if not (ROOT / "tests" / (name + ".py")).is_file():
                print(f"缺少测试文件 {name}.py，请检查项目是否完整。")
                return 1
        run("-m", "unittest", "discover", "-s", "tests", "-v")
    except (OSError, subprocess.CalledProcessError) as exc:
        print(f"初始化或测试未通过，请保留上方输出并参考 docs/环境搭建指南.md。{exc}")
        return 1
    print("READY - 请在 Codex 打开当前项目根目录，按 docs/开发进度.md 接续。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
