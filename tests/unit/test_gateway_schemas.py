"""锁定迁移前的模块入口、公开 API 和私有只读边界。"""

from importlib import import_module

import pytest
from pydantic import ValidationError

from src.gateway import schemas
from src.main import app

LEGACY_EXPORTS = {
    "agent_data_router": (
        "AgentDataRetrievalRequest",
        "KnowledgeGatewayError",
        "KnowledgeGatewayModel",
        "NonEmptyString",
        "QueryBudget",
        "QueryKnowledgeResult",
    ),
    "graph_router": (
        "GraphEdge",
        "GraphQueryResponse",
        "LinkConfirmationRequest",
        "LinkConfirmationResponse",
    ),
    "heatmap_router": (
        "HeatmapCollectionsResponse",
        "HeatmapDataEntry",
        "HeatmapDataResponse",
    ),
    "knowledge_query_router": (
        "KnowledgeGatewayError",
        "KnowledgeQueryRequest",
        "QueryKnowledgeResult",
    ),
    "knowledge_query_schemas": (
        "KnowledgeGatewayError",
        "KnowledgeGatewayModel",
        "KnowledgeQueryRequest",
        "NonEmptyString",
        "QueryBudget",
    ),
    "knowledge_update_router": (
        "KnowledgeUpdateGatewayError",
        "KnowledgeUpdateRequest",
        "UpdateResult",
    ),
    "knowledge_update_schemas": (
        "GatewayModel",
        "KnowledgeUpdateGatewayError",
        "KnowledgeUpdateRequest",
        "UpdateOptions",
        "UpdateResult",
        "WikiUpdateInput",
    ),
    "rag_construction_router": (
        "ConstructionStatus",
        "IndexErrorResponse",
        "MarkdownArtifactResponse",
        "MarkdownConvertRequest",
        "MarkdownConvertResponse",
        "MarkdownExtractRequest",
        "MarkdownExtractResponse",
        "PipelineRunRequest",
        "PipelineRunResponse",
        "PipelineStageResponse",
        "RagConstructionErrorResponse",
        "YamlArtifactResponse",
        "ZvecIndexRequest",
        "ZvecIndexResponse",
        "ZvecStoreResponse",
    ),
    "rag_construction_schemas": (
        "ConstructionStatus",
        "GatewayModel",
        "IndexErrorResponse",
        "MarkdownArtifactResponse",
        "MarkdownContent",
        "MarkdownConvertRequest",
        "MarkdownConvertResponse",
        "MarkdownExtractRequest",
        "MarkdownExtractResponse",
        "MarkdownSource",
        "NonEmptyString",
        "PipelineRunOptions",
        "PipelineRunRequest",
        "PipelineRunResponse",
        "PipelineStageResponse",
        "RagConstructionErrorResponse",
        "SourceName",
        "YamlArtifactResponse",
        "ZvecIndexRequest",
        "ZvecIndexResponse",
        "ZvecStoreResponse",
    ),
    "retrieval_query_schemas": (
        "KnowledgeGatewayModel",
        "NonEmptyString",
        "QueryBudget",
        "RetrievalQueryRequest",
    ),
    "retrieval_router": (
        "KnowledgeGatewayError",
        "QueryKnowledgeResult",
        "RetrievalQueryRequest",
    ),
    "router": (
        "ApiDocumentResult",
        "BatchQueryItem",
        "BatchQueryRequest",
        "BatchQueryResponse",
        "BatchQueryResult",
        "GatewayError",
        "OnceQueryRequest",
        "OnceQueryResponse",
        "RecordStatus",
    ),
    "schemas": (
        "ApiDocumentResult",
        "BatchQueryItem",
        "BatchQueryRequest",
        "BatchQueryResponse",
        "BatchQueryResult",
        "GatewayError",
        "GatewayModel",
        "NonEmptyString",
        "OnceQueryRequest",
        "OnceQueryResponse",
        "QueryFilters",
        "QueryRequestBase",
        "QueryType",
        "RecordStatus",
    ),
    "yaml_import_router": (
        "BatchYamlImportRequest",
        "BatchYamlImportResponse",
        "GatewayError",
        "YamlImportBatchStatus",
        "YamlImportItemStatus",
        "YamlImportResult",
    ),
    "yaml_import_schemas": (
        "BatchYamlImportRequest",
        "BatchYamlImportResponse",
        "CollectionName",
        "GatewayError",
        "GatewayModel",
        "NonEmptyString",
        "YamlImportBatchStatus",
        "YamlImportItem",
        "YamlImportItemStatus",
        "YamlImportResult",
    ),
}


