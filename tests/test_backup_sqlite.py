"""Проверки согласованности, восстановления и безопасной ротации backup."""
from contextlib import closing
from pathlib import Path
import sqlite3
import os
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from scripts import backup_sqlite as backup


class BackupTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='bot_backup_test_')
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.source = self.root / 'source.db'
        self.output = self.root / 'backups'
        with closing(sqlite3.connect(self.source)) as db:
            db.execute('CREATE TABLE items (id INTEGER PRIMARY KEY, value TEXT)')
            db.execute("INSERT INTO items VALUES (1, 'проверка')")
            db.commit()

    def test_live_wal_snapshot_restores_committed_rows_only(self):
        with closing(sqlite3.connect(self.source)) as writer:
            writer.execute('PRAGMA journal_mode=WAL')
            writer.execute("INSERT INTO items VALUES (2, 'committed WAL')")
            writer.commit()
            writer.execute("INSERT INTO items VALUES (3, 'uncommitted')")
            path = backup.backup_database(self.source, self.output, verify=True)
            writer.rollback()
        with closing(sqlite3.connect(path)) as restored:
            self.assertEqual(restored.execute('SELECT id FROM items ORDER BY id').fetchall(), [(1,), (2,)])
        backup.verify_restore(path)

    def test_rotation_keeps_latest_and_preserves_unrelated_files(self):
        self.output.mkdir()
        protected = self.output / 'source_before_cleanup.db'
        protected.write_bytes(b'private archive')
        paths = [backup.backup_database(self.source, self.output, verify=True) for _ in range(4)]
        backup.prune_backups(self.source, self.output, 2)
        self.assertEqual([p.exists() for p in paths], [False, False, True, True])
        self.assertEqual(protected.read_bytes(), b'private archive')

    def test_failed_restore_does_not_publish_partial_backup(self):
        previous = backup.backup_database(self.source, self.output, verify=True)
        with patch.object(backup, 'verify_restore', side_effect=RuntimeError('restore failed')):
            with self.assertRaises(RuntimeError):
                backup.backup_database(self.source, self.output, verify=True)
        self.assertEqual(list(self.output.iterdir()), [previous])

    def test_missing_source_is_never_created(self):
        missing = self.root / 'missing.db'
        with self.assertRaises(FileNotFoundError):
            backup.backup_database(missing, self.output, verify=True)
        self.assertFalse(missing.exists())

    def test_updater_cli_creates_verified_backup_with_service_db_path(self):
        result = subprocess.run(
            [sys.executable, str(Path(backup.__file__)), '--output-dir', str(self.output),
             '--verify-restore', '--keep', '7'],
            env={**os.environ, 'DB_PATH': str(self.source)},
            capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('restore_verified=True', result.stderr)
        path, = self.output.iterdir()
        with closing(sqlite3.connect(path)) as restored:
            self.assertEqual(restored.execute('SELECT value FROM items').fetchall(), [('проверка',)])

    def test_corrupt_source_does_not_publish_backup(self):
        self.source.write_bytes(b'not sqlite')
        with self.assertRaises(sqlite3.DatabaseError):
            backup.backup_database(self.source, self.output, verify=True)
        self.assertEqual(list(self.output.iterdir()), [])


if __name__ == '__main__':
    unittest.main()
