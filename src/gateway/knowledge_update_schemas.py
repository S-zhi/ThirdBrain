"""兼容旧导入路径。新增代码请从 src.gateway.schemas 导入。"""

from src.gateway.schemas import (
    GatewayModel,
    KnowledgeUpdateGatewayError,
    KnowledgeUpdateRequest,
    UpdateOptions,
    UpdateResult,
    WikiUpdateInput,
)

__all__ = [
    "GatewayModel",
    "KnowledgeUpdateGatewayError",
    "KnowledgeUpdateRequest",
    "UpdateOptions",
    "UpdateResult",
    "WikiUpdateInput",
]
