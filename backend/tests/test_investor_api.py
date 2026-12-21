"""API and service tests for M9.1 investor profile, decisions and prompts."""

from __future__ import annotations

from collections.abc import Generator
from datetime import date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, text
from sqlalchemy.exc import DatabaseError
from sqlalchemy.orm import Session, sessionmaker

from app.ai.providers.mock import MockLLMProvider
from app.core.config import Settings
from app.db.models import Instrument
from app.main import create_app
from app.services import investor as investor_service
from app.services.instruments import seed_initial_instruments
from tests.support import FakeProvider

BASE = "/api/investor"
PORTFOLIO_BASE = "/api/portfolio"


@pytest.fixture()
def investor_context(
    migrated_database: tuple[sessionmaker[Session], str],
) -> Generator[
    tuple[
        TestClient,
        FakeProvider,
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
    provider = FakeProvider(bars=[])
    llm = MockLLMProvider()
    settings = Settings(
        _env_file=None,
        app_env="test",
        log_level="INFO",
        database_url=url,
        gemini_api_key=None,
    )
    app = create_app(settings=settings, market_data_provider=provider, llm_provider=llm)
    with TestClient(app) as client:
        yield client, provider, llm, factory, url, ids


def add_position(
    client: TestClient,
    instrument_id: int,
    *,
    account_name: str = "USD Hesap",
) -> dict:
    account_response = client.post(
        f"{PORTFOLIO_BASE}/accounts",
        json={
            "name": account_name,
            "currency": "USD",
            "account_type": "broker",
        },
    )
    assert account_response.status_code == 201, account_response.text
    account = account_response.json()
    tx_response = client.post(
        f"{PORTFOLIO_BASE}/transactions",
        json={
            "account_id": account["id"],
            "transaction_type": "BUY",
            "executed_at": "2026-06-01T10:00:00",
            "quantity": 1,
            "unit_price": 100,
            "fee": 0,
            "currency": "USD",
            "fx_rate": 1,
            "instrument_id": instrument_id,
        },
    )
    assert tx_response.status_code == 201, tx_response.text
    return tx_response.json()


def profile_payload(**overrides) -> dict:
    payload = {
        "risk_tolerance": "moderate",
        "investment_horizon": "long",
        "liquidity_need": "low",
        "objectives": "Uzun vadeli reel getiri",
        "constraints": "Kısa vadede nakde ihtiyaç yok",
        "change_source": "manual_edit",
    }
    payload.update(overrides)
    return payload


# ---------------------------------------------------------------------------
# Profile
# ---------------------------------------------------------------------------


def test_profile_revisions_are_append_only_and_limited_to_five_fields(
    investor_context,
) -> None:
    client, _, _, _, _, _ = investor_context
    assert client.get(f"{BASE}/profile").json() is None

    first = client.put(f"{BASE}/profile", json=profile_payload())
    assert first.status_code == 200, first.text
    first_data = first.json()
    assert first_data["version_no"] == 1
    assert first_data["change_source"] == "manual_edit"
    assert set(first_data) == {
        "id",
        "version_no",
        "risk_tolerance",
        "investment_horizon",
        "liquidity_need",
        "objectives",
        "constraints",
        "change_source",
        "change_note",
        "created_at",
    }
    assert "age" not in first_data and "income" not in first_data

    second = client.put(
        f"{BASE}/profile",
        json=profile_payload(
            risk_tolerance="high",
            objectives="Emeklilik birikimi",
            change_source="self_assessment",
            change_note="Kısa değerlendirme sonrası güncellendi",
        ),
    )
    assert second.status_code == 200, second.text
    assert second.json()["version_no"] == 2
    assert second.json()["risk_tolerance"] == "high"

    revisions = client.get(f"{BASE}/profile/revisions").json()
    assert [item["version_no"] for item in revisions] == [2, 1]
    assert revisions[0]["change_source"] == "self_assessment"
    assert revisions[1]["risk_tolerance"] == "moderate"
    assert revisions[1]["objectives"] == "Uzun vadeli reel getiri"

    invalid = client.put(f"{BASE}/profile", json=profile_payload(risk_tolerance="extreme"))
    assert invalid.status_code == 422
    too_long = client.put(f"{BASE}/profile", json=profile_payload(objectives="x" * 501))
    assert too_long.status_code == 422


# ---------------------------------------------------------------------------
# Decision journal
# ---------------------------------------------------------------------------


def test_decision_revisions_close_and_portfolio_level(investor_context) -> None:
    client, _, _, _, _, ids = investor_context
    created = client.post(
        f"{BASE}/decisions",
        json={
            "instrument_id": ids["AAPL"],
            "thesis": "Uzun vadeli nakit akışı güçlü",
            "expectation": "Büyüme beklentinin üzerinde kalır",
            "review_date": "2027-03-31",
        },
    )
    assert created.status_code == 201, created.text
    decision = created.json()
    assert decision["status"] == "open"
    assert decision["target_kind"] == "instrument"
    assert decision["version_no"] == 1
    assert decision["change_type"] == "initial"
    assert len(decision["revisions"]) == 1

    missing_reason = client.patch(
        f"{BASE}/decisions/{decision['id']}",
        json={"thesis": "Tez güncellendi", "change_type": "view_changed"},
    )
    assert missing_reason.status_code == 422

    updated = client.patch(
        f"{BASE}/decisions/{decision['id']}",
        json={
            "thesis": "Tez güncellendi",
            "change_type": "view_changed",
            "change_reason": "Bilanço sonrası beklenti düştü",
        },
    )
    assert updated.status_code == 200, updated.text
    updated_data = updated.json()
    assert updated_data["version_no"] == 2
    assert updated_data["thesis"] == "Tez güncellendi"
    assert updated_data["expectation"] == "Büyüme beklentinin üzerinde kalır"
    assert updated_data["review_date"] == "2027-03-31"
    assert [rev["thesis"] for rev in updated_data["revisions"]] == [
        "Uzun vadeli nakit akışı güçlü",
        "Tez güncellendi",
    ]
    assert updated_data["revisions"][1]["change_reason"] == "Bilanço sonrası beklenti düştü"

    closed = client.post(
        f"{BASE}/decisions/{decision['id']}/close",
        json={"change_reason": "Hedefe ulaşıldı"},
    )
    assert closed.status_code == 200, closed.text
    closed_data = closed.json()
    assert closed_data["status"] == "closed"
    assert closed_data["version_no"] == 3
    assert closed_data["change_type"] == "closed"
    assert len(closed_data["revisions"]) == 3
    assert closed_data["revisions"][-1]["thesis"] == "Tez güncellendi"

    patch_closed = client.patch(
        f"{BASE}/decisions/{decision['id']}",
        json={
            "thesis": "Kapalıyı değiştir",
            "change_type": "updated",
            "change_reason": "Deneme",
        },
    )
    assert patch_closed.status_code == 409

    close_again = client.post(f"{BASE}/decisions/{decision['id']}/close")
    assert close_again.status_code == 409
    reopen = client.post(f"{BASE}/decisions/{decision['id']}/reopen")
    assert reopen.status_code in (404, 405)

    portfolio_decision = client.post(
        f"{BASE}/decisions",
        json={"thesis": "Portföy genelinde nakit tamponu yüksek tutulsun"},
    )
    assert portfolio_decision.status_code == 201, portfolio_decision.text
    assert portfolio_decision.json()["target_kind"] == "portfolio"
    assert portfolio_decision.json()["target_label"] == "Portföy düzeyi"

    both_targets = client.post(
        f"{BASE}/decisions",
        json={
            "instrument_id": ids["AAPL"],
            "manual_asset_id": 1,
            "thesis": "Geçersiz hedef",
        },
    )
    assert both_targets.status_code == 422

    missing_instrument = client.post(
        f"{BASE}/decisions",
        json={"instrument_id": 99999, "thesis": "Bulunmayan enstrüman"},
    )
    assert missing_instrument.status_code == 404

    listed = client.get(f"{BASE}/decisions").json()
    assert len(listed) == 2
    assert listed[0]["status"] == "open"
    closed_only = client.get(f"{BASE}/decisions?status=closed").json()
    assert [item["id"] for item in closed_only] == [decision["id"]]
    detail = client.get(f"{BASE}/decisions/{decision['id']}")
    assert detail.status_code == 200
    assert len(detail.json()["revisions"]) == 3
    assert client.get(f"{BASE}/decisions/99999").status_code == 404


def test_db_trigger_blocks_reopening_closed_decision(investor_context) -> None:
    client, _, _, _, url, _ = investor_context
    created = client.post(f"{BASE}/decisions", json={"thesis": "Tez"}).json()
    decision_id = created["id"]
    assert client.post(f"{BASE}/decisions/{decision_id}/close").status_code == 200

    engine = create_engine(url)
    try:
        with pytest.raises(DatabaseError), engine.begin() as connection:
            connection.execute(
                text("UPDATE decision_entries SET status = 'open' WHERE id = :id"),
                {"id": decision_id},
            )
        with engine.connect() as connection:
            status = connection.execute(
                text("SELECT status FROM decision_entries WHERE id = :id"),
                {"id": decision_id},
            ).scalar_one()
            revision_count = connection.execute(
                text("SELECT COUNT(*) FROM decision_revisions WHERE decision_id = :id"),
                {"id": decision_id},
            ).scalar_one()
        assert status == "closed"
        assert revision_count == 2
    finally:
        engine.dispose()


def test_close_decision_status_and_revision_are_atomic(investor_context) -> None:
    _, _, _, factory, _, _ = investor_context
    with factory() as session:
        entry = investor_service.create_decision(session, thesis="İlk tez")
        session.execute(
            text(
                "CREATE TRIGGER trg_test_block_close BEFORE UPDATE OF status "
                "ON decision_entries WHEN NEW.status = 'closed' "
                "BEGIN SELECT RAISE(ABORT, 'blocked'); END"
            )
        )
        session.commit()
        with pytest.raises(investor_service.InvestorError):
            investor_service.close_decision(session, entry.id)
        session.expire_all()
        reloaded = investor_service.get_decision(session, entry.id)
        assert reloaded.status == "open"
        assert len(reloaded.revisions) == 1
        assert reloaded.revisions[0].change_type == "initial"


# ---------------------------------------------------------------------------
# Contextual prompts
# ---------------------------------------------------------------------------


def test_new_position_prompt_snooze_seven_days_expiry_and_dismiss(
    investor_context,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, _, _, _, _, ids = investor_context
    frozen = datetime(2026, 12, 21, 10, 0, 0)
    now = {"value": frozen}
    monkeypatch.setattr(investor_service, "utc_now_naive", lambda: now["value"])

    add_position(client, ids["AAPL"])
    prompt_response = client.get(f"{BASE}/prompts")
    assert prompt_response.status_code == 200, prompt_response.text
    prompt = prompt_response.json()
    assert prompt is not None
    assert prompt["prompt_type"] == "new_position_rationale"
    assert prompt["target_key"] == f"instrument:{ids['AAPL']}"
    assert len(prompt["condition_fingerprint"]) == 64

    stale = client.post(
        f"{BASE}/prompts/snooze",
        json={
            "prompt_type": prompt["prompt_type"],
            "target_key": prompt["target_key"],
            "condition_fingerprint": "0" * 64,
        },
    )
    assert stale.status_code == 409

    snoozed = client.post(
        f"{BASE}/prompts/snooze",
        json={
            "prompt_type": prompt["prompt_type"],
            "target_key": prompt["target_key"],
            "condition_fingerprint": prompt["condition_fingerprint"],
        },
    )
    assert snoozed.status_code == 200, snoozed.text
    assert snoozed.json()["action"] == "snoozed"
    snoozed_until = datetime.fromisoformat(snoozed.json()["snoozed_until"])
    assert snoozed_until == frozen + timedelta(days=7)
    assert client.get(f"{BASE}/prompts").json() is None

    now["value"] = frozen + timedelta(days=6)
    assert client.get(f"{BASE}/prompts").json() is None
    now["value"] = frozen + timedelta(days=8)
    reappeared = client.get(f"{BASE}/prompts")
    assert reappeared.status_code == 200
    reappeared_prompt = reappeared.json()
    assert reappeared_prompt is not None
    assert reappeared_prompt["target_key"] == prompt["target_key"]
    assert reappeared_prompt["condition_fingerprint"] == prompt["condition_fingerprint"]

    stale_dismiss = client.post(
        f"{BASE}/prompts/dismiss",
        json={
            "prompt_type": prompt["prompt_type"],
            "target_key": prompt["target_key"],
            "condition_fingerprint": "f" * 64,
        },
    )
    assert stale_dismiss.status_code == 409

    dismissed = client.post(
        f"{BASE}/prompts/dismiss",
        json={
            "prompt_type": reappeared_prompt["prompt_type"],
            "target_key": reappeared_prompt["target_key"],
            "condition_fingerprint": reappeared_prompt["condition_fingerprint"],
        },
    )
    assert dismissed.status_code == 200, dismissed.text
    assert dismissed.json()["action"] == "dismissed"
    assert dismissed.json()["snoozed_until"] is None
    assert client.get(f"{BASE}/prompts").json() is None

    # Still hidden even after a long time while the condition is unchanged.
    now["value"] = frozen + timedelta(days=60)
    assert client.get(f"{BASE}/prompts").json() is None


def test_prompt_fingerprint_is_target_based_and_deterministic(
    investor_context,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, _, _, _, _, ids = investor_context
    frozen = datetime(2026, 12, 21, 10, 0, 0)
    monkeypatch.setattr(investor_service, "utc_now_naive", lambda: frozen)
    add_position(client, ids["AAPL"])
    add_position(client, ids["MSFT"], account_name="USD Hesap 2")

    first = client.get(f"{BASE}/prompts").json()
    assert first is not None
    first_key = first["target_key"]
    dismissed = client.post(
        f"{BASE}/prompts/dismiss",
        json={
            "prompt_type": first["prompt_type"],
            "target_key": first["target_key"],
            "condition_fingerprint": first["condition_fingerprint"],
        },
    )
    assert dismissed.status_code == 200
    second = client.get(f"{BASE}/prompts").json()
    assert second is not None
    second_key = second["target_key"]
    assert second_key != first_key
    assert second["condition_fingerprint"] != first["condition_fingerprint"]
    assert (
        client.post(
            f"{BASE}/prompts/dismiss",
            json={
                "prompt_type": second["prompt_type"],
                "target_key": second["target_key"],
                "condition_fingerprint": second["condition_fingerprint"],
            },
        ).status_code
        == 200
    )
    assert client.get(f"{BASE}/prompts").json() is None

    # Changing only the first target's related decision state re-enables only
    # that target; the second target stays dismissed.
    first_id = int(first_key.split(":")[1])
    created = client.post(
        f"{BASE}/decisions",
        json={"instrument_id": first_id, "thesis": "İlk karar"},
    )
    assert created.status_code == 201
    decision_id = created.json()["id"]
    assert client.post(f"{BASE}/decisions/{decision_id}/close").status_code == 200
    reappeared = client.get(f"{BASE}/prompts").json()
    assert reappeared is not None
    assert reappeared["target_key"] == first_key
    assert reappeared["condition_fingerprint"] != first["condition_fingerprint"]

    assert investor_service.compute_condition_fingerprint(
        "new_position_rationale", first_key, {"asset_id": first_id}
    ) == investor_service.compute_condition_fingerprint(
        "new_position_rationale", first_key, {"asset_id": first_id}
    )
    assert investor_service.compute_condition_fingerprint(
        "new_position_rationale", first_key, {"asset_id": first_id}
    ) != investor_service.compute_condition_fingerprint(
        "new_position_rationale", second_key, {"asset_id": second_key}
    )


def test_review_due_prompt_priority_dismiss_and_preferences(
    investor_context,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, _, _, _, _, ids = investor_context
    frozen = datetime(2026, 12, 21, 10, 0, 0)
    monkeypatch.setattr(investor_service, "utc_now_naive", lambda: frozen)
    add_position(client, ids["AAPL"])

    due = client.post(
        f"{BASE}/decisions",
        json={
            "thesis": "Portföy dağılımını yılda bir gözden geçir",
            "review_date": date(2026, 12, 20).isoformat(),
        },
    )
    assert due.status_code == 201, due.text
    decision_id = due.json()["id"]

    prompt = client.get(f"{BASE}/prompts").json()
    assert prompt["prompt_type"] == "decision_review_due"
    assert prompt["target_key"] == f"decision:{decision_id}"
    assert prompt["decision"]["id"] == decision_id

    stale = client.post(
        f"{BASE}/prompts/dismiss",
        json={
            "prompt_type": prompt["prompt_type"],
            "target_key": prompt["target_key"],
            "condition_fingerprint": "a" * 64,
        },
    )
    assert stale.status_code == 409

    dismissed = client.post(
        f"{BASE}/prompts/dismiss",
        json={
            "prompt_type": prompt["prompt_type"],
            "target_key": prompt["target_key"],
            "condition_fingerprint": prompt["condition_fingerprint"],
        },
    )
    assert dismissed.status_code == 200
    next_prompt = client.get(f"{BASE}/prompts").json()
    assert next_prompt is not None
    assert next_prompt["prompt_type"] == "new_position_rationale"

    disabled = client.put(f"{BASE}/preferences", json={"contextual_prompts_enabled": False})
    assert disabled.status_code == 200
    assert disabled.json()["contextual_prompts_enabled"] is False
    assert client.get(f"{BASE}/preferences").json()["contextual_prompts_enabled"] is False
    assert client.get(f"{BASE}/prompts").json() is None

    enabled = client.put(f"{BASE}/preferences", json={"contextual_prompts_enabled": True})
    assert enabled.status_code == 200
    assert client.get(f"{BASE}/prompts").json()["prompt_type"] == "new_position_rationale"


def test_investor_operations_make_no_provider_or_ai_calls(
    investor_context,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, market_provider, llm_provider, _, _, ids = investor_context
    frozen = datetime(2026, 12, 21, 10, 0, 0)
    monkeypatch.setattr(investor_service, "utc_now_naive", lambda: frozen)
    add_position(client, ids["AAPL"])

    assert client.put(f"{BASE}/profile", json=profile_payload()).status_code == 200
    created = client.post(
        f"{BASE}/decisions",
        json={
            "instrument_id": ids["AAPL"],
            "thesis": "Uzun vade",
            "review_date": "2026-12-21",
        },
    )
    assert created.status_code == 201
    decision_id = created.json()["id"]
    assert (
        client.patch(
            f"{BASE}/decisions/{decision_id}",
            json={
                "thesis": "Uzun vade güncel",
                "change_type": "updated",
                "change_reason": "Yeni bilgi",
            },
        ).status_code
        == 200
    )
    assert (
        client.post(
            f"{BASE}/decisions/{decision_id}/close", json={"change_reason": "Tamam"}
        ).status_code
        == 200
    )
    assert client.get(f"{BASE}/prompts").status_code == 200
    assert (
        client.put(f"{BASE}/preferences", json={"contextual_prompts_enabled": False}).status_code
        == 200
    )

    assert market_provider.bar_requests == []
    assert market_provider.metadata_requests == []
    assert llm_provider.calls == 0
