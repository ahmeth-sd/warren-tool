"""Tests for FastAPI startup, liveness, and database readiness endpoints."""

from pathlib import Path

from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app


def test_liveness_health_endpoint(client: TestClient) -> None:
    response = client.get("/api/health")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "service": "marketscope-backend",
        "environment": "test",
    }


def test_readiness_health_endpoint_reports_wal_and_fk(
    client: TestClient,
    tmp_path: Path,
) -> None:
    response = client.get("/api/health/ready")

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "ready"
    assert payload["database"]["connected"] is True
    assert payload["database"]["journal_mode"] == "wal"
    assert payload["database"]["foreign_keys"] is True
    assert (tmp_path / "test_marketscope.db").exists()


def test_readiness_returns_503_when_database_check_fails(
    monkeypatch,
    test_settings: Settings,
) -> None:
    def _broken_check(_engine: object) -> dict[str, object]:
        raise RuntimeError("simulated database failure")

    monkeypatch.setattr("app.api.routes.health.check_db_readiness", _broken_check)
    application = create_app(settings=test_settings)

    with TestClient(application) as local_client:
        response = local_client.get("/api/health/ready")

    assert response.status_code == 503
    assert response.json() == {
        "status": "not_ready",
        "detail": "Database readiness check failed",
    }


def test_tests_do_not_touch_default_user_database(client: TestClient) -> None:
    default_db = Path("data/marketscope.db")
    existed_before = default_db.exists()
    stat_before = default_db.stat() if existed_before else None

    client.get("/api/health/ready")

    assert default_db.exists() is existed_before
    if stat_before is not None:
        stat_after = default_db.stat()
        assert stat_after.st_size == stat_before.st_size
        assert stat_after.st_mtime_ns == stat_before.st_mtime_ns
