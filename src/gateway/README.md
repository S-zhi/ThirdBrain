# Gateway HTTP 契约

所有 Gateway 自定义请求、响应、枚举和字段约束都定义在 [schemas.py](schemas.py)。
新代码直接导入所需类型。旧模块与路由继续导出同一对象，调用方可以逐步改导入路径，
无需改 JSON、路由、模型名或校验逻辑。

```python
from src.gateway.schemas import RetrievalQueryRequest

request = RetrievalQueryRequest(
    query="CreateTensor",
    wiki_id="wiki-1",
    namespace="org.example.tensor.v1",
    version="v1",
    top_k=3,
    update_wiki=False,
)
print(request.model_dump_json())
```

在根目录运行 `uv run uvicorn src.main:app --host 127.0.0.1`。
[Swagger UI](http://127.0.0.1:8000/docs) 和 [OpenAPI JSON](http://127.0.0.1:8000/openapi.json)
给出当前应用完整的字段类型、必填项和限制。运行 `uv run pytest tests/unit/test_gateway_schemas.py`
检查兼容入口和路由绑定。部署配置见[交付说明](../../docs/V1_DELIVERY.md)。

## 公开接口

下表路径均相对于 `/api/v1`。使用 `Authorization: Bearer …` 或 `X-API-Key`，
两者同时提供时优先使用非空的后者。凭证错误或缺失返回 401，服务端未设置
`KNOWLEDGE_API_KEY` 返回 503。鉴权与依赖异常可返回 FastAPI 的 `detail`。
表中最后一列列出 OpenAPI 额外声明的业务错误。请求校验失败仍可能返回 422
及 `detail` 列表，即使该操作将 422 描述为业务错误。

| 方法与路径 | 请求体或查询参数 | 200 响应 | 业务错误 |
|---|---|---|---|
| POST `/agent/query/once` | OnceQueryRequest | OnceQueryResponse | 503 GatewayError |
| POST `/agent/query/batch` | BatchQueryRequest | BatchQueryResponse | 见各项 error |
| POST `/knowledge/query` | KnowledgeQueryRequest | QueryKnowledgeResult | 503 KnowledgeGatewayError |
| POST `/knowledge/update` | KnowledgeUpdateRequest | UpdateResult | 422、503 KnowledgeUpdateGatewayError |
| POST `/retrieval/query` | RetrievalQueryRequest | QueryKnowledgeResult | 503 KnowledgeGatewayError |
| GET `/graph/edges` | wiki_id、namespace、version、min_score | GraphQueryResponse | — |
| POST `/graph/link/confirm` | LinkConfirmationRequest | LinkConfirmationResponse | — |
| GET `/heatmap/collections` | 无 | HeatmapCollectionsResponse | — |
| GET `/heatmap/data` | collection、top_n、keyword | HeatmapDataResponse | — |
| POST `/admin/yaml-imports/batch` | BatchYamlImportRequest | BatchYamlImportResponse | 见各项 error |
| POST `/admin/rag-construction/markdown/extract` | MarkdownExtractRequest | MarkdownExtractResponse | 502 RagConstructionErrorResponse |
| POST `/admin/rag-construction/yaml/convert` | MarkdownConvertRequest | MarkdownConvertResponse | 422 RagConstructionErrorResponse |
| POST `/admin/rag-construction/zvec/index` | ZvecIndexRequest | ZvecIndexResponse | 422、503 RagConstructionErrorResponse |
| POST `/admin/rag-construction/pipeline/run` | PipelineRunRequest | PipelineRunResponse | 422、502、503 RagConstructionErrorResponse |

应用还公开 `GET /health`，由 `src/main.py` 返回初始化状态字典。
私有 `POST /internal/v1/agent-data/retrieval/context` 使用 `AgentDataRetrievalRequest`
和 `QueryKnowledgeResult`，只接受匹配 `AGENT_PLATFORM_API_KEY` 的
`X-Agent-Platform-Key`，不进入公开 OpenAPI。

## 迁移清单与字段索引

以下文件均位于 `src/gateway/`。五个 `*_schemas.py` 只保留兼容导出。
各路由负责鉴权依赖、HTTP 参数和服务转换。`auth.py` 定义两种鉴权，
`__init__.py` 导出路由。数据库、配置和知识领域模型仍由原模块维护。

- **schemas.py → router.py**
  `GatewayModel` 禁止多余字段，`NonEmptyString` 去除首尾空白并拒绝空串。
  `QueryFilters` 固定 namespace、version，可选 language。`QueryRequestBase`
  添加 query、query_type（`QueryType` 为 name 或 semantic）和 top_k。
  `OnceQueryRequest` 使用这些字段。`BatchQueryRequest.items` 的 `BatchQueryItem`
  另含 custom_id。`OnceQueryResponse` 返回 request_id、查询回显、记录信息、total 和
  documents。`ApiDocumentResult` 包含标识、版本、弃用信息、签名、参数、返回值、示例、正文及分数。
  `BatchQueryResponse` 返回 request_id、batch_id 和 results，其中 `BatchQueryResult`
  以 custom_id 关联文档或错误。`RecordStatus` 为 recorded 或 failed。
  `GatewayError` 含 code、message、request_id 和可选的 query_record_id、record_status。
- **knowledge_query_schemas.py → knowledge_query_router.py**
  `KnowledgeGatewayModel` 继承严格配置。`KnowledgeQueryRequest` 要求 query、wiki_id、
  namespace、version。可选 rag_collection_ids、language、top_k（默认 10，1～50）、
  budget（`QueryBudget` 默认 medium）、include_stale（默认 false）、expand_relations
  （默认 true）、relation_limit（默认 6，0～20）。`KnowledgeGatewayError` 只有 code、message。
- **retrieval_query_schemas.py → retrieval_router.py、agent_data_router.py**
  `RetrievalQueryRequest` 在只读 Wiki 查询字段上增加 update_wiki（默认 true），可回退到原始 RAG。
  原在 `agent_data_router.py` 的 `AgentDataRetrievalRequest` 复用只读字段，拒绝 update_wiki。
  两条链路共用 `src.knowledge` 的 `QueryKnowledgeResult`，含范围、found、abstention、
  knowledge_hits、source_hits、recall_capsule、预算与 trace。
- **knowledge_update_schemas.py → knowledge_update_router.py**
  `KnowledgeUpdateRequest` 包含 wiki（`WikiUpdateInput`）和可省略的 options（`UpdateOptions`）。
  `UpdateResult` 返回操作 ID、状态、文档和制品计数、校验及索引结果。以上领域类型来自
  `src.knowledge`。`KnowledgeUpdateGatewayError` 含 code、message、request_id、可选 operation_id。
- **graph_router.py**
  `GraphQueryResponse` 返回查询范围、total_edges、edges（`src.knowledge.graph.models.GraphEdge`）。
  min_score 默认 0.2，范围 0～1。`LinkConfirmationRequest` 接收 source_artifact_id、
  target_artifact_id、relation_type、confirmed（默认 true）、notes（默认空串）。
  `LinkConfirmationResponse` 回显两个 ID、success、message 和 approved/rejected 状态，
  不写库。图与热力图模型沿用 Pydantic 默认的额外字段处理。
- **heatmap_router.py**
  `HeatmapCollectionsResponse` 返回 collections，`HeatmapDataResponse` 返回 collection、total、
  keyword 和 data。两者都有 code 和 disabled。collection 必填，top_n 默认 100（1～1000），
  keyword 可选。`HeatmapDataEntry` 含 api_id、api_name、hits、坐标 x/y 和同源 target_url。
- **yaml_import_schemas.py → yaml_import_router.py**
  `BatchYamlImportRequest.items` 的 `YamlImportItem` 含 custom_id、file_path、collection
  （`CollectionName` 规则见下文）。`BatchYamlImportResponse` 含 request_id、status
  （`YamlImportBatchStatus` 为 succeeded、partial 或 failed）、成功/重复/失败计数和 results。
  `YamlImportResult` 回显输入、status（`YamlImportItemStatus` 为 inserted、duplicate 或 failed）、
  schema_version、inserted_id 和 error。
- **rag_construction_schemas.py → rag_construction_router.py**
  `MarkdownExtractRequest.source` 是带 source_id 和 url 的 `MarkdownSource`。
  `MarkdownConvertRequest` 含 profile_id、markdown、source_name、source_url 和 hints。
  `MarkdownContent` 限制正文或 YAML 为 1～2,000,000 字符，`SourceName` 为 1～255 字符。
  `MarkdownExtractResponse` 和 `MarkdownConvertResponse` 都返回 request_id、status 和 artifact。
  `MarkdownArtifactResponse` 含来源、标题、Markdown 和哈希。`YamlArtifactResponse`
  含 profile、schema 版本、来源名、document、yaml_content 和哈希。
  `ZvecIndexRequest` 含 profile_id、store_alias、yaml_content、source_name 和 dry_run。
  `ZvecIndexResponse` 返回请求、profile、状态、计数、document_ids、vector_store
  （`ZvecStoreResponse` 的 alias、backend、collection_name）和 errors
  （`IndexErrorResponse` 的 document_id、message）。
  `PipelineRunRequest` 组合 source、profile_id、store_alias、hints 和 `PipelineRunOptions`
  （dry_run、include_intermediate_artifacts，默认都为 false）。`PipelineRunResponse`
  包含 request_id、run_id、profile、库、状态、index、可选 markdown/yaml 和 stages
  （`PipelineStageResponse` 的 name、status、duration_ms）。`ConstructionStatus`
  为 succeeded、partial、failed 或 dry_run。`RagConstructionErrorResponse`
  含 code、message、request_id、failed_stage 和 completed_stages。

## Agent 查询

单次与批量均支持以下方式。

- `name`：根据函数名或完整 API ID 精确查询，例如 `DataStoreBarrier`、
  `com.huawei.cann.ascendc.op.910beta3.datastorebarrier`。
- `semantic`：根据自然语言描述查询，例如“把字符串转换成时间”。

### 请求字段

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `query` | `string` | 是 | 查询内容；自动去除首尾空格，处理后不能为空 |
| `query_type` | `name \| semantic` | 是 | 查询方式 |
| `top_k` | `integer` | 否 | 返回数量，默认 `5`，范围 `1`～`20` |
| `filters.namespace` | `string` | 是 | 完整命名空间 |
| `filters.version` | `string` | 是 | 精确版本 |
| `filters.language` | `string \| null` | 否 | 按语言过滤 |

Agent 查询模型禁止未知字段。非空字符串字段会先去除首尾空格再校验。

## 单次查询

### 请求示例

```bash
curl -i -X POST 'http://127.0.0.1:8000/api/v1/agent/query/once' \
  -H "X-API-Key: $KNOWLEDGE_API_KEY" \
  -H 'Content-Type: application/json' \
  -d '{
    "query": "DataStoreBarrier",
    "query_type": "name",
    "top_k": 5,
    "filters": {
      "namespace": "com.huawei.cann.ascendc.op.910beta3",
      "version": "910beta3",
      "language": "cpp"
    }
  }'
```

自然语言查询只需将 `query_type` 改为 `semantic`：

```json
{
  "query": "在核函数中执行数据同步",
  "query_type": "semantic",
  "top_k": 5,
  "filters": {
    "namespace": "com.huawei.cann.ascendc.op.910beta3",
    "version": "910beta3",
    "language": "cpp"
  }
}
```

### 成功响应模型

成功响应为 HTTP `200`：

```json
{
  "request_id": "6cb5e534-e3dc-4390-a318-0ff171478227",
  "query_record_id": "b6221994-f260-477d-a999-8dc5b05598db",
  "record_status": "recorded",
  "query": "DataStoreBarrier",
  "query_type": "name",
  "documents": [
    {
      "api_id": "com.huawei.cann.ascendc.op.910beta3.datastorebarrier",
      "name": "DataStoreBarrier",
      "api_name": "数据同步接口",
      "namespace": "com.huawei.cann.ascendc.op.910beta3",
      "version": "910beta3",
      "kind": "function",
      "language": "cpp",
      "version_support": ["910B"],
      "deprecated": false,
      "ingested_at": 1785160800,
      "signature": "void DataStoreBarrier()",
      "description": "执行数据同步。",
      "parameters_md": "",
      "returns_json": "",
      "examples": [],
      "source_markdown": "完整 API 文档内容",
      "deprecation_note": "",
      "score": null
    }
  ],
  "total": 1
}
```

名称查询的 `score` 为 `null`；语义查询返回 Zvec dense score。

## 批量查询

批量请求的 `items` 至少包含 1 项、最多包含 100 项。每项必须提供非空且在当前批次中
唯一的 `custom_id`，并允许混合使用不同的 `query_type`。

### 请求示例

```bash
curl -i -X POST 'http://127.0.0.1:8000/api/v1/agent/query/batch' \
  -H "X-API-Key: $KNOWLEDGE_API_KEY" \
  -H 'Content-Type: application/json' \
  -d '{
    "items": [
      {
        "custom_id": "query-1",
        "query": "DataStoreBarrier",
        "query_type": "name",
        "top_k": 5,
        "filters": {"namespace": "com.huawei.cann.ascendc.op.910beta3", "version": "910beta3"}
      },
      {
        "custom_id": "query-2",
        "query": "在核函数中执行数据同步",
        "query_type": "semantic",
        "top_k": 5,
        "filters": {"namespace": "com.huawei.cann.ascendc.op.910beta3", "version": "910beta3"}
      }
    ]
  }'
```

### 成功与部分失败响应模型

批量请求整体返回 HTTP `200`。单项失败只写入对应结果的 `error`，
不影响其他项：

```json
{
  "request_id": "848ff5a7-e77b-47e8-aed6-048d3218cb80",
  "batch_id": "eef9a1d9-d9e8-4acd-9a11-b64c521e66e5",
  "results": [
    {
      "custom_id": "query-1",
      "query_record_id": "3b655435-2e11-4622-bbd7-f2e18d661ebb",
      "record_status": "recorded",
      "query": "DataStoreBarrier",
      "query_type": "name",
      "documents": [],
      "total": 0,
      "error": null
    },
    {
      "custom_id": "query-2",
      "query_record_id": "21a148ca-6d5b-4f86-84c7-d9098644228e",
      "record_status": "recorded",
      "query": "在核函数中执行数据同步",
      "query_type": "semantic",
      "documents": [],
      "total": 0,
      "error": {
        "code": "RETRIEVAL_FAILED",
        "message": "查询失败",
        "request_id": "848ff5a7-e77b-47e8-aed6-048d3218cb80",
        "query_record_id": "21a148ca-6d5b-4f86-84c7-d9098644228e",
        "record_status": "recorded"
      }
    }
  ]
}
```

## Python 调用示例

客户端安装了 `httpx` 时，可以这样调用：

```python
import os

import httpx


response = httpx.post(
    "http://127.0.0.1:8000/api/v1/agent/query/once",
    headers={"X-API-Key": os.environ["KNOWLEDGE_API_KEY"]},
    json={
        "query": "DataStoreBarrier",
        "query_type": "name",
        "top_k": 5,
        "filters": {
            "namespace": "com.huawei.cann.ascendc.op.910beta3",
            "version": "910beta3",
        },
    },
    timeout=10.0,
)

print(response.status_code)
print(response.json())
```

检索成功返回 `200`；查询记录写入失败不会阻断结果，响应中的 `record_status` 为 `failed`。

## RAG 构建接口

构建接口与查询接口分离：前者负责受控地把来源页面变成可检索的 Zvec 文档，后者只负责
召回。四个接口调用同一个 `RagConstructionService`，因此单独调用和完整流程始终使用相同的
Markdown Parser、YAML Mapper、Schema Profile 和 Zvec 映射。

`/markdown/extract` 的 `source_id` 必须来自 `configs/document_sync.yaml` 中已启用的来源；URL
仍会经过该 Adapter 的 allowlist、重定向和 robots 策略校验。接口不接受本地文件路径或任意
collection 名。

### 分阶段调用

Markdown 提取：

```json
{
  "source": {
    "source_id": "hiascend-cann-910beta3",
    "url": "https://www.hiascend.com/document/detail/zh/CANNCommunityEdition/910beta3/API/ascendcopapi/example.html"
  }
}
```

Markdown 转 YAML：

```json
{
  "profile_id": "api-document-zvec/v2.1",
  "markdown": "# CreateTensor\n\n创建张量。",
  "source_name": "create_tensor.md",
  "source_url": "https://docs.example.com/create_tensor",
  "hints": {
    "namespace": "com.example.api",
    "version": "v1",
    "language": "cpp"
  }
}
```

YAML 入库：

```json
{
  "profile_id": "api-document-zvec/v2.1",
  "store_alias": "schema21",
  "yaml_content": "schema_version: '2.1'\ndocuments: []\n",
  "source_name": "create_tensor.yaml",
  "dry_run": false
}
```

`dry_run: true` 会执行 YAML Schema、Profile 映射和目标表结构校验，但不会创建 Embedder 或
写入 Zvec。一个批次中出现重复 `chunk_id` 时，会跳过该 ID 的全部记录，避免 upsert 顺序决定
最终内容。

### 完整流程

```json
{
  "source": {
    "source_id": "hiascend-cann-910beta3",
    "url": "https://www.hiascend.com/document/detail/zh/CANNCommunityEdition/910beta3/API/ascendcopapi/example.html"
  },
  "profile_id": "api-document-zvec/v2.1",
  "store_alias": "schema21",
  "hints": {
    "namespace": "com.example.api",
    "version": "v1"
  },
  "options": {
    "dry_run": false,
    "include_intermediate_artifacts": true
  }
}
```

完整流程响应带有 `run_id` 与每个阶段的 `duration_ms`。若某阶段失败，错误响应会给出
`failed_stage` 和 `completed_stages`，但不会泄露 Adapter、模型或向量后端的原始异常。

### 动态选择向量库

请求只传 `store_alias`。默认别名为：

- `default`：`config.yaml` 中的 `zvec.default_collection`。
- `schema21`：`config.yaml` 中的 `zvec.shadow_collection`。

部署时可用独立环境变量扩展或覆盖别名，不需要变更全局 `ZvecConfig`：

```ini
RAG_CONSTRUCTION_ZVEC_STORES={"staging":"api_docs_staging","benchmark":"api_docs_benchmark"}
```

同一个 `profile_id` 每次请求都会按别名重新绑定 collection，所以同一 Schema 可用于生产、灰度
和 Benchmark 等不同物理库。需要替换来源清单时设置：

```ini
RAG_CONSTRUCTION_DOCUMENT_SYNC_CONFIG=configs/document_sync.yaml
```

构建接口会自动注册为 FastAPI 应用的生命周期依赖；它与已有
`/api/v1/admin/yaml-imports/batch` 不同，后者写 MongoDB 原始 YAML，前者写 Zvec 检索数据。

## Gateway 实现说明

一次请求的处理流程如下：

```text
HTTP 请求
  → Pydantic 参数校验与字符串规范化
  → Gateway Schema 转换为 Service dataclass command
  → AgentQueryService.query_once/query_batch
  → Service result 转换为 Gateway response
  → HTTP 200
```

Service 的同步 Zvec/Embedding 调用在线程中执行；检索失败由 Gateway 转换为带
`request_id/query_record_id/record_status` 的 HTTP `503`。其他传输入口仍可复用
`src/service` 中的 command、result 和 Service。

相关实现：

- `src/gateway/schemas.py`：HTTP 请求、响应及校验模型。
- `src/gateway/router.py`：HTTP 路由、Service 分发和响应转换。
- `src/gateway/__init__.py`：Gateway router 导出。
- `src/service/agent_query_service.py`：传输无关的 Service 契约。
- `src/main.py`：FastAPI 应用与路由注册。

## YAML 批量导入 MongoDB

内部管理接口 `POST /api/v1/admin/yaml-imports/batch` 将提取脚本生成的 YAML 文件写入
调用方指定的 MongoDB Collection。

写入约定：

- 一个 YAML 文件对应一条 MongoDB 记录，除稳定 `_id` 外不改变字段层级。
- 兼容扁平 Schema 1.0 和包含 `documents` 的 Schema 2.0、2.1，后两者不拆分记录。
- 批次允许 1～100 项，单项失败不影响其他文件。
- Schema 1.0 使用顶层 `chunk_id`、Schema 2.0、2.1 使用 `source.content_hash` 判断重复；重复导入
  不新增记录，单项状态返回 `duplicate`，`inserted_id` 返回已有记录 ID。
- Collection 名必须匹配 `^[a-z][a-z0-9_]{0,62}$`。

允许读取的目录与单文件大小通过环境变量配置：

```ini
RAG_YAML_IMPORT_ALLOWED_ROOTS=["./yaml","./ingest/output"]
RAG_YAML_IMPORT_MAX_FILE_BYTES=10485760
```

请求示例：

```json
{
  "items": [
    {
      "custom_id": "ai-cpu-001",
      "file_path": "/absolute/path/to/yaml/AI_CPU_API/DataStoreBarrier.yaml",
      "collection": "api_docs_ai_cpu"
    }
  ]
}
```

成功或重复结果包含 `inserted_id` 和识别到的 `schema_version`，汇总中的
`duplicate_count` 表示命中已有记录的数量。文件不存在、路径越界、YAML
错误、Schema 错误或 MongoDB 写入错误放在对应 `results[].error` 中，合法批次仍返回 HTTP
200。该接口可以读取 Server 文件并选择 Collection，必须部署在内部网络并由上游网关或
鉴权中间件保护。
