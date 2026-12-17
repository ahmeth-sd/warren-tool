"""API tests for M4 AI report generation, reuse, archive, and errors."""

import asyncio
from collections.abc import Generator
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.ai.errors import (
    LLMInvalidOutputError,
    LLMRateLimitError,
    LLMTimeoutError,
)
from app.ai.prompt import build_prompt_payload
from app.ai.providers.gemini import GeminiProvider
from app.ai.providers.mock import MockLLMProvider, build_mock_report
from app.core.config import Settings
from app.core.time import utc_now_naive
from app.db.models import AIReport, Instrument, OHLCVBar
from app.main import create_app
from app.services.ai_reports import AIReportInProgressError, AIReportService
from app.services.instruments import seed_initial_instruments
from tests.support import FakeProvider

START = date(2024, 1, 1)


@pytest.fixture()
def api_context(
    migrated_database: tuple[sessionmaker[Session], str],
) -> Generator[
    tuple[TestClient, MockLLMProvider, sessionmaker[Session], dict[str, int]], None, None
]:
    """Yield client + mock LLM + factory + symbol->id map over an isolated DB."""
    factory, url = migrated_database
    with factory() as session:
        seed_initial_instruments(session)
        ids = {
            instrument.symbol: instrument.id
            for instrument in session.scalars(select(Instrument)).all()
        }

    mock = MockLLMProvider()
    settings = Settings(
        _env_file=None,
        app_env="test",
        log_level="INFO",
        database_url=url,
        gemini_api_key=None,
    )
    app = create_app(
        settings=settings,
        market_data_provider=FakeProvider(bars=[]),
        llm_provider=mock,
    )
    with TestClient(app) as client:
        yield client, mock, factory, ids


def insert_bars(
    factory: sessionmaker[Session],
    instrument_id: int,
    count: int = 220,
    *,
    timeframe: str = "1d",
) -> None:
    with factory() as session:
        for i in range(count):
            session.add(
                OHLCVBar(
                    instrument_id=instrument_id,
                    timeframe=timeframe,
                    bar_date=START + timedelta(days=i),
                    bar_timestamp=(START + timedelta(days=i)).isoformat(),
                    open=100.0,
                    high=101.0,
                    low=99.0,
                    close=100.0,
                    adj_close=100.0,
                    volume=1_000_000,
                    source_provider="yfinance",
                    fetched_at=utc_now_naive(),
                )
            )
        session.commit()


def context_with_bars(
    api_context: tuple[TestClient, MockLLMProvider, sessionmaker[Session], dict[str, int]],
    count: int = 220,
) -> tuple[TestClient, MockLLMProvider, sessionmaker[Session], int]:
    client, mock, factory, ids = api_context
    insert_bars(factory, ids["AAPL"], count)
    return client, mock, factory, ids["AAPL"]


def swap_provider(
    api_context: tuple[TestClient, MockLLMProvider, sessionmaker[Session], dict[str, int]],
    provider: object,
) -> tuple[TestClient, sessionmaker[Session], dict[str, int]]:
    """Rebuild the app around a different LLM provider over the same DB."""
    client, _mock, factory, ids = api_context
    with factory() as session:
        database_url = str(session.get_bind().url)
    settings = Settings(
        _env_file=None,
        app_env="test",
        log_level="INFO",
        database_url=database_url,
        gemini_api_key=None,
    )
    app = create_app(
        settings=settings,
        market_data_provider=FakeProvider(bars=[]),
        llm_provider=provider,  # type: ignore[arg-type]
    )
    return TestClient(app), factory, ids


def test_create_report_returns_201_with_location_and_full_body(
    api_context: tuple[TestClient, MockLLMProvider, sessionmaker[Session], dict[str, int]],
) -> None:
    client, mock, _factory, instrument_id = context_with_bars(api_context)

    response = client.post(f"/api/instruments/{instrument_id}/ai-reports", json={"timeframe": "1d"})

    assert response.status_code == 201
    assert mock.calls == 1
    body = response.json()
    assert body["reused"] is False
    assert response.headers["location"] == f"/api/ai-reports/{body['report']['id']}"
    report = body["report"]
    assert report["headline"]
    assert report["report_json"]["schema_version"] == "1.0.0"
    assert report["report_json"]["language"] == "tr"
    assert "Genel Değerlendirme" in report["report_markdown"]
    assert "Yatırım riski uyarısı" in report["report_markdown"]
    assert report["input_snapshot_json"]["snapshot_hash"]
    assert report["input_snapshot_json"]["token_usage"]["input_tokens"] is not None
    assert report["input_snapshot_json"]["token_usage"]["output_tokens"] is not None
    assert report["as_of_bar_date"]


