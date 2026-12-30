"""本地演示、真实数据库与网关的一致性验证。"""

from __future__ import annotations

import os
import subprocess
import sys
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from pymongo import MongoClient
from redis import Redis

import config
from src.cli.demo import EXAMPLE, INDEX_URL, ROOT, SCOPE
from src.dao.emb import CollectionSession, SearchQuery, search
from src.dao.mongo import MongoDatabase, MongoSettings
from src.dao.mongo.exceptions import DAOConcurrentUpdateError
from src.dao.redis import reset_redis_settings
from src.knowledge.mongo_repository import MongoKnowledgeRepository
from src.main import app
from src.rag import reset_rag_profile_registry
from tests.unit.test_mongo_repository import _mock_artifact_revision, _mock_source_revision


def test_demo_without_credentials(tmp_path: Path) -> None:
    env = {k: v for k, v in os.environ.items() if not k.endswith("API_KEY")}
    result = subprocess.run(
        [sys.executable, "-m", "src.cli.demo", "--check"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
        timeout=45,
        env={**env, "TMPDIR": str(tmp_path)},
    )
    assert "PASS health web auth ingest name batch semantic scope retrieval" in result.stdout
    assert not list(tmp_path.glob("thirdbrain-*"))


@pytest.mark.skipif(os.getenv("RUN_MONGO_LIVE") != "1", reason="需要 MongoDB")
@pytest.mark.parametrize("transactional", [False, True])
async def test_real_publish_conflict_and_rollback(transactional: bool) -> None:
    database = "test_publish_" + uuid4().hex
    mongo = MongoDatabase(MongoSettings(database=database, use_transactions=transactional))
    await mongo.connect()
    try:
        if transactional and not (await mongo.db.command("hello")).get("setName"):
            pytest.skip("事务测试需要副本集")
        repo = MongoKnowledgeRepository(mongo)
        await repo.ensure_indexes()
        source = _mock_source_revision()
        artifact = _mock_artifact_revision()
        stage = await repo.stage("first", source, (artifact,))
        other = source.model_copy(update={"source_revision_id": "sr_second"})
        stale = await repo.stage("other", other, ())
        assert len(await repo.publish(stage)) == 1
        assert await repo.publish(stage) == await repo.publish(stage)
        with pytest.raises(DAOConcurrentUpdateError):
            await repo.publish(stale)
        assert (await repo._load_staging(stale))["state"] == "staged"
        assert await repo._sources().count_documents({}) == (1 if transactional else 2)
        assert len(await repo.list_active_artifact_revisions()) == 1

        # 第二个 Artifact ID 冲突，事务必须回滚已写入的 Source 和第一个 Artifact。
        third = source.model_copy(update={"source_revision_id": "sr_third"})
        new_artifact = artifact.model_copy(
            update={"source_revision_id": "sr_third", "artifact_revision_id": "ar_new"}
        )
        collision = artifact.model_copy(update={"source_revision_id": "sr_third"})
        bad = await repo.stage("bad", third, (new_artifact, collision))
        with pytest.raises(DAOConcurrentUpdateError if transactional else ValueError):
            await repo.publish(bad)
        assert (await repo._active_catalog(source.wiki_id) or {})["revision"] == 1
        if transactional:
            assert not await repo._sources().find_one({"_id": "sr_third"})
            assert not await repo._artifacts().find_one({"_id": "ar_new"})
        else:
            # 重试相同、完整的不可变内容时，单机模式不得把重复写视为冲突。
            await repo._insert_immutable_revisions(third, (new_artifact,))
    finally:
        await mongo.client.drop_database(database)
        await mongo.close()


@pytest.mark.skipif(
    os.getenv("RUN_MONGO_LIVE") != "1" or os.getenv("RUN_REDIS_LIVE") != "1",
    reason="需要 MongoDB 与 Redis",
)
def test_real_gateway_storage(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """仅替换付费向量 API 网络调用，使用真实 Zvec、Redis 和 MongoDB。"""
    from src.cli.demo import DemoEmbedder

    prefix = "test_" + uuid4().hex
    monkeypatch.setenv("KNOWLEDGE_API_KEY", "local-test")
    monkeypatch.setenv("DASHSCOPE_API_KEY", "stub")
    monkeypatch.setenv("RAG_MONGO_DATABASE", prefix)
    monkeypatch.setenv("REDIS_KEY_PREFIX", prefix)
    monkeypatch.setenv("REDIS_ENABLED", "true")
    monkeypatch.delenv("RAG_CONSTRUCTION_ZVEC_STORES", raising=False)
    settings = MongoSettings()
    cfg = config.load_config()
    monkeypatch.setattr(
        config,
        "_config",
        replace(
            cfg,
            zvec=replace(cfg.zvec, collection_path=str(tmp_path), default_collection="demo"),
            embedder=replace(
                cfg.embedder, type="bailian", bailian=replace(cfg.embedder.bailian, dimension=384)
            ),
        ),
    )
    reset_redis_settings()
    reset_rag_profile_registry()
    mongo: MongoClient[dict[str, Any]] = MongoClient(settings.uri.get_secret_value())
    redis = Redis.from_url(os.getenv("REDIS_URL", "redis://localhost:6379/0"))
    encoder = DemoEmbedder()

    def embed(**kwargs: Any) -> SimpleNamespace:
        assert kwargs["request_timeout"] == cfg.embedder.bailian.timeout
        text = kwargs["input"]
        item = {
            "embedding": encoder.embed_dense(text),
            "sparse_embedding": [
                {"index": k, "value": v} for k, v in encoder.embed_sparse(text).items()
            ],
        }
        return SimpleNamespace(status_code=200, output={"embeddings": [item]})

    try:
        with (
            patch("dashscope.TextEmbedding.call", side_effect=embed),
            TestClient(app, headers={"Authorization": "Bearer local-test"}) as client,
        ):
            health = client.get("/health").json()
            assert health["status"] == "ok" and health["redis"]
            sample = EXAMPLE.read_text(encoding="utf-8")
            for text in (sample, sample.replace("org.example.tensor", "org.other.tensor")):
                result = client.post(
                    INDEX_URL, json={"store_alias": "default", "yaml_content": text}
                )
                assert result.status_code == 200, result.text
                assert result.json()["indexed_count"] == 1, result.text
            with CollectionSession("demo", read_only=True) as collection:
                exact = search(
                    collection,
                    SearchQuery(
                        "CreateTensor", namespace=SCOPE["namespace"], version=SCOPE["version"]
                    ),
                    encoder,
                )
                assert [r.fields["namespace"] for r in exact] == [SCOPE["namespace"]]
            query = {"query": "CreateTensor", "query_type": "name", "filters": SCOPE}
            response = client.post("/api/v1/agent/query/once", json=query)
            assert response.json()["record_status"] == "recorded", response.text
            assert response.json()["total"] == 1
            scope = {"wiki_id": "wiki-1", "query": "CreateTensor", **SCOPE}
            assert client.post("/api/v1/knowledge/query", json=scope).json()["found"] is False
            retrieval = client.post("/api/v1/retrieval/query", json={**scope, "update_wiki": False})
            assert retrieval.json()["found"], retrieval.text
            assert (
                client.get("/api/v1/graph/edges", params={"wiki_id": "wiki-1", **SCOPE}).status_code
                == 200
            )
            for _ in range(99):
                assert client.post("/api/v1/agent/query/once", json=query).json()["total"] == 1
            # TestClient 退出后，异步计数也必须已经落库。
        assert redis.get(f"{prefix}:demo:org.example.tensor.v1.CreateTensor") == b"100"
        assert mongo[prefix][settings.query_record_collection].count_documents({}) == 100
    finally:
        mongo.drop_database(prefix)
        mongo.close()
        redis.delete(f"{prefix}:demo:org.example.tensor.v1.CreateTensor")
        redis.close()
        reset_rag_profile_registry()
        reset_redis_settings()


@pytest.mark.skipif(os.getenv("RUN_MONGO_LIVE") != "1", reason="需要 MongoDB")
async def test_live_export_while_graph_grows() -> None:
    import asyncio

    from src.knowledge.graph import MongoRelationGraphStore, iter_graph_export_batches
    from tests.unit.test_graph_incremental import NAMESPACE, VERSION, WIKI_ID, _build_edge

    database = "test_graph_" + uuid4().hex
    mongo = MongoDatabase(MongoSettings(database=database))
    await mongo.connect()
    try:
        graph = MongoRelationGraphStore(mongo)
        await graph.ensure_indexes()
        edges = [_build_edge("a", "A", f"b{i}", f"B{i}") for i in range(8)]
        await graph.upsert_edges(edges)
        seen: list[str] = []
        markers = []
        async with asyncio.timeout(10):
            async for batch in iter_graph_export_batches(
                graph, WIKI_ID, NAMESPACE, VERSION, batch_size=2
            ):
                seen.extend(row["edge_id"] for row in batch.edges)
                markers.append(batch.is_last)
                if len(markers) == 1:
                    await graph.upsert_edges([_build_edge("a", "A", "late", "Late")])
        assert {edge.edge_id for edge in edges}.issubset(seen)
        assert len(seen) == len(set(seen))
        assert markers[-1] and sum(markers) == 1
    finally:
        await mongo.client.drop_database(database)
        await mongo.close()
