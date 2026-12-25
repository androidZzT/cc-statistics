"""Codex 归档记录：两个目录、两种格式都读，被子 agent 和分叉抄走的用量只算一次。"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path

import pytest

import cc_stats.cli as cli
from cc_stats import batches, codex_files, codex_stats, sources, zstd_heads
from cc_stats.analyzer import merge_stats
from cc_stats.codex_files import find_rollouts, read_heads, relatives_of, unread_archives
from cc_stats.codex_stats import analyze_rollouts
from cc_stats.receipt import streams, workers
from cc_stats.receipt.scanner import scan
from cc_stats.reporter import generate_report
from cc_stats.sources import (
    SourceKind,
    collect_session_files,
    collect_session_files_by_keyword,
    list_projects,
    parse_file,
)
from cc_stats_web import server
from .receipt_fixtures import codex_call, codex_meta, codex_turn, compress, rollout, write_lines


@pytest.fixture
def home(tmp_path, monkeypatch) -> Path:
    for name, folder in {
        "CC_STATS_CODEX_HOME": "codex",
        "CC_STATS_CLAUDE_PROJECTS_DIR": "claude",
        "CC_STATS_GEMINI_HOME": "gemini",
        "CC_STATS_AGY_HOME": "agy",
        "CC_STATS_CURSOR_STATE_DB": "cursor/state.vscdb",
    }.items():
        monkeypatch.setenv(name, str(tmp_path / folder))
    monkeypatch.setattr(cli, "_check_update_hint", lambda: None)
    monkeypatch.setattr(cli, "_trigger_background_check", lambda: None)
    codex_files._HEADS.clear()
    return tmp_path / "codex"


def meta(session: str, cwd: str, *, forked: str | None = None, parent: str | None = None) -> dict:
    record = codex_meta(session, cwd)
    links = {"forked_from_id": forked, "parent_thread_id": parent}
    return {**record, "payload": {**record["payload"], **{k: v for k, v in links.items() if v}}}


def user_text(text: str, ts: str = "2026-05-01T01:00:00.000Z") -> dict:
    content = [{"type": "input_text", "text": text}]
    return {"timestamp": ts, "type": "response_item", "payload": {"type": "message", "role": "user", "content": content}}


def tool_output(size: int) -> str:
    """和真实记录一样紧凑的一行工具输出。"""
    record = {
        "timestamp": "2026-05-01T01:00:00.000Z",
        "ordinal": 7,
        "type": "response_item",
        "payload": {"type": "function_call_output", "output": "x" * size},
    }
    return json.dumps(record, separators=(",", ":"))


def total(stats) -> int:
    return stats.token_usage.total


def family(home: Path) -> dict[str, Path]:
    """父会话两次调用；分叉和子 agent 各把它们抄一遍（时间是抄的那一刻），再各加一次自己的。"""
    one = codex_call("2026-05-01T01:00:00.000Z", 100, 100, 40, 10)
    two = codex_call("2026-05-01T01:05:00.000Z", 300, 200, 80, 20)
    copied = "2026-05-02T09:00:00.000Z"
    return {
        "parent": compress(rollout(home, "parent", [
            meta("parent", "/work/app"), codex_turn("gpt-6-sol"), one, two, user_text("好", "2026-05-01T01:06:00.000Z"),
        ], archived=True)),
        "fork": compress(rollout(home, "fork", [
            meta("fork", "/work/app", forked="parent"), meta("parent", "/work/app"), codex_turn("gpt-6-luna"),
            {**one, "timestamp": copied}, {**two, "timestamp": copied},
            codex_call("2026-05-02T09:10:00.000Z", 700, 400, 0, 40), user_text("好", "2026-05-02T09:11:00.000Z"),
        ])),
        "agent": rollout(home, "agent", [
            meta("agent", "/work/app", parent="parent"), codex_turn("gpt-6-luna"),
            {**one, "timestamp": copied},
            codex_call("2026-05-02T09:20:00.000Z", 1500, 800, 0, 80), user_text("好", "2026-05-02T09:21:00.000Z"),
        ]),
    }


OWN = {"parent": 110 + 220, "fork": 440, "agent": 880}


# ── 找文件 ───────────────────────────────────────────────

def test_both_folders_and_both_formats_are_found(home):
    live = rollout(home, "a", [meta("a", "/work/app")])
    packed = compress(rollout(home, "b", [meta("b", "/work/app")]))
    archived = compress(rollout(home, "c", [meta("c", "/work/app")], archived=True))
    archived_plain = rollout(home, "d", [meta("d", "/work/app")], archived=True)
    assert set(find_rollouts(home)) == {live, packed, archived, archived_plain}
    assert set(collect_session_files("codex")) == {live, packed, archived, archived_plain}


def test_a_session_in_both_formats_counts_once(home):
    lines = [meta("a", "/work/app"), codex_call("2026-05-01T01:00:00.000Z", 100, 100, 0, 10)]
    compress(rollout(home, "a", lines))
    live = rollout(home, "a", lines)
    compress(rollout(home, "a", lines, archived=True))
    assert find_rollouts(home) == [live]


def test_archives_are_filtered_by_project_and_listed(home):
    mine = compress(rollout(home, "a", [meta("a", "/work/app")], archived=True))
    compress(rollout(home, "b", [meta("b", "/work/other")]))
    assert collect_session_files("codex", project_dir=Path("/work/app")) == [mine]
    assert {(p.key, p.session_count) for p in list_projects("codex")} == {("/work/app", 1), ("/work/other", 1)}
    assert server._collect_session_files("/work/app", source="codex") == [mine]


def test_keyword_looks_inside_archives(home):
    by_text = compress(rollout(home, "a", [meta("a", "/work/one"), user_text("帮我修 Needle 那个问题")], archived=True))
    by_project = compress(rollout(home, "b", [meta("b", "/work/needle-app")]))
    compress(rollout(home, "c", [meta("c", "/work/two"), tool_output(50).replace("x" * 50, "needle")]))
    assert set(collect_session_files_by_keyword("needle", "codex")) == {by_text, by_project}


# ── 只看开头 ─────────────────────────────────────────────

def test_heads_do_not_read_the_rest(home):
    path = compress(rollout(home, "a", [meta("a", "/work/app", forked="z"), tool_output(3_000_000)]))
    path.write_bytes(path.read_bytes()[:-40])  # 尾巴坏了也认得出会话和项目
    head = read_heads([path])[path]
    assert (head.session, head.project, head.relatives) == ("a", "/work/app", ("z",))


def test_heads_through_the_command_match_the_standard_library(home, monkeypatch):
    exe = streams.shutil.which("zstd")
    if exe is None:
        pytest.skip("本机没有 zstd 命令")
    long_meta = meta("long", "/work/long")
    long_meta["payload"]["base_instructions"] = os.urandom(300_000).hex()  # 首行比一个压缩块还长
    paths = [compress(rollout(home, f"s{i}", [meta(f"s{i}", f"/work/{i}"), tool_output(200_000)])) for i in range(5)]
    paths.append(compress(rollout(home, "long", [long_meta])))
    broken = home / "archived_sessions" / "rollout-2026-05-01T00-00-00-broken.jsonl.zst"
    broken.parent.mkdir(parents=True, exist_ok=True)
    broken.write_bytes(b"not zstd at all")
    expected = read_heads([*paths, broken])
    assert expected[paths[5]].project == "/work/long"

    codex_files._HEADS.clear()
    runs: list[list[str]] = []
    real_run = subprocess.run
    monkeypatch.setattr(codex_files, "zstd_reader", lambda: exe)
    monkeypatch.setattr(streams, "zstd_reader", lambda: exe)
    monkeypatch.setattr(zstd_heads.subprocess, "run", lambda *a, **k: runs.append(a[0]) or real_run(*a, **k))
    assert read_heads([*paths, broken]) == expected
    assert len(runs) == 1, "一批文件只该起一个进程"


def test_one_corrupt_beginning_does_not_cost_a_process_per_file(home, monkeypatch):
    exe = shutil.which("zstd")
    if exe is None:
        pytest.skip("本机没有 zstd 命令")
    paths = [compress(rollout(home, f"s{i}", [meta(f"s{i}", "/work/app")])) for i in range(9)]
    raw = bytearray(paths[1].read_bytes())
    start = zstd_heads._header_size(raw) + 3
    raw[start:] = b"\xff" * (len(raw) - start)
    paths[1].write_bytes(raw)
    runs = []
    real_run = subprocess.run
    monkeypatch.setattr(codex_files, "zstd_reader", lambda: exe)
    monkeypatch.setattr(streams, "zstd_reader", lambda: exe)
    monkeypatch.setattr(zstd_heads.subprocess, "run", lambda *a, **k: runs.append(a[0]) or real_run(*a, **k))
    monkeypatch.setattr(codex_files, "_read_head", lambda path: runs.append(path) or codex_files.Head())
    heads = read_heads(paths)
    assert [heads[path].session for path in paths] == ["s0", "", *(f"s{i}" for i in range(2, 9))]
    assert len(runs) == 3, "坏的那个之后接着批量解，只有坏的单独再试"


# ── 去重 ─────────────────────────────────────────────────

def test_copied_usage_counts_once_on_the_earliest_session(home):
    files = family(home)
    batch = analyze_rollouts(collect_session_files("codex"))
    assert {name: total(batch.stats[path]) for name, path in files.items()} == OWN
    parent, fork = batch.stats[files["parent"]], batch.stats[files["fork"]]
    assert list(parent.token_by_date) == ["2026-05-01"]
    assert list(fork.token_by_model) == ["gpt-6-luna"] and fork.token_by_model["gpt-6-luna"].total == 440
    assert sum(u.total for u in fork.token_by_date.values()) == 440
    assert sum(u.total for u in fork.token_by_minute.values()) == 440
    assert sum(p["token_count"] for p in fork.coding_rhythm.values()) == 440


def test_same_total_as_the_receipt(home):
    family(home)
    batch = analyze_rollouts(collect_session_files("codex"))
    ledger = scan([SourceKind.CODEX], workers=1).ledgers[SourceKind.CODEX]
    assert total(merge_stats(list(batch.stats.values()))) == sum(call.tokens for call in ledger.calls())


def test_one_session_alone_still_knows_what_it_copied(home):
    files = family(home)
    assert set(relatives_of([files["fork"]], find_rollouts(home))) == {files["parent"], files["agent"]}
    batch = analyze_rollouts([files["fork"]])
    assert list(batch.stats) == [files["fork"]]
    assert total(batch.stats[files["fork"]]) == OWN["fork"]


def test_another_copy_of_the_same_session_does_not_take_its_usage(home, tmp_path):
    """按路径打开一个文件时，同一个会话的另一份不能把用量抢走，不然显示成 0。"""
    lines = [meta("a", "/work/app"), codex_call("2026-05-01T01:00:00.000Z", 100, 100, 0, 10)]
    packed = compress(rollout(home, "a", lines))
    rollout(home, "a", lines)
    same_name, renamed = tmp_path / packed.name, tmp_path / "rollout-copy.jsonl.zst"
    for copy in (same_name, renamed):
        copy.write_bytes(packed.read_bytes())
    for opened in (packed, same_name, renamed):
        assert total(analyze_rollouts([opened]).stats[opened]) == 110, opened


def test_missing_parent_leaves_the_copy_on_the_earliest_sibling(home):
    files = family(home)
    files["parent"].unlink()
    batch = analyze_rollouts(collect_session_files("codex"))
    assert sum(map(total, batch.stats.values())) == sum(OWN.values())


def test_repeated_event_inside_one_file_counts_once(home):
    event = codex_call("2026-05-01T01:00:00.000Z", 100, 100, 40, 10)
    path = rollout(home, "a", [
        meta("a", "/work/app"), event, codex_call("2026-05-01T01:01:00.000Z", 50, 50, 0, 5),
        {**event, "timestamp": "2026-05-01T01:02:00.000Z"},
    ])
    assert total(analyze_rollouts([path]).stats[path]) == 110 + 55


def test_cache_writes_are_kept_apart(home):
    path = rollout(home, "a", [meta("a", "/work/app"), codex_call("2026-05-01T01:00:00.000Z", 100, 100, 40, 10, 25)])
    usage = analyze_rollouts([path]).stats[path].token_usage
    assert (usage.input_tokens, usage.cache_creation_input_tokens, usage.cache_read_input_tokens) == (35, 25, 40)


def test_usage_belongs_to_the_day_it_happened(home):
    """回答在午夜前写完，用量记录在午夜后：按用量自己的时间归日，和小票一致。"""
    noon = datetime(2026, 5, 1, 12, tzinfo=timezone.utc)
    later = noon.replace(day=3)
    path = rollout(home, "a", [
        meta("a", "/work/app"),
        {"timestamp": noon.isoformat(), "type": "event_msg", "payload": {"type": "agent_message", "message": "好"}},
        codex_call(later.isoformat(), 100, 100, 0, 10),
    ])
    stats = analyze_rollouts([path]).stats[path]
    assert list(stats.token_by_date) == [later.astimezone().strftime("%Y-%m-%d")]
    assert stats.end_time == noon, "用量记录不算一次活动，不能拉长时长"


def test_workers_and_single_process_agree(home, monkeypatch):
    family(home)
    paths = collect_session_files("codex")
    alone = analyze_rollouts(paths)
    monkeypatch.setattr(batches, "_SMALL_BATCH_BYTES", 0)
    assert analyze_rollouts(paths) == alone


# ── 读不了、读坏了 ───────────────────────────────────────

def test_a_worker_that_cannot_start_falls_back_to_reading_here(home, monkeypatch):
    family(home)
    monkeypatch.setattr(batches, "_SMALL_BATCH_BYTES", 0)
    monkeypatch.setattr(batches, "_SPARE_CORES", -8)

    def refuse(*_args):
        raise BlockingIOError("进程数到上限了")

    monkeypatch.setattr(workers, "_hire", refuse)
    batch = analyze_rollouts(collect_session_files("codex"))
    assert sum(map(total, batch.stats.values())) == sum(OWN.values())


def test_without_zstd_the_gap_is_announced(home, monkeypatch, capsys):
    family(home)
    monkeypatch.setattr(codex_files, "zstd_reader", lambda: None)
    assert unread_archives(home) == 2
    cli.main(["--all", "--source", "codex"])
    assert "有 2 个压缩记录没读到，装 zstd 后可读" in capsys.readouterr().err
    assert server._get_dashboard_payload(source="codex")["unread_archives"] == 2


def test_everything_compressed_and_no_zstd_is_not_silence(home, monkeypatch, capsys):
    compress(rollout(home, "a", [meta("a", "/work/app")], archived=True))
    monkeypatch.setattr(codex_files, "zstd_reader", lambda: None)
    with pytest.raises(SystemExit):
        cli.main(["--all", "--source", "codex"])
    assert "有 1 个压缩记录没读到，装 zstd 后可读" in capsys.readouterr().err


def test_no_gap_no_notice(home, capsys):
    family(home)
    cli.main(["--all", "--source", "codex"])
    assert capsys.readouterr().err == ""


def test_a_damaged_archive_keeps_what_was_read(home):
    calls = [codex_call(f"2026-05-01T01:{i:02}:00.000Z", 100 * i, 100, 0, 10) for i in range(1, 9)]
    lines = [meta("a", "/work/app")]
    for call in calls:
        lines += [call, tool_output(1) .replace('"x"', json.dumps(os.urandom(120_000).hex()))]
    broken = compress(rollout(home, "a", lines))
    broken.write_bytes(broken.read_bytes()[:-200_000])
    fine = compress(rollout(home, "b", [meta("b", "/work/app"), codex_call("2026-05-01T03:00:00.000Z", 7, 7, 0, 1)]))
    batch = analyze_rollouts([broken, fine])
    assert batch.damaged == 1
    assert 0 < total(batch.stats[broken]) < 8 * 110
    assert total(batch.stats[fine]) == 8


def test_garbage_lines_do_not_break_a_session(home):
    path = rollout(home, "a", [
        meta("a", "/work/app"), "{oops", "[1, 2]", "null", '{"type": "event_msg", "payload": 3}',
        {"timestamp": {"odd": 1}, "type": "event_msg", "payload": {"type": "user_message", "message": "嗨"}},
        codex_call("2026-05-01T01:00:00.000Z", 100, 100, 0, 10),
    ])
    assert total(analyze_rollouts([path]).stats[path]) == 110


# ── 各个入口用的是同一份数 ───────────────────────────────

def test_every_entrance_reports_the_same_tokens(home, capsys):
    family(home)
    cli.main(["--all", "--source", "codex"])
    assert f"{sum(OWN.values()) / 1000:.1f}K" in capsys.readouterr().out
    payload = server._get_dashboard_payload(source="codex", period="all")
    assert payload["stats"]["token_usage"]["total"] == sum(OWN.values())
    one = server._get_dashboard_payload(project_dir_name="/work/app", source="codex", period="all")
    assert one["stats"]["token_usage"]["total"] == sum(OWN.values())


def test_since_does_not_blame_a_recent_fork_for_old_usage(home, capsys):
    files = family(home)
    old, recent = (datetime(2026, 5, d, tzinfo=timezone.utc).timestamp() for d in (1, 3))
    os.utime(files["parent"], (old, old))
    for name in ("fork", "agent"):
        os.utime(files[name], (recent, recent))
    loaded = cli.load_session_stats(
        collect_session_files("codex"), since=datetime(2026, 5, 2, tzinfo=timezone.utc))
    assert {item.path: total(item.stats) for item in loaded.items} == {
        files["fork"]: OWN["fork"], files["agent"]: OWN["agent"]}


def test_weekly_report_reads_archives(home):
    now = datetime.now(timezone.utc)
    stamp = now.strftime("%Y-%m-%dT%H:%M:%S.000Z")
    compress(rollout(home, "a", [meta("a", "/work/app"), codex_turn("gpt-6-luna"), user_text("嗨", stamp),
                                 codex_call(stamp, 4000, 4000, 0, 321)], archived=True))
    assert "4.3K" in generate_report("week", source=SourceKind.CODEX)


def test_an_archive_can_be_opened_by_path(home, capsys):
    path = compress(rollout(home, "a", [meta("a", "/work/app"), codex_call("2026-05-01T01:00:00.000Z", 9, 9000, 0, 100)]))
    cli.main([str(path)])
    assert "9.1K" in capsys.readouterr().out


def test_last_n_counts_archives_too(home, capsys):
    for i in range(3):
        path = compress(rollout(home, f"s{i}", [
            meta(f"s{i}", "/work/app"), codex_call(f"2026-05-01T0{i}:00:00.000Z", i, 1000 * (i + 1), 0, 0)]))
        os.utime(path, (1000 + i, 1000 + i))
    cli.main(["--all", "--source", "codex", "--last", "2"])
    assert "5.0K" in capsys.readouterr().out


def test_web_does_not_reread_unchanged_archives(home, monkeypatch):
    family(home)
    read: list[str] = []
    real = codex_stats.parse_codex_jsonl
    monkeypatch.setattr(codex_stats, "parse_codex_jsonl", lambda p, **k: read.append(p.name) or real(p, **k))
    server._analyze_session_files(collect_session_files("codex"))
    assert len(read) == 3
    fresh = write_lines(home / "sessions/2026/05/03/rollout-2026-05-03T00-00-00-new.jsonl", [meta("new", "/work/app")])
    server._analyze_session_files(collect_session_files("codex"))
    assert read[3:] == [fresh.name]


def test_switching_models_takes_effect_on_the_next_turn(home):
    switched = {"timestamp": "2026-05-01T01:01:00.000Z", "type": "event_msg", "payload": {
        "type": "thread_settings_applied", "thread_settings": {"model": "gpt-6-luna"}}}
    path = rollout(home, "a", [
        meta("a", "/work/app"), codex_turn("gpt-6-sol"),
        codex_call("2026-05-01T01:00:30.000Z", 100, 100, 0, 10), switched,
        codex_call("2026-05-01T01:02:00.000Z", 300, 200, 0, 20), codex_turn("gpt-6-luna"),
        codex_call("2026-05-01T01:03:00.000Z", 700, 400, 0, 40),
    ])
    models = analyze_rollouts([path]).stats[path].token_by_model
    assert {name: usage.total for name, usage in models.items()} == {"gpt-6-sol": 330, "gpt-6-luna": 440}


def test_listing_projects_does_not_read_whole_conversations(home, monkeypatch):
    claude = home.parent / "claude" / "-work-app"
    said = {"type": "user", "timestamp": "2026-05-01T01:00:00.000Z", "message": {"role": "user", "content": "好"}}
    path = write_lines(claude / "one.jsonl", [{"type": "summary", "cwd": "/no"}, "坏行", said, {**said, "cwd": "/work/app"}])
    compress(rollout(home, "a", [meta("a", "/work/app")], archived=True))
    assert parse_file(path).project_path == "/work/app"
    monkeypatch.setattr(sources, "parse_sessions", lambda path: pytest.fail(f"整段读了 {path}"))
    assert [(p.source.value, p.display_name) for p in list_projects()] == [("claude", "/work/app"), ("codex", "/work/app")]
    assert set(server._collect_session_files("/work/app")) == {path, *collect_session_files("codex")}
