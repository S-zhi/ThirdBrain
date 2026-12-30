"""API 命中热力图查询接口。

观测旁路：Redis 不可用时**不**报错，返回 ``200`` + 空 data +
``disabled=true``，前端据此显示"功能未启用"占位。
使用统一服务鉴权依赖 ``require_service_auth``，确保未授权请求不会泄露命中数据。
"""

from __future__ import annotations

from typing import Annotated
from urllib.parse import quote

from fastapi import APIRouter, Depends, Query, Request

from src.gateway.auth import require_service_auth
from src.gateway.schemas import (
    HeatmapCollectionsResponse,
    HeatmapDataEntry,
    HeatmapDataResponse,
)
from src.service.heatmap_counter import HeatmapCounter, HeatmapEntry

router = APIRouter(
    prefix="/api/v1/heatmap",
    tags=["Heatmap"],
    dependencies=[Depends(require_service_auth)],
)

#: top_n 上下界。前端默认 100；上限 1000 防止误请求拉爆 Redis。
_DEFAULT_TOP_N = 100
_MAX_TOP_N = 1000


def get_heatmap_counter_or_none(request: Request) -> HeatmapCounter | None:
    """从 ``app.state`` 取 counter；不存在（lifespan 失败）返回 None。"""
    return getattr(request.app.state, "heatmap_counter", None)


def _to_entry(index: int, entry: HeatmapEntry) -> HeatmapDataEntry:
    """把业务 ``HeatmapEntry`` 投影为 router 层的响应模型。"""
    return HeatmapDataEntry(
        api_id=entry.api_id,
        api_name=entry.api_name,
        hits=entry.hits,
        x=index,
        y=entry.hits,
        target_url="/web/?q=" + quote(entry.api_id, safe=""),
    )


@router.get(
    "/collections",
    response_model=HeatmapCollectionsResponse,
    summary="列出有命中数据的 RAG collection",
)
async def list_heatmap_collections(
    counter: Annotated[HeatmapCounter | None, Depends(get_heatmap_counter_or_none)],
) -> HeatmapCollectionsResponse:
    """Redis 不可用或无任何命中时返回 ``disabled=true`` 或空列表。"""
    if counter is None:
        return HeatmapCollectionsResponse(disabled=True, collections=[])
    return HeatmapCollectionsResponse(
        collections=await counter.list_collections(),
        disabled=False,
    )


@router.get(
    "/data",
    response_model=HeatmapDataResponse,
    summary="取某 collection 下的命中 Top-N",
)
async def get_heatmap_data(
    collection: str = Query(..., min_length=1, description="RAG collection 名（必填）"),
    top_n: int = Query(
        _DEFAULT_TOP_N,
        ge=1,
        le=_MAX_TOP_N,
        description="返回条数上限，1-1000",
    ),
    keyword: str | None = Query(
        None,
        description="按 api_id 做大小写不敏感的子串过滤；空字符串视作无过滤",
    ),
    counter: Annotated[HeatmapCounter | None, Depends(get_heatmap_counter_or_none)] = None,
) -> HeatmapDataResponse:
    """``disabled=true`` 表示 Redis 未启用或连接失败，data 必定为空。"""
    if counter is None:
        return HeatmapDataResponse(
            collection=collection,
            total=0,
            data=[],
            keyword=keyword,
            disabled=True,
        )
    entries = await counter.get_top_n(collection, top_n, keyword=keyword)
    data = [_to_entry(i, entry) for i, entry in enumerate(entries)]
    return HeatmapDataResponse(
        collection=collection,
        total=len(data),
        data=data,
        keyword=keyword,
        disabled=False,
    )


__all__ = [
    "HeatmapCollectionsResponse",
    "HeatmapDataEntry",
    "HeatmapDataResponse",
    "get_heatmap_counter_or_none",
    "get_heatmap_data",
    "list_heatmap_collections",
    "router",
]