@pytest.mark.parametrize(("module", "names"), LEGACY_EXPORTS.items())
def test_legacy_schema_identity(module: str, names: tuple[str, ...]) -> None:
    old = import_module(f"src.gateway.{module}")
    for name in names:
        assert name in schemas.__all__
        assert getattr(old, name) is getattr(schemas, name)


def test_query_contracts_are_distinct() -> None:
    scope = {"query": "  Create  ", "wiki_id": "w", "namespace": "Org.Api.v1", "version": "v1"}
    for model in (schemas.KnowledgeQueryRequest, schemas.AgentDataRetrievalRequest):
        request = model.model_validate(scope)
        assert request.query == "Create"
        assert request.top_k == 10
        with pytest.raises(ValidationError):
            model.model_validate({**scope, "update_wiki": True})
    assert schemas.RetrievalQueryRequest.model_validate(scope).update_wiki


def test_app_openapi() -> None:
    spec = app.openapi()
    components = spec["components"]["schemas"]
    assert "AgentDataRetrievalRequest" not in components
    assert not any(path.startswith("/internal/") for path in spec["paths"])
    endpoints = {
        "/api/v1/admin/rag-construction/markdown/extract": (
            "MarkdownExtractRequest",
            "MarkdownExtractResponse",
        ),
        "/api/v1/admin/rag-construction/pipeline/run": (
            "PipelineRunRequest",
            "PipelineRunResponse",
        ),
        "/api/v1/admin/rag-construction/yaml/convert": (
            "MarkdownConvertRequest",
            "MarkdownConvertResponse",
        ),
        "/api/v1/admin/rag-construction/zvec/index": ("ZvecIndexRequest", "ZvecIndexResponse"),
        "/api/v1/admin/yaml-imports/batch": ("BatchYamlImportRequest", "BatchYamlImportResponse"),
        "/api/v1/agent/query/batch": ("BatchQueryRequest", "BatchQueryResponse"),
        "/api/v1/agent/query/once": ("OnceQueryRequest", "OnceQueryResponse"),
        "/api/v1/graph/edges": (None, "GraphQueryResponse"),
        "/api/v1/graph/link/confirm": ("LinkConfirmationRequest", "LinkConfirmationResponse"),
        "/api/v1/heatmap/collections": (None, "HeatmapCollectionsResponse"),
        "/api/v1/heatmap/data": (None, "HeatmapDataResponse"),
        "/api/v1/knowledge/query": ("KnowledgeQueryRequest", "QueryKnowledgeResult"),
        "/api/v1/knowledge/update": ("KnowledgeUpdateRequest", "UpdateResult"),
        "/api/v1/retrieval/query": ("RetrievalQueryRequest", "QueryKnowledgeResult"),
    }
    assert {p for p in spec["paths"] if p.startswith("/api/v1/")} == set(endpoints)
    for path, (request, response) in endpoints.items():
        operation = spec["paths"][path]["post" if request else "get"]
        if request:
            body = operation["requestBody"]["content"]["application/json"]
            assert body["schema"]["$ref"] == f"#/components/schemas/{request}"
            assert request in components
        result = operation["responses"]["200"]["content"]["application/json"]
        assert result["schema"]["$ref"] == f"#/components/schemas/{response}"
        assert response in components
    assert components["RetrievalQueryRequest"]["properties"]["top_k"]["maximum"] == 50
    assert components["OnceQueryRequest"]["properties"]["top_k"]["maximum"] == 20
    assert "update_wiki" not in components["KnowledgeQueryRequest"]["properties"]
    assert components["KnowledgeQueryRequest"]["additionalProperties"] is False
    assert "additionalProperties" not in components["LinkConfirmationRequest"]


def test_demo_document_matches_import_contract() -> None:
    """演示样例同时用于 Zvec 检索和 MongoDB 严格导入。"""
    from src.cli.demo import EXAMPLE
    from src.core.api_document_yaml import read_yaml_document

    doc = read_yaml_document(EXAMPLE, max_file_bytes=1024 * 1024)
    use = doc.payload["documents"][0]["use"]
    assert use["function_details"]["input_parameters"]
    assert use["function_details"]["output_parameters"]
    assert use["examples"]
