from unittest.mock import AsyncMock

from httpx import AsyncClient


async def test_root_endpoint_preserved(
    app_client: tuple[AsyncClient, AsyncMock],
) -> None:
    client, _ = app_client
    resp = await client.get("/")
    assert resp.status_code == 200
    assert "Interview Intelligence API is running" in resp.json()["message"]


async def test_health_endpoint_healthy(
    app_client: tuple[AsyncClient, AsyncMock],
) -> None:
    client, mock_redis = app_client
    resp = await client.get("/api/v1/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "healthy"
    assert body["version"] == "2.0.0"
    assert body["checks"] == {"postgres": "ok", "redis": "ok"}
    mock_redis.ping.assert_awaited_once()


async def test_health_endpoint_degraded_when_redis_down(
    app_client: tuple[AsyncClient, AsyncMock],
) -> None:
    client, mock_redis = app_client
    mock_redis.ping.side_effect = ConnectionError("Redis unreachable")

    resp = await client.get("/api/v1/health")
    assert resp.status_code == 503
    body = resp.json()
    assert body["status"] == "degraded"
    assert body["checks"]["postgres"] == "ok"
    assert body["checks"]["redis"] == "error"
    assert "Redis unreachable" in body["details"]["redis"]
