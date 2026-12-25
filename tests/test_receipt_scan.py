"""年度小票：读记录、去重、跳过坏数据。"""

from __future__ import annotations

import multiprocessing
import shutil
import sqlite3
import time

import pytest

from cc_stats.receipt import readers, scanner, streams
from cc_stats.receipt.scanner import scan
from cc_stats.receipt.summary import summarize
from cc_stats.sources import SourceKind

from .receipt_fixtures import (
    agy_db,
    agy_generation,
    claude_call,
    codex_call,
    codex_event,
    codex_meta,
    codex_turn,
    codex_usage,
    compress,
    refuse_processes_after,
    rollout,
    write_lines,
)


@pytest.fixture(autouse=True)
def homes(tmp_path, monkeypatch):
    """所有数据目录都指到临时目录，绝不碰本机真实记录。"""
    paths = {name: tmp_path / name for name in ("codex", "claude", "agy", "gemini")}
    monkeypatch.setenv("CC_STATS_CODEX_HOME", str(paths["codex"]))
    monkeypatch.setenv("CC_STATS_CLAUDE_PROJECTS_DIR", str(paths["claude"]))
    monkeypatch.setenv("CC_STATS_AGY_HOME", str(paths["agy"]))
    monkeypatch.setenv("CC_STATS_GEMINI_HOME", str(paths["gemini"]))
    monkeypatch.setenv("CC_STATS_CURSOR_STATE_DB", str(tmp_path / "none.vscdb"))
    set_timezone(monkeypatch, "Asia/Shanghai")
    yield paths
    monkeypatch.undo()
    time.tzset()


def set_timezone(monkeypatch, name: str) -> None:
    monkeypatch.setenv("TZ", name)
    time.tzset()


def run(*sources: SourceKind, workers: int = 1):
    return scan(sources or (SourceKind.CODEX, SourceKind.CLAUDE, SourceKind.AGY), workers=workers)


# ── Codex ────────────────────────────────────────────────

def test_codex_fork_copies_are_counted_once_at_earliest_time(homes):
    shared = [
        codex_call("2026-05-01T02:00:00.000Z", 1000, 1000, 400, 50),
        codex_call("2026-05-01T02:01:00.000Z", 3000, 2000, 900, 70),
    ]
    rollout(homes["codex"], "parent", [codex_meta("parent"), codex_turn("gpt-6-sol"), *shared])
    late = [
        codex_call("2026-06-09T02:00:00.000Z", 1000, 1000, 400, 50),
        codex_call("2026-06-09T02:00:00.000Z", 3000, 2000, 900, 70),
    ]
    own = codex_call("2026-06-09T02:05:00.000Z", 3500, 500, 100, 10)
    rollout(homes["codex"], "child", [codex_meta("child"), codex_turn("gpt-6-sol"), *late, own])

    result = summarize(run(SourceKind.CODEX).calls(), 2026)

    assert result.total.calls == 3
    assert result.total.tokens == (1000 + 50) + (2000 + 70) + (500 + 10)
    assert result.months[5].tokens == 1050 + 2070
    assert result.months[6].tokens == 510


def test_codex_copies_must_match_in_both_total_and_last_usage(homes):
    rollout(homes["codex"], "a", [
        codex_turn("gpt-6-sol"),
        codex_call("2026-05-01T02:00:00Z", 1000, 100, 0, 5),
        codex_call("2026-05-01T02:01:00Z", 1100, 100, 0, 5),  # 这次用量一样，累计不同
        codex_event("2026-05-01T02:02:00Z", codex_usage(1100, 0, 5), codex_usage(70, 0, 5)),  # 累计一样，这次不同
    ])
    result = summarize(run(SourceKind.CODEX).calls(), 2026)
    assert (result.total.calls, result.total.tokens) == (3, 105 + 105 + 75)


