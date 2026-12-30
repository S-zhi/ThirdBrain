"""对真实临时索引执行跨命名空间与版本的精确查询回归。"""

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import config
from src.cli.demo import EXAMPLE, INDEX_URL, app
from src.dao.emb import CollectionSession, search_by_name


def test_zvec_scope_cases(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("KNOWLEDGE_API_KEY", "benchmark")
    monkeypatch.setattr(config, "_config", None)
    path = Path(__file__).parent / "cases" / "zvec_scope_v1.json"
    sample = EXAMPLE.read_text(encoding="utf-8").replace("org.example.tensor", "org.other.tensor")
    with TestClient(app, headers={"X-API-Key": "benchmark"}) as client:
        response = client.post(INDEX_URL, json={"yaml_content": sample})
        assert response.json()["indexed_count"] == 1
        with CollectionSession("demo", read_only=True) as collection:
            for case in json.loads(path.read_text(encoding="utf-8"))["cases"]:
                hits = search_by_name(
                    collection, case["query"], namespace=case["namespace"], version=case["version"]
                )
                assert [hit.fields["api_id"] for hit in hits] == case["expected_ids"], case
