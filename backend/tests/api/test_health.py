import httpx
from fastapi import FastAPI

from app.api.v1.health import get_database_readiness_check


async def test_health_live_returns_200_with_request_id(client: httpx.AsyncClient) -> None:
    response = await client.get("/api/v1/health/live", headers={"X-Request-ID": "req-live-123"})
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
    assert response.headers["X-Request-ID"] == "req-live-123"


async def test_health_ready_returns_200_when_db_is_ready(
    app: FastAPI, client: httpx.AsyncClient
) -> None:
    async def _ready() -> bool:
        return True

    app.dependency_overrides[get_database_readiness_check] = lambda: _ready
    response = await client.get("/api/v1/health/ready")
    assert response.status_code == 200
    assert response.json() == {"status": "ready", "database": "ok"}


async def test_health_ready_returns_503_without_leaking_secrets(
    app: FastAPI, client: httpx.AsyncClient
) -> None:
    async def _not_ready() -> bool:
        return False

    app.dependency_overrides[get_database_readiness_check] = lambda: _not_ready
    response = await client.get("/api/v1/health/ready")
    assert response.status_code == 503
    body = response.json()
    assert body["error"]["code"] == "service_unavailable"
    assert body["error"]["request_id"] == response.headers["X-Request-ID"]
    serialized = response.text.lower()
    assert "postgresql" not in serialized
    assert "password" not in serialized
    assert "traceback" not in serialized


async def test_unknown_route_returns_unified_404_error_envelope(
    client: httpx.AsyncClient,
) -> None:
    response = await client.get("/api/v1/does-not-exist")
    assert response.status_code == 404
    body = response.json()
    assert body["error"]["code"] == "not_found"
    assert body["error"]["request_id"] == response.headers["X-Request-ID"]