def test_codex_very_long_sessions_are_not_merged(homes):
    """累计值可以超过单次请求的合理上限，比对时要用原数。"""
    rollout(homes["codex"], "a", [
        codex_turn("gpt-6-sol"),
        codex_call("2026-05-01T02:00:00Z", 3_000_000_000, 100, 0, 5),
        codex_call("2026-05-01T02:01:00Z", 3_000_000_100, 100, 0, 5),
    ])
    assert summarize(run(SourceKind.CODEX).calls(), 2026).total.calls == 2


def test_codex_input_includes_cached_and_cache_write(homes):
    rollout(homes["codex"], "a", [
        codex_meta(), codex_turn("gpt-6-sol"),
        codex_call("2026-05-01T02:00:00Z", 1000, 1000, 400, 50, write=100),
    ])
    total = summarize(run(SourceKind.CODEX).calls(), 2026).total
    assert (total.fresh, total.write, total.read, total.output) == (500, 100, 400, 50)


def test_codex_model_follows_latest_turn_context(homes):
    rollout(homes["codex"], "a", [
        codex_meta(), codex_turn("gpt-5.5"),
        codex_call("2026-05-01T02:00:00Z", 10, 10, 0, 1),
        codex_turn("gpt-6-sol"),
        codex_call("2026-05-01T02:01:00Z", 30, 20, 0, 2),
    ])
    models = summarize(run(SourceKind.CODEX).calls(), 2026).models
    assert models["gpt-5.5"].tokens == 11
    assert models["gpt-6-sol"].tokens == 22


def test_codex_reads_archive_and_zst(homes):
    line = [codex_meta(), codex_turn("gpt-6-sol")]
    rollout(homes["codex"], "live", [*line, codex_call("2026-05-01T02:00:00Z", 10, 10, 0, 1)])
    rollout(homes["codex"], "old", [*line, codex_call("2026-05-02T02:00:00Z", 20, 20, 0, 2)], archived=True)
    compress(rollout(homes["codex"], "zip", [*line, codex_call("2026-05-03T02:00:00Z", 30, 30, 0, 3)], archived=True))
    found = run(SourceKind.CODEX)
    assert summarize(found.calls(), 2026).total.tokens == 11 + 22 + 33
    assert found.skipped_zst == 0


def test_zst_command_is_used_when_stdlib_is_missing(homes, monkeypatch):
    if streams.shutil.which("zstd") is None:
        pytest.skip("本机没有 zstd 命令")
    monkeypatch.setattr(streams, "_stdlib_zstd", lambda: None)
    compress(rollout(homes["codex"], "zip", [
        codex_turn("gpt-6-sol"), codex_call("2026-05-03T02:00:00Z", 30, 30, 0, 3)]))
    assert summarize(run(SourceKind.CODEX).calls(), 2026).total.tokens == 33


def test_zstd_program_lying_in_the_current_folder_is_not_used(monkeypatch):
    monkeypatch.setattr(streams, "_stdlib_zstd", lambda: None)
    monkeypatch.setattr(streams.shutil, "which", lambda _: ".\\zstd.EXE")
    assert streams.zstd_reader() is None


def test_zst_files_are_reported_when_nothing_can_open_them(homes, monkeypatch):
    compress(rollout(homes["codex"], "zip", [codex_call("2026-05-03T02:00:00Z", 30, 30, 0, 3)]))
    rollout(homes["codex"], "live", [codex_turn("gpt-6-sol"), codex_call("2026-05-01T02:00:00Z", 10, 10, 0, 1)])
    monkeypatch.setattr(streams, "_stdlib_zstd", lambda: None)
    monkeypatch.setattr(streams.shutil, "which", lambda _: None)
    found = run(SourceKind.CODEX)
    assert found.skipped_zst == 1
    assert summarize(found.calls(), 2026).total.tokens == 11


