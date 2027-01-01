import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path

from scripts.enterprise_guard import copy_public
from scripts import check_environment as check


class HandoffTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "新电脑 AI数仓"
        copy_public(check.ROOT, self.root)

    def test_platform_paths(self):
        self.assertEqual(check.venv_python(self.root, True), self.root / ".venv/Scripts/python.exe")
        self.assertEqual(check.venv_python(self.root, False), self.root / ".venv/bin/python")

    @unittest.skipUnless(os.name == "nt", "Windows 启动入口")
    def test_windows_launcher_preserves_failure_and_skips_alias(self):
        # 用临时 bootstrap 返回非零码，验证不会换个解释器重跑并掩盖失败。
        aliases = self.root / "WindowsApps"
        aliases.mkdir()
        (aliases / "py.exe").touch()
        marker = self.root / "attempts"
        (self.root / "scripts/bootstrap.py").write_text(
            "with open('attempts', 'a') as log: log.write('run')\nraise SystemExit(17)\n",
            encoding="utf-8")
        env = os.environ.copy()
        env["PATH"] = os.pathsep.join([str(aliases), str(Path(sys.executable).parent),
                                      str(Path(env["SYSTEMROOT"]) / "System32")])
        proc = subprocess.run([env["COMSPEC"], "/d", "/c", "Start-Windows.cmd", "--no-pause"],
                              cwd=self.root, env=env, capture_output=True, timeout=30)
        self.assertEqual(proc.returncode, 17, proc)
        self.assertEqual(marker.read_text(), "run")

    def test_missing_and_invalid_files(self):
        self.assertFalse(check.project_errors(self.root))
        (self.root / "AGENTS.md").unlink()
        (self.root / "docs/开发进度.md").write_bytes(b"\xff")
        self.assertEqual(len(check.project_errors(self.root)), 2)

    def test_v12_handoff_allowlist(self):
        names = ("docs/V1.2使用手册.md", "docs/V1.2离线验收.md")
        for name in names:
            self.assertEqual(check.FILES.count(name), 1)
            self.assertEqual((self.root / name).read_bytes(), (check.ROOT / name).read_bytes())
        # 同目录的未登记文件不得被复制到交接副本。
        (self.root / "docs/fixture-only.local.md").write_text("fixture", encoding="utf-8")
        dest = self.root.parent / "public"
        copy_public(self.root, dest)
        self.assertEqual({p.relative_to(dest).as_posix() for p in dest.rglob("*") if p.is_file()},
                         set(check.FILES))
        for name in names:
            (dest / name).unlink()
        self.assertEqual(len(check.project_errors(dest)), 2)

    def test_links_and_python_requirement(self):
        metadata = tomllib.loads((self.root / "pyproject.toml").read_text(encoding="utf-8"))
        self.assertEqual(metadata["project"]["requires-python"], ">=3.11")
        for doc in self.root.rglob("*.md"):
            content = doc.read_text(encoding="utf-8")
            for link in re.findall(r'\]\(([^)]+)\)', content):
                if "://" not in link and not link.startswith("#"):
                    self.assertTrue((doc.parent / link.split("#")[0]).exists(), (doc, link))

    def run_script(self, name):
        return subprocess.run(
            [sys.executable, "-X", "utf8", str(self.root / "scripts" / name)],
            cwd=self.root.parent, timeout=90, capture_output=True,
        )

    def test_offline_setup_twice_from_another_directory(self):
        config = self.root / ".env"
        config.write_bytes(b"LOCAL_ONLY=1")
        self.assertNotEqual(self.run_script("check_environment.py").returncode, 0)
        first = self.run_script("setup.py")
        self.assertEqual(first.returncode, 0, first)
        marker = self.root / ".venv/pyvenv.cfg"
        stamp = marker.stat().st_mtime_ns
        second = self.run_script("setup.py")
        self.assertEqual(second.returncode, 0, second)
        self.assertEqual(stamp, marker.stat().st_mtime_ns)
        self.assertEqual(config.read_bytes(), b"LOCAL_ONLY=1")
        self.assertTrue(check.probe_venv(self.root))

    def test_quickstart_lifecycle(self):
        """从手册提取参数，仅在临时项目中运行预期的工作流子命令。"""
        manual = (self.root / "docs/V1使用手册.md").read_text(encoding="utf-8")
        lines = re.search(r"```bash\n(.*?)\n```", manual, re.S).group(1).splitlines()
        actions = ["create", "status", "start", "pause", "resume", "rework", "start", "status", "history"]
        results = []
        for line, action in zip(lines, actions, strict=True):
            argv = shlex.split(line)
            self.assertEqual(argv[:5], [".venv/bin/python", "-m", "workflow.cli", action, "DEMO-GUIDE"])
            proc = subprocess.run([sys.executable, "-X", "utf8", *argv[1:]], cwd=self.root,
                                  timeout=30, capture_output=True)
            self.assertEqual(proc.returncode, 0, proc.stderr.decode())
            results.append(json.loads(proc.stdout))
        self.assertEqual([item["status"] for item in results[:-1]],
                         ["CREATED", "CREATED", "RUNNING", "PAUSED", "RUNNING",
                          "INVALIDATED", "RUNNING", "RUNNING"])
        self.assertEqual(results[2]["run"], results[4]["run"])
        self.assertNotEqual(results[2]["run"], results[6]["run"])
        self.assertEqual((results[6]["revision"], results[6]["version"]), (6, 2))
        self.assertEqual([e["action"] for e in results[-1]],
                         ["create", "start", "pause", "resume", "rework", "start"])
        for step in (2, 6):
            path = self.root / "requirements/DEMO-GUIDE" / results[step]["directory"]
            self.assertTrue((path / "requirements.md").is_file())

    def test_foreign_venv_is_preserved(self):
        folder = self.root / ".venv"
        folder.mkdir()
        (folder / "sentinel").touch()
        self.assertNotEqual(self.run_script("setup.py").returncode, 0)
        self.assertEqual(list(folder.iterdir()), [folder / "sentinel"])


if __name__ == "__main__":
    unittest.main()