def test_create_without_body_uses_defaults(
    api_context: tuple[TestClient, MockLLMProvider, sessionmaker[Session], dict[str, int]],
) -> None:
    client, mock, _factory, instrument_id = context_with_bars(api_context)

    response = client.post(f"/api/instruments/{instrument_id}/ai-reports")

    assert response.status_code == 201
    assert mock.calls == 1


def test_second_request_reuses_report_without_provider_call(
    api_context: tuple[TestClient, MockLLMProvider, sessionmaker[Session], dict[str, int]],
) -> None:
    client, mock, _factory, instrument_id = context_with_bars(api_context)
    url = f"/api/instruments/{instrument_id}/ai-reports"

    first = client.post(url, json={"timeframe": "1d"})
    second = client.post(url, json={"timeframe": "1d"})

    assert first.status_code == 201
    assert second.status_code == 200
    assert second.json()["reused"] is True
    assert second.json()["report"]["id"] == first.json()["report"]["id"]
    assert mock.calls == 1


def test_force_true_regenerates_report(
    api_context: tuple[TestClient, MockLLMProvider, sessionmaker[Session], dict[str, int]],
) -> None:
    client, mock, _factory, instrument_id = context_with_bars(api_context)
    url = f"/api/instruments/{instrument_id}/ai-reports"

    first = client.post(url, json={"timeframe": "1d"})
    forced = client.post(url, json={"timeframe": "1d", "force": True})

    assert forced.status_code == 201
    assert forced.json()["reused"] is False
    assert forced.json()["report"]["id"] != first.json()["report"]["id"]
    assert mock.calls == 2


def test_new_bar_invalidates_reuse(
    api_context: tuple[TestClient, MockLLMProvider, sessionmaker[Session], dict[str, int]],
) -> None:
    client, mock, factory, instrument_id = context_with_bars(api_context)
    url = f"/api/instruments/{instrument_id}/ai-reports"
    client.post(url, json={"timeframe": "1d"})

    with factory() as session:
        session.add(
            OHLCVBar(
                instrument_id=instrument_id,
                timeframe="1d",
                bar_date=START + timedelta(days=220),
                bar_timestamp=(START + timedelta(days=220)).isoformat(),
                open=101.0,
                high=102.0,
                low=100.0,
                close=101.0,
                adj_close=101.0,
                volume=1_000_000,
                source_provider="yfinance",
                fetched_at=utc_now_naive(),
            )
        )
        session.commit()

    response = client.post(url, json={"timeframe": "1d"})
    assert response.status_code == 201
    assert mock.calls == 2


def test_unknown_instrument_returns_404(
    api_context: tuple[TestClient, MockLLMProvider, sessionmaker[Session], dict[str, int]],
) -> None:
    client, mock, _factory, _ids = api_context

    response = client.post("/api/instruments/999999/ai-reports", json={"timeframe": "1d"})

    assert response.status_code == 404
    assert mock.calls == 0


def test_insufficient_data_returns_422(
    api_context: tuple[TestClient, MockLLMProvider, sessionmaker[Session], dict[str, int]],
) -> None:
    client, mock, _factory, ids = api_context

    response = client.post(f"/api/instruments/{ids['AAPL']}/ai-reports", json={"timeframe": "1d"})

    assert response.status_code == 422
    assert mock.calls == 0


def test_weekly_timeframe_is_rejected(
    api_context: tuple[TestClient, MockLLMProvider, sessionmaker[Session], dict[str, int]],
) -> None:
    client, mock, _factory, instrument_id = context_with_bars(api_context)

    response = client.post(
        f"/api/instruments/{instrument_id}/ai-reports", json={"timeframe": "1wk"}
    )

    assert response.status_code == 422
    assert mock.calls == 0


def test_list_and_detail_endpoints(
    api_context: tuple[TestClient, MockLLMProvider, sessionmaker[Session], dict[str, int]],
) -> None:
    client, _mock, _factory, instrument_id = context_with_bars(api_context)
    url = f"/api/instruments/{instrument_id}/ai-reports"
    created = client.post(url, json={"timeframe": "1d"}).json()["report"]
    client.post(url, json={"timeframe": "1d", "force": True})

    listing = client.get(url)
    assert listing.status_code == 200
    body = listing.json()
    assert body["total"] == 2
    assert [item["id"] for item in body["items"]] == [
        body["items"][0]["id"],
        body["items"][1]["id"],
    ]
    assert body["items"][0]["headline"] == created["headline"]
    assert "report_json" not in body["items"][0]

    detail = client.get(f"/api/ai-reports/{created['id']}")
    assert detail.status_code == 200
    assert detail.json()["id"] == created["id"]
    assert detail.json()["report_markdown"]