@pytest.mark.parametrize("archived", [False, True])
def test_zst_next_to_its_plain_copy_is_not_reported_as_missing(homes, monkeypatch, archived):
    """同一个会话两种格式都在：没压缩的那份读到了，就不能再说压缩的那份没算进去。"""
    lines = [codex_turn("gpt-6-sol"), codex_call("2026-05-01T02:00:00Z", 10, 10, 0, 1)]
    compress(rollout(homes["codex"], "both", lines, archived=archived))
    rollout(homes["codex"], "both", lines)
    compress(rollout(homes["codex"], "zip", [codex_call("2026-05-03T02:00:00Z", 30, 30, 0, 3)]))
    monkeypatch.setattr(streams, "_stdlib_zstd", lambda: None)
    monkeypatch.setattr(streams.shutil, "which", lambda _: None)
    found = run(SourceKind.CODEX)
    assert found.skipped_zst == 1
    assert summarize(found.calls(), 2026).total.tokens == 11


@pytest.mark.parametrize("empty", [True, False])
def test_zst_still_counts_as_missing_when_its_plain_copy_could_not_be_read(homes, monkeypatch, empty):
    """没压缩的那份是空的或者读坏了，会话就没读到，得照样提醒。"""
    lines = [codex_turn("gpt-6-sol"), codex_call("2026-05-01T02:00:00Z", 10, 10, 0, 1)]
    compress(rollout(homes["codex"], "both", lines))
    plain = rollout(homes["codex"], "both", lines)
    if empty:
        plain.write_bytes(b"")
    else:
        broken = scanner._TOOLS[SourceKind.CODEX]._replace(read=lambda *_: 1 / 0)
        monkeypatch.setitem(scanner._TOOLS, SourceKind.CODEX, broken)
    monkeypatch.setattr(streams, "_stdlib_zstd", lambda: None)
    monkeypatch.setattr(streams.shutil, "which", lambda _: None)
    found = run(SourceKind.CODEX)
    assert (found.skipped_zst, found.damaged_files) == (1, 0 if empty else 1)


def test_zst_is_reported_as_missing_when_the_command_cannot_start(homes, monkeypatch):
    """装了 zstd，可系统不让起新进程：没压缩的照算，压缩的说清楚没算进去，不当成文件坏了。"""
    rollout(homes["codex"], "live", [codex_turn("gpt-6-sol"), codex_call("2026-05-01T02:00:00Z", 10, 10, 0, 1)])
    for name in ("a", "b"):
        rollout(homes["codex"], name, ["x"]).rename(homes["codex"] / "sessions" / f"rollout-{name}.jsonl.zst")

    def refuse(*_, **__):
        raise BlockingIOError(35, "Resource temporarily unavailable")

    monkeypatch.setattr(streams, "_stdlib_zstd", lambda: None)
    monkeypatch.setattr(streams.shutil, "which", lambda _: "/opt/fake/zstd")
    monkeypatch.setattr(streams.subprocess, "Popen", refuse)
    refuse_processes_after(monkeypatch, 0)
    found = run(SourceKind.CODEX, workers=3)
    assert (found.skipped_zst, found.damaged_files) == (2, 0)
    assert summarize(found.calls(), 2026).total.tokens == 11


@pytest.mark.parametrize("stdlib", [True, False])
def test_truncated_zst_is_counted_and_does_not_crash(homes, monkeypatch, stdlib):
    if not stdlib:
        monkeypatch.setattr(streams, "_stdlib_zstd", lambda: None)
    if streams.zstd_reader() is None:
        pytest.skip("这个环境没有 zstd")
    path = compress(rollout(homes["codex"], "cut", [
        codex_call(f"2026-05-03T02:00:{i:02d}Z", i, i, 0, i * 7919) for i in range(1, 60)]))
    path.write_bytes(path.read_bytes()[:-40])
    rollout(homes["codex"], "ok", [codex_turn("gpt-6-sol"), codex_call("2026-06-01T02:00:00Z", 7, 7, 0, 1)])
    found = run(SourceKind.CODEX)
    assert found.damaged_files == 1
    assert summarize(found.calls(), 2026).months[6].tokens == 8


