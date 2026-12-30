"""兼容旧导入路径。新增代码请从 src.gateway.schemas 导入。"""

from src.gateway.schemas import (
    BatchYamlImportRequest,
    BatchYamlImportResponse,
    CollectionName,
    GatewayError,
    GatewayModel,
    NonEmptyString,
    YamlImportBatchStatus,
    YamlImportItem,
    YamlImportItemStatus,
    YamlImportResult,
)

__all__ = [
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
]
