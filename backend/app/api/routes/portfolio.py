"""Portfolio ledger, accounts, manual assets and FX endpoints."""

from __future__ import annotations

from decimal import Decimal
from typing import Annotated, NoReturn

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    Request,
    Response,
    UploadFile,
    status,
)
from sqlalchemy.exc import OperationalError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.api.deps import get_db
from app.api.schemas.portfolio import (
    AccountCreate,
    AccountRead,
    AccountUpdate,
    AssetTransferCreate,
    AssetTransferRead,
    ExternalTransferCreate,
    FxRateManualCreate,
    FxRateRead,
    FxRateUpsertResponse,
    FxRefreshItemRead,
    FxRefreshResponse,
    ImportCommitPayload,
    ImportCommitResponse,
    ImportPreviewResponse,
    ManualAssetCreate,
    ManualAssetRead,
    ManualAssetUpdate,
    ManualAssetValuationCreate,
    ManualAssetValuationRead,
    PortfolioOverviewResponse,
    TokenMigrationCreate,
    TransactionCreate,
    TransactionRead,
)
from app.db.models import FxRate, ManualAsset, ManualAssetValuation, PortfolioTransaction
from app.portfolio_constants import DEFAULT_DISPLAY_CURRENCY
from app.services import import_adapters
from app.services import portfolio as portfolio_service
from app.services.portfolio import (
    PortfolioConflictError,
    PortfolioError,
    PortfolioNotFoundError,
    PortfolioValidationError,
    TransactionInput,
)

router = APIRouter(prefix="/portfolio", tags=["portfolio"])


def _raise_http(exc: PortfolioError) -> NoReturn:
    if isinstance(exc, PortfolioNotFoundError):
        code = status.HTTP_404_NOT_FOUND
    elif isinstance(exc, PortfolioConflictError):
        code = status.HTTP_409_CONFLICT
    elif isinstance(exc, PortfolioValidationError):
        code = status.HTTP_422_UNPROCESSABLE_CONTENT
    else:
        code = status.HTTP_400_BAD_REQUEST
    raise HTTPException(status_code=code, detail=str(exc)) from exc


def _account_to_read(account: object) -> AccountRead:
    return AccountRead.model_validate(account)


def _valuation_to_read(valuation: ManualAssetValuation) -> ManualAssetValuationRead:
    return ManualAssetValuationRead(
        id=valuation.id,
        manual_asset_id=valuation.manual_asset_id,
        valuation_date=valuation.valuation_date,
        unit_price=valuation.unit_price,
        source=valuation.source,
        note=valuation.note,
        created_at=valuation.created_at,
    )


def _manual_asset_to_read(
    asset: ManualAsset, latest: ManualAssetValuation | None
) -> ManualAssetRead:
    return ManualAssetRead(
        id=asset.id,
        symbol=asset.symbol,
        name=asset.name,
        asset_type=asset.asset_type,
        currency=asset.currency,
        unit=asset.unit,
        note=asset.note,
        is_active=asset.is_active,
        created_at=asset.created_at,
        updated_at=asset.updated_at,
        latest_valuation=_valuation_to_read(latest) if latest is not None else None,
    )


def _transaction_to_read(transaction: PortfolioTransaction) -> TransactionRead:
    instrument = transaction.instrument
    manual_asset = transaction.manual_asset
    transfer_account = transaction.transfer_account
    if transaction.instrument_id is not None and instrument is not None:
        asset_kind: str | None = "instrument"
        symbol: str | None = instrument.symbol
        asset_name: str | None = instrument.name
    elif transaction.manual_asset_id is not None and manual_asset is not None:
        asset_kind = "manual_asset"
        symbol = manual_asset.symbol
        asset_name = manual_asset.name
    else:
        asset_kind = None
        symbol = None
        asset_name = None

    return TransactionRead(
        id=transaction.id,
        account_id=transaction.account_id,
        account_name=transaction.account.name,
        account_currency=transaction.account.currency,
        transaction_type=transaction.transaction_type,
        executed_at=transaction.executed_at,
        quantity=transaction.quantity,
        unit_price=transaction.unit_price,
        fee=transaction.fee,
        currency=transaction.currency,
        fx_rate=transaction.fx_rate,
        instrument_id=transaction.instrument_id,
        manual_asset_id=transaction.manual_asset_id,
        asset_kind=asset_kind,
        symbol=symbol,
        asset_name=asset_name,
        transfer_account_id=transaction.transfer_account_id,
        transfer_account_name=(transfer_account.name if transfer_account is not None else None),
        secondary_instrument_id=transaction.secondary_instrument_id,
        secondary_manual_asset_id=transaction.secondary_manual_asset_id,
        secondary_quantity=transaction.secondary_quantity,
        fee_instrument_id=transaction.fee_instrument_id,
        fee_manual_asset_id=transaction.fee_manual_asset_id,
        fee_quantity=transaction.fee_quantity,
        total_value=transaction.total_value,
        valuation_method=transaction.valuation_method,
        settlement_conversion_method=transaction.settlement_conversion_method,
        fee_audits=list(transaction.fee_audit_json or []),
        transfer_group_id=transaction.transfer_group_id,
        note=transaction.note,
        created_at=transaction.created_at,
        updated_at=transaction.updated_at,
    )


