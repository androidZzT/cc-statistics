"""流式读记录文件，包括 .zst 压缩过的。内存只跟最长的一行有关。"""

from __future__ import annotations

import io
import os
import shutil
import subprocess
from collections.abc import Iterator
from contextlib import contextmanager
from functools import partial
from pathlib import Path
from typing import BinaryIO

_BUFFER = 1 << 20
_MAX_LINE = 64 << 20  # 再长的行不可能是 token 记录


class DamagedFile(Exception):
    """文件读到一半读不下去了。"""


class ZstdNotStarted(OSError):
    """解压命令起不来，文件本身没问题，只是一点没读。"""


def _stdlib_zstd():
    try:
        from compression import zstd  # Python 3.14+
    except ImportError:
        return None
    return zstd


def zstd_reader() -> str | None:
    """能用哪种办法读 .zst："stdlib"、命令行程序的路径，或 None。"""
    if _stdlib_zstd():
        return "stdlib"
    command = shutil.which("zstd")
    # Windows 会先找当前目录，那里的 zstd.exe 不可信；只认绝对路径
    return command if command and os.path.isabs(command) else None


@contextmanager
def open_records(path: Path) -> Iterator[BinaryIO]:
    if path.suffix != ".zst":
        with open(path, "rb", buffering=_BUFFER) as stream:
            yield stream
        return
    reader = zstd_reader()
    if reader is None:
        raise DamagedFile("没有可用的 zstd")
    if reader == "stdlib":
        zstd = _stdlib_zstd()
        try:
            with zstd.open(path, "rb") as raw, io.BufferedReader(raw, _BUFFER) as stream:
                yield stream
        except zstd.ZstdError as exc:
            raise DamagedFile(str(exc)) from exc
        return
    yield from _open_with_command(reader, path)


def _open_with_command(executable: str, path: Path) -> Iterator[BinaryIO]:
    """起一个 zstd 子进程解压。只在工作进程里调用，参数不经过 shell。"""
    try:
        process = subprocess.Popen(
            [executable, "-dcq", "--", str(path)],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            bufsize=_BUFFER,
        )
    except OSError as exc:
        raise ZstdNotStarted("zstd 命令起不来") from exc
    try:
        yield process.stdout
        process.stdout.close()
        if process.wait() != 0:
            raise DamagedFile(f"zstd 退出码 {process.returncode}")
    finally:
        if process.poll() is None:
            process.kill()  # 只会是上面自己起的这个子进程
        process.stdout.close()
        process.wait()


def iter_lines(stream: BinaryIO) -> Iterator[bytes]:
    """逐行读；超长行整行丢掉，不攒进内存。"""
    for line in iter(partial(stream.readline, _MAX_LINE), b""):
        if len(line) < _MAX_LINE or line.endswith(b"\n"):
            yield line
            continue
        while line and not line.endswith(b"\n"):
            line = stream.readline(_MAX_LINE)
