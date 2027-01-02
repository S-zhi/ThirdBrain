"""只读检查网关配置，默认不连接外部服务。"""

import argparse
import os
import sys
from collections import Counter
from importlib.util import find_spec
from pathlib import Path
from urllib.parse import urlsplit

import yaml
from dotenv import dotenv_values


def _ping(service: str, url: str) -> None:
    """仅在显式请求时导入客户端并发送 ping。"""
    if service == "MongoDB":
        from pymongo import MongoClient

        with MongoClient[dict[str, object]](
            url, serverSelectionTimeoutMS=2000, connectTimeoutMS=2000, timeoutMS=2000
        ) as mongo:
            mongo.admin.command("ping")
    else:
        from redis import Redis
        from redis.backoff import NoBackoff
        from redis.retry import Retry

        with Redis.from_url(
            url, socket_connect_timeout=2, socket_timeout=2, retry=Retry(NoBackoff(), 0)
        ) as redis:
            redis.ping()


def _valid_url(url: str, schemes: tuple[str, ...]) -> bool:
    try:
        parsed = urlsplit(url)
        # 副本集可包含多个主机，离线检查时避免解析 SRV 记录。
        hosts = parsed.netloc.rsplit("@", 1)[-1].split(",")
        return parsed.scheme in schemes and all(
            (part := urlsplit("//" + host)).hostname and part.port != 0 for host in hosts
        )
    except ValueError:
        return False


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", type=Path, default=Path(".env"))
    parser.add_argument("--config", type=Path, default=Path("config.yaml"))
    parser.add_argument("--check-connections", action="store_true", help="对已启用的服务执行 ping")
    args = parser.parse_args(argv)
    counts: Counter[str] = Counter()

    def report(status: str, message: str) -> None:
        counts[status] += 1
        print(f"[{status}] {message}")

    version = sys.version_info[:2]
    report("PASS" if version == (3, 14) else "FAIL", f"Python {version[0]}.{version[1]}，需要 3.14")

    env = dict(os.environ)
    try:
        mode = args.env_file.stat().st_mode
        with args.env_file.open(encoding="utf-8") as stream:
            for name, value in dotenv_values(stream=stream).items():
                if value is not None:
                    env.setdefault(name, value)
        if os.name == "posix" and mode & 0o077:
            report("WARN", f"{args.env_file} 权限过宽，请执行 chmod 600 {args.env_file}")
        else:
            report("PASS", f"已读取 {args.env_file}")
    except FileNotFoundError:
        report("WARN", f"未找到 {args.env_file}，使用进程环境变量")
    except OSError, UnicodeError:
        report("FAIL", f"无法读取 {args.env_file}，请检查权限和 UTF-8 编码")

    def require_key(name: str) -> None:
        if env.get(name, "").strip():
            report("PASS", f"{name} 已配置")
        else:
            report("FAIL", f"请设置 {name}")

    require_key("KNOWLEDGE_API_KEY")
    try:
        config = yaml.safe_load(args.config.read_text(encoding="utf-8"))
        embedder = config["embedder"]["type"]
    except OSError, UnicodeError, yaml.YAMLError, KeyError, TypeError:
        report("FAIL", f"无法读取 {args.config} 中的 embedder.type，请检查文件和 YAML 格式")
    else:
        if embedder == "bailian":
            require_key("DASHSCOPE_API_KEY")
        elif embedder == "local":
            if find_spec("sentence_transformers") is None:
                report("FAIL", "缺少 sentence_transformers，请运行 uv sync --locked --extra local")
            else:
                report("PASS", "已安装 sentence_transformers")
        else:
            report("FAIL", "请将 embedder.type 设为 bailian 或 local")

    def check_service(service: str, url: str, schemes: tuple[str, ...], variable: str) -> None:
        if not _valid_url(url, schemes):
            report("FAIL", f"{variable} 无效，请检查协议、主机和端口")
        elif args.check_connections:
            from pymongo.errors import PyMongoError
            from redis.exceptions import RedisError

            try:
                _ping(service, url)
            except OSError, ValueError, PyMongoError, RedisError:
                # 驱动错误可能包含带凭据的 URI。
                report("FAIL", f"{service} ping 失败，请检查 {variable} 和服务状态")
            else:
                report("PASS", f"{service} ping 成功")
        else:
            report("PASS", f"{service} {variable} 格式检查通过")

    database = env.get("RAG_MONGO_DATABASE", "rag_cold_api")
    init = env.get("RAG_MONGO_INIT_MODE", "auto")
    if not database.strip() or any(c in database for c in '/\\." $\0'):
        report("FAIL", "请设置有效的 RAG_MONGO_DATABASE")
    elif init not in ("auto", "validate", "off"):
        report("FAIL", "RAG_MONGO_INIT_MODE 应为 auto、validate 或 off")
    else:
        report("PASS", f"RAG_MONGO_DATABASE 已配置，RAG_MONGO_INIT_MODE={init}")
    check_service(
        "MongoDB",
        env.get("RAG_MONGO_URI", "mongodb://127.0.0.1:27017"),
        ("mongodb", "mongodb+srv"),
        "RAG_MONGO_URI",
    )
    enabled = env.get("REDIS_ENABLED", "true").strip().lower()
    if enabled in ("false", "no", "off", "0"):
        report("PASS", "Redis 已禁用，跳过连接检查")
    elif enabled in ("true", "yes", "on", "1"):
        check_service(
            "Redis",
            env.get("REDIS_URL", "redis://localhost:6379/0"),
            ("redis", "rediss"),
            "REDIS_URL",
        )
    else:
        report("FAIL", "请将 REDIS_ENABLED 设为 true 或 false")

    print(f"汇总：PASS {counts['PASS']}  WARN {counts['WARN']}  FAIL {counts['FAIL']}")
    return int(counts["FAIL"] > 0)


if __name__ == "__main__":
    raise SystemExit(main())
