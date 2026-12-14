"""Database backup endpoints (local-first admin tooling).

Backups always target the configured SQLite file and a server-side directory
next to it; callers cannot choose arbitrary filesystem paths.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, HTTPException, Request, status

from app.api.schemas.backup import BackupListItemRead, BackupListRead, BackupRead
from app.db.backup import (
    BackupError,
    UnsupportedDatabaseError,
    create_backup,
    default_backup_dir,
    list_backups,
)

logger = logging.getLogger(__name__)

router = APIRouter(tags=["db-admin"])


@router.post(
    "/db/backup",
    response_model=BackupRead,
    status_code=status.HTTP_201_CREATED,
    responses={
        422: {"description": "Database is not a backup-eligible SQLite file"},
        500: {"description": "Backup could not be created or verified"},
    },
)
def create_db_backup(request: Request) -> BackupRead:
    """Create and integrity-verify a new SQLite backup."""
    database_url = request.app.state.settings.database_url
    try:
        info = create_backup(database_url)
    except UnsupportedDatabaseError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc
    except BackupError as exc:
        logger.warning("Database backup failed: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Veritabanı yedeği oluşturulamadı.",
        ) from exc
    return BackupRead(
        filename=info.filename,
        size_bytes=info.size_bytes,
        integrity_check=info.integrity_check,
        created_at=info.created_at,
        table_counts=info.table_counts,
    )


@router.get("/db/backups", response_model=BackupListRead)
def list_db_backups(request: Request) -> BackupListRead:
    """List existing backups with their integrity-check results."""
    database_url = request.app.state.settings.database_url
    try:
        directory = default_backup_dir(database_url)
    except UnsupportedDatabaseError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc
    items = [
        BackupListItemRead(
            filename=info.filename,
            size_bytes=info.size_bytes,
            modified_at=info.modified_at,
            integrity_check=info.integrity_check,
        )
        for info in list_backups(directory)
    ]
    return BackupListRead(items=items)