def test_bad_lines_and_wrong_types_are_skipped(homes):
    good = codex_call("2026-05-01T02:00:00Z", 10, 10, 0, 1)
    rollout(homes["codex"], "a", [
        codex_turn("gpt-6-sol"),
        '{"type":"event_msg","payload":{"type":"token_count","info":{"last',
        '["token_count"]',
        '{"type":"event_msg","payload":"token_count" }',
        codex_event("2026-05-01T02:00:00Z", None, None),
        {"timestamp": "2026-05-01T02:00:00Z", "type": "event_msg", "payload": {
            "type": "token_count", "info": {"total_token_usage": [], "last_token_usage": "x"}}},
        codex_event("不是时间", codex_usage(5, 0, 5), codex_usage(5, 0, 5)),
        good,
    ])
    found = run(SourceKind.CODEX)
    assert summarize(found.calls(), 2026).total.tokens == 11
    assert found.bad_lines == 1
    assert found.undated == 1


def test_overlong_line_is_dropped_and_the_next_one_still_counts(homes, monkeypatch):
    monkeypatch.setattr(streams, "_MAX_LINE", 1 << 16)
    huge = {**codex_call("2026-05-01T02:00:00Z", 99, 99, 0, 9), "pad": "x" * (1 << 18)}
    rollout(homes["codex"], "a", [
        codex_turn("gpt-6-sol"), huge, codex_call("2026-05-01T02:01:00Z", 10, 10, 0, 1)])
    assert summarize(run(SourceKind.CODEX).calls(), 2026).total.tokens == 11


def test_impossible_token_counts_do_not_poison_the_total(homes):
    rollout(homes["codex"], "a", [
        codex_turn("gpt-6-sol"),
        codex_call("2026-05-01T02:00:00Z", 2**62, 2**62, 0, 1),
        codex_call("2026-05-01T02:01:00Z", 10, 10, 0, 1),
    ])
    assert summarize(run(SourceKind.CODEX).calls(), 2026).total.tokens == 1 + 11


# ── Claude Code ──────────────────────────────────────────

def test_claude_keeps_largest_output_and_earliest_time(homes):
    write_lines(homes["claude"] / "p" / "a.jsonl", [
        claude_call("2026-05-31T15:59:00Z", "m1", out=3),
        claude_call("2026-05-31T16:01:00Z", "m1", out=90),
        claude_call("2026-05-31T16:02:00Z", "m1", out=40),
    ])
    write_lines(homes["claude"] / "p" / "sess" / "subagents" / "b.jsonl", [
        claude_call("2026-06-02T00:00:00Z", "m1", out=90),
        claude_call("2026-06-02T00:00:00Z", "m2", request="req-2", out=1),
    ])
    result = summarize(run(SourceKind.CLAUDE).calls(), 2026)
    assert result.total.calls == 2
    assert result.months[5].output == 90
    assert result.months[6].output == 1


def test_claude_cache_write_lengths_and_fast_reach_the_price(homes):
    million = 1_000_000
    write_lines(homes["claude"] / "p" / "a.jsonl", [
        claude_call("2026-05-01T00:00:00Z", "m1", fresh=0, write_5m=million, write_1h=million, out=0),
        claude_call("2026-06-01T00:00:00Z", "m2", fresh=0, out=million, speed="fast"),
    ])
    months = summarize(run(SourceKind.CLAUDE).calls(), 2026).months
    assert months[5].write == 2 * million
    assert months[5].usd == pytest.approx(5 + 8)  # 5 分钟档 $5，1 小时档 $8
    assert months[6].usd == pytest.approx(2 * 20)


def test_claude_one_hour_part_never_exceeds_the_whole_write(homes):
    line = claude_call("2026-05-01T00:00:00Z", "m1", fresh=0, write_1h=100, out=0)
    line["message"]["usage"]["cache_creation_input_tokens"] = 40
    write_lines(homes["claude"] / "p" / "a.jsonl", [line])
    assert summarize(run(SourceKind.CLAUDE).calls(), 2026).total.tokens == 40


