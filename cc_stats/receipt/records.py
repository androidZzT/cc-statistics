"""一次 AI 请求的用量记录，以及跨文件去重。"""

from __future__ import annotations

import hashlib
import struct
from collections.abc import Callable, Iterator
from typing import NamedTuple

# 时间、会话摘要、模型序号、fast、五个 token 数
_LAYOUT = struct.Struct("<d8sIB5Q")
_KEY_SIZE = 16
_MAX_TOKENS = 10**9  # 一次请求不可能有十亿 token，再大就是坏数据
_EARLIEST, _LATEST = 946_684_800, 4_102_444_800  # 2000 年到 2100 年


class Call(NamedTuple):
    """一次请求。fresh 是没走缓存的普通输入，各字段互不重叠。"""

    time: float
    model: str
    session: bytes
    fresh: int
    write_5m: int
    write_1h: int
    read: int
    output: int
    fast: bool

    @property
    def prompt(self) -> int:
        return self.fresh + self.write_5m + self.write_1h + self.read

    @property
    def tokens(self) -> int:
        return self.prompt + self.output


Merge = Callable[[Call, Call], Call]


def digest(*parts: object, size: int = _KEY_SIZE) -> bytes:
    """把标识压成定长摘要：省内存，也不让会话 ID 往后传。"""
    text = "\x1f".join(str(part) for part in parts)
    return hashlib.blake2b(text.encode("utf-8", "replace"), digest_size=size).digest()


def session_digest(session: object) -> bytes:
    return digest(session, size=8)


def token_count(value: object) -> int:
    """外部数据里的 token 数；不是合理数字就当 0。"""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0
    if not 0 < value <= _MAX_TOKENS:  # 顺带挡掉 NaN 和负数
        return 0
    return int(value)


def known_time(seconds: float) -> float | None:
    """外部数据里的时间；离谱的值（毫秒当成秒、公元 1 年）当作没有时间。"""
    return float(seconds) if _EARLIEST <= seconds < _LATEST else None


def keep_earliest(a: Call, b: Call) -> Call:
    """同一条记录被抄了几份：留最早的。时间一样时按内容排，结果不随读取顺序变。"""
    return min(a, b, key=lambda call: (call.time, not call.model, call))


def keep_largest_output(a: Call, b: Call) -> Call:
    """流式输出会把同一条消息写好几遍：用量取最完整的，时间取最早的。"""
    best = max(a, b, key=lambda call: (call.output, call.tokens, call[1:]))
    return best._replace(time=min(a.time, b.time))


class Ledger:
    """按 key 去重的账本。每条压成定长字节，几十万条也只占一百来 MB。"""

    def __init__(self, merge: Merge) -> None:
        self._merge = merge
        self._rows: dict[bytes, bytes] = {}
        self._models: dict[str, int] = {}
        self._names: list[str] = []

    def __len__(self) -> int:
        return len(self._rows)

    def add(self, key: bytes, call: Call) -> None:
        old = self._rows.get(key)
        self._rows[key] = self._pack(call if old is None else self._merge(self._unpack(old), call))

    def calls(self) -> Iterator[Call]:
        return map(self._unpack, self._rows.values())

    def dump(self) -> tuple[list[str], bytes]:
        """工作进程交回主进程用的紧凑格式。"""
        return self._names, b"".join(key + row for key, row in self._rows.items())

    def absorb(self, dumped: tuple[list[str], bytes]) -> None:
        names, blob = dumped
        step = _KEY_SIZE + _LAYOUT.size
        for start in range(0, len(blob), step):
            key = blob[start:start + _KEY_SIZE]
            self.add(key, _unpack(blob, start + _KEY_SIZE, names))

    def _pack(self, call: Call) -> bytes:
        index = self._models.get(call.model)
        if index is None:
            index = self._models[call.model] = len(self._names)
            self._names.append(call.model)
        return _LAYOUT.pack(call.time, call.session, index, call.fast, *call[3:8])

    def _unpack(self, row: bytes) -> Call:
        return _unpack(row, 0, self._names)


def _unpack(data: bytes, offset: int, names: list[str]) -> Call:
    when, session, index, fast, *tokens = _LAYOUT.unpack_from(data, offset)
    return Call(when, names[index], session, *tokens, bool(fast))
