"""API and service tests for M9.2 approved portfolio review reports."""

from __future__ import annotations

import copy
import json
from collections.abc import Generator
from datetime import date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app.ai.errors import (
    LLMAuthError,
    LLMConfigurationError,
    LLMInvalidOutputError,
    LLMProviderError,
    LLMRateLimitError,
    LLMTimeoutError,
    LLMUnavailableError,
)
from app.ai.portfolio_review_validation import PortfolioReviewOutputValidationError
from app.ai.providers.mock import MockLLMProvider, build_mock_portfolio_review
from app.core.config import Settings
from app.core.time import utc_now_naive
from app.db.models import Instrument, OHLCVBar, PortfolioReviewReport
from app.main import create_app
from app.services import investor as investor_service
from app.services.instruments import seed_initial_instruments
from app.services.portfolio_reviews import build_portfolio_review_context
from tests.support import FakeProvider

BASE = "/api/portfolio/reviews"
PORTFOLIO_BASE = "/api/portfolio"
INVESTOR_BASE = "/api/investor"


@pytest.fixture()
def review_context(
    migrated_database: tuple[sessionmaker[Session], str],
) -> Generator[
    tuple[
        TestClient,
        MockLLMProvider,
        sessionmaker[Session],
        str,
        dict[str, int],
    ],
    None,
    None,
]:
    factory, url = migrated_database
    with factory() as session:
        seed_initial_instruments(session)
        ids = {
            instrument.symbol: instrument.id
            for instrument in session.scalars(select(Instrument)).all()
        }
    llm = MockLLMProvider()
    client = _make_client(url, llm)
    with client:
        yield client, llm, factory, url, ids


def _make_client(url: str, llm: MockLLMProvider) -> TestClient:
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
        llm_provider=llm,
    )
    return TestClient(app)


def _profile_payload(**overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "risk_tolerance": "moderate",
        "investment_horizon": "long",
        "liquidity_need": "low",
        "objectives": "Uzun vadeli reel getiri",
        "constraints": "Kısa vadede nakde ihtiyaç yok",
        "change_source": "manual_edit",
    }
    payload.update(overrides)
    return payload


def seed_review_data(
    client: TestClient,
    factory: sessionmaker[Session],
    ids: dict[str, int],
) -> dict[str, object]:
    """Create an account/position, bar, profile and open decision in an isolated DB."""
    account_response = client.post(
        f"{PORTFOLIO_BASE}/accounts",
        json={
            "name": "Gizli Broker Hesabı",
            "broker": "GizliBroker",
            "currency": "USD",
            "account_type": "broker",
            "note": "Hesap notu",
        },
    )
    assert account_response.status_code == 201, account_response.text
    account = account_response.json()
    deposit_response = client.post(
        f"{PORTFOLIO_BASE}/transactions",
        json={
            "account_id": account["id"],
            "transaction_type": "DEPOSIT",
            "executed_at": "2026-05-31T10:00:00",
            "quantity": 1000,
            "unit_price": 1,
            "fee": 0,
            "currency": "USD",
            "fx_rate": 1,
            "note": "Gizli nakit notu",
        },
    )
    assert deposit_response.status_code == 201, deposit_response.text
    tx_response = client.post(
        f"{PORTFOLIO_BASE}/transactions",
        json={
            "account_id": account["id"],
            "transaction_type": "BUY",
            "executed_at": "2026-06-01T10:00:00",
            "quantity": 2,
            "unit_price": 100,
            "fee": 0,
            "currency": "USD",
            "fx_rate": 1,
            "instrument_id": ids["AAPL"],
            "note": "Gizli işlem notu",
        },
    )
    assert tx_response.status_code == 201, tx_response.text

    bar_date = date.today() - timedelta(days=10)
    with factory() as session:
        session.add(
            OHLCVBar(
                instrument_id=ids["AAPL"],
                timeframe="1d",
                bar_date=bar_date,
                bar_timestamp=bar_date.isoformat(),
                open=145.0,
                high=151.0,
                low=144.0,
                close=150.0,
                adj_close=150.0,
                volume=1_000_000,
                source_provider="yfinance",
                fetched_at=utc_now_naive(),
            )
        )
        session.commit()

    profile_response = client.put(
        f"{INVESTOR_BASE}/profile",
        json=_profile_payload(),
    )
    assert profile_response.status_code == 200, profile_response.text
    decision_response = client.post(
        f"{INVESTOR_BASE}/decisions",
        json={
            "instrument_id": ids["AAPL"],
            "manual_asset_id": None,
            "thesis": "Gizli tez metni",
            "expectation": "Gizli beklenti metni",
            "review_date": "2026-12-30",
        },
    )
    assert decision_response.status_code == 201, decision_response.text
    return {
        "account": account,
        "profile": profile_response.json(),
        "decision": decision_response.json(),
    }


