"""真实 Zvec 目录切换、Mongo 索引升级与 Redis 批量计数。"""

import asyncio
import os
from dataclasses import replace
from pathlib import Path
from threading import Event
from unittest.mock import patch
from uuid import uuid4

import pytest
import zvec
from bson import ObjectId

import config
from src.cli.demo import EXAMPLE, DemoEmbedder
from src.dao.emb.director import CollectionSession
from src.dao.emb.indexer import fetch_batch, fetch_doc
from src.dao.mongo import (
    LIGUpdateRecordDAO,
    LIGUpdateRecordPatch,
    MongoDatabase,
    MongoSettings,
    UpdateStatus,
    YamlDocumentDAO,
)
from src.dao.redis.client import RedisDatabase
from src.dao.redis.settings import get_redis_settings
from src.knowledge.graph.export import iter_graph_export_batches
from src.knowledge.graph.storage import GRAPH_EDGES_COLLECTION, MongoRelationGraphStore
from src.knowledge.mongo_repository import SOURCE_REVISIONS_COLLECTION, MongoKnowledgeRepository
from src.knowledge.query_contracts import QueryScope
from src.knowledge.readers import ZvecArtifactVectorRetriever
from src.knowledge.zvec_index import ZvecKnowledgeIndexWriter, get_knowledge_collection_schema
from src.service.heatmap_counter import HeatmapCounter, build_hit_key
from src.service.yaml_import_service import YamlImportCommand, YamlImportService, YamlImportSettings
from tests.unit.test_graph_incremental import NAMESPACE, VERSION, WIKI_ID, _build_edge
from tests.unit.test_knowledge_reindex import _artifact
from tests.unit.test_mongo_dao import _make_record