def _transaction_input(body: TransactionCreate) -> TransactionInput:
    return TransactionInput(
        account_id=body.account_id,
        transaction_type=body.transaction_type,
        executed_at=body.executed_at,
        quantity=body.quantity,
        unit_price=body.unit_price,
        fee=body.fee,
        currency=body.currency,
        fx_rate=body.fx_rate,
        instrument_id=body.instrument_id,
        manual_asset_id=body.manual_asset_id,
        transfer_account_id=body.transfer_account_id,
        secondary_instrument_id=body.secondary_instrument_id,
        secondary_manual_asset_id=body.secondary_manual_asset_id,
        secondary_quantity=body.secondary_quantity,
        fee_instrument_id=body.fee_instrument_id,
        fee_manual_asset_id=body.fee_manual_asset_id,
        fee_quantity=body.fee_quantity,
        total_value=body.total_value,
        valuation_method=body.valuation_method,
        settlement_conversion_method=body.settlement_conversion_method,
        transfer_group_id=body.transfer_group_id,
        note=body.note,
    )


# ---------------------------------------------------------------------------
# Overview
# ---------------------------------------------------------------------------


@router.get("", response_model=PortfolioOverviewResponse)
def get_portfolio(
    db: Annotated[Session, Depends(get_db)],
    display_currency: Annotated[str | None, Query(min_length=3, max_length=3)] = None,
    reporting_currency: Annotated[str | None, Query(min_length=3, max_length=3)] = None,
) -> PortfolioOverviewResponse:
    """Return the full portfolio valuation in the selected display/reporting currency.

    ``reporting_currency`` defaults to ``display_currency`` (legacy parameter),
    which in turn defaults to TRY. Both parameters remain supported for
    backward compatibility with M8/M8.1 clients.
    """
    effective_display = display_currency or reporting_currency or DEFAULT_DISPLAY_CURRENCY
    effective_reporting = reporting_currency or display_currency or DEFAULT_DISPLAY_CURRENCY
    try:
        data = portfolio_service.build_portfolio_overview(
            db,
            effective_display,
            reporting_currency=effective_reporting,
        )
    except PortfolioError as exc:
        db.rollback()
        _raise_http(exc)
    return PortfolioOverviewResponse(**data)


# ---------------------------------------------------------------------------
# Accounts
# ---------------------------------------------------------------------------


@router.get("/accounts", response_model=list[AccountRead])
def list_accounts(db: Annotated[Session, Depends(get_db)]) -> list[AccountRead]:
    return [_account_to_read(account) for account in portfolio_service.list_accounts(db)]


@router.post("/accounts", response_model=AccountRead, status_code=status.HTTP_201_CREATED)
def create_account(
    db: Annotated[Session, Depends(get_db)],
    body: AccountCreate,
) -> AccountRead:
    try:
        account = portfolio_service.create_account(
            db,
            name=body.name,
            currency=body.currency,
            broker=body.broker,
            account_type=body.account_type,
            note=body.note,
        )
    except PortfolioError as exc:
        db.rollback()
        _raise_http(exc)
    db.commit()
    db.refresh(account)
    return _account_to_read(account)