def test_preview_is_deterministic_minimized_and_hashes_selections(
    review_context,
) -> None:
    client, llm, factory, _, ids = review_context
    seed_review_data(client, factory, ids)

    first = client.post(f"{BASE}/preview", json={"reporting_currency": "USD"})
    assert first.status_code == 200, first.text
    preview = first.json()
    second = client.post(f"{BASE}/preview", json={"reporting_currency": "USD"})
    assert second.status_code == 200, second.text
    assert second.json()["payload_hash"] == preview["payload_hash"]
    assert len(preview["payload_hash"]) == 64
    assert llm.calls == 0

    payload = preview["payload"]
    assert payload["reporting_currency"] == "USD"
    assert payload["options"] == {
        "include_absolute_amounts": False,
        "included_optional_fields": [],
    }
    assert payload["portfolio"]["position_count"] == 1
    allocations = {
        entry["label"]: entry["percentage"] for entry in payload["portfolio"]["allocation_by_asset"]
    }
    assert allocations["AAPL"] == pytest.approx(27.27272727)
    assert allocations["Nakit"] == pytest.approx(72.72727273)
    assert payload["portfolio"]["return_pct_reporting"] == pytest.approx(50.0)
    assert "absolute_amounts" not in payload["portfolio"]
    assert payload["portfolio"]["data_quality"]["stale_price_count"] == 1
    assert set(payload["profile"]) == {
        "risk_tolerance",
        "investment_horizon",
        "liquidity_need",
    }
    assert payload["profile"]["risk_tolerance"] == "moderate"
    assert len(payload["decisions"]) == 1
    assert payload["decisions_total_open"] == 1
    assert payload["decisions_truncated"] is False
    decision = payload["decisions"][0]
    assert set(decision) == {
        "target_kind",
        "target_label",
        "status",
        "review_date",
    }
    assert decision["status"] == "open"
    assert decision["review_date"] == "2026-12-30"

    payload_text = json.dumps(payload, ensure_ascii=False)
    for forbidden in (
        "Gizli Broker Hesabı",
        "GizliBroker",
        "Hesap notu",
        "Gizli işlem notu",
        "Gizli nakit notu",
        "Uzun vadeli reel getiri",
        "Kısa vadede nakde ihtiyaç yok",
        "Gizli tez metni",
        "Gizli beklenti metni",
    ):
        assert forbidden not in payload_text
    assert "accounts" not in payload
    assert "transactions" not in payload
    assert "accounts.name" in preview["excluded_fields"]
    assert "accounts.broker" in preview["excluded_fields"]
    assert "transactions.raw_ledger" in preview["excluded_fields"]
    assert "transactions.note" in preview["excluded_fields"]
    assert "profile.objectives" in preview["excluded_fields"]
    assert "portfolio.absolute_amounts" in preview["excluded_fields"]
    assert "portfolio.allocation_by_asset" in preview["included_fields"]

    with_absolute = client.post(
        f"{BASE}/preview",
        json={"reporting_currency": "USD", "include_absolute_amounts": True},
    )
    assert with_absolute.status_code == 200, with_absolute.text
    absolute_preview = with_absolute.json()
    assert absolute_preview["payload_hash"] != preview["payload_hash"]
    assert absolute_preview["payload"]["portfolio"]["absolute_amounts"] == {
        "total_value": 1100.0,
        "total_positions_value": 300.0,
        "total_cash_value": 800.0,
        "total_cost_basis": 200.0,
        "unrealized_pnl": 100.0,
        "realized_pnl": 0.0,
    }
    assert "portfolio.absolute_amounts" in absolute_preview["included_fields"]

    with_optional = client.post(
        f"{BASE}/preview",
        json={
            "reporting_currency": "USD",
            "included_optional_fields": [
                "objectives",
                "constraints",
                "thesis",
                "expectation",
                "change_reason",
                "thesis",
            ],
        },
    )
    assert with_optional.status_code == 200, with_optional.text
    optional_preview = with_optional.json()
    assert optional_preview["payload_hash"] != preview["payload_hash"]
    assert optional_preview["included_optional_fields"] == [
        "change_reason",
        "constraints",
        "expectation",
        "objectives",
        "thesis",
    ]
    assert optional_preview["payload"]["profile"]["objectives"] == "Uzun vadeli reel getiri"
    assert optional_preview["payload"]["profile"]["constraints"] == (
        "Kısa vadede nakde ihtiyaç yok"
    )
    assert optional_preview["payload"]["decisions"][0]["thesis"] == "Gizli tez metni"
    assert optional_preview["payload"]["decisions"][0]["expectation"] == "Gizli beklenti metni"
    assert optional_preview["payload"]["decisions"][0]["change_reason"] is None
    assert "profile.objectives" in optional_preview["included_fields"]
    assert "profile.objectives" not in optional_preview["excluded_fields"]


