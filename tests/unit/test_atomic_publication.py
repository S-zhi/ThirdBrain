"""对目录发布、同步恢复、Zvec 写入的各阶段注入故障。"""

import hashlib
import os
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from src.dao.emb import director
from src.dao.emb.indexer import fetch_batch, fetch_doc
from src.doc_sync.errors import ResumeError
from src.doc_sync.models import JournalAction, SyncOperation, SyncStateEntry
from src.doc_sync.storage import SyncStorage
from src.knowledge.zvec_index import ZvecKnowledgeIndexWriter
from src.script.extract_docs import write_v21_debug_artifacts
from src.script.markdown_yaml_v21 import PipelineResult
from tests.unit.test_knowledge_reindex import _artifact


def test_artifact_publication(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    source = Path("example.md")
    result = PipelineResult(
        {"source": {"source_markdown": "s", "preprocess_markdown": "p"}}, {}, [], [], None, None
    )
    write = Path.write_text

    def interrupted(path: Path, *args, **kwargs):
        if path.name.startswith("05"):
            raise KeyboardInterrupt
        return write(path, *args, **kwargs)

    for existing in (False, True):
        with monkeypatch.context() as mp:
            mp.setattr(Path, "write_text", interrupted)
            with pytest.raises(KeyboardInterrupt):
                write_v21_debug_artifacts(tmp_path, source, result, "partial")
        assert len(list(tmp_path.iterdir())) == int(existing)
        if existing:
            assert next(tmp_path.glob("*/08_result.yaml")).read_text() == "first"
        value = "second" if existing else "first"
        target = write_v21_debug_artifacts(tmp_path, source, result, value)
        assert len(list(target.iterdir())) == 8
        assert (target / "08_result.yaml").read_text() == value
        assert list(tmp_path.iterdir()) == [target]


def test_sync_interruption_resume_and_backup_history(tmp_path: Path) -> None:
    storage = SyncStorage(Mock(runtime_root=tmp_path / "runtime", workspace_root=tmp_path))
    staging = storage.staging_directory / "run" / "doc"
    staging.parent.mkdir(parents=True)
    target = tmp_path / "doc"
    target.write_text("v1")
    backup = storage.backup_directory / "run" / "doc"

    def apply(version: str) -> None:
        staging.write_text(version)
        state = SyncStateEntry(
            source_id="s",
            document_id="d",
            canonical_uri="u",
            relative_path="doc",
            file_hash=hashlib.sha256(version.encode()).hexdigest(),
            content_hash="c",
            last_seen_at=datetime.now(UTC),
        )
        storage.apply_action(
            JournalAction(
                source_id="s",
                adapter_type="test",
                document_id="d",
                operation=SyncOperation.UPDATED,
                relative_path="doc",
                staging_path=str(staging),
                target_path=str(target),
                backup_path=str(backup),
                state_entry=state,
            ),
            "run",
        )

    with (
        patch("src.doc_sync.storage.shutil.copy2", side_effect=OSError("full")),
        pytest.raises(OSError),
    ):
        apply("v2")
    assert not backup.exists() and target.read_text() == "v1"
    replace = os.replace

    def fail_publish(src, dst):
        if dst == target:
            raise KeyboardInterrupt
        replace(src, dst)

    with (
        patch("src.doc_sync.storage.os.replace", side_effect=fail_publish),
        pytest.raises(KeyboardInterrupt),
    ):
        apply("v2")
    assert target.read_text() == backup.read_text() == "v1"
    assert not list(tmp_path.rglob("*.tmp"))
    apply("v2")
    apply("v3")
    apply("v3")
    assert target.read_text() == "v3" and backup.read_text() == "v2"
    assert {p.read_text() for p in backup.parent.iterdir()} == {"v1", "v2"}
    with patch("src.doc_sync.storage._sha256_file", return_value="bad"), pytest.raises(ResumeError):
        apply("v4")
    assert target.read_text() == "v3"
    assert not list(tmp_path.rglob("*.tmp"))


@pytest.mark.parametrize("shape", ["mapping", "list", "empty", "none"])
def test_consistency_fetch_shapes(shape: str, isolated_config) -> None:
    one, two = _artifact(1), _artifact(2)
    doc = SimpleNamespace(id=one.artifact_id)
    with patch("src.knowledge.zvec_index.CollectionSession") as session:
        fetch = session.return_value.__enter__.return_value.fetch
        fetch.return_value = {"mapping": {doc.id: doc}, "list": [doc], "empty": [], "none": None}[
            shape
        ]
        report = ZvecKnowledgeIndexWriter()._check_consistency_sync((one, two, one))
        assert report["present_count"] == int(shape in {"mapping", "list"})
        assert report["expected_count"] == 2
        missing = report["missing_artifact_ids"]
        assert isinstance(missing, tuple) and two.artifact_id in missing
        assert fetch.call_args.kwargs["include_vector"] is False


def test_vector_projection_and_session_gc() -> None:
    coll = Mock()
    doc = SimpleNamespace(id="one")
    coll.fetch.return_value = [doc]
    assert fetch_doc(coll, "one") is doc
    coll.fetch.assert_called_with(ids="one", include_vector=True)
    assert fetch_doc(coll, "one", include_vector=False) is doc
    coll.fetch.assert_called_with(ids="one", include_vector=False)
    assert fetch_batch(coll, ["one"]) == {"one": doc}
    coll.fetch.assert_called_with(ids=["one"], include_vector=True)
    with (
        patch.object(director, "open_or_create_collection", return_value=coll),
        patch.object(director.gc, "collect") as collect,
    ):
        for _ in range(200):
            session = director.CollectionSession("demo")
            with session:
                pass
            assert session._coll is None
        assert collect.call_count == 2


def test_batch_embeddings_precede_open_even_with_failures() -> None:
    events = []

    def project(key):
        events.append(key)
        if key == "bad":
            raise ValueError(key)
        return key

    docs = [Mock(doc_id=k, to_zvec=lambda k=k: project(k)) for k in ("a", "bad", "b")]
    coll = Mock()
    coll.upsert.side_effect = [OSError("disk"), Mock(ok=lambda: True)]

    def open_collection(*args, **kwargs):
        events.append("open")
        return coll

    with patch.object(director, "open_or_create_collection", side_effect=open_collection):
        result = director.insert_many("demo", iter(docs))
    assert events == ["a", "bad", "b", "open"]
    assert result == {"ok": 1, "fail": 2, "errors": [("a", "disk"), ("bad", "bad")]}
