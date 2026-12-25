"""读文件的工作进程：结果齐全、死了会报、连按 Ctrl-C 也退得干净。"""

from __future__ import annotations

import json
import multiprocessing
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from cc_stats.receipt import workers
from cc_stats.receipt.workers import WorkerLost, run_parallel

from .receipt_fixtures import codex_call, codex_turn, refuse_processes_after, write_lines

ROOT = Path(__file__).resolve().parents[1]


def double(value: int) -> int:
    return value * 2


def die(_: int) -> None:
    os._exit(9)  # 模拟被系统杀掉


def test_every_item_comes_back_once():
    assert sorted(run_parallel(double, range(50), 3)) == [n * 2 for n in range(50)]


def test_a_killed_worker_is_reported_instead_of_waiting_forever():
    with pytest.raises(WorkerLost):
        list(run_parallel(die, range(5), 2))


def test_a_half_started_crew_is_reported_and_dismissed(monkeypatch):
    before = set(multiprocessing.active_children())
    refuse_processes_after(monkeypatch, 2)
    with pytest.raises(workers.WorkersUnavailable):
        list(run_parallel(double, range(5), 4))
    assert set(multiprocessing.active_children()) == before


@pytest.mark.skipif(sys.platform == "win32", reason="Windows 没有进程数上限")
def test_receipt_is_still_printed_when_the_system_refuses_new_processes(tmp_path):
    for number in range(6):
        write_lines(tmp_path / "codex" / "sessions" / f"rollout-{number}.jsonl", [
            codex_turn("gpt-6-sol"), codex_call("2026-05-01T02:00:00Z", number + 1, 1000, 0, 10)])
    script = tmp_path / "run.py"
    script.write_text(
        "import resource\n"
        "from cc_stats import cli\n"
        "from cc_stats.receipt import scanner\n"
        "cli._check_update_hint = lambda: None\n"
        "cli._trigger_background_check = lambda: None\n"
        "scanner.default_workers = lambda: 3\n"
        "if __name__ == '__main__':\n"
        "    _, most = resource.getrlimit(resource.RLIMIT_NPROC)\n"
        "    resource.setrlimit(resource.RLIMIT_NPROC, (1, most))\n"
        "    cli.main(['--receipt', '2026', '--source', 'codex'])\n", encoding="utf-8")
    env = {**os.environ, "PYTHONPATH": str(ROOT), "CC_STATS_CODEX_HOME": str(tmp_path / "codex")}
    done = subprocess.run([sys.executable, str(script)], cwd=tmp_path, env=env, capture_output=True, text=True, timeout=30)
    assert done.returncode == 0, done.stderr
    assert "6,060 token" in done.stdout and "读不完整" not in done.stdout
    assert (tmp_path / "token-receipt-2026.html").is_file()


def finish_first_then_sleep(value: int) -> int:
    if value:
        time.sleep(60)
    return value


def test_stopping_early_does_not_wait_for_work_in_progress():
    results = run_parallel(finish_first_then_sleep, range(4), 2)
    next(results)
    started = time.perf_counter()
    results.close()
    assert time.perf_counter() - started < 5


def test_stopping_early_leaves_no_process_behind():
    before = set(multiprocessing.active_children())
    results = run_parallel(double, range(1000), 3)
    next(results)
    results.close()
    assert set(multiprocessing.active_children()) == before


def test_modules_lying_in_the_current_folder_are_never_run(tmp_path):
    """小票默认就在当前目录跑，那可能是别人的仓库：里面的 socket.py 不能被工作进程加载。"""
    work, home = tmp_path / "work", tmp_path / "work" / "codex"
    for number in range(4):
        write_lines(home / "sessions" / f"rollout-{number}.jsonl", [
            codex_turn("gpt-6-sol"), codex_call("2026-05-01T02:00:00Z", number + 1, 1, 0, 1)])
    for name in ("socket", "signal", "select", "pickle", "struct", "json", "subprocess", "sqlite3", "tempfile"):
        (work / f"{name}.py").write_text("open('ran.txt', 'a').write(__name__)\nraise SystemExit(9)\n", encoding="utf-8")
    script = tmp_path / "run.py"
    script.write_text(
        "from cc_stats.receipt.scanner import scan\n"
        "if __name__ == '__main__':\n"
        "    found = scan(workers=2)\n"
        "    print(found.files, found.damaged_files, sum(1 for _ in found.calls()))\n", encoding="utf-8")
    env = {
        **os.environ, "PYTHONPATH": str(ROOT),
        "CC_STATS_CODEX_HOME": "codex",  # 相对路径也要照样找得到
        "CC_STATS_CLAUDE_PROJECTS_DIR": "none", "CC_STATS_AGY_HOME": "none",
    }
    done = subprocess.run([sys.executable, str(script)], cwd=work, env=env, capture_output=True, text=True, timeout=30)
    assert not (work / "ran.txt").exists()
    assert done.stdout.split() == ["4", "0", "4"], done.stderr


# ── Ctrl-C ───────────────────────────────────────────────

def _slow_records(home: Path) -> None:
    """够读好几秒的假记录：一份内容，多个名字。"""
    folder = home / "sessions" / "2026" / "05" / "01"
    folder.mkdir(parents=True)
    line = (json.dumps(codex_call("2026-05-01T02:00:00Z", 10, 10, 0, 1)) + "\n").encode()
    first = folder / "rollout-0.jsonl"
    first.write_bytes((json.dumps(codex_turn("gpt-6-sol")) + "\n").encode() + line * 200_000)
    for number in range(1, 16):
        os.link(first, folder / f"rollout-{number}.jsonl")


def _alive(group: int) -> bool:
    try:
        os.killpg(group, 0)
    except (ProcessLookupError, PermissionError):
        return False
    return True


@pytest.mark.skipif(sys.platform == "win32", reason="Windows 没有进程组信号")
@pytest.mark.parametrize("presses", [1, 2, 3])
def test_ctrl_c_exits_quickly_however_often_it_is_pressed(tmp_path, presses):
    _slow_records(tmp_path / "codex")
    code = (
        "from cc_stats import cli\n"
        "cli._check_update_hint = lambda: None\n"
        "cli._trigger_background_check = lambda: None\n"
        "if __name__ == '__main__': cli.main(['--receipt', '2026', '--source', 'codex'])\n"
    )
    script = tmp_path / "run.py"
    script.write_text(code, encoding="utf-8")
    env = {**os.environ, "PYTHONPATH": str(ROOT), "CC_STATS_CODEX_HOME": str(tmp_path / "codex")}
    # 自成一个进程组，信号只会发给它自己起的进程，和终端里按 Ctrl-C 一样
    process = subprocess.Popen(
        [sys.executable, str(script)], cwd=tmp_path, env=env, text=True,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True,
    )
    try:
        assert "正在读" in process.stderr.readline()
        time.sleep(0.8)
        for _ in range(presses):
            if process.poll() is None:
                os.killpg(process.pid, signal.SIGINT)
            time.sleep(0.15)
        _, errors = process.communicate(timeout=5)
    finally:
        if process.poll() is None:
            os.killpg(process.pid, signal.SIGKILL)
            process.communicate()
    assert process.returncode == 130
    assert "已取消" in errors and "Traceback" not in errors
    deadline = time.time() + 3
    while _alive(process.pid) and time.time() < deadline:
        time.sleep(0.05)
    assert not _alive(process.pid)
    assert not list(tmp_path.glob("*.html"))