def test_preview_truncates_open_decisions_deterministically(review_context) -> None:
    client, _, factory, _, ids = review_context
    with factory() as session:
        for index in range(27):
            review_date = None if index % 5 == 0 else date(2027, 1, 1) + timedelta(days=index)
            investor_service.create_decision(
                session,
                instrument_id=ids["AAPL"],
                thesis=f"Tez {index:02d}",
                review_date=review_date,
            )
        all_open = investor_service.list_decisions(session, status="open")
        expected = sorted(
            all_open,
            key=lambda entry: (
                investor_service.latest_decision_revision(entry).review_date is None,
                investor_service.latest_decision_revision(entry).review_date or date.max,
                entry.id,
            ),
        )[:25]
        expected_theses = [
            investor_service.latest_decision_revision(entry).thesis for entry in expected
        ]

    response = client.post(
        f"{BASE}/preview",
        json={
            "reporting_currency": "TRY",
            "included_optional_fields": ["thesis"],
        },
    )
    assert response.status_code == 200, response.text
    preview = response.json()
    assert preview["decisions_total_open"] == 27
    assert preview["decisions_truncated"] is True
    assert len(preview["payload"]["decisions"]) == 25
    assert len(preview["decision_revision_ids"]) == 25
    assert [item["thesis"] for item in preview["payload"]["decisions"]] == expected_theses
    assert preview["payload"]["decisions_total_open"] == 27
    assert preview["payload"]["decisions_truncated"] is True


def test_generate_requires_consent_hash_and_rebuilds_same_payload(review_context) -> None:
    client, llm, factory, _, ids = review_context
    seed_review_data(client, factory, ids)
    selection = {"reporting_currency": "USD"}
    preview_response = client.post(f"{BASE}/preview", json=selection)
    assert preview_response.status_code == 200, preview_response.text
    preview = preview_response.json()

    without_consent = client.post(
        f"{BASE}",
        json={**selection, "payload_hash": preview["payload_hash"], "consent": False},
    )
    assert without_consent.status_code == 422
    assert llm.calls == 0

    missing_hash = client.post(f"{BASE}", json={**selection, "consent": True})
    assert missing_hash.status_code == 422
    assert llm.calls == 0

    wrong_hash = client.post(
        f"{BASE}",
        json={**selection, "payload_hash": "0" * 64, "consent": True},
    )
    assert wrong_hash.status_code == 409
    assert llm.calls == 0

    before = utc_now_naive()
    generated = client.post(
        f"{BASE}",
        json={**selection, "payload_hash": preview["payload_hash"], "consent": True},
    )
    after = utc_now_naive()
    assert generated.status_code == 201, generated.text
    body = generated.json()
    assert body["reused"] is False
    report = body["report"]
    assert report["id"] > 0
    assert report["payload_hash"] == preview["payload_hash"]
    assert report["input_snapshot_json"] == preview["payload"]
    assert report["report_json"]["schema_version"] == "1.0.0"
    assert report["report_json"]["language"] == "tr"
    assert "Yatırım riski uyarısı" in report["report_markdown"]
    assert "Onay zamanı (UTC)" in report["report_markdown"]
    assert report["report_json"]["headline"] in report["report_markdown"]
    assert llm.calls == 1
    assert llm.requests[-1].payload == preview["payload"]
    assert llm.requests[-1].response_schema.__name__ == "PortfolioReviewDraft"

    stored_time = datetime.fromisoformat(report["consent_confirmed_at"])
    assert before - timedelta(seconds=1) <= stored_time <= after + timedelta(seconds=2)

    detail = client.get(f"{BASE}/{report['id']}")
    assert detail.status_code == 200
    assert detail.json() == report

    reused = client.post(
        f"{BASE}",
        json={**selection, "payload_hash": preview["payload_hash"], "consent": True},
    )
    assert reused.status_code == 200, reused.text
    reused_body = reused.json()
    assert reused_body["reused"] is True
    assert reused_body["report"]["id"] == report["id"]
    assert llm.calls == 1

    forced = client.post(
        f"{BASE}",
        json={
            **selection,
            "payload_hash": preview["payload_hash"],
            "consent": True,
            "force": True,
        },
    )
    assert forced.status_code == 201, forced.text
    assert forced.json()["reused"] is False
    assert forced.json()["report"]["id"] != report["id"]
    assert llm.calls == 2

    listing = client.get(f"{BASE}?limit=10")
    assert listing.status_code == 200, listing.text
    assert listing.json()["total"] == 2
    assert [item["id"] for item in listing.json()["items"]] == [
        forced.json()["report"]["id"],
        report["id"],
    ]


