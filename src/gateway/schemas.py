"""Gateway 统一 HTTP 契约。路由负责传输，领域类型沿用原定义。"""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated, Any, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    HttpUrl,
    StringConstraints,
    model_validator,
)

from src.knowledge import (
    QueryBudget,
    QueryKnowledgeResult,
    UpdateOptions,
    UpdateResult,
    WikiUpdateInput,
)
from src.knowledge.graph.models import GraphEdge

NonEmptyString = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class GatewayModel(BaseModel):
    """Gateway 模型的公共配置。"""

    model_config = ConfigDict(extra="forbid")


def _check_custom_ids(custom_ids: list[str]) -> None:
    """查询、导入两种批次都按规范化后的标识符去重。"""
    if len(custom_ids) != len(set(custom_ids)):
        raise ValueError("同一批次中的 custom_id 必须唯一")


# Agent 文档查询


class QueryType(StrEnum):
    """Agent API 文档查询方式。"""

    NAME = "name"
    SEMANTIC = "semantic"


class RecordStatus(StrEnum):
    """查询记录的 MongoDB 持久化状态。"""

    RECORDED = "recorded"
    FAILED = "failed"


class QueryFilters(GatewayModel):
    """强制 namespace 与 version 的 API 文档查询过滤条件。"""

    namespace: NonEmptyString
    version: NonEmptyString
    language: NonEmptyString | None = None


class QueryRequestBase(GatewayModel):
    """单次查询与批量查询项共享的请求字段。"""

    query: NonEmptyString
    query_type: QueryType
    top_k: int = Field(default=5, ge=1, le=20)
    filters: QueryFilters


class OnceQueryRequest(QueryRequestBase):
    """执行一次 API 文档查询的请求。"""


class BatchQueryItem(QueryRequestBase):
    """批量 API 文档查询中的单个请求项。"""

    custom_id: NonEmptyString


class BatchQueryRequest(GatewayModel):
    """批量执行 API 文档查询的请求。"""

    items: list[BatchQueryItem] = Field(min_length=1, max_length=100)

    @model_validator(mode="after")
    def validate_unique_custom_ids(self) -> Self:
        """校验同一批次内的 custom_id 不重复。"""
        _check_custom_ids([item.custom_id for item in self.items])
        return self


class ApiDocumentResult(GatewayModel):
    """一次检索命中的强类型 API 文档结果。"""

    api_id: str
    name: str
    api_name: str
    namespace: str
    version: str
    kind: str
    language: str
    version_support: list[str]
    deprecated: bool
    ingested_at: int
    signature: str
    description: str
    parameters_md: str
    returns_json: str
    examples: list[str]
    source_markdown: str
    deprecation_note: str
    score: float | None = None


class GatewayError(GatewayModel):
    """Gateway 接口统一返回的结构化错误。"""

    code: str
    message: str
    request_id: str
    query_record_id: str | None = None
    record_status: RecordStatus | None = None


class OnceQueryResponse(GatewayModel):
    """单次 API 文档查询的成功响应。"""

    request_id: str
    query_record_id: str
    record_status: RecordStatus
    query: str
    query_type: QueryType
    documents: list[ApiDocumentResult]
    total: int = Field(ge=0)


class BatchQueryResult(GatewayModel):
    """批量查询响应中的单项执行结果。"""

    custom_id: str
    query_record_id: str
    record_status: RecordStatus
    query: str
    query_type: QueryType
    documents: list[ApiDocumentResult] = Field(default_factory=list)
    total: int = Field(default=0, ge=0)
    error: GatewayError | None = None


class BatchQueryResponse(GatewayModel):
    """批量 API 文档查询的成功响应。"""

    request_id: str
    batch_id: str
    results: list[BatchQueryResult]


# Wiki 查询


class KnowledgeGatewayModel(GatewayModel):
    """Knowledge Gateway 的严格模型基类。"""


