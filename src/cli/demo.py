"""独立进程中的离线演示，使用临时 Zvec 集合与确定性词项向量。"""

from __future__ import annotations

import argparse
import os
import re
import secrets
from collections import Counter, deque
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from zlib import crc32

import uvicorn
import yaml
from fastapi import Depends, FastAPI
from fastapi.staticfiles import StaticFiles

from config import get_config, reset_config
from src.dao.emb.embedder import Embedder, Mode, SharedEmbedder
from src.dao.mongo import QueryRecord
from src.gateway import gateway_router, retrieval_router
from src.gateway.auth import require_service_auth
from src.gateway.rag_construction_router import index_zvec
from src.gateway.rag_construction_schemas import ZvecIndexResponse
from src.knowledge.query_service import KnowledgeQueryService
from src.knowledge.readers import EmptyKnowledgeReader
from src.retrieve.pipeline import RagSourceReader, RetrievalPipelineService
from src.service.agent_query_service import AgentQueryService, ZvecAgentQueryRetriever
from src.service.rag_construction_service import (
    MarkdownArtifact,
    RagConstructionService,
    VectorStoreRegistry,
)

ROOT = Path(__file__).resolve().parents[2]
EXAMPLE = ROOT / "examples/demo.yaml"
INDEX_URL = "/api/v1/admin/rag-construction/zvec/index"
SCOPE = {"namespace": "org.example.tensor.v1", "version": "v1"}
DIMENSION = 384


class DemoEmbedder(Embedder):
    """只验证索引与召回链路，词项散列不代表语义模型质量。"""

    def embed_sparse(self, text: str, mode: Mode = "document") -> dict[int, float]:
        tokens = re.findall(r"[a-z0-9_]+|[\u4e00-\u9fff]", text.lower()) or [text]
        counts = Counter(crc32(token.encode()) % (1 << 24) for token in tokens)
        return {i: float(n) for i, n in counts.items()}

    def embed_dense(self, text: str, mode: Mode = "document") -> list[float]:
        vector = [0.0] * DIMENSION
        for index, weight in self.embed_sparse(text).items():
            vector[index % DIMENSION] += weight
        return vector

    def close(self) -> None:
        pass


class MemoryRecords:
    """仅保存最近的查询快照。"""

    def __init__(self) -> None:
        self.records: deque[QueryRecord] = deque(maxlen=100)

    async def create(self, record: QueryRecord) -> QueryRecord:
        self.records.append(record)
        return record


class OfflineExtractor:
    async def extract(self, source_id: str, source_url: str) -> MarkdownArtifact:
        raise RuntimeError("演示不支持网络抓取")


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """仅供独立 CLI 进程使用，配置单例的路径必须指向临时目录。"""
    with TemporaryDirectory(prefix="thirdbrain-") as temp:
        config_path = Path(temp) / "config.yaml"
        config_path.write_text(
            yaml.safe_dump(
                {
                    "embedder": {"type": "local", "local": {"dimension": DIMENSION}},
                    "zvec": {"collection_path": temp, "default_collection": "demo"},
                }
            ),
            encoding="utf-8",
        )
        cfg = get_config(config_path)
        if Path(cfg.zvec.collection_path) != Path(temp):
            raise RuntimeError("配置已被加载，拒绝写入非演示目录")
        query_embedder = SharedEmbedder(DemoEmbedder)
        try:
            app.state.rag_construction_service = RagConstructionService(
                OfflineExtractor(),
                VectorStoreRegistry({"schema21": "demo", "default": "demo"}),
                embedder_factory=DemoEmbedder,
            )
            app.state.agent_query_service = AgentQueryService(
                ZvecAgentQueryRetriever("demo", query_embedder),
                MemoryRecords(),
                collection_name="demo",
            )
            app.state.retrieval_pipeline_service = RetrievalPipelineService(
                KnowledgeQueryService(EmptyKnowledgeReader()),
                RagSourceReader("demo", embedder_factory=query_embedder),
            )
            seed = await app.state.rag_construction_service.index_yaml(
                profile_id="api-document-zvec/v2.1",
                store_alias="schema21",
                yaml_content=EXAMPLE.read_text(encoding="utf-8"),
                source_name=EXAMPLE.name,
                dry_run=False,
            )
            if seed.indexed_count != 1:
                raise RuntimeError(f"演示索引创建失败 {seed.errors}")
            yield
        finally:
            query_embedder.close()
            reset_config()


app = FastAPI(title="ThirdBrain Demo", version="1.2.1", lifespan=lifespan)
app.include_router(gateway_router)
app.include_router(retrieval_router)
app.post(INDEX_URL, response_model=ZvecIndexResponse, dependencies=[Depends(require_service_auth)])(
    index_zvec
)
app.mount("/web", StaticFiles(directory=ROOT / "web", html=True), name="web")


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok", "mode": "demo", **SCOPE}


def verify(key: str) -> None:
    """通过真实 ASGI 生命周期验证鉴权、导入、查询、范围过滤与静态页。"""
    from fastapi.testclient import TestClient

    with TestClient(app) as client:
        client.get("/health").raise_for_status()
        client.get("/web/").raise_for_status()
        if client.post(INDEX_URL, json={}).status_code != 401:
            raise RuntimeError("匿名写入未被拒绝")
        client.headers["X-API-Key"] = key
        sample = EXAMPLE.read_text(encoding="utf-8").replace("CreateTensor", "NewTensor")
        indexed = client.post(INDEX_URL, json={"yaml_content": sample})
        indexed.raise_for_status()
        if indexed.json()["indexed_count"] != 1:
            raise RuntimeError(indexed.text)
        query = {"query": "NewTensor", "query_type": "name", "filters": SCOPE}
        once = client.post("/api/v1/agent/query/once", json=query)
        once.raise_for_status()
        if once.json()["documents"][0]["name"] != "NewTensor":
            raise RuntimeError(once.text)
        batch = client.post(
            "/api/v1/agent/query/batch",
            json={
                "items": [
                    {**query, "custom_id": "hit", "query_type": "semantic"},
                    {**query, "custom_id": "miss", "filters": {**SCOPE, "version": "v2"}},
                ]
            },
        )
        batch.raise_for_status()
        hit, miss = batch.json()["results"]
        if hit["total"] < 1 or miss["total"] or hit["error"] or miss["error"]:
            raise RuntimeError(batch.text)
        unified = client.post(
            "/api/v1/retrieval/query",
            json={
                "wiki_id": "wiki-1",
                "query": "CreateTensor",
                "update_wiki": False,
                **SCOPE,
            },
        )
        unified.raise_for_status()
        if not unified.json()["found"]:
            raise RuntimeError(unified.text)
        print("PASS health web auth ingest name batch semantic scope retrieval")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="运行端到端验证后退出")
    parser.add_argument("--host", default="127.0.0.1", help="监听地址")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    key = os.getenv("KNOWLEDGE_API_KEY", "").strip()
    if not key:
        key = secrets.token_urlsafe(24)
        os.environ["KNOWLEDGE_API_KEY"] = key
        if not args.check:
            print(f"本次演示临时密钥 {key}", flush=True)
    if args.check:
        verify(key)
    else:
        print(f"http://{args.host}:{args.port}/web/  输入 CreateTensor", flush=True)
        uvicorn.run(app, host=args.host, port=args.port)


if __name__ == "__main__":
    main()
