"""隔离环境变量驱动的存储设置，确保网关和测试读取同一临时库。"""

from collections.abc import Iterator

import pytest

from src.dao.mongo import reset_mongo_settings


@pytest.fixture(autouse=True)
def isolated_storage_settings() -> Iterator[None]:
    reset_mongo_settings()
    yield
    reset_mongo_settings()
