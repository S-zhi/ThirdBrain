"""覆盖实际路由挂载、认证顺序与降级路径。"""

import logging
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi.testclient import TestClient

from src.dao.redis import RedisDatabase
from src.main import app
from src.service.heatmap_counter import HeatmapEntry


@pytest.mark.parametrize(
    "path",
    [
        "admin/yaml-imports/batch",
        "admin/rag-construction/markdown/extract",
        "admin/rag-construction/yaml/convert",
        "admin/rag-construction/zvec/index",
        "admin/rag-construction/pipeline/run",
        "agent/query/once",
        "agent/query/batch",
    ],
)
def test_auth_precedes_service_and_validation(path: str, monkeypatch: pytest.MonkeyPatch) -> None:
    client = TestClient(app)
    url = "/api/v1/" + path
    monkeypatch.delenv("KNOWLEDGE_API_KEY", raising=False)
    assert client.post(url, json={}).status_code == 503
    monkeypatch.setenv("KNOWLEDGE_API_KEY", "unit")
    for headers in ({}, {"Authorization": "Bearer invalid"}, {"X-API-Key": "bad"}):
        response = client.post(url, headers=headers, json={})
        assert response.status_code == 401
        assert response.headers["WWW-Authenticate"] == "Bearer"
    for headers in ({"X-API-Key": "unit"}, {"Authorization": "Bearer unit"}):
        response = client.post(url, headers=headers, json={})
        assert response.status_code == 503
        assert "unavailable" in response.json()["detail"]


def test_heatmap_link_is_same_origin_and_encoded(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("KNOWLEDGE_API_KEY", "unit")
    counter = MagicMock()
    counter.get_top_n = AsyncMock(
        return_value=[HeatmapEntry(api_id="Foo&x=/a", api_name="Foo", hits=1)]
    )
    monkeypatch.setattr(app.state, "heatmap_counter", counter, raising=False)
    response = TestClient(app).get(
        "/api/v1/heatmap/data?collection=x", headers={"X-API-Key": "unit"}
    )
    assert response.json()["data"][0]["target_url"] == "/web/?q=Foo%26x%3D%2Fa"


def test_degraded_startup_has_no_stale_services(monkeypatch: pytest.MonkeyPatch) -> None:
    mongo = AsyncMock()
    mongo.connect.side_effect = OSError("private backend")
    monkeypatch.setattr("src.main.MongoDatabase", lambda: mongo)
    monkeypatch.setattr(RedisDatabase, "connect", AsyncMock(return_value=False))
    monkeypatch.setenv("KNOWLEDGE_API_KEY", "unit")
    app.state.agent_query_service = object()
    with TestClient(app, headers={"X-API-Key": "unit"}) as client:
        health = client.get("/health")
        assert health.json()["status"] == "degraded" and not health.json()["mongo"]
        assert "private backend" not in health.text
        assert client.get("/api/v1/heatmap/collections").json()["disabled"]
        assert client.post("/api/v1/agent/query/once", json={}).status_code == 503
        assert client.get("/openapi.json").json()["info"]["version"] == "1.0.0"
    mongo.close.assert_awaited_once()


async def test_disabled_redis_never_logs_credentials(caplog: pytest.LogCaptureFixture) -> None:
    from dataclasses import replace

    from src.dao.redis.settings import get_redis_settings

    settings = replace(get_redis_settings(), enabled=False, url="redis://:private@localhost")
    with caplog.at_level(logging.INFO):
        assert not await RedisDatabase(settings).connect()
    assert "private" not in caplog.text


def test_authenticated_yaml_import_with_in_memory_service(monkeypatch: pytest.MonkeyPatch) -> None:
    from src.service.yaml_import_service import (
        BatchYamlImportResult,
        YamlImportBatchStatus,
        YamlImportItemResult,
        YamlImportItemStatus,
    )

    item = {"custom_id": "demo", "file_path": "examples/demo.yaml", "collection": "test_docs"}
    service = AsyncMock()
    service.import_batch.return_value = BatchYamlImportResult(
        YamlImportBatchStatus.SUCCEEDED,
        1,
        0,
        0,
        (
            YamlImportItemResult(
                item["custom_id"],
                item["file_path"],
                item["collection"],
                status=YamlImportItemStatus.INSERTED,
                inserted_id="ok",
            ),
        ),
    )
    monkeypatch.setenv("KNOWLEDGE_API_KEY", "unit")
    monkeypatch.setattr(app.state, "yaml_import_service", service, raising=False)
    client = TestClient(app)
    url = "/api/v1/admin/yaml-imports/batch"
    assert client.post(url, json={"items": [item]}).status_code == 401
    service.import_batch.assert_not_awaited()
    response = client.post(url, json={"items": [item]}, headers={"X-API-Key": "unit"})
    assert response.status_code == 200 and response.json()["succeeded_count"] == 1
    service.import_batch.assert_awaited_once()
