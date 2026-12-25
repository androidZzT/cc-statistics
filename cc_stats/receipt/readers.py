"""把三个工具的本机记录读成统一的 Call。只取 token、模型、时间，不碰对话内容。"""

from __future__ import annotations

import json
import shutil
import sqlite3
import tempfile
from collections import Counter
from collections.abc import Iterator
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import protobuf
from .records import Call, digest, known_time, session_digest, token_count
from .streams import iter_lines, open_records

BAD_LINE = "bad_line"
UNDATED = "undated"

Reading = Iterator[tuple[bytes, Call]]


def _parse_time(value: object) -> float | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=timezone.utc)
        return known_time(moment.timestamp())
    except (ValueError, OverflowError, OSError):
        return None


def _parse_line(line: bytes, issues: Counter[str]) -> dict[str, Any]:
    try:
        record = json.loads(line.decode("utf-8", "replace"))
    except (ValueError, RecursionError):
        issues[BAD_LINE] += 1
        return {}
    return record if isinstance(record, dict) else {}


def _dict(value: object) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _text(value: object) -> str:
    return value if isinstance(value, str) else ""


# ── Codex ────────────────────────────────────────────────

_CODEX_FIELDS = (
    "input_tokens",
    "cached_input_tokens",
    "cache_write_input_tokens",
    "output_tokens",
    "reasoning_output_tokens",
    "total_tokens",
)


def read_codex(path: Path, issues: Counter[str]) -> Reading:
    """rollout 文件。子 agent 和分叉会话会把父会话的事件抄一遍，

    所以用（累计用量，本次用量）当 key，由账本全局去重。
    """
    model = ""
    session = b""
    with open_records(path) as stream:
        for line in iter_lines(stream):
            if b'"token_count"' in line:
                record = _parse_line(line, issues)
                yield from _codex_call(record, model, session or session_digest(path.name), issues)
            elif b'"turn_context"' in line:
                record = _parse_line(line, issues)
                if record.get("type") == "turn_context":
                    model = _text(_dict(record.get("payload")).get("model")) or model
            elif not session and b'"session_meta"' in line:
                record = _parse_line(line, issues)
                name = _dict(record.get("payload")).get("id")
                if record.get("type") == "session_meta" and name:
                    session = session_digest(name)


def _codex_call(record: dict[str, Any], model: str, session: bytes, issues: Counter[str]) -> Reading:
    payload = _dict(record.get("payload"))
    if record.get("type") != "event_msg" or payload.get("type") != "token_count":
        return
    info = _dict(payload.get("info"))
    last = _dict(info.get("last_token_usage"))
    if not last:
        return
    when = _parse_time(record.get("timestamp"))
    if when is None:
        issues[UNDATED] += 1
        return
    total = _dict(info.get("total_token_usage"))
    prompt, cached, written, output = (token_count(last.get(name)) for name in _CODEX_FIELDS[:4])
    # input 已含缓存读和缓存写
    read = min(cached, prompt)
    write = min(written, prompt - read)
    # 比对用原数：长会话的累计值可以很大，不能套单次请求的上限
    so_far = [total.get(name) for name in _CODEX_FIELDS] if total else [record["timestamp"]]
    key = digest(*so_far, *(last.get(name) for name in _CODEX_FIELDS))
    yield key, Call(when, model, session, prompt - read - write, write, 0, read, output, False)


# ── Claude Code ──────────────────────────────────────────

def read_claude(path: Path, issues: Counter[str]) -> Reading:
    with open_records(path) as stream:
        for number, line in enumerate(iter_lines(stream)):
            if b'"usage"' not in line or b'"assistant"' not in line:
                continue
            record = _parse_line(line, issues)
            message = _dict(record.get("message"))
            usage = _dict(message.get("usage"))
            model = _text(message.get("model"))
            if record.get("type") != "assistant" or not usage or model.startswith("<"):
                continue  # <synthetic> 是本地补的提示，没有真的请求
            when = _parse_time(record.get("timestamp"))
            if when is None:
                issues[UNDATED] += 1
                continue
            message_id = message.get("id")
            key = digest(message_id, record.get("requestId")) if message_id else digest(path, number)
            session = session_digest(record.get("sessionId") or path.name)
            yield key, _claude_call(when, model, session, usage)