@router.patch("/accounts/{account_id}", response_model=AccountRead)
def update_account(
    account_id: int,
    db: Annotated[Session, Depends(get_db)],
    body: AccountUpdate,
) -> AccountRead:
    try:
        account = portfolio_service.update_account(
            db, account_id, body.model_dump(exclude_unset=True)
        )
    except PortfolioError as exc:
        db.rollback()
        _raise_http(exc)
    db.commit()
    db.refresh(account)
    return _account_to_read(account)


@router.delete("/accounts/{account_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_account(
    account_id: int,
    db: Annotated[Session, Depends(get_db)],
) -> None:
    try:
        portfolio_service.delete_account(db, account_id)
    except PortfolioError as exc:
        db.rollback()
        _raise_http(exc)
    db.commit()


# ---------------------------------------------------------------------------
# Transactions
# ---------------------------------------------------------------------------


@router.get("/transactions", response_model=list[TransactionRead])
def list_transactions(
    db: Annotated[Session, Depends(get_db)],
    account_id: Annotated[int | None, Query(ge=1)] = None,
    transaction_type: Annotated[str | None, Query(min_length=1, max_length=20)] = None,
    limit: Annotated[int, Query(ge=1, le=1000)] = 500,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[TransactionRead]:
    try:
        transactions = portfolio_service.list_transactions(
            db,
            account_id=account_id,
            transaction_type=transaction_type,
            limit=limit,
            offset=offset,
        )
    except PortfolioError as exc:
        db.rollback()
        _raise_http(exc)
    return [_transaction_to_read(transaction) for transaction in transactions]


@router.post("/transactions", response_model=TransactionRead, status_code=status.HTTP_201_CREATED)
def create_transaction(
    db: Annotated[Session, Depends(get_db)],
    body: TransactionCreate,
    allow_duplicate: Annotated[bool, Query()] = False,
) -> TransactionRead:
    try:
        transaction = portfolio_service.create_transaction(
            db, _transaction_input(body), allow_duplicate=allow_duplicate
        )
    except PortfolioError as exc:
        db.rollback()
        _raise_http(exc)
    db.commit()
    db.refresh(transaction)
    return _transaction_to_read(transaction)


@router.put("/transactions/{transaction_id}", response_model=TransactionRead)
def update_transaction(
    transaction_id: int,
    db: Annotated[Session, Depends(get_db)],
    body: TransactionCreate,
    allow_duplicate: Annotated[bool, Query()] = False,
) -> TransactionRead:
    try:
        transaction = portfolio_service.update_transaction(
            db, transaction_id, _transaction_input(body), allow_duplicate=allow_duplicate
        )
    except PortfolioError as exc:
        db.rollback()
        _raise_http(exc)
    db.commit()
    db.refresh(transaction)
    return _transaction_to_read(transaction)


@router.delete("/transactions/{transaction_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_transaction(
    transaction_id: int,
    db: Annotated[Session, Depends(get_db)],
) -> None:
    try:
        portfolio_service.delete_transaction(db, transaction_id)
    except PortfolioError as exc:
        db.rollback()
        _raise_http(exc)
    db.commit()


@router.post(
    "/asset-transfers",
    response_model=AssetTransferRead,
    status_code=status.HTTP_201_CREATED,
)
def create_asset_transfer(
    db: Annotated[Session, Depends(get_db)],
    body: AssetTransferCreate,
) -> AssetTransferRead:
    """Create an internal paired asset-out/in account transfer atomically."""
    common = {
        "unit_price": Decimal("1"),
        "fee": Decimal("0"),
        "currency": body.currency,
        "fx_rate": body.fx_rate,
        "transfer_group_id": body.transfer_group_id,
        "note": body.note,
    }
    out_payload = TransactionInput(
        **common,
        account_id=body.source_account_id,
        transaction_type="ASSET_TRANSFER_OUT",
        executed_at=body.out_executed_at,
        quantity=body.out_quantity,
        instrument_id=body.out_instrument_id,
        manual_asset_id=body.out_manual_asset_id,
    )
    in_payload = TransactionInput(
        **common,
        account_id=body.destination_account_id,
        transaction_type="ASSET_TRANSFER_IN",
        executed_at=body.in_executed_at,
        quantity=body.in_quantity,
        instrument_id=body.in_instrument_id,
        manual_asset_id=body.in_manual_asset_id,
    )
    try:
        out_transaction, in_transaction = portfolio_service.create_asset_transfer_pair(
            db, out_payload, in_payload
        )
    except PortfolioError as exc:
        db.rollback()
        _raise_http(exc)
    db.commit()
    db.refresh(out_transaction)
    db.refresh(in_transaction)
    return AssetTransferRead(
        out_transaction=_transaction_to_read(out_transaction),
        in_transaction=_transaction_to_read(in_transaction),
    )


@router.post(
    "/external-transfers",
    response_model=TransactionRead,
    status_code=status.HTTP_201_CREATED,
)
def create_external_transfer(
    db: Annotated[Session, Depends(get_db)],
    body: ExternalTransferCreate,
) -> TransactionRead:
    """Create one one-sided external-wallet in/out movement."""
    transaction_type = "EXTERNAL_TRANSFER_IN" if body.direction == "in" else "EXTERNAL_TRANSFER_OUT"
    payload = TransactionInput(
        account_id=body.account_id,
        transaction_type=transaction_type,
        executed_at=body.executed_at,
        quantity=body.quantity,
        unit_price=Decimal("1"),
        fee=Decimal("0"),
        currency=body.currency,
        fx_rate=body.fx_rate,
        instrument_id=body.instrument_id,
        manual_asset_id=body.manual_asset_id,
        total_value=body.total_value,
        valuation_method=body.valuation_method,
        note=body.note,
    )
    try:
        transaction = portfolio_service.create_external_transfer(db, payload)
    except PortfolioError as exc:
        db.rollback()
        _raise_http(exc)
    db.commit()
    db.refresh(transaction)
    return _transaction_to_read(transaction)


@router.post(
    "/token-migrations",
    response_model=AssetTransferRead,
    status_code=status.HTTP_201_CREATED,
)
def create_token_migration(
    db: Annotated[Session, Depends(get_db)],
    body: TokenMigrationCreate,
) -> AssetTransferRead:
    """Create a same-account token migration pair atomically."""
    common = {
        "account_id": body.account_id,
        "unit_price": Decimal("1"),
        "fee": Decimal("0"),
        "currency": body.currency,
        "fx_rate": body.fx_rate,
        "transfer_group_id": body.transfer_group_id,
        "note": body.note,
    }
    out_payload = TransactionInput(
        **common,
        transaction_type="TOKEN_MIGRATION_OUT",
        executed_at=body.out_executed_at,
        quantity=body.out_quantity,
        instrument_id=body.out_instrument_id,
        manual_asset_id=body.out_manual_asset_id,
    )
    in_payload = TransactionInput(
        **common,
        transaction_type="TOKEN_MIGRATION_IN",
        executed_at=body.in_executed_at,
        quantity=body.in_quantity,
        instrument_id=body.in_instrument_id,
        manual_asset_id=body.in_manual_asset_id,
    )
    try:
        out_transaction, in_transaction = portfolio_service.create_token_migration_pair(
            db, out_payload, in_payload
        )
    except PortfolioError as exc:
        db.rollback()
        _raise_http(exc)
    db.commit()
    db.refresh(out_transaction)
    db.refresh(in_transaction)
    return AssetTransferRead(
        out_transaction=_transaction_to_read(out_transaction),
        in_transaction=_transaction_to_read(in_transaction),
    )


# ---------------------------------------------------------------------------
# Manual assets
# ---------------------------------------------------------------------------


@router.get("/manual-assets", response_model=list[ManualAssetRead])
def list_manual_assets(db: Annotated[Session, Depends(get_db)]) -> list[ManualAssetRead]:
    latest = portfolio_service.latest_valuations_by_asset(db)
    return [
        _manual_asset_to_read(asset, latest.get(asset.id))
        for asset in portfolio_service.list_manual_assets(db)
    ]


@router.post("/manual-assets", response_model=ManualAssetRead, status_code=status.HTTP_201_CREATED)
def create_manual_asset(
    db: Annotated[Session, Depends(get_db)],
    body: ManualAssetCreate,
) -> ManualAssetRead:
    try:
        asset = portfolio_service.create_manual_asset(
            db,
            symbol=body.symbol,
            name=body.name,
            asset_type=body.asset_type,
            currency=body.currency,
            unit=body.unit,
            note=body.note,
        )
    except PortfolioError as exc:
        db.rollback()
        _raise_http(exc)
    db.commit()
    db.refresh(asset)
    return _manual_asset_to_read(asset, None)


@router.patch("/manual-assets/{manual_asset_id}", response_model=ManualAssetRead)
def update_manual_asset(
    manual_asset_id: int,
    db: Annotated[Session, Depends(get_db)],
    body: ManualAssetUpdate,
) -> ManualAssetRead:
    try:
        asset = portfolio_service.update_manual_asset(
            db, manual_asset_id, body.model_dump(exclude_unset=True)
        )
    except PortfolioError as exc:
        db.rollback()
        _raise_http(exc)
    db.commit()
    db.refresh(asset)
    latest = portfolio_service.latest_valuations_by_asset(db).get(asset.id)
    return _manual_asset_to_read(asset, latest)


@router.delete("/manual-assets/{manual_asset_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_manual_asset(
    manual_asset_id: int,
    db: Annotated[Session, Depends(get_db)],
) -> None:
    try:
        portfolio_service.delete_manual_asset(db, manual_asset_id)
    except PortfolioError as exc:
        db.rollback()
        _raise_http(exc)
    db.commit()


@router.get(
    "/manual-assets/{manual_asset_id}/valuations",
    response_model=list[ManualAssetValuationRead],
)
def list_manual_asset_valuations(
    manual_asset_id: int,
    db: Annotated[Session, Depends(get_db)],
) -> list[ManualAssetValuationRead]:
    try:
        valuations = portfolio_service.list_valuations(db, manual_asset_id)
    except PortfolioError as exc:
        db.rollback()
        _raise_http(exc)
    return [_valuation_to_read(valuation) for valuation in valuations]


@router.post(
    "/manual-assets/{manual_asset_id}/valuations",
    response_model=ManualAssetValuationRead,
    status_code=status.HTTP_201_CREATED,
)
def create_manual_asset_valuation(
    manual_asset_id: int,
    db: Annotated[Session, Depends(get_db)],
    body: ManualAssetValuationCreate,
) -> ManualAssetValuationRead:
    try:
        valuation = portfolio_service.create_manual_valuation(
            db,
            manual_asset_id,
            valuation_date=body.valuation_date,
            unit_price=body.unit_price,
            note=body.note,
        )
    except PortfolioError as exc:
        db.rollback()
        _raise_http(exc)
    db.commit()
    db.refresh(valuation)
    return _valuation_to_read(valuation)


# ---------------------------------------------------------------------------
# FX rates
# ---------------------------------------------------------------------------


def _fx_rate_to_read(row: FxRate) -> FxRateRead:
    return FxRateRead(
        base_currency=row.base_currency,
        quote_currency=row.quote_currency,
        rate=row.rate,
        as_of_date=row.as_of_date,
        source=row.source,
        fetched_at=row.fetched_at,
    )


@router.get("/fx-rates", response_model=list[FxRateRead])
def get_fx_rates(db: Annotated[Session, Depends(get_db)]) -> list[FxRateRead]:
    return [_fx_rate_to_read(row) for row in portfolio_service.current_fx_rates(db)]


@router.post("/fx-rates", response_model=FxRateUpsertResponse)
def record_fx_rate(
    db: Annotated[Session, Depends(get_db)],
    response: Response,
    body: FxRateManualCreate,
) -> FxRateUpsertResponse:
    try:
        row, created = portfolio_service.record_manual_fx_rate(
            db,
            base_currency=body.base_currency,
            quote_currency=body.quote_currency,
            rate=body.rate,
            as_of_date=body.as_of_date,
            note=body.note,
        )
    except PortfolioError as exc:
        db.rollback()
        _raise_http(exc)
    db.commit()
    db.refresh(row)
    response.status_code = status.HTTP_201_CREATED if created else status.HTTP_200_OK
    return FxRateUpsertResponse(created=created, rate=_fx_rate_to_read(row))


@router.post("/fx-rates/refresh", response_model=FxRefreshResponse)
def refresh_fx_rates(
    request: Request,
    db: Annotated[Session, Depends(get_db)],
) -> FxRefreshResponse:
    provider = request.app.state.market_data_provider
    items = portfolio_service.refresh_fx_rates(db, provider)
    db.commit()
    return FxRefreshResponse(
        results=[
            FxRefreshItemRead(
                base_currency=item.base_currency,
                quote_currency=item.quote_currency,
                provider_symbol=item.provider_symbol,
                success=item.success,
                rate=item.rate,
                as_of_date=item.as_of_date,
                source=item.source,
                error=item.error,
            )
            for item in items
        ]
    )


# ---------------------------------------------------------------------------
# Broker import (M8.1)
# ---------------------------------------------------------------------------


def _check_csv_filename(filename: str | None) -> str:
    name = filename or "import.csv"
    if not name.lower().endswith(".csv"):
        raise PortfolioValidationError(
            "Yalnızca CSV dosyaları desteklenir; XLSX veya diğer biçimler reddedilir."
        )
    return name


async def _read_upload(file: UploadFile) -> tuple[str, bytes]:
    name = _check_csv_filename(file.filename)
    data = await file.read()
    return name, data


@router.post("/import/preview", response_model=ImportPreviewResponse)
async def preview_broker_import(
    db: Annotated[Session, Depends(get_db)],
    file: Annotated[UploadFile, File()],
) -> ImportPreviewResponse:
    """Parse a supported CSV in memory and return a preview; writes nothing."""
    try:
        name, data = await _read_upload(file)
        parsed_import = import_adapters.parse_import(data)
        preview = parsed_import.adapter.build_preview(
            db,
            parsed_import.parsed,
            file_name=name,
            file_hash=parsed_import.file_hash,
        )
    except PortfolioError as exc:
        db.rollback()
        _raise_http(exc)
    return ImportPreviewResponse(
        file_hash=parsed_import.file_hash,
        file_name=name,
        file_size=len(data),
        **preview,
    )


@router.post(
    "/import/commit",
    response_model=ImportCommitResponse,
    response_model_exclude_none=True,
)
async def commit_broker_import(
    db: Annotated[Session, Depends(get_db)],
    file: Annotated[UploadFile, File()],
    payload: Annotated[str, Form()],
) -> ImportCommitResponse:
    """Re-parse the same file (hash must match preview) and import atomically."""
    try:
        name, data = await _read_upload(file)
        parsed_import = import_adapters.parse_import(data)
        adapter = parsed_import.adapter
        adapter.ensure_committable()
        body = ImportCommitPayload.model_validate_json(payload)
        if body.file_hash.lower() != parsed_import.file_hash:
            raise PortfolioValidationError(
                "Dosya, önizlemenin yapıldığı dosyayla aynı değil (hash uyuşmazlığı). "
                "Lütfen dosyayı yeniden analiz edip onaylayın."
            )
        result = adapter.commit(
            db,
            parsed_import.parsed,
            file_hash=parsed_import.file_hash,
            body=body.model_dump(),
            file_name=name,
            file_size=len(data),
        )
    except PortfolioError as exc:
        db.rollback()
        _raise_http(exc)
    except ValueError as exc:  # malformed JSON payload
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Aktarım kararı okunamadı: {exc}",
        ) from exc
    except OperationalError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "Veritabanı yazma çakışması nedeniyle içe aktarma tamamen geri alındı; "
                "hiçbir kayıt yazılmadı. Lütfen tekrar deneyin."
            ),
        ) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "Veritabanı kısıtı nedeniyle içe aktarma tamamen geri alındı; "
                "hiçbir kayıt yazılmadı."
            ),
        ) from exc
    db.commit()
    return ImportCommitResponse(
        file_hash=result["file_hash"],
        created_count=result["created_count"],
        created_ids=result["created_ids"],
        by_type=result["by_type"],
        overview=PortfolioOverviewResponse(**result["overview"]),
        plan_hash=result.get("plan_hash"),
        batch_id=result.get("batch_id"),
        batch_status=result.get("batch_status"),
        imported_source_rows=result.get("imported_source_rows"),
        already_imported_count=result.get("already_imported_count"),
        skipped_rows=result.get("skipped_rows"),
        pending_count=result.get("pending_count"),
        pending_source_rows=result.get("pending_source_rows"),
        candidate_matches_count=result.get("candidate_matches_count"),
        audit_row_count=result.get("audit_row_count"),
    )
