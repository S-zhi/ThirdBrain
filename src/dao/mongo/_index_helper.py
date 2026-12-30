"""MongoDB 索引创建、并发校验与漂移检测。"""

from __future__ import annotations

from typing import Any

from pymongo.errors import PyMongoError

from src.dao.mongo._tracing import remap_pymongo_error


def _index_keys_match(a: Any, b: Any) -> bool:
    """Compare whether two index key descriptions are identical.

    Handles different pymongo formats: list of tuples or dict/SON.
    """
    if a is None or b is None:
        return a is b
    a_pairs = [(k, v) for k, v in (a.items() if isinstance(a, dict) else a)]
    b_pairs = [(k, v) for k, v in (b.items() if isinstance(b, dict) else b)]
    return a_pairs == b_pairs


async def index_definitions(collection: Any) -> dict[str, Any]:
    """每个集合只取一次索引快照，新库还没有集合时视为空。"""
    try:
        cursor = await collection.list_indexes()
        return {idx["name"]: idx async for idx in cursor}
    except PyMongoError as error:
        if getattr(error, "code", None) == 26:
            return {}
        raise remap_pymongo_error(error) from error


async def create_index_if_missing(
    collection: Any,
    keys: list[tuple[str, int]],
    *,
    name: str,
    partial_filter: dict[str, Any] | None = None,
    existing: dict[str, Any] | None = None,
) -> None:
    """校验已有定义，只有并发创建的索引完全匹配时才视为成功。"""

    def matches(existing: dict[str, Any]) -> bool:
        if name not in existing:
            return False
        existing_idx = existing[name]
        existing_key = existing_idx.get("key")
        if not _index_keys_match(existing_key, keys):
            raise RuntimeError(
                f"index {collection.name}.{name} key drift: "
                f"existing={existing_key}, expected={keys}; "
                f"manual migration required"
            )

        existing_filter = existing_idx.get("partialFilterExpression")
        if partial_filter != existing_filter:
            raise RuntimeError(
                f"index {collection.name}.{name} partialFilterExpression drift: "
                f"existing={existing_filter}, expected={partial_filter}; "
                f"manual migration required"
            )
        if existing_idx.get("unique") or existing_idx.get("sparse"):
            raise RuntimeError(f"index {collection.name}.{name} unique/sparse drift")
        return True

    if matches(existing if existing is not None else await index_definitions(collection)):
        return
    try:
        options: dict[str, Any] = {"name": name}
        if partial_filter is not None:
            options["partialFilterExpression"] = partial_filter
        await collection.create_index(keys, **options)
    except PyMongoError as exc:
        conflict = getattr(exc, "code", None) in (68, 85, 86) or any(
            marker in str(exc)
            for marker in ("already exists", "IndexOptionsConflict", "IndexKeySpecsConflict")
        )
        if conflict and matches(await index_definitions(collection)):
            return
        raise remap_pymongo_error(exc) from exc
