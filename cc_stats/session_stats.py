"""把一批会话文件变成统计结果。Codex 要跨文件去重，其余的一个文件管一个文件。"""

from __future__ import annotations

import os
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import datetime
from functools import partial
from pathlib import Path
from typing import NamedTuple

from .analyzer import SessionStats, analyze_session
from .batches import map_files
from .codex_files import is_rollout, unread_archives
from .codex_stats import Analyze, ReadingCache, analyze_rollouts
from .parser import Session
from .sources import SourceKind, active_sources, codex_home, parse_file

# 这些工具的一个会话要整段读进内存，大的有一两个 GB，不能同时开太多
_CONVERSATION_WORKERS = 3


class LoadedStats(NamedTuple):
    path: Path
    source: str
    stats: SessionStats


@dataclass(frozen=True)
class SessionLoad:
    items: list[LoadedStats]
    damaged: int = 0


def one_session(path: Path) -> list[Session]:
    """一个文件算一个会话；Antigravity 的空启动日志不算。"""
    session = parse_file(path)
    return [] if session.source == SourceKind.AGY.value and not session.messages else [session]


def load_session_stats(
    paths: Iterable[Path],
    *,
    parse: Callable[[Path], list[Session]] = one_session,
    analyze: Analyze = analyze_session,
    since: datetime | None = None,
    cache: ReadingCache | None = None,
) -> SessionLoad:
    """按给定顺序返回，不含 git（用 attach_git_stats 补）。读不了的跳过并计数。

    since: 在这之后没动过的 Codex 文件不用读，里面不会有更新的内容。
    cache: 长期运行的程序传进来，没变过的 Codex 文件不读第二遍。
    """
    files = [Path(os.path.abspath(path)) for path in paths]
    rollouts = [path for path in files if is_rollout(path) and _touched_since(path, since)]
    batch = analyze_rollouts(rollouts, analyze=analyze, cache=cache)
    loaded = {path: [LoadedStats(path, SourceKind.CODEX.value, stats)] for path, stats in batch.stats.items()}
    damaged = batch.damaged
    others = [path for path in files if not is_rollout(path)]
    for path, found in map_files(partial(_load, parse, analyze), others, limit=_CONVERSATION_WORKERS):
        loaded[path] = found or []
        damaged += found is None
    return SessionLoad([item for path in files for item in loaded.get(path, ())], damaged)


def _load(
    parse: Callable[[Path], list[Session]], analyze: Analyze, path: Path,
) -> list[LoadedStats] | None:
    """多半在工作进程里跑，交回去的只有统计结果，不带对话内容。"""
    try:
        return [LoadedStats(path, session.source, analyze(session, include_git=False)) for session in parse(path)]
    except Exception:  # 外部文件坏成什么样都有可能；坏一个不能拖垮全部，坏了几个会告诉用户
        return None


def gap_notes(source: SourceKind | str | None, damaged: int = 0) -> list[str]:
    """没算进去的都说清楚，不能默默少算。"""
    unread = unread_archive_count(source)
    return [
        *([f"有 {unread:,} 个压缩记录没读到，装 zstd 后可读"] if unread else []),
        *([f"有 {damaged:,} 个记录文件读不完整，只算了读得出的部分"] if damaged else []),
    ]


def unread_archive_count(source: SourceKind | str | None) -> int:
    return unread_archives(codex_home()) if SourceKind.CODEX in active_sources(source) else 0


def _touched_since(path: Path, since: datetime | None) -> bool:
    try:
        return since is None or path.stat().st_mtime >= since.timestamp()
    except OSError:
        return True
