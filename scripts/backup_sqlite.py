import argparse
from contextlib import closing
import hashlib
import logging
import re
import sqlite3
import sys
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

load_dotenv()

from app.config import DB_PATH  # noqa: E402


def database_digest(connection: sqlite3.Connection) -> str:
    """Контрольная сумма схемы и данных без вывода содержимого в лог."""
    digest = hashlib.sha256()
    for line in connection.iterdump():
        digest.update(line.encode('utf-8') + b'\n')
    return digest.hexdigest()


def check_database(connection: sqlite3.Connection) -> None:
    if connection.execute('PRAGMA integrity_check').fetchall() != [('ok',)]:
        raise RuntimeError('SQLite integrity check failed')
    if connection.execute('PRAGMA foreign_key_check').fetchall():
        raise RuntimeError('SQLite foreign key check failed')


def verify_restore(backup_path: Path) -> None:
    """Восстановить во временную базу и сравнить схему и все данные."""
    with tempfile.TemporaryDirectory(prefix='bot_restore_check_') as directory:
        restored_path = Path(directory) / 'restored.db'
        with closing(sqlite3.connect(backup_path.resolve().as_uri() + '?mode=ro', uri=True)) as source:
            with closing(sqlite3.connect(restored_path)) as restored:
                source.backup(restored)
                check_database(restored)
                if database_digest(source) != database_digest(restored):
                    raise RuntimeError('Restored database differs from backup')


def backup_database(source_path: Path, output_dir: Path, *, verify: bool = False) -> Path:
    source_path = source_path.resolve()
    if not source_path.exists():
        raise FileNotFoundError(f"SQLite database not found: {source_path}")

    output_dir.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now(UTC).strftime("%Y%m%d_%H%M%S_%f")
    backup_path = output_dir / f"{source_path.stem}_{timestamp}_{uuid4().hex[:8]}.db"
    temporary_path = backup_path.with_suffix('.db.tmp')
    try:
        # mode=ro запрещает создать пустую исходную базу при ошибке пути.
        with closing(sqlite3.connect(source_path.as_uri() + '?mode=ro', uri=True)) as source:
            with closing(sqlite3.connect(temporary_path)) as target:
                source.backup(target)
                target.execute('PRAGMA journal_mode=DELETE')
                check_database(target)
        if verify:
            verify_restore(temporary_path)
        temporary_path.replace(backup_path)
    finally:
        temporary_path.unlink(missing_ok=True)
    return backup_path


def prune_backups(source_path: Path, output_dir: Path, keep: int) -> None:
    """Удалять только собственные завершённые backup-файлы; архивы не трогать."""
    if keep < 1:
        return
    pattern = re.compile(re.escape(source_path.stem) + r'_\d{8}_\d{6}_\d{6}_[0-9a-f]{8}\.db')
    backups = sorted((p for p in output_dir.iterdir() if p.is_file() and pattern.fullmatch(p.name)),
                     key=lambda p: p.name, reverse=True)
    for path in backups[keep:]:
        path.unlink()


def main() -> int:
    parser = argparse.ArgumentParser(description="Create a consistent SQLite backup.")
    parser.add_argument("--db", default=DB_PATH, help="Source SQLite database path.")
    parser.add_argument(
        "--output-dir",
        default="backups",
        help="Directory where backup files are written.",
    )
    parser.add_argument('--verify-restore', action='store_true', help='Restore into a temporary DB and compare all data.')
    parser.add_argument('--keep', type=int, default=0, help='Keep this many backups in output-dir; 0 disables pruning.')
    parser.add_argument('--interval-seconds', type=int, default=0, help='Repeat after this interval; 0 runs once.')
    args = parser.parse_args()
    source_path, output_dir = Path(args.db), Path(args.output_dir)
    if args.keep < 0 or args.interval_seconds < 0:
        parser.error('--keep and --interval-seconds must be non-negative')
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
    while True:
        try:
            backup_path = backup_database(source_path, output_dir, verify=args.verify_restore)
            # Ротация выполняется только после успешного создания и проверки новой копии.
            prune_backups(source_path, output_dir, args.keep)
            logging.info('Backup written: %s; restore_verified=%s', backup_path, args.verify_restore)
        except Exception:
            logging.exception('SQLite backup failed')
            if not args.interval_seconds:
                return 1
            time.sleep(min(300, args.interval_seconds))
            continue
        if not args.interval_seconds:
            return 0
        time.sleep(args.interval_seconds)


if __name__ == "__main__":
    raise SystemExit(main())