def test_generate_rejects_stale_preview_without_provider_call(review_context) -> None:
    client, llm, factory, _, ids = review_context
    seed_review_data(client, factory, ids)
    preview = client.post(f"{BASE}/preview", json={"reporting_currency": "USD"}).json()

    changed = client.put(
        f"{INVESTOR_BASE}/profile",
        json=_profile_payload(risk_tolerance="high"),
    )
    assert changed.status_code == 200, changed.text

    stale = client.post(
        f"{BASE}",
        json={
            "reporting_currency": "USD",
            "payload_hash": preview["payload_hash"],
            "consent": True,
        },
    )
    assert stale.status_code == 409
    assert llm.calls == 0


def test_delete_permanently_removes_payload_and_prevents_reuse(review_context) -> None:
    client, llm, factory, _, ids = review_context
    seed_review_data(client, factory, ids)
    selection = {"reporting_currency": "USD"}
    preview = client.post(f"{BASE}/preview", json=selection).json()
    generated = client.post(
        f"{BASE}",
        json={**selection, "payload_hash": preview["payload_hash"], "consent": True},
    )
    assert generated.status_code == 201, generated.text
    report_id = generated.json()["report"]["id"]
    assert llm.calls == 1

    deleted = client.delete(f"{BASE}/{report_id}")
    assert deleted.status_code == 204
    assert client.get(f"{BASE}/{report_id}").status_code == 404
    assert client.delete(f"{BASE}/{report_id}").status_code == 404
    listing = client.get(f"{BASE}")
    assert listing.status_code == 200
    assert listing.json() == {"items": [], "total": 0}

    with factory() as session:
        assert session.get(PortfolioReviewReport, report_id) is None
        assert session.scalar(select(func.count()).select_from(PortfolioReviewReport)) == 0

    regenerated = client.post(
        f"{BASE}",
        json={**selection, "payload_hash": preview["payload_hash"], "consent": True},
    )
    assert regenerated.status_code == 201, regenerated.text
    assert regenerated.json()["reused"] is False
    assert regenerated.json()["report"]["input_snapshot_json"] == preview["payload"]
    assert llm.calls == 2
    with factory() as session:
        assert session.scalar(select(func.count()).select_from(PortfolioReviewReport)) == 1


def test_semantic_validation_rejects_advice_invented_numbers_and_scores(
    review_context,
) -> None:
    client, _, factory, url, ids = review_context
    seed_review_data(client, factory, ids)
    preview = client.post(f"{BASE}/preview", json={"reporting_currency": "USD"}).json()
    base_content = build_mock_portfolio_review(preview["payload"])

    invalid_variants: list[dict[str, object]] = []
    advice = copy.deepcopy(base_content)
    advice["executive_summary"] = (
        f"{advice['executive_summary']} Bu hisse için kesinlikle alım yapılmalıdır."
    )
    invalid_variants.append(advice)
    invented_number = copy.deepcopy(base_content)
    invented_number["portfolio_observations"] = (
        f"{invented_number['portfolio_observations']} Toplam değer 999999 USD."
    )
    invalid_variants.append(invented_number)
    suitability_score = copy.deepcopy(base_content)
    suitability_score["limitations"] = "Portföy için uygunluk puanı hesaplandı."
    invalid_variants.append(suitability_score)
    unknown_date = copy.deepcopy(base_content)
    unknown_date["decision_context"] = (
        f"{unknown_date['decision_context']} Son inceleme 01.01.2030 tarihinde yapıldı."
    )
    invalid_variants.append(unknown_date)

    for invalid in invalid_variants:
        llm = MockLLMProvider(content_override=invalid)
        with _make_client(url, llm) as bad_client:
            response = bad_client.post(
                f"{BASE}",
                json={
                    "reporting_currency": "USD",
                    "payload_hash": preview["payload_hash"],
                    "consent": True,
                },
            )
            assert response.status_code == 502, response.text
            assert llm.calls == 1

    with factory() as session:
        assert session.scalar(select(func.count()).select_from(PortfolioReviewReport)) == 0


