"""找出本机记录文件，多进程读取，跨文件去重。"""

from __future__ import annotations

import os
from collections import Counter
from collections.abc import Callable, Iterable, Iterator
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import NamedTuple

from cc_stats.codex_files import rollout_name
from cc_stats.sources import SourceKind, agy_home, claude_projects_dir, codex_home

from .readers import BAD_LINE, UNDATED, Reading, read_antigravity, read_claude, read_codex
from .records import Call, Ledger, Merge, keep_earliest, keep_largest_output
from .streams import ZstdNotStarted, zstd_reader
from .workers import WorkersUnavailable, run_parallel

SUPPORTED = (SourceKind.CODEX, SourceKind.CLAUDE, SourceKind.AGY)
Progress = Callable[[int, int], None]

_MAX_WORKERS = 6
_SPARE_CORES = 2


class _Tool(NamedTuple):
    name: str
    read: Callable[[Path, Counter[str]], Reading]
    merge: Merge


_TOOLS: dict[SourceKind, _Tool] = {
    SourceKind.CODEX: _Tool("Codex", read_codex, keep_earliest),
    SourceKind.CLAUDE: _Tool("Claude Code", read_claude, keep_largest_output),
    SourceKind.AGY: _Tool("Antigravity", read_antigravity, keep_earliest),
}


class _Task(NamedTuple):
    source: SourceKind
    path: Path
    size: int


class _FileResult(NamedTuple):
    task: _Task
    rows: tuple[list[str], bytes]
    issues: Counter[str]
    damaged: bool
    unopened: bool  # 系统不让起解压命令，一点没读


@dataclass(frozen=True)
class ScanResult:
    ledgers: dict[SourceKind, Ledger]
    files: int = 0
    damaged_files: int = 0
    bad_lines: int = 0
    undated: int = 0
    skipped_zst: int = 0

    def calls(self) -> Iterator[tuple[str, Call]]:
        """去重后的每次请求，带工具名。"""
        for source, ledger in self.ledgers.items():
            for call in ledger.calls():
                yield _TOOLS[source].name, call


def default_workers() -> int:
    return max(1, min(_MAX_WORKERS, (os.cpu_count() or 1) - _SPARE_CORES))


def scan(
    sources: Iterable[SourceKind] = SUPPORTED,
    *,
    workers: int | None = None,
    progress: Progress | None = None,
) -> ScanResult:
    """progress(已读字节, 总字节)。单个文件坏了只计数，不影响其他文件。"""
    ledgers = {source: Ledger(_TOOLS[source].merge) for source in sources}
    tasks = [task for source in ledgers for task in _find_tasks(source)]
    can_unzip = zstd_reader() is not None
    readable = [task for task in tasks if can_unzip or task.path.suffix != ".zst"]
    unread = [task for task in tasks if not can_unzip and task.path.suffix == ".zst"]
    # 大文件先读，免得最后只剩一个进程在忙
    ordered = sorted(readable, key=lambda task: task.size, reverse=True)
    total = sum(task.size for task in ordered)
    done = damaged = 0
    issues: Counter[str] = Counter()
    whole: set[str] = set()  # 完整读到的会话

    with closing(_run(ordered, workers or default_workers())) as results:
        for result in results:
            ledgers[result.task.source].absorb(result.rows)
            issues.update(result.issues)
            damaged += result.damaged
            done += result.task.size
            if result.unopened:
                unread.append(result.task)
            elif result.task.size and not result.damaged:
                whole.add(rollout_name(result.task.path))
            if progress:
                progress(done, total)

    return ScanResult(
        ledgers=ledgers,
        files=len(ordered),
        damaged_files=damaged,
        bad_lines=issues[BAD_LINE],
        undated=issues[UNDATED],
        # 同一个会话没压缩的那份读到了，就不算没读到
        skipped_zst=sum(rollout_name(task.path) not in whole for task in unread),
    )


def _run(tasks: list[_Task], workers: int) -> Iterator[_FileResult]:
    workers = min(workers, len(tasks))
    if workers > 1:
        try:
            yield from run_parallel(_read_file, tasks, workers)
            return
        except WorkersUnavailable:  # 一个结果都还没交回，从头自己读，慢一点
            pass
    yield from map(_read_file, tasks)


def _read_file(task: _Task) -> _FileResult:
    """在工作进程里跑：读一个文件，先在文件内去重再交回。"""
    tool = _TOOLS[task.source]
    issues: Counter[str] = Counter()
    ledger = Ledger(tool.merge)
    damaged = unopened = False
    try:
        for key, call in tool.read(task.path, issues):
            ledger.add(key, call)
    except ZstdNotStarted:
        unopened = True
    except Exception:  # 外部文件坏成什么样都有可能，坏一个不能拖垮全部；数目会印在终端
        damaged = True  # 已经读出来的部分是真记录，留着
    return _FileResult(task, ledger.dump(), issues, damaged, unopened)


def _find_tasks(source: SourceKind) -> list[_Task]:
    paths = {path.absolute() for path in _find_paths(source) if path.is_file()}  # 工作进程的当前目录不一样
    return [_Task(source, path, _size(path)) for path in sorted(paths)]


def _find_paths(source: SourceKind) -> Iterator[Path]:
    if source == SourceKind.CODEX:
        home = codex_home()
        for suffix in (".jsonl", ".jsonl.zst"):
            yield from home.glob(f"sessions/**/rollout-*{suffix}")
            yield from home.glob(f"archived_sessions/rollout-*{suffix}")
    elif source == SourceKind.CLAUDE:
        yield from claude_projects_dir().glob("**/*.jsonl")
    elif source == SourceKind.AGY:
        yield from agy_home().glob("conversations/*.db")


def _size(path: Path) -> int:
    try:
        return path.stat().st_size
    except OSError:
        return 0
