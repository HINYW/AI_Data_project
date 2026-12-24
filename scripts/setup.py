"""从可信项目副本离线创建本机虚拟环境，保留已有环境和配置。"""
import subprocess
import sys
import venv

from check_environment import ROOT, main as check_environment, project_errors


def main():
    if sys.version_info < (3, 11):
        print("需要 Python 3.11 或更高版本。")
        return 1
    errors = project_errors(ROOT)
    if errors:
        for message in errors:
            print(f"[错误] {message}")
        return 1
    target = ROOT / ".venv"
    if target.is_symlink():
        print("发现 .venv 符号链接，未修改。请检查目标后使用本机独立环境。")
        return 1
    if target.exists():
        print("保留已有 .venv，检查其是否适用于本机。")
    else:
        try:
            venv.EnvBuilder(with_pip=True).create(target)
        except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as exc:
            print(f"创建 .venv 失败，请检查写权限及 Python 的 venv 和 ensurepip 组件。{exc}")
            return 1
        print("本机 .venv 已创建。")
    return check_environment()


if __name__ == "__main__":
    sys.exit(main())
