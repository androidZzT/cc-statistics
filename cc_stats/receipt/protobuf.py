"""够用就好的 protobuf 读取：没有 .proto，只按字段号取值。"""

from __future__ import annotations

from collections.abc import Iterator

_VARINT, _FIXED64, _BYTES, _FIXED32 = 0, 1, 2, 5
_FIXED_SIZE = {_FIXED64: 8, _FIXED32: 4}


class Malformed(ValueError):
    pass


def _varint(data: bytes, start: int) -> tuple[int, int]:
    value = shift = 0
    for position in range(start, min(start + 10, len(data))):
        byte = data[position]
        value |= (byte & 0x7F) << shift
        if byte < 0x80:
            return value, position + 1
        shift += 7
    raise Malformed("varint 不完整")


def fields(data: bytes) -> Iterator[tuple[int, int | bytes]]:
    position = 0
    while position < len(data):
        tag, position = _varint(data, position)
        number, kind = tag >> 3, tag & 7
        if kind == _VARINT:
            value, position = _varint(data, position)
            yield number, value
            continue
        if kind == _BYTES:
            size, position = _varint(data, position)
        elif kind in _FIXED_SIZE:
            size = _FIXED_SIZE[kind]
        else:
            raise Malformed(f"不认识的类型 {kind}")
        if position + size > len(data):
            raise Malformed("字段超出长度")
        yield number, data[position:position + size]
        position += size


def message(data: bytes, number: int) -> bytes | None:
    """第一个字段号为 number 的子消息或字符串。"""
    return next((v for n, v in fields(data) if n == number and isinstance(v, bytes)), None)


def integers(data: bytes) -> dict[int, int]:
    return {n: v for n, v in fields(data) if isinstance(v, int)}


def repeated_integers(data: bytes, number: int) -> list[int]:
    """repeated 整数，打包和不打包两种写法都认。"""
    values: list[int] = []
    for n, value in fields(data):
        if n != number:
            continue
        if isinstance(value, int):
            values.append(value)
            continue
        position = 0
        while position < len(value):
            item, position = _varint(value, position)
            values.append(item)
    return values