def test_list_unknown_instrument_returns_404(
    api_context: tuple[TestClient, MockLLMProvider, sessionmaker[Session], dict[str, int]],
) -> None:
    client, _mock, _factory, _ids = api_context
    assert client.get("/api/instruments/999999/ai-reports").status_code == 404


def test_detail_unknown_report_returns_404(
    api_context: tuple[TestClient, MockLLMProvider, sessionmaker[Session], dict[str, int]],
) -> None:
    client, _mock, _factory, _ids = api_context
    assert client.get("/api/ai-reports/999999").status_code == 404


def test_list_pagination(
    api_context: tuple[TestClient, MockLLMProvider, sessionmaker[Session], dict[str, int]],
) -> None:
    client, _mock, _factory, instrument_id = context_with_bars(api_context)
    url = f"/api/instruments/{instrument_id}/ai-reports"
    client.post(url, json={"timeframe": "1d"})
    client.post(url, json={"timeframe": "1d", "force": True})
    client.post(url, json={"timeframe": "1d", "force": True})

    page = client.get(url, params={"limit": 2, "offset": 0}).json()
    assert page["total"] == 3
    assert len(page["items"]) == 2
    page2 = client.get(url, params={"limit": 2, "offset": 2}).json()
    assert len(page2["items"]) == 1
    assert page2["items"][0]["id"] != page["items"][0]["id"]


def test_invalid_model_output_returns_502_and_persists_nothing(
    api_context: tuple[TestClient, MockLLMProvider, sessionmaker[Session], dict[str, int]],
) -> None:
    _client, _mock, factory, ids = api_context
    insert_bars(factory, ids["AAPL"], 220)
    bad = MockLLMProvider(content_override={"as_of_bar_date": "2024-01-01"})
    client, _f, _i = swap_provider(api_context, bad)

    with client:
        response = client.post(
            f"/api/instruments/{ids['AAPL']}/ai-reports", json={"timeframe": "1d"}
        )
        assert response.status_code == 502
        listing = client.get(f"/api/instruments/{ids['AAPL']}/ai-reports")
        assert listing.json()["total"] == 0


def test_semantically_invalid_output_returns_502_and_persists_nothing(
    api_context: tuple[TestClient, MockLLMProvider, sessionmaker[Session], dict[str, int]],
) -> None:
    _client, _mock, factory, ids = api_context
    insert_bars(factory, ids["AAPL"], 220)
    payload = build_prompt_payload(_snapshot_for(factory, ids["AAPL"]))
    tampered = build_mock_report(payload)
    tampered["overall_view"] = tampered["overall_view"] + " Fiyat 999,99 olabilir mi?"
    bad = MockLLMProvider(content_override=tampered)
    client, _f, _i = swap_provider(api_context, bad)

    with client:
        response = client.post(
            f"/api/instruments/{ids['AAPL']}/ai-reports", json={"timeframe": "1d"}
        )
        assert response.status_code == 502
        assert client.get(f"/api/instruments/{ids['AAPL']}/ai-reports").json()["total"] == 0


def _snapshot_for(factory: sessionmaker[Session], instrument_id: int):
    from app.services.analysis import TechnicalAnalysisService

    with factory() as session:
        return TechnicalAnalysisService().snapshot_for_instrument(session, instrument_id)


def test_timeout_maps_to_504(
    api_context: tuple[TestClient, MockLLMProvider, sessionmaker[Session], dict[str, int]],
) -> None:
    _client, _mock, factory, ids = api_context
    insert_bars(factory, ids["AAPL"], 220)
    client, _f, _i = swap_provider(
        api_context, MockLLMProvider(failure=LLMTimeoutError("AI sağlayıcı zaman aşımı"))
    )
    with client:
        response = client.post(
            f"/api/instruments/{ids['AAPL']}/ai-reports", json={"timeframe": "1d"}
        )
        assert response.status_code == 504


def test_rate_limit_maps_to_503(
    api_context: tuple[TestClient, MockLLMProvider, sessionmaker[Session], dict[str, int]],
) -> None:
    _client, _mock, factory, ids = api_context
    insert_bars(factory, ids["AAPL"], 220)
    client, _f, _i = swap_provider(
        api_context, MockLLMProvider(failure=LLMRateLimitError("AI sağlayıcı limiti"))
    )
    with client:
        response = client.post(
            f"/api/instruments/{ids['AAPL']}/ai-reports", json={"timeframe": "1d"}
        )
        assert response.status_code == 503