def test_semantic_validation_accepts_rounded_values_and_negated_disclaimer(
    review_context,
) -> None:
    client, _llm, factory, url, ids = review_context
    seed_review_data(client, factory, ids)
    preview = client.post(f"{BASE}/preview", json={"reporting_currency": "USD"}).json()
    content = build_mock_portfolio_review(preview["payload"])
    content["portfolio_observations"] = (
        "Portföy ağırlığı yaklaşık %27 AAPL ve %73 nakitten oluşuyor; "
        "dağılım yalnızca onaylanan oranlarla sınırlı."
    )
    content["limitations"] = (
        "Bu değerlendirme yatırım tavsiyesi, uygunluk puanı, hedef getiri veya "
        "getiri garantisi içermez."
    )
    accepting_llm = MockLLMProvider(content_override=content)
    with _make_client(url, accepting_llm) as accepting_client:
        response = accepting_client.post(
            f"{BASE}",
            json={
                "reporting_currency": "USD",
                "payload_hash": preview["payload_hash"],
                "consent": True,
            },
        )
    assert response.status_code == 201, response.text
    assert accepting_llm.calls == 1
    with factory() as session:
        assert session.scalar(select(func.count()).select_from(PortfolioReviewReport)) == 1


def test_provider_error_categories_are_distinct_and_failures_not_persisted(
    review_context,
) -> None:
    client, _llm, factory, url, ids = review_context
    seed_review_data(client, factory, ids)
    preview = client.post(f"{BASE}/preview", json={"reporting_currency": "USD"}).json()
    request_body = {
        "reporting_currency": "USD",
        "payload_hash": preview["payload_hash"],
        "consent": True,
    }
    cases = [
        (
            LLMConfigurationError("AI sağlayıcısı yapılandırılmamış."),
            503,
            "GEMINI_API_KEY",
        ),
        (
            LLMAuthError("AI sağlayıcı kimlik doğrulaması başarısız."),
            502,
            "kimlik doğrulaması",
        ),
        (
            LLMRateLimitError(
                "AI sağlayıcı istek limiti aşıldı; lütfen biraz sonra tekrar deneyin."
            ),
            503,
            "istek limiti",
        ),
        (
            LLMTimeoutError("AI sağlayıcı zaman aşımına uğradı."),
            504,
            "zaman aşımı",
        ),
        (
            LLMUnavailableError(
                "AI sağlayıcısı geçici olarak kullanılamıyor (HTTP 503); "
                "lütfen biraz sonra tekrar deneyin."
            ),
            502,
            "geçici olarak kullanılamıyor",
        ),
        (
            LLMProviderError("gizli sağlayıcı detayı 123"),
            502,
            "ulaşılamadı",
        ),
        (
            LLMInvalidOutputError("gizli model detayı 123"),
            502,
            "boş, kesik veya geçersiz",
        ),
    ]
    for failure, expected_status, expected_detail in cases:
        failing_llm = MockLLMProvider(failure=failure)
        with _make_client(url, failing_llm) as failing_client:
            response = failing_client.post(f"{BASE}", json=request_body)
            assert response.status_code == expected_status, response.text
            assert expected_detail in response.json()["detail"]
            assert "gizli" not in response.text
            assert failing_llm.calls == 1
        with factory() as session:
            assert session.scalar(select(func.count()).select_from(PortfolioReviewReport)) == 0

    success_llm = MockLLMProvider()
    with _make_client(url, success_llm) as success_client:
        success = success_client.post(f"{BASE}", json=request_body)
    assert success.status_code == 201, success.text
    assert success.json()["reused"] is False
    assert success_llm.calls == 1
    with factory() as session:
        assert session.scalar(select(func.count()).select_from(PortfolioReviewReport)) == 1


def test_build_context_is_pure_and_validates_selections(migrated_database) -> None:
    factory, _ = migrated_database
    with factory() as session:
        context = build_portfolio_review_context(session, reporting_currency="TRY")
        assert context.payload["decisions"] == []
        assert context.payload["profile"] is None
        assert context.payload["decisions_total_open"] == 0
        assert "accounts.name" in context.excluded_fields
        from app.services.portfolio_reviews import PortfolioReviewValidationError

        with pytest.raises(PortfolioReviewValidationError):
            build_portfolio_review_context(session, reporting_currency="GBP")
        with pytest.raises(PortfolioReviewValidationError):
            build_portfolio_review_context(
                session,
                included_optional_fields=["change_note"],
            )


def test_output_validation_error_type_is_exposed() -> None:
    assert issubclass(PortfolioReviewOutputValidationError, Exception)
