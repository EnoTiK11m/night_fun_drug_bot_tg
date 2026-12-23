import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

from app.infrastructure import recovery
from app.services.zip_export import ZipExportManager


class ZipRecoveryTests(unittest.TestCase):
    def test_restore_only_allowed_pending_exports(self):
        manager = ZipExportManager(application=SimpleNamespace(bot=None), source_loader=None, queue_capacity=4)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "pending.json"
            now = time.time()
            recovery.save(path, [
                ["a"*32, 1, 1, "favorites", None, "test", 1, now],
                ["b"*32, 2, 2, "favorites", None, "test", 2, now],
                ["c"*32, 3, 3, "favorites", None, "test", 3, now-1900],
            ])
            manager.restore_pending(path, lambda user, *_: user != 2)
            self.assertEqual(list(manager._pending_job_ids), ["a"*32])
            self.assertTrue(manager._jobs_by_id["a"*32].ready_event.is_set())
            self.assertEqual(len(recovery.load(path)), 1)
