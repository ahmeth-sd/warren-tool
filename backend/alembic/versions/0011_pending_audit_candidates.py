"""M10 Stage 3.2 pending audit source rows and candidate matches

Revision ID: 0011_pending_audit_candidates
Revises: 0010_small_asset_exchange
Create Date: 2026-12-27 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0011_pending_audit_candidates"
down_revision: str | Sequence[str] | None = "0010_small_asset_exchange"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_BATCH_COLUMNS = (
    "id, broker, format_type, file_hash, file_name, file_size, status, "
    "total_rows, created_count, skipped_count, error_count, summary_json, "
    "created_at, completed_at"
)
_SOURCE_COLUMNS = (
    "id, batch_id, source_index, source_line, source_account, operation, coin, "
    "change_text, remark_masked, source_ref_hash, identity_strength, classification, "
    "ledger_effect, status, decision_codes, warnings, errors, operation_known, "
    "source_event_candidate_key, event_group_id, duplicate_kind, action, "
    "transaction_id, created_at"
)


def _sqlite_fk_off(bind: sa.engine.Connection) -> None:
    if bind.dialect.name != "sqlite":
        return
    bind.exec_driver_sql("PRAGMA foreign_keys=OFF")
    if bind.exec_driver_sql("PRAGMA foreign_keys").scalar() != 0:
        raise RuntimeError("SQLite foreign_keys kapatılamadı; migration güvenli değil.")


def _assert_fk_clean(bind: sa.engine.Connection) -> None:
    if bind.dialect.name != "sqlite":
        return
    violations = bind.exec_driver_sql("PRAGMA foreign_key_check").fetchall()
    if violations:
        raise RuntimeError(f"Migration sonrası foreign_key_check ihlali: {violations[:5]}")


def _create_batches_table(name: str, *, pending: bool) -> None:
    columns = [
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("broker", sa.String(length=32), nullable=False),
        sa.Column("format_type", sa.String(length=32), nullable=False),
        sa.Column("file_hash", sa.String(length=64), nullable=False),
        sa.Column("file_name", sa.String(length=255), nullable=True),
        sa.Column("file_size", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("total_rows", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("skipped_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("error_count", sa.Integer(), nullable=False, server_default="0"),
    ]
    if pending:
        columns.append(
            sa.Column("pending_count", sa.Integer(), nullable=False, server_default="0")
        )
    columns.extend(
        [
            sa.Column("summary_json", sa.JSON(), nullable=False),
            sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
            sa.Column("completed_at", sa.DateTime(), nullable=True),
            sa.PrimaryKeyConstraint("id", name="pk_import_batches"),
            sa.CheckConstraint("broker IN ('IBKR', 'BINANCE')", name="broker"),
            sa.CheckConstraint(
                "status IN ('previewed', 'committed', 'partial', 'failed')", name="status"
            ),
            sa.CheckConstraint("length(file_hash) = 64", name="file_hash_length"),
            sa.CheckConstraint("total_rows >= 0", name="total_rows_non_negative"),
            sa.CheckConstraint("created_count >= 0", name="created_count_non_negative"),
            sa.CheckConstraint("skipped_count >= 0", name="skipped_count_non_negative"),
            sa.CheckConstraint("error_count >= 0", name="error_count_non_negative"),
        ]
    )
    if pending:
        columns.append(
            sa.CheckConstraint("pending_count >= 0", name="pending_count_non_negative")
        )
    op.create_table(name, *columns)


def _create_source_rows_table(name: str, *, pending: bool) -> None:
    status_length = 64 if pending else 20
    action_check = (
        "action IN ('imported', 'already_imported', 'pending', 'skipped', 'error', 'unsupported')"
        if pending
        else "action IN ('imported', 'already_imported', 'skipped', 'error', 'unsupported')"
    )
    op.create_table(
        name,
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("batch_id", sa.Integer(), nullable=False),
        sa.Column("source_index", sa.Integer(), nullable=False),
        sa.Column("source_line", sa.Integer(), nullable=True),
        sa.Column("source_account", sa.String(length=120), nullable=True),
        sa.Column("operation", sa.String(length=80), nullable=True),
        sa.Column("coin", sa.String(length=32), nullable=True),
        sa.Column("change_text", sa.String(length=64), nullable=True),
        sa.Column("remark_masked", sa.String(length=255), nullable=True),
        sa.Column("source_ref_hash", sa.String(length=64), nullable=True),
        sa.Column("identity_strength", sa.String(length=32), nullable=True),
        sa.Column("classification", sa.String(length=32), nullable=True),
        sa.Column("ledger_effect", sa.String(length=32), nullable=True),
        sa.Column("status", sa.String(length=status_length), nullable=False),
        sa.Column("decision_codes", sa.JSON(), nullable=False),
        sa.Column("warnings", sa.JSON(), nullable=False),
        sa.Column("errors", sa.JSON(), nullable=False),
        sa.Column("operation_known", sa.Boolean(), nullable=True),
        sa.Column("source_event_candidate_key", sa.String(length=64), nullable=True),
        sa.Column("event_group_id", sa.String(length=64), nullable=True),
        sa.Column("duplicate_kind", sa.String(length=32), nullable=True),
        sa.Column("action", sa.String(length=20), nullable=False),
        sa.Column("transaction_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.PrimaryKeyConstraint("id", name="pk_import_source_rows"),
        sa.ForeignKeyConstraint(
            ["batch_id"],
            ["import_batches.id"],
            name="fk_import_source_rows_batch_id_import_batches",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["transaction_id"],
            ["portfolio_transactions.id"],
            name="fk_import_source_rows_transaction_id_portfolio_transactions",
            ondelete="SET NULL",
        ),
        sa.UniqueConstraint("batch_id", "source_index", name="uq_import_source_rows_batch_index"),
        sa.CheckConstraint("source_index >= 0", name="source_index_non_negative"),
        sa.CheckConstraint(action_check, name="action"),
    )


def _create_candidate_matches_table() -> None:
    op.create_table(
        "import_candidate_matches",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("batch_id", sa.Integer(), nullable=False),
        sa.Column("candidate_key", sa.String(length=64), nullable=False),
        sa.Column("event_group_id", sa.String(length=64), nullable=True),
        sa.Column("kind", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=64), nullable=False),
        sa.Column("coin", sa.String(length=32), nullable=True),
        sa.Column("principal_quantity", sa.String(length=64), nullable=True),
        sa.Column("settlement_quantity", sa.String(length=64), nullable=True),
        sa.Column("yield_quantity", sa.String(length=64), nullable=True),
        sa.Column("source_rows", sa.JSON(), nullable=False),
        sa.Column("details", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_import_candidate_matches")),
        sa.ForeignKeyConstraint(
            ["batch_id"],
            ["import_batches.id"],
            name=op.f("fk_import_candidate_matches_batch_id_import_batches"),
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint(
            "batch_id", "candidate_key", name=op.f("uq_import_candidate_matches_batch_key")
        ),
        sa.CheckConstraint(
            "length(candidate_key) = 64",
            name=op.f("ck_import_candidate_matches_candidate_key_length"),
        ),
    )
    op.create_index(
        "ix_import_candidate_matches_batch_id", "import_candidate_matches", ["batch_id"]
    )
    op.create_index("ix_import_candidate_matches_status", "import_candidate_matches", ["status"])


def _create_batch_indexes() -> None:
    op.create_index("ix_import_batches_file_hash", "import_batches", ["file_hash"])
    op.create_index("ix_import_batches_broker_created", "import_batches", ["broker", "created_at"])


def _create_source_indexes() -> None:
    op.create_index(
        "ix_import_source_rows_batch_index", "import_source_rows", ["batch_id", "source_index"]
    )
    op.create_index(
        "ix_import_source_rows_transaction_id", "import_source_rows", ["transaction_id"]
    )


def upgrade() -> None:
    bind = op.get_bind()
    _sqlite_fk_off(bind)

    _create_batches_table("import_batches_0011_new", pending=True)
    op.execute(
        sa.text(
            "INSERT INTO import_batches_0011_new "
            f"({_BATCH_COLUMNS}) SELECT {_BATCH_COLUMNS} FROM import_batches"
        )
    )
    op.drop_table("import_batches")
    op.rename_table("import_batches_0011_new", "import_batches")
    _create_batch_indexes()

    _create_source_rows_table("import_source_rows_0011_new", pending=True)
    op.execute(
        sa.text(
            "INSERT INTO import_source_rows_0011_new "
            f"({_SOURCE_COLUMNS}) SELECT {_SOURCE_COLUMNS} FROM import_source_rows"
        )
    )
    op.drop_table("import_source_rows")
    op.rename_table("import_source_rows_0011_new", "import_source_rows")
    _create_source_indexes()

    _create_candidate_matches_table()
    _assert_fk_clean(bind)


def downgrade() -> None:
    bind = op.get_bind()
    _assert_fk_clean(bind)
    pending_rows = bind.exec_driver_sql(
        "SELECT 1 FROM import_source_rows WHERE action = 'pending' LIMIT 1"
    ).first()
    if pending_rows is not None:
        raise RuntimeError(
            "0011 downgrade reddedildi: pending audit kaynak satırları var; veri kaybını "
            "önlemek için önce bu kayıtları açıkça kaldırın."
        )
    pending_batches = bind.exec_driver_sql(
        "SELECT 1 FROM import_batches WHERE pending_count > 0 LIMIT 1"
    ).first()
    if pending_batches is not None:
        raise RuntimeError(
            "0011 downgrade reddedildi: pending sayacı olan import batch kayıtları var; "
            "veri kaybını önlemek için önce bu kayıtları açıkça kaldırın."
        )
    matches = bind.exec_driver_sql("SELECT 1 FROM import_candidate_matches LIMIT 1").first()
    if matches is not None:
        raise RuntimeError(
            "0011 downgrade reddedildi: aday eşleşme audit kayıtları var; veri kaybını "
            "önlemek için önce bu kayıtları açıkça kaldırın."
        )
    _sqlite_fk_off(bind)

    op.drop_index("ix_import_candidate_matches_status", table_name="import_candidate_matches")
    op.drop_index("ix_import_candidate_matches_batch_id", table_name="import_candidate_matches")
    op.drop_table("import_candidate_matches")

    _create_batches_table("import_batches_0011_old", pending=False)
    op.execute(
        sa.text(
            "INSERT INTO import_batches_0011_old "
            f"({_BATCH_COLUMNS}) SELECT {_BATCH_COLUMNS} FROM import_batches"
        )
    )
    op.drop_table("import_batches")
    op.rename_table("import_batches_0011_old", "import_batches")
    _create_batch_indexes()

    _create_source_rows_table("import_source_rows_0011_old", pending=False)
    op.execute(
        sa.text(
            "INSERT INTO import_source_rows_0011_old "
            f"({_SOURCE_COLUMNS}) SELECT {_SOURCE_COLUMNS} FROM import_source_rows"
        )
    )
    op.drop_table("import_source_rows")
    op.rename_table("import_source_rows_0011_old", "import_source_rows")
    _create_source_indexes()
    _assert_fk_clean(bind)
