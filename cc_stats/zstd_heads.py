"""一个 zstd 进程解开一批文件的开头。

认出会话属于哪个项目只要第一行，可老版本 Python 自己解不了 .zst，一个文件起一个进程，
三千个归档要等十几秒。zstd 数据是一帧里装着一串独立成段的块（RFC 8878），所以从每个文件里
取第一块，各自重新封成一小帧，中间夹上分隔标记，一起喂给同一个进程。
"""

from __future__ import annotations

import secrets
import subprocess
import tempfile
from collections.abc import Sequence

ZSTD_MAGIC = b"\x28\xb5\x2f\xfd"
# 不写内容长度、不带校验、不用字典；窗口 1 MiB，一块解开最多 128 KiB
_PLAIN_HEADER = ZSTD_MAGIC + b"\x00" + bytes([10 << 3])
_RAW, _RLE, _COMPRESSED = 0, 1, 2
_TIMEOUT_SECONDS = 60


def decode_beginnings(command: str, beginnings: Sequence[bytes]) -> list[bytes]:
    """给出每个文件开头几十 KB 的压缩数据，换回各自解开的开头；认不出的是空的。"""
    frames = [first_block(raw) for raw in beginnings]
    plain: list[bytes] = []
    while len(plain) < len(frames):  # 有一段坏了，zstd 会停在那里：跳过它，从下一个接着解
        plain += _decode_until_broken(command, frames[len(plain):])
    return plain


def _decode_until_broken(command: str, frames: Sequence[bytes]) -> list[bytes]:
    """从头解到第一个坏的为止（含），至少交回一个。"""
    marker = secrets.token_hex(16).encode()  # 随机的，文件内容伪造不出来
    with tempfile.TemporaryFile() as source:  # 走管道的话，标准库一次只写 512 字节，慢好几倍
        source.write(_raw_frame(marker).join(frames))
        source.seek(0)
        try:
            done = subprocess.run(
                [command, "-dcq"], stdin=source, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                timeout=_TIMEOUT_SECONDS,
            )
        except (OSError, subprocess.TimeoutExpired):  # 命令跑不起来，再试也一样：由调用的人逐个去读
            return [b""] * len(frames)
    return done.stdout.split(marker)[:len(frames)]


def first_block(raw: bytes) -> bytes:
    """截出一帧的第一块，重新封成一帧。首行通常二三十 KB，一块装得下。"""
    start = _header_size(raw)
    if start is None or start + 3 > len(raw):
        return b""
    header = int.from_bytes(raw[start:start + 3], "little")
    kind, size = header >> 1 & 3, header >> 3
    end = start + 3 + (1 if kind == _RLE else size)
    if kind > _COMPRESSED or end > len(raw):
        return b""
    return _PLAIN_HEADER + _block(kind, size, raw[start + 3:end])


def _header_size(raw: bytes) -> int | None:
    if len(raw) < 6 or not raw.startswith(ZSTD_MAGIC):
        return None
    flags = raw[4]
    single_segment = flags >> 5 & 1
    if flags & 3:  # 要字典才解得开
        return None
    length_field = (1 if single_segment else 0, 2, 4, 8)[flags >> 6]
    return 5 + (0 if single_segment else 1) + length_field


def _block(kind: int, size: int, data: bytes) -> bytes:
    return (size << 3 | kind << 1 | 1).to_bytes(3, "little") + data  # 末位的 1：这是最后一块


def _raw_frame(content: bytes) -> bytes:
    return _PLAIN_HEADER + _block(_RAW, len(content), content)