def test_claude_same_message_with_other_request_is_a_new_call(homes):
    write_lines(homes["claude"] / "p" / "a.jsonl", [
        claude_call("2026-05-01T00:00:00Z", "m1", request="r1"),
        claude_call("2026-05-01T00:00:00Z", "m1", request="r2"),
    ])
    assert summarize(run(SourceKind.CLAUDE).calls(), 2026).total.calls == 2


def test_claude_records_without_ids_are_not_merged(homes):
    no_id = [claude_call(f"2026-05-01T00:0{i}:00Z", None, request=None) for i in range(3)]
    write_lines(homes["claude"] / "p" / "a.jsonl", no_id)
    write_lines(homes["claude"] / "p" / "b.jsonl", no_id)
    assert summarize(run(SourceKind.CLAUDE).calls(), 2026).total.calls == 6


def test_claude_ignores_synthetic_messages_and_stats_cache(homes):
    write_lines(homes["claude"] / "p" / "a.jsonl", [
        claude_call("2026-05-01T00:00:00Z", "m1", model="<synthetic>"),
        claude_call("2026-05-01T00:00:00Z", "m2", model="claude-opus-5-5"),
    ])
    write_lines(homes["claude"] / "p" / "stats-cache.json", [{"tokens": 999999}])
    assert summarize(run(SourceKind.CLAUDE).calls(), 2026).total.calls == 1


def test_claude_line_with_broken_bytes_is_still_read(homes):
    path = write_lines(homes["claude"] / "p" / "a.jsonl", [
        claude_call("2026-05-01T00:00:00Z", "m1", out=5)])
    path.write_bytes(path.read_bytes().replace("编造".encode(), b"\xff\xfe"))
    assert summarize(run(SourceKind.CLAUDE).calls(), 2026).total.output == 5


# ── Antigravity ──────────────────────────────────────────

MAY_1 = 1777600800  # 2026-05-01 02:00 UTC


def _wal_database(homes, *, crashed: bool):
    """最后一条记录还在 -wal 里没合并的数据库。crashed：程序崩了，-shm 没了。"""
    live = agy_db(homes["agy"].parent / "making", "c1", {1: MAY_1}, [agy_generation(1, "r1", fresh=5, read=1, out=1)])
    writer = sqlite3.connect(live)
    writer.execute("PRAGMA journal_mode=WAL")
    writer.execute("INSERT INTO gen_metadata VALUES (1, ?, 1)", (agy_generation(1, "r2", fresh=30, read=1, out=1),))
    writer.commit()
    folder = homes["agy"] / "conversations"
    folder.mkdir(parents=True)
    for tail in ("", "-wal") if crashed else ("", "-wal", "-shm"):
        shutil.copy(f"{live}{tail}", folder)
    writer.close()
    return folder


@pytest.mark.parametrize("crashed", [True, False])
def test_antigravity_unmerged_records_are_read_without_touching_the_folder(homes, crashed):
    folder = _wal_database(homes, crashed=crashed)
    before = {p.name: p.read_bytes() for p in folder.iterdir() if not p.name.endswith("-shm")}
    names = sorted(p.name for p in folder.iterdir())
    assert summarize(run(SourceKind.AGY).calls(), 2026).total.tokens == 7 + 32
    assert sorted(p.name for p in folder.iterdir()) == names
    assert {name: (folder / name).read_bytes() for name in before} == before


def test_antigravity_merged_wal_database_leaves_no_new_files(homes):
    path = agy_db(homes["agy"], "c1", {1: MAY_1}, [agy_generation(1, "r1", fresh=5, read=1, out=1)])
    writer = sqlite3.connect(path)
    writer.execute("PRAGMA journal_mode=WAL")
    writer.close()
    assert summarize(run(SourceKind.AGY).calls(), 2026).total.tokens == 7
    assert [p.name for p in path.parent.iterdir()] == ["c1.db"]


