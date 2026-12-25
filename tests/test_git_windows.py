"""一个仓库只跑一次 git log，结果和逐个会话去查的一样。"""

from __future__ import annotations

import os
import subprocess
from datetime import datetime, timedelta, timezone

from cc_stats import analyzer
from cc_stats.analyzer import SessionStats, _collect_git_stats, attach_git_stats

START = datetime(2026, 5, 1, 10, tzinfo=timezone.utc)


def _git(repo, *args, when=None):
    env = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull}
    if when:
        env |= {"GIT_AUTHOR_DATE": when.isoformat(), "GIT_COMMITTER_DATE": when.isoformat()}
    identity = ["-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false"]
    subprocess.run(["git", *identity, *args], cwd=repo, check=True, env=env, capture_output=True)


def _repo(path):
    path.mkdir()
    _git(path, "init", "-q")
    for hour in range(6):
        (path / f"f{hour}.py").write_text("x\n" * (hour + 1))
        _git(path, "add", ".")
        message = f"第 {hour} 次" + ("\n\nCo-Authored-By: Claude <noreply@example.invalid>" if hour % 2 else "")
        _git(path, "commit", "-q", "-m", message, when=START + timedelta(hours=hour))
    return path


def _session(repo, first, last):
    return SessionStats(
        session_id=f"{first}-{last}", project_path=str(repo),
        start_time=START + timedelta(hours=first), end_time=START + timedelta(hours=last))


def test_batched_windows_match_one_by_one(tmp_path, monkeypatch):
    repos = [_repo(tmp_path / name) for name in ("a", "b")]
    windows = [(0, 0.5), (0, 2), (1.5, 3), (4.99, 5), (7, 9)]
    sessions = [_session(repo, *window) for repo in repos for window in windows]
    expected = [_collect_git_stats(s.project_path, s.start_time, s.end_time) for s in sessions]
    assert [e.commit_count for e in expected[:5]] == [1, 3, 2, 1, 0]

    runs = []
    real = subprocess.run
    monkeypatch.setattr(analyzer.subprocess, "run", lambda *a, **k: runs.append(k["cwd"]) or real(*a, **k))
    attached = attach_git_stats(sessions)
    assert sorted(runs) == sorted(map(str, repos))
    for stats, git in zip(attached, expected):
        assert stats.git_available == (git.commit_count > 0)
        assert (stats.git_commit_count, stats.git_total_added, stats.git_total_removed) == (
            git.commit_count, git.total_added, git.total_removed)
        assert (stats.git_ai_commit_count, stats.git_ai_added) == (git.ai_commit_count, git.ai_added)
        assert stats.git_lines_by_lang == git.lines_by_lang


def test_a_repo_too_big_for_one_log_falls_back_to_short_windows(tmp_path, monkeypatch):
    repo = _repo(tmp_path / "big")
    sessions = [_session(repo, *window) for window in [(0, 0.5), (0.4, 1), (4.99, 5)]]
    expected = [stats.git_commit_count for stats in attach_git_stats(sessions)]
    assert expected == [1, 1, 1]
    runs = []
    real = subprocess.run

    def slow_for_long_spans(*args, **options):
        runs.append(args)
        if len(runs) == 1:
            raise subprocess.TimeoutExpired("git", options["timeout"])
        return real(*args, **options)

    monkeypatch.setattr(analyzer.subprocess, "run", slow_for_long_spans)
    assert [stats.git_commit_count for stats in attach_git_stats(sessions)] == expected
    assert len(runs) == 3, "重叠的时间段合成一段再查"


def test_sessions_without_a_repo_or_time_are_left_alone(tmp_path):
    plain = _session(tmp_path, 0, 1)
    timeless = SessionStats(session_id="x", project_path=str(_repo(tmp_path / "a")))
    assert attach_git_stats([plain, timeless]) == [plain, timeless]
