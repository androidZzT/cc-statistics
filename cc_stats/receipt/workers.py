"""几个只管读文件的工作进程。

没用 ProcessPoolExecutor：它的进程抢同一条任务队列，连按两次 Ctrl-C 后会有进程一直等
收工通知，主进程又在等它，整个程序就退不出去。这里每个进程单独一根管子，随时可以直接结束；
主进程要是先没了，它们读到管子尽头也会自己退出。
"""

from __future__ import annotations

import multiprocessing
import os
import signal
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from multiprocessing.connection import Connection, wait
from multiprocessing.process import BaseProcess
from typing import TypeVar

Item = TypeVar("Item")
Result = TypeVar("Result")
_Crew = dict[Connection, BaseProcess]


class WorkerLost(RuntimeError):
    """工作进程半路没了，多半是内存不够被系统结束的。"""


class WorkersUnavailable(OSError):
    """系统不让起新进程，多半是进程数到上限了。这时还没开始做事。"""


def run_parallel(work: Callable[[Item], Result], items: Iterable[Item], workers: int) -> Iterator[Result]:
    """谁先做完先交回谁的结果。提前关掉这个迭代器，工作进程会立刻结束。"""
    waiting = iter(items)
    crew = _hire(work, workers)
    try:
        busy = {pipe for pipe in crew if _hand_next(pipe, waiting)}
        while busy:
            for pipe in wait(busy):
                result = pipe.recv()
                if not _hand_next(pipe, waiting):
                    busy.remove(pipe)
                yield result
    except (EOFError, OSError) as exc:  # 死在半条消息上时是 OSError
        raise WorkerLost("读记录的工作进程意外结束") from exc
    finally:
        _dismiss(crew)


def _hand_next(pipe: Connection, waiting: Iterator[Item]) -> bool:
    for item in waiting:
        pipe.send(item)
        return True
    return False


def _hire(work: Callable[[Item], Result], count: int) -> _Crew:
    # 固定用 spawn：fork 出来的进程会抄走别人的管子，主进程没了也读不到尽头
    context = multiprocessing.get_context("spawn")
    crew: _Crew = {}
    try:
        with _interrupts_ignored(), _inside_stdlib():
            for _ in range(count):
                ours, theirs = context.Pipe()
                process = context.Process(target=_serve, args=(theirs, work), daemon=True)
                process.start()
                theirs.close()
                crew[ours] = process
    except OSError as exc:
        _dismiss(crew)  # 已经起来的几个也收掉
        raise WorkersUnavailable("起不了读记录的工作进程") from exc
    return crew


def _dismiss(crew: _Crew) -> None:
    for pipe, process in crew.items():
        pipe.close()
        process.terminate()  # 只会是 _hire 起的这几个
    for process in crew.values():
        process.join()


@contextmanager
def _interrupts_ignored() -> Iterator[None]:
    """这期间起的子进程会继承「不理 Ctrl-C」，由主进程统一收场。"""
    try:
        previous = signal.signal(signal.SIGINT, signal.SIG_IGN)
    except ValueError:  # 不在主线程，改不了也收不到
        yield
        return
    try:
        yield
    finally:
        signal.signal(signal.SIGINT, previous)


@contextmanager
def _inside_stdlib() -> Iterator[None]:
    """Python 起子进程时会先在当前目录找模块。小票常在别人的仓库里跑，那里的 socket.py 不能被执行。"""
    here = os.getcwd()
    os.chdir(os.path.dirname(os.__file__))
    try:
        yield
    finally:
        os.chdir(here)


def _serve(pipe: Connection, work: Callable[[Item], Result]) -> None:
    signal.signal(signal.SIGINT, signal.SIG_IGN)  # Windows 不继承，这里再设一次
    while True:
        try:
            item = pipe.recv()
        except (EOFError, OSError):
            return
        result = work(item)
        try:
            pipe.send(result)
        except OSError:
            return