def test_antigravity_reads_usage_and_step_time(homes):
    agy_db(homes["agy"], "c1", {1: MAY_1, 5: MAY_1 + 40 * 86400}, [
        agy_generation(1, "r1", fresh=100, read=50, out=7),
        agy_generation(5, "r2", fresh=10, read=5, out=1),
        agy_generation(9, "r3", fresh=1, read=1, out=1),  # 没有对应步骤，沿用上一条时间
    ])
    result = summarize(run(SourceKind.AGY).calls(), 2026)
    assert result.months[5].tokens == 157
    assert result.months[6].tokens == 16 + 3
    assert (result.total.fresh, result.total.read, result.total.output) == (111, 56, 9)


def test_antigravity_copies_are_counted_once_and_broken_db_is_skipped(homes):
    one = agy_generation(1, "r1", fresh=100, read=50, out=7)
    agy_db(homes["agy"], "c1", {1: MAY_1}, [one])
    agy_db(homes["agy"], "c2", {1: MAY_1 + 60}, [one])
    (homes["agy"] / "conversations" / "broken.db").write_bytes(b"not a database" * 100)
    before = sorted(p.name for p in (homes["agy"] / "conversations").iterdir())
    found = run(SourceKind.AGY)
    assert summarize(found.calls(), 2026).total.calls == 1
    assert found.damaged_files == 1
    # 只读：不能在用户目录里留下 -wal / -shm 之类的新文件
    assert sorted(p.name for p in (homes["agy"] / "conversations").iterdir()) == before


@pytest.mark.parametrize("seconds", [MAY_1 * 1000, 2**63, 5])
def test_antigravity_impossible_step_time_is_counted_as_undated(homes, seconds):
    agy_db(homes["agy"], "bad", {1: seconds}, [agy_generation(1, "r1", fresh=1, read=1, out=1)])
    agy_db(homes["agy"], "ok", {1: MAY_1}, [agy_generation(1, "r2", fresh=5, read=1, out=1)])
    found = run(SourceKind.AGY)
    assert summarize(found.calls(), 2026).total.tokens == 7
    assert (found.undated, found.damaged_files) == (1, 0)


@pytest.mark.parametrize("junk", ["一段文字", 5, 1.5])
def test_antigravity_wrong_column_types_are_skipped(homes, junk):
    path = agy_db(homes["agy"], "c1", {1: MAY_1}, [agy_generation(1, "r1", fresh=5, read=1, out=1)])
    with sqlite3.connect(path) as connection:
        connection.execute("INSERT INTO steps VALUES (2, ?, ?)", (junk, b"x"))
        connection.execute("INSERT INTO gen_metadata VALUES (9, ?, 1)", (junk,))
    connection.close()
    found = run(SourceKind.AGY)
    assert summarize(found.calls(), 2026).total.tokens == 7
    assert found.damaged_files == 0


def test_one_file_failing_in_any_way_does_not_stop_the_rest(homes, monkeypatch):
    write_lines(homes["claude"] / "p" / "a.jsonl", [claude_call("2026-05-01T00:00:00Z", "m1", fresh=10, out=5)])
    write_lines(homes["claude"] / "p" / "b.jsonl", [claude_call("2026-05-01T00:00:00Z", "m2")])
    real = readers.open_records

    def flaky(path):
        if path.name == "b.jsonl":
            raise RuntimeError("没料到的错误")
        return real(path)

    monkeypatch.setattr(readers, "open_records", flaky)
    found = run(SourceKind.CLAUDE)
    assert found.damaged_files == 1
    assert summarize(found.calls(), 2026).total.tokens == 15


# ── 时间与空数据 ─────────────────────────────────────────

@pytest.mark.parametrize("moment", [
    "9999-12-31T23:59:59Z", "0001-01-01T00:00:00Z", "0001-01-01T00:00:00+14:00", "1970-01-01T00:00:00Z"])
