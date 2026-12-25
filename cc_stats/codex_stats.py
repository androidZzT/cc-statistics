"""成批统计 Codex 会话：工作进程里读，主进程里跨文件去重。

子 agent 和分叉出来的会话会把父会话的用量抄一遍。每个文件先各算各的，同时交回每次用量的标识
和时间；同一个标识只留最早的那次，其余的从抄它的会话里扣掉。整段对话只在工作进程里待一会儿，
主进程拿到的只有统计结果和定长的用量行。
"""

from __future__ import annotations

import struct
from collections.abc import Callable, Iterable, MutableMapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from functools import partial
from pathlib import Path
from typing import NamedTuple

from .analyzer import SessionStats, TokenUsage, analyze_session, model_name, parse_timestamp
from .batches import Stamp, file_stamp, map_files
from .codex_files import find_rollouts, relatives_of
from .parser import Message, parse_codex_jsonl

# 标识、时间、模型序号、四种 token
_ROW = struct.Struct("<16sdI4Q")

Analyze = Callable[..., SessionStats]


class Reading(NamedTuple):
    """读完一个文件留下的东西。"""

    stats: SessionStats | None  # None 是一点都没读出来
    models: tuple[str, ...] = ()
    rows: bytes = b""
    damaged: bool = False


ReadingCache = MutableMapping[Path, tuple[Stamp, Reading]]


class _Use(NamedTuple):
    time: float
    model: str
    usage: TokenUsage


@dataclass(frozen=True)
class CodexBatch:
    stats: dict[Path, SessionStats]
    damaged: int = 0


def analyze_rollouts(
    paths: Iterable[Path], *, home: Path | None = None,
    analyze: Analyze = analyze_session, cache: ReadingCache | None = None,
) -> CodexBatch:
    """统计这些会话（不含 git）。home 里的亲属会话也会读，只用来认出哪些用量是抄来的。

    cache: 长期运行的程序传进来，文件没变就不再读第二遍。
    """
    wanted = list(dict.fromkeys(paths))
    if not wanted:
        return CodexBatch({})
    relatives = relatives_of(wanted, find_rollouts(home or _default_home()))
    readings = _read_all([*wanted, *relatives], analyze, {} if cache is None else cache)
    settled = _settle(readings)
    return CodexBatch(
        stats={path: settled[path] for path in wanted if path in settled},
        damaged=sum(readings[path].damaged for path in wanted),
    )


def _default_home() -> Path:
    from .sources import codex_home  # sources 依赖 parser，放到用的时候再取

    return codex_home()


# ── 读 ───────────────────────────────────────────────────

def _read_all(paths: Sequence[Path], analyze: Analyze, cache: ReadingCache) -> dict[Path, Reading]:
    stamps = {path: file_stamp(path) for path in paths}
    known = {path: cache[path][1] for path, stamp in stamps.items() if path in cache and cache[path][0] == stamp}
    missing = [path for path in paths if path not in known]
    for path, reading in map_files(partial(_read_rollout, analyze), missing):
        known[path] = reading
        if (stamp := stamps[path]) is not None:
            cache[path] = (stamp, reading)
    return {path: known[path] for path in paths}


def _read_rollout(analyze: Analyze, path: Path) -> Reading:
    """多半在工作进程里跑。外部文件坏成什么样都有可能，坏一个不能拖垮全部；坏了几个会告诉用户。"""
    damage: list[bool] = []
    try:
        session = parse_codex_jsonl(path, on_damage=lambda: damage.append(True))
        stats = analyze(session, include_git=False)
    except Exception:
        return Reading(None, damaged=True)
    models, rows = _pack([message for message in session.messages if message.is_usage_only])
    return Reading(stats, models, rows, bool(damage))


def _pack(messages: list[Message]) -> tuple[tuple[str, ...], bytes]:
    models: dict[str, int] = {}
    rows = bytearray()
    for message in messages:
        when = parse_timestamp(message.timestamp)
        if when is None:  # 没有时间的用量，analyze_session 也不算
            continue
        rows += _ROW.pack(
            bytes.fromhex(message.message_id),
            when.timestamp(),
            models.setdefault(model_name(message), len(models)),
            message.usage["input_tokens"],
            message.usage["output_tokens"],
            message.usage["cache_read_input_tokens"],
            message.usage["cache_creation_input_tokens"],
        )
    return tuple(models), bytes(rows)


# ── 去重 ─────────────────────────────────────────────────

def _settle(readings: dict[Path, Reading]) -> dict[Path, SessionStats]:
    """同一次用量归最早的会话；时间一样时按文件名排，结果不随读取顺序变。"""
    order = sorted(readings)
    owners: dict[bytes, tuple[float, int]] = {}
    for index, path in enumerate(order):
        for key, when, *_ in _ROW.iter_unpack(readings[path].rows):
            claim = (when, index)
            if key not in owners or claim < owners[key]:
                owners[key] = claim
    return {
        path: _without(reading.stats, _copied(reading, index, owners))
        for index, path in enumerate(order)
        if (reading := readings[path]).stats is not None
    }


def _copied(reading: Reading, index: int, owners: dict[bytes, tuple[float, int]]) -> list[_Use]:
    return [
        _Use(when, reading.models[model], TokenUsage(*counts))
        for key, when, model, *counts in _ROW.iter_unpack(reading.rows)
        if owners[key][1] != index
    ]


def _without(stats: SessionStats, copied: list[_Use]) -> SessionStats:
    """扣掉抄来的用量，返回新的统计，不动原来那份。"""
    if not copied:
        return stats
    moments = [datetime.fromtimestamp(use.time) for use in copied]
    days = [moment.strftime("%Y-%m-%d") for moment in moments]
    minutes = [moment.strftime("%Y-%m-%d %H:%M") for moment in moments]
    usages = [use.usage for use in copied]
    left = _subtract({"": stats.token_usage}, [("", usage) for usage in usages]).get("", TokenUsage())
    by_day = {
        day: _subtract(models, [(use.model, use.usage) for use, when in zip(copied, days) if when == day])
        for day, models in stats.token_by_model_by_date.items()
    }
    return replace(
        stats,
        token_usage=left,
        token_by_model=_subtract(stats.token_by_model, [(use.model, use.usage) for use in copied]),
        token_by_date=_subtract(stats.token_by_date, zip(days, usages)),
        token_by_model_by_date={day: models for day, models in by_day.items() if models},
        token_by_minute=_subtract(stats.token_by_minute, zip(minutes, usages)),
        coding_rhythm={period: {**data, "token_count": left.total} for period, data in stats.coding_rhythm.items()},
    )


def _subtract(
    table: dict[str, TokenUsage], losses: Iterable[tuple[str, TokenUsage]]
) -> dict[str, TokenUsage]:
    left = dict(table)
    for name, loss in losses:
        if (usage := left.get(name)) is not None:
            left[name] = TokenUsage(
                usage.input_tokens - loss.input_tokens,
                usage.output_tokens - loss.output_tokens,
                usage.cache_read_input_tokens - loss.cache_read_input_tokens,
                usage.cache_creation_input_tokens - loss.cache_creation_input_tokens,
            )
    return {name: usage for name, usage in left.items() if usage.total > 0}
