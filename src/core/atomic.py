"""在同一文件系统发布完整目录，替换已有非空目录时也不暴露空窗。"""

import ctypes
import os
from pathlib import Path


def publish_directory(staged: Path, target: Path) -> None:
    """首次发布直接改名。覆盖时原子交换，调用方负责清理交换后的旧目录。"""
    if not target.exists():
        staged.replace(target)
        return
    if target.is_symlink() or not target.is_dir():
        raise NotADirectoryError(target)
    # Linux renameat2(RENAME_EXCHANGE)。不支持时保留原目录，禁止先删再改名。
    libc = ctypes.CDLL(None, use_errno=True)
    if not hasattr(libc, "renameat2"):
        raise OSError("覆盖非空目录需要 renameat2 支持")
    at_fdcwd, rename_exchange = -100, 2
    if libc.renameat2(
        at_fdcwd, os.fsencode(staged), at_fdcwd, os.fsencode(target), rename_exchange
    ):
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error), target)