def test_impossible_dates_are_counted_not_fatal(homes, moment):
    write_lines(homes["claude"] / "p" / "a.jsonl", [
        claude_call(moment, "m1"), claude_call("2026-05-01T00:00:00Z", "m2")])
    found = run(SourceKind.CLAUDE)
    assert summarize(found.calls(), 2026).total.calls == 1
    assert found.undated == 1


@pytest.mark.parametrize("zone,year,hour", [("Asia/Shanghai", 2026, 0), ("America/Los_Angeles", 2025, 8)])
def test_year_and_hour_use_local_timezone(homes, monkeypatch, zone, year, hour):
    set_timezone(monkeypatch, zone)
    write_lines(homes["claude"] / "p" / "a.jsonl", [claude_call("2025-12-31T16:30:00.000Z", "m1")])
    calls = run(SourceKind.CLAUDE)
    other = 2025 if year == 2026 else 2026
    assert summarize(calls.calls(), other).total.calls == 0
    result = summarize(calls.calls(), year)
    assert result.total.calls == 1
    assert result.hours[hour].calls == 1


def test_event_belongs_to_the_year_of_its_earliest_copy(homes):
    write_lines(homes["claude"] / "p" / "a.jsonl", [
        claude_call("2025-06-01T00:00:00Z", "m1", out=5),
        claude_call("2026-06-01T00:00:00Z", "m1", out=5),
    ])
    calls = run(SourceKind.CLAUDE)
    assert summarize(calls.calls(), 2026).total.calls == 0
    assert summarize(calls.calls(), 2025).total.calls == 1


def test_no_records_at_all(homes):
    found = run()
    assert (found.files, found.damaged_files) == (0, 0)
    assert summarize(found.calls(), 2026).total.calls == 0


def test_process_pool_gives_the_same_answer(homes):
    for i in range(12):
        rollout(homes["codex"], f"s{i}", [
            codex_meta(f"s{i}"), codex_turn("gpt-6-sol"),
            codex_call("2026-05-01T02:00:00Z", 1000, 1000, 400, 50),
            codex_call(f"2026-05-02T02:00:{i:02d}Z", 5000 + i, 100 + i, 0, 5),
        ])
    one = summarize(run(SourceKind.CODEX, workers=1).calls(), 2026)
    many = summarize(run(SourceKind.CODEX, workers=3).calls(), 2026)
    assert one.total.calls == many.total.calls == 13
    assert one.total.tokens == many.total.tokens
    assert one.total.usd == pytest.approx(many.total.usd)
    assert one.longest_session_tokens == many.longest_session_tokens


@pytest.mark.parametrize("started", [0, 2])
def test_scan_reads_everything_itself_when_no_process_can_start(homes, monkeypatch, started):
    """一个都起不了，或者起了几个之后到了上限，都改成自己读，结果一样。"""
    for i in range(6):
        rollout(homes["codex"], f"s{i}", [
            codex_turn("gpt-6-sol"), '{"payload":{"type":"token_count","info":{"last',
            codex_call("2026-05-01T02:00:00Z", 10 + i, 10 + i, 0, 1)])
    expected = run(SourceKind.CODEX, workers=1)
    before = set(multiprocessing.active_children())
    refuse_processes_after(monkeypatch, started)
    seen = []
    found = scan((SourceKind.CODEX,), workers=4, progress=lambda done, total: seen.append((done, total)))
    assert summarize(found.calls(), 2026).total == summarize(expected.calls(), 2026).total
    assert (found.files, found.bad_lines, found.damaged_files) == (6, 6, 0)
    assert len(seen) == 6 and seen[-1][0] == seen[-1][1]
    assert set(multiprocessing.active_children()) == before


def test_progress_reaches_the_end(homes):
    write_lines(homes["claude"] / "p" / "a.jsonl", [claude_call("2026-05-01T00:00:00Z", "m1")])
    seen = []
    scan((SourceKind.CLAUDE,), workers=1, progress=lambda done, total: seen.append((done, total)))
    done, total = seen[-1]
    assert done == total > 0
