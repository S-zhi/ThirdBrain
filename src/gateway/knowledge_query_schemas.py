"""兼容旧导入路径。新增代码请从 src.gateway.schemas 导入。"""

from src.gateway.schemas import (
    KnowledgeGatewayError,
    KnowledgeGatewayModel,
    KnowledgeQueryRequest,
    NonEmptyString,
    QueryBudget,
)

__all__ = [
    "KnowledgeGatewayError",
    "KnowledgeGatewayModel",
    "KnowledgeQueryRequest",
    "NonEmptyString",
    "QueryBudget",
]
