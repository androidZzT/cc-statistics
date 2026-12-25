"""年度小票测试用的自造假记录。全部是编出来的数字和名字。"""

from __future__ import annotations

import json
import multiprocessing.context
import shutil
import sqlite3
import subprocess
from pathlib import Path
from typing import Any


def write_lines(path: Path, lines: list[Any]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = "\n".join(x if isinstance(x, str) else json.dumps(x) for x in lines) + "\n"
    path.write_text(text, encoding="utf-8")
    return path


def refuse_processes_after(monkeypatch, count: int) -> None:
    """模拟进程数到上限：前 count 个工作进程起得来，后面的系统不让起。"""
    real_start = multiprocessing.context.SpawnProcess.start
    started = []

    def start(process) -> None:
        if len(started) >= count:
            raise BlockingIOError(35, "Resource temporarily unavailable")
        started.append(process)
        real_start(process)

    monkeypatch.setattr(multiprocessing.context.SpawnProcess, "start", start)


# ── Codex ────────────────────────────────────────────────

def codex_meta(session: str = "sess-a", cwd: str = "/tmp/fake-project") -> dict:
    return {
        "timestamp": "2026-05-01T00:00:00.000Z",
        "type": "session_meta",
        "payload": {"id": session, "cwd": cwd},
    }


def codex_turn(model: str) -> dict:
    return {
        "timestamp": "2026-05-01T00:00:00.000Z",
        "type": "turn_context",
        "payload": {"model": model, "cwd": "/tmp/fake-project"},
    }


def codex_usage(inp: int, cached: int, out: int, write: int = 0) -> dict:
    return {
        "input_tokens": inp,
        "cached_input_tokens": cached,
        "cache_write_input_tokens": write,
        "output_tokens": out,
        "reasoning_output_tokens": 0,
        "total_tokens": inp + out,
    }


def codex_event(ts: str, total: dict | None, last: dict | None) -> dict:
    info = None if last is None else {"total_token_usage": total, "last_token_usage": last}
    return {
        "timestamp": ts,
        "type": "event_msg",
        "payload": {"type": "token_count", "info": info},
    }


def codex_call(ts: str, total_input: int, inp: int, cached: int, out: int, write: int = 0) -> dict:
    """一次调用：累计值由 total_input 区分，last 是这次的用量。"""
    return codex_event(
        ts,
        codex_usage(total_input, cached, out, write),
        codex_usage(inp, cached, out, write),
    )


def rollout(home: Path, name: str, lines: list[Any], *, archived: bool = False) -> Path:
    folder = home / "archived_sessions" if archived else home / "sessions" / "2026" / "05" / "01"
    return write_lines(folder / f"rollout-2026-05-01T00-00-00-{name}.jsonl", lines)


def compress(path: Path) -> Path:
    """把 .jsonl 压成 .jsonl.zst 并删掉原文件（自己造的文件）。"""
    target = path.with_name(path.name + ".zst")
    try:
        from compression import zstd
    except ImportError:
        exe = shutil.which("zstd")
        if exe is None:
            import pytest

            pytest.skip("本机没有 zstd，造不出压缩文件")
        subprocess.run([exe, "-q", str(path), "-o", str(target)], check=True)
    else:
        target.write_bytes(zstd.compress(path.read_bytes()))
    path.unlink()
    return target


# ── Claude Code ──────────────────────────────────────────

def claude_call(
    ts: str,
    msg_id: str,
    *,
    request: str | None = "req-1",
    model: str = "claude-opus-5-5",
    fresh: int = 10,
    read: int = 0,
    write_5m: int = 0,
    write_1h: int = 0,
    out: int = 5,
    session: str = "claude-session",
    speed: str = "standard",
) -> dict:
    return {
        "type": "assistant",
        "timestamp": ts,
        "requestId": request,
        "sessionId": session,
        "cwd": "/Users/fake-person/secret-project",
        "message": {
            "id": msg_id,
            "role": "assistant",
            "model": model,
            "content": [{"type": "text", "text": "这是编造的对话内容"}],
            "usage": {
                "input_tokens": fresh,
                "cache_read_input_tokens": read,
                "cache_creation_input_tokens": write_5m + write_1h,
                "cache_creation": {
                    "ephemeral_5m_input_tokens": write_5m,
                    "ephemeral_1h_input_tokens": write_1h,
                },
                "output_tokens": out,
                "speed": speed,
            },
        },
    }


# ── Antigravity ──────────────────────────────────────────

def _varint(value: int) -> bytes:
    out = bytearray()
    while True:
        low = value & 0x7F
        value >>= 7
        if value:
            out.append(low | 0x80)
        else:
            out.append(low)
            return bytes(out)


def _field(number: int, value: int | bytes) -> bytes:
    if isinstance(value, int):
        return _varint(number << 3) + _varint(value)
    return _varint(number << 3 | 2) + _varint(len(value)) + value


def agy_generation(
    step: int, request: str, *, model: str = "gemini-4-neon", fresh: int, read: int, out: int
) -> bytes:
    usage = (
        _field(2, fresh) + _field(3, out) + _field(5, read) + _field(11, request.encode())
    )
    body = _field(4, usage) + _field(19, model.encode())
    return _field(1, body) + _field(2, _varint(step))


def agy_db(home: Path, name: str, steps: dict[int, int], generations: list[bytes]) -> Path:
    folder = home / "conversations"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{name}.db"
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE steps (idx integer, metadata blob, step_payload blob)")
    con.execute("CREATE TABLE gen_metadata (idx integer, data blob, size integer)")
    con.executemany(
        "INSERT INTO steps VALUES (?, ?, ?)",
        [(idx, _field(1, _field(1, secs)), b"x") for idx, secs in steps.items()],
    )
    con.executemany(
        "INSERT INTO gen_metadata VALUES (?, ?, ?)",
        [(i, data, len(data)) for i, data in enumerate(generations)],
    )
    con.commit()
    con.close()
    return path
