"""RAG With Cold API Documents 的 FastAPI 应用入口。"""

import inspect
import logging
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, cast

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from config import get_config
from src.dao.mongo import MongoBootstrap, MongoDatabase, QueryRecordDAO, YamlDocumentDAO
from src.dao.redis import RedisDatabase
from src.gateway import (
    agent_data_router,
    gateway_router,
    graph_router,
    heatmap_router,
    knowledge_query_router,
    knowledge_update_router,
    rag_construction_router,
    retrieval_router,
    yaml_import_router,
)
from src.knowledge import (
    KnowledgeUpdateService,
    OpenAIKnowledgeExtractor,
    ZvecKnowledgeIndexWriter,
)
from src.knowledge.graph.storage import MongoRelationGraphStore
from src.knowledge.mongo_repository import MongoKnowledgeRepository
from src.knowledge.openai_extractor import OpenAICompatibleClient
from src.knowledge.query_service import build_knowledge_query_service
from src.retrieve import (
    KnowledgeUpdateServiceScheduler,
    RagSourceReader,
    RetrievalPipelineService,
)
from src.service import (
    YamlImportService,
    build_agent_query_service,
    build_rag_construction_service,
)
from src.service.heatmap_counter import HeatmapCounter

logger = logging.getLogger(__name__)

_KNOWLEDGE_LLM_KEY_ENV = ("KNOWLEDGE_LLM_API_KEY", "OPENAI_API_KEY")
_KNOWLEDGE_LLM_BASE_URL_ENV = ("KNOWLEDGE_LLM_BASE_URL", "OPENAI_BASE_URL")
_KNOWLEDGE_LLM_MODEL_ENV = ("KNOWLEDGE_LLM_MODEL", "OPENAI_MODEL")
_DEFAULT_KNOWLEDGE_LLM_MODEL = "gpt-4o-mini"


def _first_non_empty_env(names: tuple[str, ...]) -> str | None:
    """在运行时读取第一个非空环境变量，不在模块导入阶段读取密钥。"""

    for name in names:
        value = os.environ.get(name, "").strip()
        if value:
            return value
    return None


def _build_knowledge_update_service(
    repository: MongoKnowledgeRepository,
    index_writer: ZvecKnowledgeIndexWriter,
) -> tuple[KnowledgeUpdateService | None, Any | None, str | None]:
    """按运行时 provider 配置构造 Knowledge 写入 Service。

    返回 ``(service, client, disabled_reason)``。没有 provider key 时不创建
    OpenAI client，应用仍可提供只读查询；写入路由会返回显式 503。
    """

    api_key = _first_non_empty_env(_KNOWLEDGE_LLM_KEY_ENV)
    if api_key is None:
        return None, None, "LLM provider API key is not configured"
    model = _first_non_empty_env(_KNOWLEDGE_LLM_MODEL_ENV) or _DEFAULT_KNOWLEDGE_LLM_MODEL
    base_url = _first_non_empty_env(_KNOWLEDGE_LLM_BASE_URL_ENV)
    try:
        # 延迟 import 和 client 构造，避免在 import 或无 provider 配置时读取密钥。
        from openai import AsyncOpenAI

        client = AsyncOpenAI(api_key=api_key, base_url=base_url)
        extractor = OpenAIKnowledgeExtractor(cast(OpenAICompatibleClient, client), model=model)
        return (
            KnowledgeUpdateService(repository, extractor, index_writer=index_writer),
            client,
            None,
        )
    except Exception as error:  # noqa: BLE001 - 启动可降级为显式 disabled。
        logger.warning(
            "knowledge_update.disabled provider_init_error=%s",
            type(error).__name__,
        )
        return None, None, "LLM provider initialization failed"


