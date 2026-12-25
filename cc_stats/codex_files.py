"""Codex 的记录文件：找出来，只看开头认出是哪个会话、哪个项目。"""

from __future__ import annotations

import json
from collections.abc import Iterable, Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor
from itertools import islice
from pathlib import Path
from typing import NamedTuple

from .batches import Stamp, file_stamp
from .receipt.streams import DamagedFile, iter_lines, open_records, zstd_reader
from .zstd_heads import ZSTD_MAGIC, decode_beginnings

_PLAIN, _PACKED = ".jsonl", ".jsonl.zst"
_FOLDERS = ("sessions", "archived_sessions")

_HEAD_THREADS = 4
_HEAD_BATCH = 128
_HEAD_BYTES = 64 << 10  # 首行带着整段系统提示词，压缩后通常十几 KB
_HEAD_PLAIN_BYTES = 256 << 10
_HEAD_LINES = 200  # 开头这么多行还没有会话信息，就当没有


class Head(NamedTuple):
    session: str = ""
    project: str = ""
    relatives: tuple[str, ...] = ()  # 父会话、分叉来源


# 归档不会再变，一个进程里每个文件的开头只看一次
_HEADS: dict[Path, tuple[Stamp, Head]] = {}


# ── 找文件 ───────────────────────────────────────────────

def is_rollout(path: Path) -> bool:
    return path.name.startswith("rollout-") and path.name.endswith((_PLAIN, _PACKED))


def rollout_name(path: Path) -> str:
    return path.name.removesuffix(".zst").removesuffix(_PLAIN)


def find_rollouts(home: Path) -> list[Path]:
    """两个目录、两种格式都算；同一个会话有好几份时只留一份，优先没压缩的。"""
    chosen: dict[str, Path] = {}
    for suffix in (_PLAIN, _PACKED):
        for folder in _FOLDERS:
            for path in sorted((home / folder).glob(f"**/rollout-*{suffix}")):
                chosen.setdefault(rollout_name(path), path)
    return sorted(chosen.values())


def readable_rollouts(home: Path) -> list[Path]:
    found = find_rollouts(home)
    return found if zstd_reader() else [path for path in found if path.suffix != ".zst"]


def unread_archives(home: Path) -> int:
    """本机解不了 .zst 时，有几个压缩记录没读到。"""
    return 0 if zstd_reader() else sum(path.suffix == ".zst" for path in find_rollouts(home))


# ── 看开头 ───────────────────────────────────────────────

def read_heads(paths: Iterable[Path]) -> dict[Path, Head]:
    """每个文件是哪个会话、哪个项目。读不出来的给空的 Head。"""
    stamps = {path: file_stamp(path) for path in paths}
    missing = [path for path, stamp in stamps.items() if stamp and _HEADS.get(path, (None,))[0] != stamp]
    for path, head in _load_heads(missing):
        _HEADS[path] = (stamps[path], head)
    return {path: _HEADS[path][1] if stamp and path in _HEADS else Head() for path, stamp in stamps.items()}


def _load_heads(paths: list[Path]) -> Iterator[tuple[Path, Head]]:
    batches = [paths[start:start + _HEAD_BATCH] for start in range(0, len(paths), _HEAD_BATCH)]
    with ThreadPoolExecutor(_HEAD_THREADS) as pool:
        for heads in pool.map(_load_batch, batches):
            yield from heads


def _load_batch(paths: list[Path]) -> list[tuple[Path, Head]]:
    found = [_find_head(beginning.split(b"\n")) for beginning in _decode([_beginning(path) for path in paths])]
    return [(path, head if head.session or head.project else _read_head(path)) for path, head in zip(paths, found)]


def _decode(beginnings: list[bytes]) -> list[bytes]:
    reader = zstd_reader()
    packed = [index for index, raw in enumerate(beginnings) if raw.startswith(ZSTD_MAGIC)]
    if not packed or reader is None:
        return beginnings
    sources = [beginnings[index] for index in packed]
    if reader == "stdlib":
        plain = [_decode_with_library(raw) for raw in sources]
    else:
        plain = decode_beginnings(reader, sources)
    decoded = dict(zip(packed, plain))
    return [decoded.get(index, raw) for index, raw in enumerate(beginnings)]


def _decode_with_library(raw: bytes) -> bytes:
    from compression import zstd  # 只有 zstd_reader() 说 "stdlib" 时才走到这里

    try:
        return zstd.ZstdDecompressor().decompress(raw, _HEAD_PLAIN_BYTES)
    except zstd.ZstdError:
        return b""


def _beginning(path: Path) -> bytes:
    try:
        with open(path, "rb", buffering=0) as stream:
            return stream.read(_HEAD_BYTES)
    except OSError:
        return b""


def _read_head(path: Path) -> Head:
    head = Head()
    try:
        with open_records(path) as stream:
            head = _find_head(islice(iter_lines(stream), _HEAD_LINES))
    except (DamagedFile, EOFError, OSError):
        pass  # 只看开头就停手，zstd 命令会报管子断了；真坏了的话读正文时会计数
    return head


def _find_head(lines: Iterable[bytes]) -> Head:
    for line in lines:
        if b'"session_meta"' not in line:
            continue
        try:
            record = json.loads(line.decode("utf-8", "replace"))
        except (ValueError, RecursionError):
            continue
        payload = record.get("payload") if isinstance(record, dict) else None
        if isinstance(payload, dict) and record.get("type") == "session_meta":
            links = (_text(payload.get(key)) for key in ("forked_from_id", "parent_thread_id", "session_id"))
            session = _text(payload.get("id"))
            relatives = tuple(dict.fromkeys(link for link in links if link and link != session))
            return Head(session, _text(payload.get("cwd")), relatives)
    return Head()


def _text(value: object) -> str:
    return value if isinstance(value, str) else ""


# ── 亲属会话 ─────────────────────────────────────────────

def relatives_of(paths: Sequence[Path], everyone: Sequence[Path]) -> list[Path]:
    """可能和这些会话抄过同一段历史的其他文件：父会话、分叉，以及它们的分叉。

    同一个会话的另一份（没压缩的那份、拷到别处的那份）不算，不然用量会被它抢走。
    """
    chosen = set(paths)
    if chosen.issuperset(everyone):
        return []
    heads = read_heads([*paths, *everyone])
    leader: dict[str, str] = {}

    def find(name: str) -> str:
        while (above := leader.setdefault(name, name)) != name:
            leader[name] = leader[above]
            name = above
        return name

    for head in heads.values():
        for relative in head.relatives if head.session else ():
            leader[find(relative)] = find(head.session)
    families = {find(heads[path].session) for path in chosen if heads[path].session}
    names = {rollout_name(path) for path in chosen}
    copied_out = {heads[path].session for path in chosen.difference(everyone)}
    return [path for path in everyone if path not in chosen and rollout_name(path) not in names
            and (session := heads[path].session) and session not in copied_out and find(session) in families]