def test_missing_configuration_maps_to_503(
    api_context: tuple[TestClient, MockLLMProvider, sessionmaker[Session], dict[str, int]],
) -> None:
    _client, _mock, factory, ids = api_context
    insert_bars(factory, ids["AAPL"], 220)
    client, _f, _i = swap_provider(api_context, GeminiProvider(api_key=None, model=None))
    with client:
        response = client.post(
            f"/api/instruments/{ids['AAPL']}/ai-reports", json={"timeframe": "1d"}
        )
        assert response.status_code == 503
        assert "GEMINI" in response.json()["detail"]


def test_invalid_output_error_maps_to_502_without_leaking_details(
    api_context: tuple[TestClient, MockLLMProvider, sessionmaker[Session], dict[str, int]],
) -> None:
    _client, _mock, factory, ids = api_context
    insert_bars(factory, ids["AAPL"], 220)
    client, _f, _i = swap_provider(
        api_context, MockLLMProvider(failure=LLMInvalidOutputError("gizli detay 123"))
    )
    with client:
        response = client.post(
            f"/api/instruments/{ids['AAPL']}/ai-reports", json={"timeframe": "1d"}
        )
        assert response.status_code == 502
        assert "gizli detay" not in response.text


def test_generation_does_not_touch_stored_bars(
    api_context: tuple[TestClient, MockLLMProvider, sessionmaker[Session], dict[str, int]],
) -> None:
    client, _mock, factory, instrument_id = context_with_bars(api_context)
    with factory() as session:
        before = session.scalars(select(OHLCVBar)).all()
        snapshot_before = [(b.bar_date, b.close, b.volume) for b in before]

    client.post(f"/api/instruments/{instrument_id}/ai-reports", json={"timeframe": "1d"})

    with factory() as session:
        after = session.scalars(select(OHLCVBar)).all()
        assert [(b.bar_date, b.close, b.volume) for b in after] == snapshot_before


def test_partial_data_report_includes_limitations(
    api_context: tuple[TestClient, MockLLMProvider, sessionmaker[Session], dict[str, int]],
) -> None:
    client, _mock, factory, ids = api_context
    insert_bars(factory, ids["AAPL"], 60)

    response = client.post(f"/api/instruments/{ids['AAPL']}/ai-reports", json={"timeframe": "1d"})

    assert response.status_code == 201
    assert response.json()["report"]["report_json"]["data_limitations"]
    assert "Veri Sınırlamaları" in response.json()["report"]["report_markdown"]


# --- service-level concurrency -------------------------------------------


def test_concurrent_generation_is_rejected_with_409_at_service_level(
    migrated_database: tuple[sessionmaker[Session], str],
) -> None:
    factory, _url = migrated_database
    with factory() as session:
        seed_initial_instruments(session)
        instrument_id = session.scalars(select(Instrument)).first().id  # type: ignore[union-attr]
    insert_bars(factory, instrument_id, 220)

    gate = asyncio.Event()
    provider = MockLLMProvider(gate=gate)
    service = AIReportService(provider)

    async def scenario() -> None:
        first_session = factory()
        task = asyncio.create_task(service.generate(first_session, instrument_id))
        try:
            for _ in range(100):
                await asyncio.sleep(0.02)
                if provider.calls >= 1:
                    break
            assert provider.calls >= 1

            second_session = factory()
            try:
                await service.generate(second_session, instrument_id)
                raise AssertionError("second generation should have been rejected")
            except AIReportInProgressError:
                pass
            finally:
                second_session.close()
        finally:
            gate.set()
            await task
            first_session.close()

    asyncio.run(scenario())

    with factory() as session:
        rows = session.scalars(select(AIReport)).all()
        assert len(rows) == 1


def test_service_rejects_weekly_timeframe(
    migrated_database: tuple[sessionmaker[Session], str],
) -> None:
    factory, _url = migrated_database
    with factory() as session:
        seed_initial_instruments(session)
        instrument_id = session.scalars(select(Instrument)).first().id  # type: ignore[union-attr]
    insert_bars(factory, instrument_id, 220)

    from app.services.ai_reports import AIReportUnsupportedTimeframeError

    service = AIReportService(MockLLMProvider())
    with factory() as session, pytest.raises(AIReportUnsupportedTimeframeError):
        asyncio.run(service.generate(session, instrument_id, timeframe="1wk"))
