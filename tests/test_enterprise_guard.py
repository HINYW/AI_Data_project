"""仅在无远端的临时仓库中检查隔离，所有输入均为虚构标记。"""
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile
from io import BytesIO

from scripts import enterprise_guard as guard


class GuardFixture(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "交接 目录"
        guard.copy_public(guard.ROOT, self.root, "knowledge", guard.DECISIONS)
        self.private = self.root / guard.PRIVATE
        for name in (".gitignore", ".gitattributes", "scripts/enterprise_guard.py", ".githooks/pre-commit"):
            target = self.root / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(guard.ROOT / name, target)


class BoundaryTests(GuardFixture):
    def test_copy_only_public_files(self):
        self.private.mkdir()
        (self.private / "demo.txt").write_text("synthetic")
        (self.root / "knowledge/extra.txt").write_text("synthetic")
        dest = self.root / "临时演练"
        guard.copy_public_knowledge(self.root, dest)
        self.assertFalse((dest / guard.PRIVATE).exists())
        self.assertFalse((dest / "knowledge/extra.txt").exists())
        self.assertTrue((dest / guard.CATALOG).is_file())

    def test_reject_private_catalog_before_copy(self):
        with (self.root / guard.CATALOG).open("a", encoding="utf-8") as f:
            f.write('\n[[entries]]\nscope="enterprise"\nid="test"\n')
        dest = self.root / "other"
        with self.assertRaises(guard.GuardError):
            guard.copy_public_knowledge(self.root, dest)
        self.assertFalse(dest.exists())

    def test_non_git_copy_cannot_claim_git_protection(self):
        with self.assertRaisesRegex(guard.GuardError, "Git"):
            guard.check(self.root, init=True)
        self.assertFalse(self.private.exists())

    def check_directory_link(self, create_link):
        self.private.mkdir()
        outside = self.root / "outside"
        outside.mkdir()
        link = self.private / "sources"
        create_link(link, outside)
        self.assertTrue(link.samefile(outside))
        with self.assertRaisesRegex(guard.GuardError, "链接") as error:
            guard.check(self.root, init=True)
        self.assertNotIn(str(outside), str(error.exception))
        self.assertNotIn(link.name, str(error.exception))
        self.assertEqual(list(outside.iterdir()), [])

    def create_symlink(self, link, outside):
        try:
            link.symlink_to(outside, target_is_directory=True)
        except OSError as exc:
            if os.name == "nt" and exc.winerror == 1314:
                self.skipTest("WinError 1314：当前令牌无创建符号链接权限，目录联接另测")
            raise
        self.assertTrue(link.is_symlink())

    def test_no_follow_or_print_link(self):
        self.check_directory_link(self.create_symlink)

    @unittest.skipUnless(os.name == "nt", "Windows NTFS 目录联接")
    def test_real_directory_junction(self):
        import _winapi

        def junction(link, outside):
            _winapi.CreateJunction(str(outside), str(link))
            info = link.lstat()
            self.assertEqual(info.st_reparse_tag, stat.IO_REPARSE_TAG_MOUNT_POINT)

        self.check_directory_link(junction)

    def test_symlink_privilege_errors_are_not_generic_skips(self):
        # 其他文件系统故障必须暴露给调用者。
        with patch.object(Path, "symlink_to", side_effect=FileNotFoundError("missing")):
            with self.assertRaises(FileNotFoundError):
                self.create_symlink(self.private, self.root)

    def test_reject_hard_link(self):
        self.private.mkdir()
        (self.private / "sample").hardlink_to(self.root / ".gitignore")
        with self.assertRaisesRegex(guard.GuardError, "硬链接"):
            guard.inspect_tree(self.root)

    def test_reject_windows_reparse_point(self):
        with patch.object(Path, "lstat") as info:
            info.return_value.st_mode = stat.S_IFDIR
            info.return_value.st_file_attributes = stat.FILE_ATTRIBUTE_REPARSE_POINT
            with self.assertRaisesRegex(guard.GuardError, "重解析点"):
                guard.inspect_node(self.private)

    def test_occupied_directory_not_overwritten(self):
        self.private.mkdir()
        marker = self.private / "metrics"
        marker.write_bytes(b"sample")
        with self.assertRaisesRegex(guard.GuardError, "占用"):
            guard.check(self.root, init=True)
        self.assertEqual(marker.read_bytes(), b"sample")
        self.assertFalse((self.private / "sources").exists())


@unittest.skipUnless(shutil.which("git"), "需要本机 Git")
class GitTests(GuardFixture):
    def setUp(self):
        super().setUp()
        # 不继承调用者的仓库、索引、用户钩子或签名设置。
        env = {k: v for k,v in os.environ.items() if not k.startswith("GIT_")}
        env["PATH"] = str(Path(sys.executable).parent) + os.pathsep + env["PATH"]
        env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
                   GIT_AUTHOR_NAME="Example", GIT_COMMITTER_NAME="Example",
                   GIT_AUTHOR_EMAIL="test@example.invalid", GIT_COMMITTER_EMAIL="test@example.invalid")
        change = patch.dict(os.environ, env, clear=True)
        change.start()
        self.addCleanup(change.stop)
        self.git("init", "-q")
        self.git("add", ".gitignore", ".gitattributes", guard.CATALOG, guard.DECISIONS)
        guard.check(self.root, init=True)
        self.sentinel = self.private / "sources" / "private-test-only.md"
        self.sentinel.write_bytes(b"fictional-example")

    def git(self, *args):
        return subprocess.check_output(["git", *args], cwd=self.root, stderr=subprocess.PIPE)

    def test_repeat_init_preserves_files_and_status(self):
        before = self.git("status", "--porcelain")
        guard.check(self.root, init=True)
        guard.check(self.root, staged=True)
        self.assertEqual(self.git("status", "--porcelain"), before)
        self.assertEqual(self.sentinel.read_bytes(), b"fictional-example")
        self.assertTrue(all((self.private / name).is_dir() for name in guard.FOLDERS))
        if os.name == "posix":
            self.assertEqual(self.private.stat().st_mode & 0o077, 0)

    def test_partial_tree_can_be_repaired(self):
        (self.private / "models").rmdir()
        with self.assertRaisesRegex(guard.GuardError, "不完整"):
            guard.check(self.root)
        guard.check(self.root, init=True)
        guard.check(self.root)
        self.assertTrue((self.private / "models").is_dir())
        self.assertEqual(self.sentinel.read_bytes(), b"fictional-example")

    def test_git_add_and_mistaken_force_add(self):
        self.git("add", "-A")
        self.assertNotIn(guard.PRIVATE.encode(), self.git("ls-files"))
        self.git("add", "-f", guard.PRIVATE)
        proc = subprocess.run([sys.executable, "-X", "utf8", "scripts/enterprise_guard.py"],
                              cwd=self.root, capture_output=True)
        self.assertEqual(proc.returncode, 1)
        self.assertIn("索引", proc.stderr.decode())
        self.assertNotIn(self.sentinel.name.encode(), proc.stderr)
        self.assertNotIn(self.sentinel.read_bytes(), proc.stderr)

    def test_head_remains_blocked_and_archive_excludes_private_tree(self):
        self.git("add", "-f", guard.PRIVATE)
        self.git("commit", "-qm", "synthetic fixture")
        self.git("rm", "-rq", "--cached", guard.PRIVATE)
        with self.assertRaisesRegex(guard.GuardError, "当前提交"):
            guard.check(self.root)
        with zipfile.ZipFile(BytesIO(self.git("archive", "--format=zip", "HEAD"))) as archive:
            self.assertFalse(any(guard.PRIVATE in name for name in archive.namelist()))

    def test_overridden_ignore_rejected(self):
        with (self.root / ".gitignore").open("a", encoding="utf-8") as f:
            f.write("!/knowledge/enterprise/\n")
        with self.assertRaisesRegex(guard.GuardError, "未生效"):
            guard.check(self.root)

    def test_staged_rules_differ_from_checked_rules(self):
        path = self.root / ".gitignore"
        original = path.read_bytes()
        path.write_bytes(b"# removed\n")
        self.git("add", ".gitignore")
        path.write_bytes(original)
        with self.assertRaisesRegex(guard.GuardError, "暂存"):
            guard.check(self.root, staged=True)

    def test_staged_catalog_hidden_by_worktree(self):
        catalog = self.root / guard.CATALOG
        original = catalog.read_bytes()
        catalog.write_bytes(original + b'\n[[entries]]\nscope="enterprise"\nid="test"\n')
        self.git("add", guard.CATALOG)
        catalog.write_bytes(original)
        with self.assertRaisesRegex(guard.GuardError, "公共知识目录"):
            guard.check(self.root, staged=True)

    def check_commit_hook(self):
        (self.root / ".githooks/pre-commit").chmod(0o755)
        self.git("config", "core.hooksPath", ".githooks")
        self.git("commit", "-qm", "public fixture")
        self.git("add", "-f", guard.PRIVATE)
        with self.assertRaises(subprocess.CalledProcessError) as rejected:
            self.git("commit", "-qm", "must not pass")
        self.assertIn("阻断".encode(), rejected.exception.stderr)
        self.assertEqual(self.git("rev-list", "--count", "HEAD").strip(), b"1")

    def test_optional_commit_hook(self):
        self.check_commit_hook()

    def test_hook_ignores_store_alias_and_propagates_rejection(self):
        # 临时仓库没有 .venv。即使 PATH 中有商店占位程序，也要找到可用的 Python。
        aliases = self.root / "WindowsApps"
        aliases.mkdir()
        stub = aliases / "python3"
        stub.write_bytes(b"#!/bin/sh\necho invoked > alias-used\nexit 1\n")
        stub.chmod(0o755)
        os.environ["PATH"] = str(aliases) + os.pathsep + os.environ["PATH"]
        self.check_commit_hook()
        self.assertFalse((self.root / "alias-used").exists())
