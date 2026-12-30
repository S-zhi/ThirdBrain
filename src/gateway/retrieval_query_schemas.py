"""兼容旧导入路径。新增代码请从 src.gateway.schemas 导入。"""

from src.gateway.schemas import (
    KnowledgeGatewayModel,
    NonEmptyString,
    QueryBudget,
    RetrievalQueryRequest,
)

__all__ = [
    "KnowledgeGatewayModel",
    "NonEmptyString",
    "QueryBudget",
    "RetrievalQueryRequest",
]
