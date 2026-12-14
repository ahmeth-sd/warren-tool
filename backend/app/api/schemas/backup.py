"""Request/response schemas for database backup endpoints."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel


class BackupRead(BaseModel):
    """Result of a newly created, integrity-verified backup."""

    filename: str
    size_bytes: int
    integrity_check: str
    created_at: datetime
    table_counts: dict[str, int]


class BackupListItemRead(BaseModel):
    """One existing backup file in the archive listing."""

    filename: str
    size_bytes: int
    modified_at: datetime
    integrity_check: str


class BackupListRead(BaseModel):
    """All backups in the configured backup directory, newest first."""

    items: list[BackupListItemRead]
