"""成批读会话文件：量大时分给几个工作进程，量小就自己读。"""

from __future__ import annotations

import os
from collections.abc import Callable, Iterable, Iterator
from functools import partial
from pathlib import Path
from typing import TypeVar

from .receipt.workers import WorkerLost, run_parallel

Result = TypeVar("Result")
Stamp = tuple[int, int]

_MAX_WORKERS = 6
_SPARE_CORES = 2
_SMALL_BATCH_BYTES = 16 << 20  # 比这少就不值得起工作进程
_PACKED_RATIO = 3  # .zst 解开大约是这么多倍


def file_stamp(path: Path) -> Stamp | None:
    """修改时间和大小，没变就当内容没变。"""
    try:
        info = path.stat()
    except OSError:
        return None
    return info.st_mtime_ns, info.st_size


def map_files(
    work: Callable[[Path], Result], paths: Iterable[Path], *, limit: int = _MAX_WORKERS,
) -> Iterator[tuple[Path, Result]]:
    """每个文件做同一件事，做完一个交一个，顺序不定。最多 limit 个工作进程，给别的程序留核。

    起工作进程时会短暂换当前目录，paths 得是绝对路径。
    """
    sizes = {path: _plain_size(path) for path in paths}
    pending = sorted(sizes, key=sizes.__getitem__, reverse=True)  # 大的先读，免得最后只剩一个进程在忙
    workers = min(limit, (os.cpu_count() or 1) - _SPARE_CORES, len(pending))
    if workers > 1 and sum(sizes.values()) > _SMALL_BATCH_BYTES:
        finished: set[Path] = set()
        try:
            for path, result in run_parallel(partial(_tagged, work), pending, workers):
                finished.add(path)
                yield path, result
            return
        except (WorkerLost, OSError):  # 起不了或中途没了：剩下的自己读，慢一点但不少算
            pending = [path for path in pending if path not in finished]
    for path in pending:
        yield path, work(path)


def _tagged(work: Callable[[Path], Result], path: Path) -> tuple[Path, Result]:
    return path, work(path)


def _plain_size(path: Path) -> int:
    stamp = file_stamp(path)
    return (stamp[1] if stamp else 0) * (_PACKED_RATIO if path.suffix == ".zst" else 1)