class KnowledgeQueryRequest(KnowledgeGatewayModel):
    """一次带强制 namespace/version 的上层知识查询。

    ``rag_collection_ids`` 保留为旧客户端的可选过滤器。省略它表示查询整个
    独立 LLM Wiki，而不是让 Gateway 去连接底层 RAG。
    """

    query: NonEmptyString
    wiki_id: NonEmptyString
    rag_collection_ids: tuple[NonEmptyString, ...] = ()
    namespace: NonEmptyString
    version: NonEmptyString
    language: NonEmptyString | None = None
    top_k: int = Field(default=10, ge=1, le=50)
    budget: QueryBudget = QueryBudget.MEDIUM
    include_stale: bool = False
    expand_relations: bool = True
    relation_limit: int = Field(default=6, ge=0, le=20)


class KnowledgeGatewayError(KnowledgeGatewayModel):
    """Knowledge Reader 不可用时的脱敏错误响应。"""

    code: str
    message: str


# 统一检索


class RetrievalQueryRequest(KnowledgeQueryRequest):
    """执行 ``LLM Wiki → 原始 RAG → Wiki 更新调度`` 的请求。"""

    update_wiki: bool = True


# Agent Platform 私有只读数据面


class AgentDataRetrievalRequest(KnowledgeQueryRequest):
    """Agent Platform 调用 Core 统一检索的数据契约。

    有意不提供 ``update_wiki``，防止一次 Agent 查询变成 Knowledge 写入。
    """


# Wiki 更新


class KnowledgeUpdateRequest(GatewayModel):
    """一次独立 Wiki 更新请求。

    ``wiki`` 是领域层的完整写入输入，``options`` 描述本次编译和发布行为。
    Gateway 不接受底层 RAG 的 collection 句柄；领域模型中保留的来源标识只
    是文档元数据，不会触发对外部检索器的调用。
    """

    wiki: WikiUpdateInput
    options: UpdateOptions = Field(default_factory=UpdateOptions)


class KnowledgeUpdateGatewayError(GatewayModel):
    """写入服务不可用或执行失败时的脱敏错误响应。"""

    code: str
    message: str
    request_id: str
    operation_id: str | None = None


# RAG 构建


MarkdownContent = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=2_000_000),
]
SourceName = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=255),
]


class ConstructionStatus(StrEnum):
    """构建阶段及其聚合结果的稳定状态。"""

    SUCCEEDED = "succeeded"
    PARTIAL = "partial"
    FAILED = "failed"
    DRY_RUN = "dry_run"


class MarkdownSource(GatewayModel):
    """请求一个已注册来源 Adapter 抓取的单页 URL。"""

    source_id: NonEmptyString
    url: HttpUrl


class MarkdownExtractRequest(GatewayModel):
    """来源页面到 Markdown 的请求。"""

    source: MarkdownSource


class MarkdownConvertRequest(GatewayModel):
    """Markdown 到 Profile YAML 的请求。"""

    profile_id: NonEmptyString = "api-document-zvec/v2.1"
    markdown: MarkdownContent
    source_name: SourceName = "inline.md"
    source_url: HttpUrl | None = None
    hints: dict[NonEmptyString, str | None] = Field(default_factory=dict)


class ZvecIndexRequest(GatewayModel):
    """已生成 YAML 写入指定 Zvec store 的请求。"""

    profile_id: NonEmptyString = "api-document-zvec/v2.1"
    store_alias: NonEmptyString = "schema21"
    yaml_content: MarkdownContent
    source_name: SourceName = "inline.yaml"
    dry_run: bool = False


class PipelineRunOptions(GatewayModel):
    """完整流程的可选执行行为。"""

    dry_run: bool = False
    include_intermediate_artifacts: bool = False


class PipelineRunRequest(GatewayModel):
    """从来源页面一路构建到 Zvec 的请求。"""

    source: MarkdownSource
    profile_id: NonEmptyString = "api-document-zvec/v2.1"
    store_alias: NonEmptyString = "schema21"
    hints: dict[NonEmptyString, str | None] = Field(default_factory=dict)
    options: PipelineRunOptions = Field(default_factory=PipelineRunOptions)