def _claude_call(when: float, model: str, session: bytes, usage: dict[str, Any]) -> Call:
    written = token_count(usage.get("cache_creation_input_tokens"))
    one_hour = min(token_count(_dict(usage.get("cache_creation")).get("ephemeral_1h_input_tokens")), written)
    return Call(
        when,
        model,
        session,
        token_count(usage.get("input_tokens")),
        written - one_hour,
        one_hour,
        token_count(usage.get("cache_read_input_tokens")),
        token_count(usage.get("output_tokens")),
        usage.get("speed") == "fast",
    )


# ── Antigravity CLI ──────────────────────────────────────

def read_antigravity(path: Path, issues: Counter[str]) -> Reading:
    """每个对话一个 SQLite。用量在 gen_metadata，时间在它引用的 steps 里。"""
    session = session_digest(path.name)
    with _open_database(path) as connection:
        times = _step_times(connection)
        last = min(times.values(), default=None)
        for index, data in connection.execute("SELECT idx, data FROM gen_metadata ORDER BY idx"):
            try:
                found = _generation(data)
            except protobuf.Malformed:
                issues[BAD_LINE] += 1
                continue
            if found is None:
                continue
            steps, request, model, usage = found
            last = next((times[step] for step in steps if step in times), last)
            if last is None:
                issues[UNDATED] += 1
                continue
            fresh, output, write, read = (token_count(usage.get(n)) for n in (2, 3, 4, 5))
            key = digest(request, fresh, read, output) if request else digest(path, index)
            yield key, Call(last, model, session, fresh, write, 0, read, output, False)


@contextmanager
def _open_database(path: Path) -> Iterator[sqlite3.Connection]:
    """只读打开，也不让 SQLite 在用户目录里建 -shm。"""
    wal, shm = (path.with_name(path.name + tail) for tail in ("-wal", "-shm"))
    if not wal.exists() or wal.stat().st_size == 0:
        with closing(_connect(path, "mode=ro&immutable=1")) as connection:
            yield connection
    elif shm.exists():  # 程序正开着
        with closing(_connect(path, "mode=ro")) as connection:
            yield connection
    else:  # 程序上次没正常退出：没合并的记录在 -wal 里，复制出来读
        with tempfile.TemporaryDirectory(prefix="cc-stats-") as scratch:
            for file in (path, wal):
                shutil.copy2(file, scratch)
            with closing(_connect(Path(scratch, path.name), "mode=ro")) as connection:
                yield connection


def _connect(path: Path, options: str) -> sqlite3.Connection:
    return sqlite3.connect(f"{path.resolve().as_uri()}?{options}", uri=True)


def _step_times(connection: sqlite3.Connection) -> dict[int, float]:
    times: dict[int, float] = {}
    for index, metadata in connection.execute("SELECT idx, metadata FROM steps WHERE metadata IS NOT NULL"):
        if not isinstance(metadata, bytes):  # SQLite 不管列类型，什么都可能塞进来
            continue
        try:
            seconds = protobuf.integers(protobuf.message(metadata, 1) or b"").get(1, 0)
        except protobuf.Malformed:
            continue
        when = known_time(seconds)
        if when is not None:
            times[index] = when
    return times


def _generation(data: object) -> tuple[list[int], bytes, str, dict[int, int]] | None:
    if not isinstance(data, bytes):
        return None
    body = protobuf.message(data, 1)
    usage = protobuf.message(body, 4) if body else None
    if not body or not usage:
        return None
    model = protobuf.message(body, 19)
    if not model:
        return None  # 没有模型名的是占位记录
    return (
        protobuf.repeated_integers(data, 2),
        protobuf.message(usage, 11) or b"",
        model.decode("utf-8", "replace"),
        protobuf.integers(usage),
    )
