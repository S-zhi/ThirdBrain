"""预检不访问真实服务，也不写入进程配置。"""

import os
import sys
from pathlib import Path
from unittest.mock import Mock, call

import pytest

from src.cli import demo, doctor


@pytest.fixture(autouse=True)
def isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    for name in list(os.environ):
        if name.startswith(("RAG_MONGO_", "REDIS_")) or name in (
            "KNOWLEDGE_API_KEY",
            "DASHSCOPE_API_KEY",
        ):
            monkeypatch.delenv(name)
    Path("config.yaml").write_text("embedder: {type: bailian}")
    Path(".env").write_text(
        "export KNOWLEDGE_API_KEY='private#value'\nDASHSCOPE_API_KEY=token # key\n"
    )
    Path(".env").chmod(0o600)


def test_offline_read_only(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    ping = Mock()
    monkeypatch.setattr(doctor, "_ping", ping)
    before = Path(".env").read_bytes()
    assert doctor.main([]) == 0
    ping.assert_not_called()
    assert "KNOWLEDGE_API_KEY" not in os.environ
    assert Path(".env").read_bytes() == before
    output = capsys.readouterr().out
    assert "private" not in output and "token" not in output
    assert "[PASS]" in output and "FAIL 0" in output


@pytest.mark.parametrize("key", ["KNOWLEDGE_API_KEY", "DASHSCOPE_API_KEY"])
def test_blank_env_overrides_file(
    key: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv(key, " ")
    assert doctor.main([]) == 1
    assert f"[FAIL] 请设置 {key}" in capsys.readouterr().out


def test_missing_file(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setenv("KNOWLEDGE_API_KEY", "test")
    monkeypatch.setenv("DASHSCOPE_API_KEY", "test")
    assert doctor.main(["--env-file", "missing"]) == 0
    assert "[WARN]" in capsys.readouterr().out
    assert not Path("missing").exists()


@pytest.mark.skipif(os.name != "posix", reason="仅 POSIX 权限")
def test_permissions(capsys: pytest.CaptureFixture[str]) -> None:
    Path(".env").chmod(0o640)
    assert doctor.main([]) == 0
    assert "chmod 600" in capsys.readouterr().out
    assert Path(".env").stat().st_mode & 0o777 == 0o640


@pytest.mark.parametrize("installed", [True, False])
def test_local(installed: bool, monkeypatch: pytest.MonkeyPatch) -> None:
    Path("custom.yaml").write_text("embedder: {type: local}")
    Path("custom.env").write_text("KNOWLEDGE_API_KEY=local")
    lookup = Mock(return_value=object() if installed else None)
    monkeypatch.setattr(doctor, "find_spec", lookup)
    assert doctor.main(["--config", "custom.yaml", "--env-file", "custom.env"]) == int(
        not installed
    )
    lookup.assert_called_once_with("sentence_transformers")


@pytest.mark.parametrize("content", ["", "[", "embedder: {type: unknown}"])
def test_bad_config(content: str) -> None:
    Path("config.yaml").write_text(content)
    assert doctor.main([]) == 1


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("RAG_MONGO_URI", "http://mongo"),
        ("RAG_MONGO_DATABASE", ""),
        ("RAG_MONGO_INIT_MODE", "invalid"),
        ("REDIS_ENABLED", "maybe"),
        ("REDIS_URL", "redis://redis:bad"),
    ],
)
def test_invalid_service(key: str, value: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(key, value)
    assert doctor.main([]) == 1


def test_connections(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    ping = Mock(side_effect=[None, ConnectionError("secret"), None])
    monkeypatch.setattr(doctor, "_ping", ping)
    monkeypatch.setenv("RAG_MONGO_URI", "mongodb://a:27017,b:27017")
    monkeypatch.setenv("REDIS_URL", "rediss://user:secret@redis:6379/0")
    assert doctor.main(["--check-connections"]) == 1
    assert "secret" not in capsys.readouterr().out
    monkeypatch.setenv("REDIS_ENABLED", "false")
    assert doctor.main(["--check-connections"]) == 0
    mongo = call("MongoDB", "mongodb://a:27017,b:27017")
    assert ping.call_args_list == [mongo, call("Redis", "rediss://user:secret@redis:6379/0"), mongo]


@pytest.mark.parametrize(("args", "host"), [([], "127.0.0.1"), (["--host", "0.0.0.0"], "0.0.0.0")])
def test_demo_host(args: list[str], host: str, monkeypatch: pytest.MonkeyPatch) -> None:
    run = Mock()
    monkeypatch.setattr(demo.uvicorn, "run", run)
    monkeypatch.setattr(sys, "argv", ["demo", *args, "--port", "8080"])
    monkeypatch.setenv("KNOWLEDGE_API_KEY", "test")
    demo.main()
    run.assert_called_once_with(demo.app, host=host, port=8080)


def test_wrong_python(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr(doctor.sys, "version_info", (3, 15, 0))
    assert doctor.main([]) == 1
    assert "[FAIL] Python 3.15" in capsys.readouterr().out


def test_ping_timeouts() -> None:
    from unittest.mock import ANY, patch

    with patch("pymongo.MongoClient") as client, patch("redis.Redis.from_url") as from_url:
        assert doctor.main(["--check-connections"]) == 0
        constructor = client.__getitem__.return_value
        constructor.assert_called_once_with(
            "mongodb://127.0.0.1:27017",
            serverSelectionTimeoutMS=2000,
            connectTimeoutMS=2000,
            timeoutMS=2000,
        )
        constructor.return_value.__enter__.return_value.admin.command.assert_called_once_with(
            "ping"
        )
        from_url.assert_called_once_with(
            "redis://localhost:6379/0", socket_connect_timeout=2, socket_timeout=2, retry=ANY
        )
        from_url.return_value.__enter__.return_value.ping.assert_called_once_with()
