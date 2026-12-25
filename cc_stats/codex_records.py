"""逐行读一个 Codex 记录文件，只解析统计用得到的行。"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

from .receipt.records import digest
from .receipt.streams import DamagedFile, iter_lines, open_records

# Codex 写出来的行总是这样开头。工具输出、推理密文这些大块头看一眼开头就能跳过，
# 不用整行解析；开头不长这样的一律老实解析。
_LINE_KIND = re.compile(
    rb'\{"timestamp":"[^"\\]*",(?:"ordinal":\d+,)?"type":"([a-z_]+)"(?:,"payload":\{"type":"([a-z_]+)")?'
)
_USEFUL: dict[bytes, frozenset[bytes] | None] = {
    b"session_meta": None,
    b"turn_context": None,
    b"event_msg": frozenset((b"user_message", b"agent_message", b"token_count", b"thread_settings_applied")),
    b"response_item": frozenset((b"function_call", b"web_search_call", b"message")),
}

_USAGE_FIELDS = (
    "input_tokens",
    "cached_input_tokens",
    "cache_write_input_tokens",
    "output_tokens",
    "reasoning_output_tokens",
    "total_tokens",
)


def iter_codex_records(path: Path, on_damage: Callable[[], None] | None = None) -> Iterator[dict[str, Any]]:
    """文件读到一半坏了：给了 on_damage 就通知一声，留住已经读出来的；没给就报错。"""
    try:
        with open_records(path) as stream:
            for line in iter_lines(stream):
                if _is_useful(line) and (record := _parse(line)):
                    yield record
    except (DamagedFile, EOFError, OSError):
        if on_damage is None:
            raise
        on_damage()


def _is_useful(line: bytes) -> bool:
    found = _LINE_KIND.match(line)
    if found is None:
        return True
    kind, item = found.groups()
    if kind not in _USEFUL:
        return False
    items = _USEFUL[kind]
    return items is None or item is None or item in items


def _parse(line: bytes) -> dict[str, Any]:
    try:
        record = json.loads(line.decode("utf-8", "replace"))
    except (ValueError, RecursionError):
        return {}
    return record if isinstance(record, dict) else {}


def usage_key(info: dict[str, Any], timestamp: object) -> str:
    """同一次用量不管被抄到哪个文件，key 都一样：累计用量加这次用量，和小票同一个口径。"""
    last = info.get("last_token_usage") or {}
    so_far = info.get("total_token_usage")
    totals = [so_far.get(name) for name in _USAGE_FIELDS] if isinstance(so_far, dict) and so_far else [timestamp]
    return digest(*totals, *(last.get(name) for name in _USAGE_FIELDS)).hex()