class MarkdownArtifactResponse(GatewayModel):
    """Markdown 提取阶段返回的内联制品。"""

    source_id: str
    source_url: str
    source_name: str
    title: str
    markdown: str
    content_hash: str


class YamlArtifactResponse(GatewayModel):
    """YAML 转换阶段返回的结构化与文本制品。"""

    profile_id: str
    schema_version: str
    source_name: str
    document: dict[str, Any]
    yaml_content: str
    content_hash: str


class IndexErrorResponse(GatewayModel):
    """一条 YAML 文档在入库过程中的失败信息。"""

    document_id: str
    message: str


class ZvecStoreResponse(GatewayModel):
    """响应中公开的库绑定信息。"""

    alias: str
    backend: str = "zvec"
    collection_name: str


class ZvecIndexResponse(GatewayModel):
    """YAML → Zvec 的汇总响应。"""

    request_id: str
    profile_id: str
    vector_store: ZvecStoreResponse
    status: ConstructionStatus
    parsed_count: int = Field(ge=0)
    indexed_count: int = Field(ge=0)
    skipped_count: int = Field(ge=0)
    document_ids: list[str]
    errors: list[IndexErrorResponse]


class MarkdownExtractResponse(GatewayModel):
    """Markdown 提取成功响应。"""

    request_id: str
    status: ConstructionStatus = ConstructionStatus.SUCCEEDED
    artifact: MarkdownArtifactResponse


class MarkdownConvertResponse(GatewayModel):
    """Markdown 转 YAML 成功响应。"""

    request_id: str
    status: ConstructionStatus = ConstructionStatus.SUCCEEDED
    artifact: YamlArtifactResponse


class PipelineStageResponse(GatewayModel):
    """完整流程中一个阶段的执行信息。"""

    name: str
    status: ConstructionStatus
    duration_ms: int = Field(ge=0)


class PipelineRunResponse(GatewayModel):
    """完整构建流程的聚合响应。"""

    request_id: str
    run_id: str
    status: ConstructionStatus
    profile_id: str
    vector_store: ZvecStoreResponse
    stages: list[PipelineStageResponse]
    index: ZvecIndexResponse
    markdown: MarkdownArtifactResponse | None = None
    yaml: YamlArtifactResponse | None = None


class RagConstructionErrorResponse(GatewayModel):
    """RAG 构建接口统一的公开错误格式。"""

    code: str
    message: str
    request_id: str
    failed_stage: str | None = None
    completed_stages: list[str] = Field(default_factory=list)


# YAML 批量导入


CollectionName = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        min_length=1,
        max_length=63,
        pattern=r"^[a-z][a-z0-9_]{0,62}$",
    ),
]


class YamlImportItemStatus(StrEnum):
    """单个 YAML 文件的 HTTP 响应状态。"""

    INSERTED = "inserted"
    DUPLICATE = "duplicate"
    FAILED = "failed"


class YamlImportBatchStatus(StrEnum):
    """整个 YAML 批次的 HTTP 响应状态。"""

    SUCCEEDED = "succeeded"
    PARTIAL = "partial"
    FAILED = "failed"


class YamlImportItem(GatewayModel):
    """定义一个 YAML 文件与目标 Collection 的映射。"""

    custom_id: NonEmptyString
    file_path: NonEmptyString
    collection: CollectionName


class BatchYamlImportRequest(GatewayModel):
    """批量 YAML 导入请求。"""

    items: list[YamlImportItem] = Field(min_length=1, max_length=100)

    @model_validator(mode="after")
    def validate_unique_custom_ids(self) -> Self:
        """校验同一批次内的 custom_id 不重复。"""
        _check_custom_ids([item.custom_id for item in self.items])
        return self


class YamlImportResult(GatewayModel):
    """单个 YAML 文件的导入结果。"""

    custom_id: str
    file_path: str
    collection: str
    status: YamlImportItemStatus
    schema_version: str | None = None
    inserted_id: str | None = None
    error: GatewayError | None = None


