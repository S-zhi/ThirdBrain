"""验证同一批次的幂等跳过、内容冲突和 CLI 退出码。"""

import json
import sys
from pathlib import Path
from unittest.mock import Mock

import pytest

from src.script import ingest


@pytest.mark.parametrize(
    ("second_name", "malformed", "dry_run", "status", "exit_code"),
    [
        ("Create", False, False, "skipped", 0),
        ("Create", False, True, "dry_run", 0),
        ("Changed", False, False, "failed", 1),
        ("Create", True, False, "failed", 1),
    ],
)
def test_duplicate_batch_cli(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    second_name: str,
    malformed: bool,
    dry_run: bool,
    status: str,
    exit_code: int,
) -> None:
    source = tmp_path / "Sub"
    source.mkdir()
    for index, name in enumerate(("Create", second_name)):
        (source / f"{index}.yaml").write_text(
            f"chunk_id: same\nnamespace: Org.Api.v1\nname: {name}\ningested_at: {index}\n"
        )
    if malformed:
        (source / "invalid.yaml").write_text("invalid: [")
    insert = Mock()
    monkeypatch.setattr(ingest, "insert_vector_documents", insert)
    args = ["ingest", str(source), "--record-dir", str(tmp_path)]
    monkeypatch.setattr(sys, "argv", args + (["--dry-run"] if dry_run else []))
    assert ingest.main() == exit_code
    insert.assert_not_called()
    result = json.loads(capsys.readouterr().out)
    record = json.loads(Path(result["record_path"]).read_text())
    assert record == result["record"]
    assert record["status"] == status
    assert record["indexed_count"] == 0
    assert record["parsed_count"] == record["skipped_count"] == 2
    assert record["failed_count"] == len(record["errors"]) == exit_code


@pytest.mark.parametrize(
    ("parsed", "skipped", "indexed", "dry_run", "expected"),
    [
        (0, 0, 0, True, "failed"),
        (3, 2, 0, False, "failed"),
        (3, 2, 1, False, "succeeded"),
    ],
)
def test_skip_requires_a_complete_nonempty_batch(
    parsed: int, skipped: int, indexed: int, dry_run: bool, expected: str
) -> None:
    record = ingest.IngestRunRecord(
        source="fixture",
        sub_directory="Sub",
        collection="test",
        dry_run=dry_run,
        parsed_count=parsed,
        skipped_count=skipped,
        indexed_count=indexed,
    )
    ingest._finalize_status(record)
    assert record.status == expected