def _clear_services(app: FastAPI) -> None:
    for name in (
        "mongo",
        "agent_query_service",
        "rag_construction_service",
        "yaml_import_service",
        "knowledge_repository",
        "knowledge_index_writer",
        "knowledge_graph_store",
        "knowledge_query_service",
        "knowledge_update_service",
        "retrieval_pipeline_service",
    ):
        setattr(app.state, name, None)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """连接 MongoDB、装配查询与导入 Service，并在关闭时释放连接。

    依赖降级矩阵：
    - Mongo 失败 → 降级模式，其他 service 也不装配。
    - Redis 失败 → 仅热力图接口降级，Mongo 服务照常工作（独立 try 块）。
    """
    mongo = MongoDatabase()
    redis_db = RedisDatabase()
    redis_connected = False

    # ---- Redis 独立初始化（Mongo 失败不影响热力图降级矩阵）----
    try:
        redis_connected = await redis_db.connect()
    except Exception as error:  # noqa: BLE001 - 启动期允许降级。
        logger.warning("redis.connect_failed_in_lifespan error_type=%s", type(error).__name__)
    heatmap_counter: HeatmapCounter | None = HeatmapCounter(redis_db) if redis_connected else None
    app.state.redis_db = redis_db
    app.state.heatmap_counter = heatmap_counter

    # ---- Mongo 初始化（失败时进入 降级模式）----
    try:
        await mongo.connect()
        await MongoBootstrap(mongo).ensure_schema()
        app.state.mongo = mongo
        app.state.yaml_import_service = YamlImportService(YamlDocumentDAO(mongo))
        collection_name = get_config().zvec.default_collection
        app.state.agent_query_service = build_agent_query_service(
            QueryRecordDAO(mongo),
            collection_name=collection_name,
            heatmap_counter=heatmap_counter,
        )
        knowledge_repository = MongoKnowledgeRepository(mongo)
        await knowledge_repository.ensure_indexes()
        knowledge_index_writer = ZvecKnowledgeIndexWriter()
        app.state.knowledge_repository = knowledge_repository
        app.state.knowledge_index_writer = knowledge_index_writer
        # 构造图存储并保证索引存在；用于图召回
        graph_store = MongoRelationGraphStore(mongo)
        await graph_store.ensure_indexes()
        app.state.knowledge_graph_store = graph_store
        app.state.knowledge_query_service = build_knowledge_query_service(
            knowledge_repository,
            graph_store=graph_store,
        )
        (
            app.state.knowledge_update_service,
            app.state.knowledge_llm_client,
            disabled_reason,
        ) = _build_knowledge_update_service(knowledge_repository, knowledge_index_writer)
        app.state.knowledge_update_disabled_reason = disabled_reason
        if disabled_reason:
            logger.warning("knowledge_update.disabled reason=%s", disabled_reason)
        update_scheduler = (
            KnowledgeUpdateServiceScheduler(app.state.knowledge_update_service)
            if app.state.knowledge_update_service is not None
            else None
        )
        app.state.retrieval_pipeline_service = RetrievalPipelineService(
            app.state.knowledge_query_service,
            RagSourceReader(collection_name),
            update_scheduler,
        )
        app.state.rag_construction_service = build_rag_construction_service()
        app.state.ready = True
    except Exception as error:  # noqa: BLE001 - 启动期允许无 mongo 模式。
        app.state.ready = False
        _clear_services(app)
        logger.warning("gateway.startup_failed error_type=%s (degraded)", type(error).__name__)

    # ---- Warmup LocalEmbedder if configured ----
    cfg = get_config()
    app.state.embedding_configured = bool(_first_non_empty_env(("DASHSCOPE_API_KEY",)))
    if cfg.embedder.type == "local":
        app.state.embedding_configured = False
        try:
            import asyncio

            from src.dao.emb.embedder import build_embedder

            embedder = build_embedder()
            try:
                await asyncio.to_thread(lambda: embedder.embed_dense("warmup", mode="query"))
                app.state.embedding_configured = True
                logger.info("LocalEmbedder warmup succeeded.")
            except Exception as warmup_err:  # noqa: BLE001 - 预热失败不影响服务启动
                logger.warning("LocalEmbedder warmup failed: %s", warmup_err)
            finally:
                embedder.close()
        except Exception as embedder_init_err:  # noqa: BLE001 - 可选模型未安装时降级
            logger.warning("LocalEmbedder build failed during warmup: %s", embedder_init_err)

    try:
        yield
    finally:
        llm_client = getattr(app.state, "knowledge_llm_client", None)
        if llm_client is not None:
            try:
                close_result = llm_client.close()
                if inspect.isawaitable(close_result):
                    await close_result
            except Exception as error:  # noqa: BLE001 - 关闭期允许降级。
                logger.warning("knowledge_update.llm_close_error type=%s", type(error).__name__)
        app.state.ready = False
        if app.state.agent_query_service is not None:
            await app.state.agent_query_service.drain_heatmap_tasks()
        await redis_db.close()
        await mongo.close()
        _clear_services(app)
        app.state.heatmap_counter = None
        app.state.knowledge_llm_client = None


app = FastAPI(
    title="RAG With Cold API Documents",
    description="面向代码 Agent 的 API 文档查询服务。",
    version="1.0.0",
    lifespan=lifespan,
)
app.include_router(agent_data_router)
app.include_router(gateway_router)
app.include_router(graph_router)
app.include_router(heatmap_router)
app.include_router(knowledge_query_router)
app.include_router(knowledge_update_router)
app.include_router(retrieval_router)
app.include_router(yaml_import_router)
app.include_router(rag_construction_router)


@app.get("/health")
async def health() -> dict[str, object]:
    """只公开初始化能力，避免返回连接信息和密钥。"""
    ready = getattr(app.state, "ready", False)
    configured = bool(_first_non_empty_env(("KNOWLEDGE_API_KEY",)))
    embedding = getattr(app.state, "embedding_configured", False)
    return {
        "status": "ok" if ready and configured and embedding else "degraded",
        "mode": "production",
        "mongo": ready,
        "redis": getattr(app.state, "heatmap_counter", None) is not None,
        "auth_configured": configured,
        "embedding_configured": embedding,
    }


web_dir = Path(__file__).resolve().parents[1] / "web"
if web_dir.exists():
    app.mount("/web", StaticFiles(directory=web_dir, html=True), name="web")