class BatchYamlImportResponse(GatewayModel):
    """批量 YAML 导入的汇总响应。"""

    request_id: str
    status: YamlImportBatchStatus
    succeeded_count: int = Field(ge=0)
    duplicate_count: int = Field(ge=0)
    failed_count: int = Field(ge=0)
    results: list[YamlImportResult]


# 关系图


class GraphQueryResponse(BaseModel):
    wiki_id: str
    namespace: str
    version: str
    total_edges: int
    edges: list[GraphEdge]


class LinkConfirmationRequest(BaseModel):
    source_artifact_id: str
    target_artifact_id: str
    relation_type: str
    # 默认 True：人工审核默认通过，不强制 reviewer 显式 ack。LLM 抽取的关系
    # 在 ``RelationGraphBuilder.upsert_artifact_edges`` 阶段已落库，
    # 这里是审计/可观测接口，不再做写库动作。
    confirmed: bool = True
    notes: str = ""


class LinkConfirmationResponse(BaseModel):
    success: bool
    message: str
    source_artifact_id: str
    target_artifact_id: str
    status: str


# 命中热力图


class HeatmapDataEntry(BaseModel):
    """热力图单条数据。"""

    api_id: str = Field(..., description="RAG 文档里的 api_id 字段原值")
    api_name: str = Field(..., description="从 api_id 启发式解析的展示名")
    hits: int = Field(..., description="该 API 在 Redis 中的累计命中次数")
    x: int = Field(..., description="0-indexed 排名；与 y 一一对应，便于 ECharts 绑定 dataIndex")
    y: int = Field(..., description="= hits；ECharts value 轴直接用 y")
    target_url: str = Field(..., description="在同源查询页中预填 API 标识符")


class HeatmapDataResponse(BaseModel):
    """``GET /api/v1/heatmap/data`` 响应。"""

    code: int = 200
    collection: str
    total: int
    data: list[HeatmapDataEntry]
    keyword: str | None = None
    disabled: bool = False


class HeatmapCollectionsResponse(BaseModel):
    """``GET /api/v1/heatmap/collections`` 响应。"""

    code: int = 200
    collections: list[str]
    disabled: bool = False


__all__ = [
    "AgentDataRetrievalRequest",
    "ApiDocumentResult",
    "BatchQueryItem",
    "BatchQueryRequest",
    "BatchQueryResponse",
    "BatchQueryResult",
    "BatchYamlImportRequest",
    "BatchYamlImportResponse",
    "CollectionName",
    "ConstructionStatus",
    "GatewayError",
    "GatewayModel",
    "GraphEdge",
    "GraphQueryResponse",
    "HeatmapCollectionsResponse",
    "HeatmapDataEntry",
    "HeatmapDataResponse",
    "IndexErrorResponse",
    "KnowledgeGatewayError",
    "KnowledgeGatewayModel",
    "KnowledgeQueryRequest",
    "KnowledgeUpdateGatewayError",
    "KnowledgeUpdateRequest",
    "LinkConfirmationRequest",
    "LinkConfirmationResponse",
    "MarkdownArtifactResponse",
    "MarkdownContent",
    "MarkdownConvertRequest",
    "MarkdownConvertResponse",
    "MarkdownExtractRequest",
    "MarkdownExtractResponse",
    "MarkdownSource",
    "NonEmptyString",
    "OnceQueryRequest",
    "OnceQueryResponse",
    "PipelineRunOptions",
    "PipelineRunRequest",
    "PipelineRunResponse",
    "PipelineStageResponse",
    "QueryBudget",
    "QueryFilters",
    "QueryKnowledgeResult",
    "QueryRequestBase",
    "QueryType",
    "RagConstructionErrorResponse",
    "RecordStatus",
    "RetrievalQueryRequest",
    "SourceName",
    "UpdateOptions",
    "UpdateResult",
    "WikiUpdateInput",
    "YamlArtifactResponse",
    "YamlImportBatchStatus",
    "YamlImportItem",
    "YamlImportItemStatus",
    "YamlImportResult",
    "ZvecIndexRequest",
    "ZvecIndexResponse",
    "ZvecStoreResponse",
]
