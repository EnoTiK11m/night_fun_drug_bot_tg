import os
from pathlib import Path
import sqlite3
import tempfile
import time
import unittest
from unittest.mock import patch

from app.infrastructure import recovery
from scripts import host_update as host


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def test_sqlite_check_rejects_corrupt_file(self):
        db = self.root / "database"
        with sqlite3.connect(db) as conn:
            conn.execute("CREATE TABLE test (value TEXT)")
        conn.close()
        recovery.check_database(db)
        db.write_bytes(b"invalid")
        with self.assertRaises(sqlite3.DatabaseError):
            recovery.check_database(db)

    def test_restore_only_recent_search(self):
        state = dict(tags="test", blacklist={"tag"}, used_posts={42}, current_pid=3, last_used=time.monotonic())
        path = self.root / "search"
        recovery.save(path, recovery.search_snapshot({1: state, 2: dict(state, last_used=time.monotonic()-1900)}))
        restored = {}
        recovery.restore_search(path, restored)
        self.assertEqual(list(restored), [1])
        self.assertEqual(restored[1]["used_posts"], {42})
        self.assertEqual(restored[1]["blacklist"], {"tag"})

    def test_late_restart_fails_health(self):
        with patch.object(host, "compose", return_value="id"), patch.object(host.time, "sleep"), \
                patch.object(host, "run", side_effect=["true 0", "true 1"]):
            with self.assertRaisesRegex(RuntimeError, "restarted"):
                host.monitor_candidate()

    @unittest.skipUnless(os.name == "posix", "Linux updater")
    def test_exclusive_updates(self):
        with patch.object(host, "PROJECT", self.root), patch.object(host, "deploy") as deploy:
            deploy.side_effect = lambda **kwargs: host.locked_deploy()
            host.locked_deploy()
            deploy.assert_called_once()

    def test_low_disk(self):
        with patch.object(host, "run", return_value="/docker"), patch.object(host.shutil, "disk_usage") as usage:
            usage.return_value.free = 1024
            with self.assertRaisesRegex(RuntimeError, "GiB"):
                host.check_space()

    def test_retire_only_unused_candidate(self):
        tag = "night-fun-drug-bot:candidate-123456abcdef"
        with patch.object(host, "run", side_effect=["old", "unused", "", ""]) as run:
            host.retire_image("other-image", set())
            run.assert_not_called()
            host.retire_image(tag, {"old"})
            self.assertEqual(run.call_count, 1)
            host.retire_image(tag, {"old"})
            run.assert_called_with("docker", "image", "rm", tag, timeout=30)

    def test_delayed_failure_restores_old_image_and_quarantines_commit(self):
        target = "b" * 40
        state = self.root / "state"
        state.write_text('{"commit":"old"}', encoding="utf-8")
        images = []

        def compose(*args, **kwargs):
            if args[0] == "up":
                images.append(kwargs["override"].read_text())

        with (
            patch.object(host, "PROJECT", self.root),
            patch.object(host, "STATE", state),
            patch.object(host, "PENDING", self.root / "pending"),
            patch.object(host, "container_image", return_value="sha256:old"),
            patch.object(host, "remote_git", side_effect=[target+" refs/heads/main", str(self.root)]),
            patch.object(host, "run", return_value=target),
            patch.object(host, "check_space"),
            patch.object(host, "compose", side_effect=compose),
            patch.object(host, "health_status", return_value=(True, "ok")),
            patch.object(host, "monitor_candidate", side_effect=RuntimeError("late restart")),
            patch.object(host.time, "sleep"),
            patch.object(host, "report_failure") as report,
        ):
            with self.assertRaisesRegex(RuntimeError, "late restart"):
                host.deploy()
            self.assertEqual(report.call_args.args[1], "probation")
            self.assertIn("sha256:old", images[1])
            self.assertEqual((self.root / ".failed-candidate").read_text(), target)
            self.assertEqual(state.read_text(), '{"commit":"old"}')