async def test_zvec_publication_rollback_and_read_during_rebuild(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = config.load_config()
    monkeypatch.setattr(
        config,
        "_config",
        replace(
            cfg,
            zvec=replace(cfg.zvec, collection_path=str(tmp_path)),
            embedder=replace(
                cfg.embedder, type="local", local=replace(cfg.embedder.local, dimension=384)
            ),
        ),
    )
    name = "knowledge_test"
    writer = ZvecKnowledgeIndexWriter(collection_name=name, embedder_factory=DemoEmbedder)
    old, other, new = _artifact(1), _artifact(2, wiki_id="other"), _artifact(3)
    scope = QueryScope(
        wiki_id=old.wiki_id, namespace=old.draft.namespace, version=old.draft.version
    )
    params = {"wiki_id": scope.wiki_id, "namespace": scope.namespace, "version": scope.version}
    reader = ZvecArtifactVectorRetriever(name, DemoEmbedder)
    await writer.rebuild((old, other))

    async def missing():
        return (await writer.check_consistency((old, other, new)))["missing_artifact_ids"]

    assert await missing() == (new.artifact_id,)
    with pytest.raises(ValueError):
        await writer.rebuild((other,), **params)
    for fault in (
        patch.object(zvec.Collection, "upsert", side_effect=OSError("write")),
        patch.object(zvec.Collection, "flush", side_effect=OSError("flush")),
        patch("src.knowledge.zvec_index.publish_directory", side_effect=OSError("swap")),
    ):
        with fault, pytest.raises(OSError):
            await writer.rebuild((new,), **params)
        assert await missing() == (new.artifact_id,)
        assert not list(tmp_path.glob(".rebuild-*"))

    started, release = Event(), Event()

    def fail_embed(*args, **kwargs):
        started.set()
        assert release.wait(10)
        raise RuntimeError("embed")

    with patch.object(DemoEmbedder, "fit_sparse", fail_embed):
        task = asyncio.create_task(writer.rebuild((new,), **params))
        try:
            assert await asyncio.to_thread(started.wait, 5)
            assert await asyncio.wait_for(missing(), 5) == (new.artifact_id,)
            hits = reader.search(old.draft.canonical_name, scope, limit=3)
            assert {hit.artifact_id for hit in hits} == {old.artifact_id}
        finally:
            release.set()
            with pytest.raises(RuntimeError, match="embed"):
                await task
    assert await missing() == (new.artifact_id,)
    await writer.rebuild((new,), **params)
    assert await missing() == (old.artifact_id,)
    with CollectionSession(
        name, read_only=True, schema=get_knowledge_collection_schema(name)
    ) as coll:
        key = new.artifact_id.removeprefix("art_")
        assert fetch_doc(coll, key).vectors
        assert not fetch_batch(coll, [key], include_vector=False)[key].vectors
    del coll
    await writer.rebuild((), **params)
    assert await missing() == tuple(sorted((old.artifact_id, new.artifact_id)))
    await writer.rebuild(())
    assert len(await missing()) == 3


@pytest.mark.skipif(os.getenv("RUN_MONGO_LIVE") != "1", reason="需要 MongoDB")
async def test_graph_upgrade_and_knowledge_drift() -> None:
    database = "test_graph_" + uuid4().hex
    mongo = MongoDatabase(MongoSettings(database=database))
    await mongo.connect()
    try:
        graph = MongoRelationGraphStore(mongo)
        coll = mongo.collection(GRAPH_EDGES_COLLECTION)
        await coll.create_index(
            [("wiki_id", 1), ("namespace", 1), ("version", 1)], name="ix_graph_scope"
        )
        for key, score in (("b", 0.8), ("c", 0.1)):
            edge = _build_edge("a", "A", key, key, score=score)
            await coll.insert_one({"_id": edge.edge_id, **edge.model_dump()})
        await graph.ensure_indexes()
        await graph.ensure_indexes()
        indexes = [
            idx async for idx in await coll.list_indexes() if idx["name"].endswith("_active")
        ]
        assert len(indexes) == 4
        assert all(idx["partialFilterExpression"] == {"is_broken": False} for idx in indexes)
        assert (
            await graph.upsert_edges(
                [_build_edge("a", "A", "d", "D"), _build_edge("a", "A", "e", "E", score=0.1)]
            )
            == 1
        )
        scope = WIKI_ID, NAMESPACE, VERSION
        assert await graph.count_edges(*scope) == 2
        assert len(await graph.get_outgoing(*scope, "a")) == 2
        assert not await graph.get_incoming(*scope, "c")
        pages = [p async for p in iter_graph_export_batches(graph, *scope, batch_size=1)]
        assert [p.is_last for p in pages] == [False, True]
        repo = MongoKnowledgeRepository(mongo)
        await mongo.collection(SOURCE_REVISIONS_COLLECTION).create_index(
            "wrong", name="ix_knowledge_source_timeline"
        )
        with pytest.raises(RuntimeError, match="ix_knowledge_source_timeline key drift"):
            await repo.ensure_indexes()
    finally:
        await mongo.client.drop_database(database)
        await mongo.close()


@pytest.mark.skipif(os.getenv("RUN_MONGO_LIVE") != "1", reason="需要 MongoDB")
async def test_record_identity_and_parallel_import(tmp_path: Path) -> None:
    database = "test_record_" + uuid4().hex
    mongo = MongoDatabase(MongoSettings(database=database))
    await mongo.connect()
    try:
        dao = LIGUpdateRecordDAO(mongo)
        records = await asyncio.gather(*(dao.create(_make_record()) for _ in range(3)))
        assert len({r.mongo_id for r in records}) == 3
        first = records[0]
        assert isinstance(first.mongo_id, ObjectId)
        updated = await dao.update(
            first.record_id, LIGUpdateRecordPatch(status=UpdateStatus.RUNNING)
        )
        assert updated.mongo_id == first.mongo_id
        service = YamlImportService(
            YamlDocumentDAO(mongo), YamlImportSettings(allowed_roots=[tmp_path])
        )
        commands = []
        for i in range(6):
            path = tmp_path / f"{i}.yaml"
            path.write_bytes(EXAMPLE.read_bytes())
            commands.append(YamlImportCommand(str(i), str(path), "demo_v1"))
        batch = await service.import_batch(commands)
        assert (batch.failed_count, batch.duplicate_count) == (0, 5)
        assert len({item.inserted_id for item in batch.results}) == 1
    finally:
        await mongo.client.drop_database(database)
        await mongo.close()


@pytest.mark.skipif(os.getenv("RUN_REDIS_LIVE") != "1", reason="需要 Redis")
async def test_redis_pipeline_partial_failure() -> None:
    prefix = uuid4().hex
    redis = RedisDatabase(replace(get_redis_settings(), key_prefix=prefix, enabled=True))
    assert await redis.connect()
    good, bad = [build_hit_key(prefix, "docs", key) for key in ("good", "bad")]
    try:
        await redis.client.set(bad, "x")
        assert await HeatmapCounter(redis).record_hits("docs", ["good", "bad", "good"]) == 2
        assert await redis.client.get(good) == "2"
    finally:
        await redis.client.delete(good, bad)
        await redis.close()


@pytest.mark.skipif(os.getenv("RUN_MONGO_LIVE") != "1", reason="需要 MongoDB")
async def test_two_sources_publish_one_claim() -> None:
    from src.knowledge import KnowledgeUpdateService
    from src.knowledge.models import Confidence
    from tests.unit.test_knowledge_update import FakeExtractor, _document, _draft

    def extract(document):
        draft = _draft(document)
        level = Confidence.HIGH if document.document_id == "b" else Confidence.LOW
        claim = draft.claims[0].model_copy(update={"text": "DataMove", "confidence": level})
        return draft.model_copy(update={"claims": (claim,)})

    database = "test_claims_" + uuid4().hex
    mongo = MongoDatabase(MongoSettings(database=database))
    await mongo.connect()
    try:
        repo = MongoKnowledgeRepository(mongo)
        await repo.ensure_indexes()
        service = KnowledgeUpdateService(repo, FakeExtractor(extract))
        for key in ("a", "b", "b"):
            doc = _document(document_id=key, content_hash=key * 64)
            await service.update_knowledge((doc,))
        (artifact,) = await repo.list_active_artifacts(doc.wiki_id, doc.namespace, doc.version)
        (claim,) = artifact.draft.claims
        assert [e.document_id for e in claim.evidence] == ["a", "b"]
        assert claim.confidence == Confidence.HIGH
    finally:
        await mongo.client.drop_database(database)
        await mongo.close()


def test_embedding_allows_zvec_access_and_concurrent_batch(monkeypatch: pytest.MonkeyPatch) -> None:
    """阻塞写入端向量计算，确认原生写锁仍可获取并执行真实批量查询。"""
    from concurrent.futures import ThreadPoolExecutor

    from fastapi.testclient import TestClient

    from src.cli.demo import INDEX_URL, SCOPE, app

    started, release = Event(), Event()
    original = DemoEmbedder.embed_dense

    def delayed(self, text, mode="document"):
        if mode == "document":
            started.set()
            assert release.wait(15)
        return original(self, text, mode)

    monkeypatch.setenv("KNOWLEDGE_API_KEY", "test")
    monkeypatch.setattr(config, "_config", None)
    with TestClient(app, headers={"X-API-Key": "test"}) as client, ThreadPoolExecutor(1) as pool:
        monkeypatch.setattr(DemoEmbedder, "embed_dense", delayed)
        sample = EXAMPLE.read_text().replace("CreateTensor", "NextTensor")
        pending = pool.submit(client.post, INDEX_URL, json={"yaml_content": sample})
        try:
            assert started.wait(5)
            with CollectionSession("demo") as coll:
                assert coll.stats.doc_count == 1
            del coll
            items = [
                {
                    "query": "CreateTensor",
                    "query_type": "semantic",
                    "filters": SCOPE,
                    "custom_id": str(i),
                }
                for i in range(8)
            ]
            batch = client.post("/api/v1/agent/query/batch", json={"items": items})
            assert batch.status_code == 200, batch.text
            rows = batch.json()["results"]
            assert [row["custom_id"] for row in rows] == [str(i) for i in range(8)]
            assert all(row["total"] == 1 for row in rows)
        finally:
            release.set()
        assert pending.result().json()["indexed_count"] == 1
