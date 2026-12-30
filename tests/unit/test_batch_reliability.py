"""批处理并发上限、单项故障隔离和模型生命周期。"""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, Mock, patch

import httpx
import pytest
from redis.exceptions import ResponseError

from src.dao.emb.embedder import BailianEmbedder, EmbedderError, SharedEmbedder
from src.dao.redis.client import RedisDatabase
from src.dao.redis.settings import RedisSettings
from src.knowledge.query_contracts import QueryKnowledgeOptions, QueryScope
from src.retrieve.pipeline import RagSourceReader, SourceReaderError
from src.service.agent_query_service import (
    AgentQueryService,
    BatchAgentQueryCommand,
    ZvecAgentQueryRetriever,
)
from src.service.heatmap_counter import HeatmapCounter
from src.service.yaml_import_service import YamlImportCommand, YamlImportService
from tests.unit.test_agent_query_service import FakeRecordWriter, FakeRetriever, _command


@pytest.mark.parametrize("yaml", [False, True])
async def test_batches_overlap_preserve_order_and_isolate_errors(yaml: bool) -> None:
    service = AgentQueryService(FakeRetriever(), FakeRecordWriter(), collection_name="test")
    importer = YamlImportService(Mock())
    running = peak = 0
    started = []
    ready = asyncio.Event()

    async def run(key):
        nonlocal running, peak
        running += 1
        peak = max(peak, running)
        started.append(key)
        if key == "0":
            await ready.wait()
        elif key == "2":
            ready.set()
        await asyncio.sleep(0)
        running -= 1
        if key == "2":
            raise RuntimeError("secret")
        return SimpleNamespace(
            custom_id=key, status="inserted", query_record_id=key, record_status="recorded"
        )

    async def batch(limit):
        if yaml:
            files = [
                YamlImportCommand(str(i), path, "t") for i, path in enumerate(("a", "a", "b", "c"))
            ]
            with patch.object(importer, "_import_one", side_effect=import_file):
                return (await importer.import_batch(files, max_concurrency=limit)).results
        commands = [BatchAgentQueryCommand(str(i), _command()) for i in range(4)]
        with patch.object(service, "query_once", side_effect=query):
            return await service.query_batch(
                commands, request_id="r", batch_id="b", max_concurrency=limit
            )

    async def import_file(command):
        return await run(command.custom_id)

    async def query(command, **kwargs):
        return await run(kwargs["custom_id"])

    with pytest.raises(ValueError):
        await batch(0)
    # 查询路径不对重复项串行化，第二项可先完成并释放一个名额。
    results = await asyncio.wait_for(batch(2), timeout=3)
    assert peak == 2 and running == 0
    if yaml:
        assert started[:2] == ["0", "2"]
    assert [r.custom_id for r in results] == ["0", "1", "2", "3"]
    assert results[2].error.code == "UNEXPECTED_ERROR"
    assert "secret" not in results[2].error.message


async def test_pipeline_keeps_duplicates_and_partial_success() -> None:
    redis = RedisDatabase(RedisSettings("redis://localhost", 1, 1, 1, "test", True))
    counter = HeatmapCounter(redis)
    assert await counter.record_hits("docs", ["id"]) == 0
    client = MagicMock()
    redis._client = client
    pipe = client.pipeline.return_value.__aenter__.return_value
    pipe.incrby = Mock()
    pipe.execute = AsyncMock(side_effect=[[1, ResponseError("bad"), 2], OSError("offline")])
    assert await counter.record_hits("docs", ["id", "", "bad", "id"]) == 2
    client.pipeline.assert_called_once_with(transaction=False)
    pipe.execute.assert_awaited_once_with(raise_on_error=False)
    assert pipe.incrby.call_count == 3
    assert pipe.incrby.call_args_list[0] == pipe.incrby.call_args_list[-1]
    assert await counter.record_hits("docs", ["id"]) == 0


async def test_shared_embedder_initialization_retry_and_close() -> None:
    profile = Mock()
    profile.search_exact.return_value = profile.search_similar.return_value = []
    model = Mock()
    model.embed_sparse.return_value = {}
    factory = Mock(side_effect=[RuntimeError("init"), model])
    shared = SharedEmbedder(factory)
    reader = RagSourceReader("docs", embedder_factory=shared, profile=profile)
    agent = ZvecAgentQueryRetriever("docs", shared, profile)
    options = QueryKnowledgeOptions(scope=QueryScope(wiki_id="w", namespace="n", version="v"))
    with (
        patch("src.retrieve.pipeline.CollectionSession"),
        patch("src.service.agent_query_service.CollectionSession"),
    ):
        with pytest.raises(SourceReaderError) as error:
            await reader.search("q", options, limit=2)
        assert isinstance(error.value.__cause__, RuntimeError)
        await asyncio.gather(*(reader.search("q", options, limit=2) for _ in range(10)))
        agent.query_semantic(_command())
        assert factory.call_count == 2
        assert profile.search_similar.call_count == 11
        model.close.assert_not_called()
        reader.close()
        agent.close()
        model.close.assert_called_once()


@pytest.mark.parametrize("sparse", [False, True])
def test_bailian_retry_and_redaction(tmp_config, sparse: bool) -> None:
    emb = BailianEmbedder("test", 1, max_retries=3)
    encode = emb.embed_sparse if sparse else emb.embed_dense
    row = {"sparse_embedding": [{"index": 1, "value": 0.5}], "embedding": [0.5]}
    ok = SimpleNamespace(status_code=200, output={"embeddings": [row]})
    with patch("src.dao.emb.embedder.time.sleep") as sleep:
        emb._call = Mock(
            side_effect=[httpx.ReadTimeout("secret"), SimpleNamespace(status_code=429), ok]
        )
        assert encode("a") == ({1: 0.5} if sparse else [0.5])
        assert sleep.call_count == 2
        emb._call = Mock(side_effect=httpx.ConnectError("secret"))
        with pytest.raises(EmbedderError, match="重试") as error:
            encode("a")
        assert emb._call.call_count == 3
        assert isinstance(error.value.__cause__, httpx.ConnectError)
        emb._call = Mock(side_effect=ValueError("secret"))
        with pytest.raises(EmbedderError) as error:
            encode("a")
        emb._call.assert_called_once()
        assert "secret" not in str(error.value)
        row.update(embedding=["bad"], sparse_embedding=[{"index": 1, "value": "nan"}])
        emb._call = Mock(return_value=ok)
        with pytest.raises(EmbedderError):
            encode("a")


def test_bailian_sdk_permanent_errors_fail_fast(tmp_config) -> None:
    from dashscope.common.error import RequestFailure  # type: ignore[import-untyped]

    emb = BailianEmbedder("test", 1, max_retries=3)
    for failure in (PermissionError("secret"), RequestFailure(message="secret", http_code=403)):
        emb._call = Mock(side_effect=failure)
        with pytest.raises(EmbedderError) as error:
            emb.embed_dense("hello")
        emb._call.assert_called_once()
        assert error.value.__cause__ is failure
        assert "secret" not in str(error.value)
