"""SQLite online backup tooling.

Uses the stdlib ``sqlite3`` online backup API (``Connection.backup``), which
copies a consistent snapshot without stopping the application.  Every backup
is verified with ``PRAGMA integrity_check`` before it is reported as usable.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from sqlalchemy.engine import make_url

CORE_TABLES = ("instruments", "ohlcv_bars", "ai_reports")


class BackupError(Exception):
    """Raised when a backup cannot be created or verified."""


class UnsupportedDatabaseError(BackupError):
    """Raised when the configured database is not a SQLite file database."""


@dataclass(frozen=True, slots=True)
class BackupInfo:
    """Verified backup metadata."""

    filename: str
    path: Path
    size_bytes: int
    integrity_check: str
    created_at: datetime
    table_counts: dict[str, int]


@dataclass(frozen=True, slots=True)
class BackupFileInfo:
    """Metadata for an existing backup file."""

    filename: str
    path: Path
    size_bytes: int
    modified_at: datetime
    integrity_check: str


def resolve_sqlite_path(database_url: str) -> Path:
    """Return the on-disk SQLite path for ``database_url``."""
    url = make_url(database_url)
    if not url.drivername.startswith("sqlite"):
        raise UnsupportedDatabaseError("Yedekleme yalnızca SQLite veritabanları için desteklenir.")
    database = url.database
    if database is None or database == "" or database == ":memory:":
        raise UnsupportedDatabaseError(
            "Bellek içi SQLite veritabanı yedeklenemez; dosya tabanlı DATABASE_URL gerekir."
        )
    path = Path(database).expanduser()
    if not path.is_absolute():
        path = Path.cwd() / path
    return path


def default_backup_dir(database_url: str) -> Path:
    """Return the default backup directory next to the database file."""
    return resolve_sqlite_path(database_url).parent / "backups"


def create_backup(
    database_url: str,
    backup_dir: Path | None = None,
    *,
    now: datetime | None = None,
) -> BackupInfo:
    """Create a verified online backup and return its metadata."""
    source_path = resolve_sqlite_path(database_url)
    if not source_path.is_file():
        raise BackupError(f"Veritabanı dosyası bulunamadı: {source_path.name}")

    created_at = now or datetime.now()
    directory = backup_dir or default_backup_dir(database_url)
    try:
        directory.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise BackupError("Yedek dizini oluşturulamadı.") from exc

    filename, destination_path = _reserve_backup_file(directory, created_at)

    try:
        source = sqlite3.connect(f"{source_path.as_uri()}?mode=ro", uri=True, timeout=30)
        try:
            destination = sqlite3.connect(destination_path, timeout=30)
            try:
                source.backup(destination)
            finally:
                destination.close()
        finally:
            source.close()
    except sqlite3.Error as exc:
        destination_path.unlink(missing_ok=True)
        raise BackupError("Veritabanı yedeği oluşturulamadı.") from exc

    try:
        integrity, table_counts = _verify_backup(destination_path)
    except BackupError:
        destination_path.unlink(missing_ok=True)
        raise
    if integrity != "ok":
        destination_path.unlink(missing_ok=True)
        raise BackupError("Yedek bütünlük kontrolünden geçemedi; yedek dosyası silindi.")

    return BackupInfo(
        filename=filename,
        path=destination_path,
        size_bytes=destination_path.stat().st_size,
        integrity_check=integrity,
        created_at=created_at,
        table_counts=table_counts,
    )


def list_backups(backup_dir: Path) -> list[BackupFileInfo]:
    """List backup files newest-first with per-file integrity results."""
    if not backup_dir.is_dir():
        return []

    infos: list[BackupFileInfo] = []
    for path in backup_dir.glob("marketscope-*.db"):
        stat = path.stat()
        try:
            integrity, _counts = _verify_backup(path)
        except BackupError:
            integrity = "unverified"
        infos.append(
            BackupFileInfo(
                filename=path.name,
                path=path,
                size_bytes=stat.st_size,
                modified_at=datetime.fromtimestamp(stat.st_mtime),
                integrity_check=integrity,
            )
        )
    infos.sort(key=lambda info: info.modified_at, reverse=True)
    return infos


def _verify_backup(path: Path) -> tuple[str, dict[str, int]]:
    try:
        connection = sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True, timeout=30)
        try:
            row = connection.execute("PRAGMA integrity_check").fetchone()
            integrity = str(row[0]) if row else "unknown"
            counts: dict[str, int] = {}
            existing = {
                str(r[0])
                for r in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'"
                ).fetchall()
            }
            for table in CORE_TABLES:
                if table in existing:
                    counts[table] = int(
                        connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                    )
            return integrity, counts
        finally:
            connection.close()
    except sqlite3.Error as exc:
        raise BackupError("Yedek dosyası doğrulanamadı.") from exc


def _reserve_backup_file(directory: Path, created_at: datetime) -> tuple[str, Path]:
    """Atomically reserve a unique backup filename inside ``directory``."""
    stem = f"marketscope-{created_at.strftime('%Y%m%d-%H%M%S')}"
    counter = 1
    while True:
        filename = f"{stem}.db" if counter == 1 else f"{stem}-{counter}.db"
        candidate = directory / filename
        try:
            candidate.touch(exist_ok=False)
            return filename, candidate
        except FileExistsError:
            counter += 1


def main(argv: list[str] | None = None) -> int:
    """CLI entry point: ``python -m app.db.backup [--output-dir PATH]``."""
    parser = argparse.ArgumentParser(description="MarketScope AI SQLite yedekleme aracı")
    parser.add_argument("--output-dir", type=Path, default=None, help="Yedek dizini")
    args = parser.parse_args(argv)

    from app.core.config import get_settings

    settings = get_settings()
    try:
        info = create_backup(
            settings.database_url,
            backup_dir=args.output_dir,
        )
    except BackupError as exc:
        print(f"Hata: {exc}", file=sys.stderr)
        return 1

    print(
        json.dumps(
            {
                "filename": info.filename,
                "path": str(info.path),
                "size_bytes": info.size_bytes,
                "integrity_check": info.integrity_check,
                "created_at": info.created_at.isoformat(),
                "table_counts": info.table_counts,
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
