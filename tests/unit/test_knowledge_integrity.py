"""知识标识、证据与 Mongo 持久化契约。"""

from unittest.mock import AsyncMock, MagicMock

import pytest
from bson import ObjectId
from pydantic import ValidationError
from pymongo.errors import OperationFailure

from src.dao.mongo._index_helper import create_index_if_missing
from src.dao.mongo.exceptions import DAOError
from src.dao.mongo.lig_update_record_dao import LIGUpdateRecordDAO, _record_to_bson
from src.knowledge.graph.storage import MongoRelationGraphStore
from src.knowledge.merge import _merge_claims
from src.knowledge.models import (
    ArtifactDraft,
    ArtifactType,
    Confidence,
    KnowledgeDocumentInput,
    sha256_text,
    stable_artifact_id,
    stable_source_id,
)
from tests.unit.test_mongo_dao import _make_record
from tests.unit.test_mongo_repository import _mock_artifact_revision, _mock_document


def test_stable_id_separator_and_compatibility() -> None:
    assert stable_source_id("W", "", "N", "v1", "D") == "src_" + sha256_text(
        "W\x1f\x1fN\x1fv1\x1fD"
    )
    with pytest.raises(ValueError, match="001F"):
        stable_source_id("W", "R", "N", "X\x1fY", "Z")
    with pytest.raises(ValueError, match="001F"):
        stable_artifact_id("W", "N", "X", ArtifactType.CONCEPT, "a\x1fb")
    with pytest.raises(ValidationError, match="001F"):
        KnowledgeDocumentInput.model_validate(
            {**_mock_document().model_dump(), "document_id": "\x1fdoc"}
        )
    with pytest.raises(ValidationError, match="001F"):
        ArtifactDraft.model_validate(
            {**_mock_artifact_revision().draft.model_dump(), "namespace": "N\x1f"}
        )


def test_claim_evidence_union_and_confidence_are_idempotent() -> None:
    high = _mock_artifact_revision().draft.claims[0]
    first = high.evidence[0]
    second = first.model_copy(update={"document_id": "second"})
    low = high.model_copy(update={"confidence": Confidence.LOW, "evidence": (second,)})
    other = high.model_copy(update={"text": "different"})
    merged = _merge_claims((low, other), (high, low))
    assert len(merged) == 2 and merged[1] == other
    assert merged[0].confidence == Confidence.HIGH and merged[0].evidence == (second, first)
    assert _merge_claims(merged, (low, high)) == merged


async def test_create_uses_inserted_id_without_readback() -> None:
    mongo = MagicMock()
    collection = mongo.record_collection.return_value
    oid = ObjectId()
    collection.insert_one = AsyncMock()
    collection.insert_one.return_value.inserted_id = oid
    record = _make_record()
    created = await LIGUpdateRecordDAO(mongo).create(record)
    assert created.mongo_id == oid and record.mongo_id is None
    collection.find_one.assert_not_called()
    for payload in (created.model_dump(), _record_to_bson(created)):
        assert "_id" not in payload and "mongo_id" not in payload


def _cursor(*indexes):
    result = MagicMock()
    result.__aiter__.return_value = indexes
    return result


async def test_missing_collection_and_non_namespace_error() -> None:
    coll = MagicMock()
    coll.list_indexes = AsyncMock(
        side_effect=[OperationFailure("missing", 26), OperationFailure("denied", 13)]
    )
    coll.create_index = AsyncMock()
    await create_index_if_missing(coll, [("k", 1)], name="ix")
    with pytest.raises(DAOError):
        await create_index_if_missing(coll, [("k", 1)], name="ix")
    coll.create_index.assert_awaited_once_with([("k", 1)], name="ix")


@pytest.mark.parametrize(
    "drift", [{}, {"key": {"k": -1}}, {"partialFilterExpression": {"x": True}}, {"unique": True}]
)
@pytest.mark.parametrize("race", [False, True])
async def test_index_match_or_drift_including_creation_race(drift, race) -> None:
    coll = MagicMock()
    existing = _cursor({"name": "ix", "key": {"k": 1}, **drift})
    coll.list_indexes = AsyncMock(side_effect=[_cursor(), existing] if race else [existing])
    coll.create_index = AsyncMock(side_effect=OperationFailure("conflict", 85))
    if drift:
        with pytest.raises(RuntimeError, match="drift"):
            await create_index_if_missing(coll, [("k", 1)], name="ix")
    else:
        await create_index_if_missing(coll, [("k", 1)], name="ix")
    assert coll.create_index.await_count == int(race)


async def test_edge_count_excludes_broken() -> None:
    mongo = MagicMock()
    count = AsyncMock(return_value=2)
    mongo.collection.return_value.count_documents = count
    assert await MongoRelationGraphStore(mongo).count_edges("w", "n", "v") == 2
    count.assert_awaited_once_with(
        {"wiki_id": "w", "namespace": "n", "version": "v", "is_broken": False}
    )
