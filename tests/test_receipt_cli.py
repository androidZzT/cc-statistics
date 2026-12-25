"""cc-stats --receipt 命令。"""

from __future__ import annotations

import time
from datetime import date

import pytest

from cc_stats import cli
from cc_stats.receipt import command, streams
from cc_stats.receipt.workers import WorkerLost

from .receipt_fixtures import claude_call, codex_call, codex_turn, compress, rollout, write_lines

THIS_YEAR = date.today().year


@pytest.fixture(autouse=True)
def sandbox(tmp_path, monkeypatch):
    monkeypatch.setenv("CC_STATS_CODEX_HOME", str(tmp_path / "codex"))
    monkeypatch.setenv("CC_STATS_CLAUDE_PROJECTS_DIR", str(tmp_path / "claude"))
    monkeypatch.setenv("CC_STATS_AGY_HOME", str(tmp_path / "agy"))
    monkeypatch.setenv("CC_STATS_GEMINI_HOME", str(tmp_path / "gemini"))
    monkeypatch.setenv("CC_STATS_CURSOR_STATE_DB", str(tmp_path / "none.vscdb"))
    monkeypatch.setenv("TZ", "Asia/Shanghai")
    time.tzset()
    monkeypatch.setattr(cli, "_check_update_hint", lambda: None)
    monkeypatch.setattr(cli, "_trigger_background_check", lambda: None)
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.chdir(work)
    yield tmp_path
    monkeypatch.undo()
    time.tzset()


def add_claude(root, year=THIS_YEAR, **kwargs):
    write_lines(root / "claude" / "p" / f"{year}.jsonl", [
        claude_call(f"{year}-01-02T03:00:00Z", f"m{year}", fresh=12_000, out=345, **kwargs)])


def test_default_writes_this_year_next_to_you(sandbox, capsys):
    add_claude(sandbox)
    cli.main(["--receipt"])
    out = capsys.readouterr().out
    target = sandbox / "work" / f"token-receipt-{THIS_YEAR}.html"
    assert target.exists()
    assert "12,345" in out and "1 天" in out and "$" in out and str(target) in out


def test_year_source_and_output(sandbox, capsys):
    add_claude(sandbox, 2025)
    rollout(sandbox / "codex", "a", [codex_turn("gpt-6-sol"), codex_call("2025-05-01T02:00:00Z", 7, 7, 0, 1)])
    target = sandbox / "work" / "mine.html"
    cli.main(["--receipt", "2025", "--source", "codex", "--output", str(target)])
    assert "合计" in capsys.readouterr().out
    page = target.read_text(encoding="utf-8")
    assert "2025 Token" in page and "claude-opus" not in page


def test_output_may_be_a_folder(sandbox):
    add_claude(sandbox)
    cli.main(["--receipt", "--output", str(sandbox / "work")])
    assert (sandbox / "work" / f"token-receipt-{THIS_YEAR}.html").exists()


def test_empty_year_explains_and_writes_nothing(sandbox, capsys):
    with pytest.raises(SystemExit) as stop:
        cli.main(["--receipt", "2024"])
    assert stop.value.code == 1
    assert "2024" in capsys.readouterr().err
    assert list((sandbox / "work").iterdir()) == []


@pytest.mark.parametrize("argv", [
    ["--receipt", "abcd"], ["--receipt", "1999"], ["--receipt", str(THIS_YEAR + 1)],
    ["--receipt", "--since", "3d"], ["--receipt", "--last", "3"],
    ["--receipt", "--report", "week"], ["--receipt", "--list"], ["--receipt", "--compare"], ["--receipt", "--git"],
    ["--receipt", "--source", "gemini"], ["--receipt", "--source", "cursor"], ["--output", "x.html"],
])
def test_bad_arguments_are_refused(sandbox, argv, capsys):
    with pytest.raises(SystemExit) as stop:
        cli.main(argv)
    assert stop.value.code == 2
    assert capsys.readouterr().err


def test_other_peoples_files_are_not_overwritten(sandbox, capsys):
    add_claude(sandbox)
    target = sandbox / "work" / "notes.html"
    target.write_text("我自己的网页", encoding="utf-8")
    with pytest.raises(SystemExit) as stop:
        cli.main(["--receipt", "--output", str(target)])
    assert stop.value.code == 1
    assert target.read_text(encoding="utf-8") == "我自己的网页"
    cli.main(["--receipt"])
    cli.main(["--receipt"])  # 自己打的小票可以重打


@pytest.mark.parametrize("name", ["nowhere/a.html", "nowhere/"])
def test_missing_folder_is_reported(sandbox, capsys, name):
    add_claude(sandbox)
    with pytest.raises(SystemExit) as stop:
        cli.main(["--receipt", "--output", f"{sandbox / 'work'}/{name}"])
    assert stop.value.code == 1
    assert "nowhere" in capsys.readouterr().err
    assert list((sandbox / "work").iterdir()) == []


def test_unknown_home_folder_is_reported(sandbox, capsys):
    add_claude(sandbox)
    with pytest.raises(SystemExit) as stop:
        cli.main(["--receipt", "--output", "~nobody-has-this-name/a.html"])
    assert stop.value.code == 1
    assert "nobody-has-this-name" in capsys.readouterr().err


def test_file_that_appears_while_scanning_is_kept(sandbox, monkeypatch):
    add_claude(sandbox)
    target = sandbox / "work" / "mine.html"
    real = command.build_sheets

    def slow(*args, **kwargs):
        target.write_text("刚写好的东西", encoding="utf-8")
        return real(*args, **kwargs)

    monkeypatch.setattr(command, "build_sheets", slow)
    with pytest.raises(SystemExit) as stop:
        cli.main(["--receipt", "--output", str(target)])
    assert stop.value.code == 1
    assert target.read_text(encoding="utf-8") == "刚写好的东西"
    assert [p.name for p in (sandbox / "work").iterdir()] == ["mine.html"]


def test_reprinting_through_a_link_updates_the_real_file(sandbox):
    add_claude(sandbox)
    real, link = sandbox / "real.html", sandbox / "work" / "link.html"
    cli.main(["--receipt", "--output", str(real)])
    link.symlink_to(real)
    real.write_text(real.read_text(encoding="utf-8") + "<!--旧的-->", encoding="utf-8")
    cli.main(["--receipt", "--output", str(link)])
    assert link.is_symlink()
    assert "旧的" not in real.read_text(encoding="utf-8")


def test_unwritable_folder_is_reported_before_the_long_scan(sandbox, monkeypatch, capsys):
    add_claude(sandbox)

    def refuse(**_):
        raise PermissionError(13, "Permission denied", "/x/tmpabc")

    monkeypatch.setattr(command.tempfile, "TemporaryFile", refuse)
    monkeypatch.setattr(command, "scan", lambda *_, **__: pytest.fail("不该开始扫描"))
    with pytest.raises(SystemExit) as stop:
        cli.main(["--receipt"])
    assert stop.value.code == 1
    message = capsys.readouterr().err
    assert str(sandbox / "work") in message and "tmpabc" not in message


def test_link_that_points_to_itself_is_reported(sandbox, capsys):
    add_claude(sandbox)
    loop = sandbox / "work" / "loop.html"
    loop.symlink_to(loop)
    with pytest.raises(SystemExit) as stop:
        cli.main(["--receipt", "--output", str(loop)])
    assert stop.value.code == 1
    assert "loop.html" in capsys.readouterr().err
    assert loop.is_symlink()


def test_receipt_gets_ordinary_file_permissions(sandbox):
    add_claude(sandbox)
    plain = sandbox / "plain.txt"
    plain.touch()
    cli.main(["--receipt"])
    target = sandbox / "work" / f"token-receipt-{THIS_YEAR}.html"
    assert target.stat().st_mode == plain.stat().st_mode


@pytest.mark.parametrize("error,code,words", [
    (WorkerLost("x"), 1, "没有打印小票"), (KeyboardInterrupt(), 130, "已取消")])
def test_interrupted_scan_ends_with_a_plain_message(sandbox, monkeypatch, capsys, error, code, words):
    def stop_midway(*_, **__):
        raise error

    monkeypatch.setattr(command, "scan", stop_midway)
    with pytest.raises(SystemExit) as stop:
        cli.main(["--receipt"])
    assert stop.value.code == code
    assert words in capsys.readouterr().err
    assert list((sandbox / "work").iterdir()) == []


def test_failed_write_leaves_nothing_behind(sandbox, monkeypatch, capsys):
    add_claude(sandbox)

    def refuse(*_):
        raise OSError("磁盘满了")

    monkeypatch.setattr(command.os, "replace", refuse)
    with pytest.raises(SystemExit) as stop:
        cli.main(["--receipt"])
    assert stop.value.code == 1
    assert "磁盘满了" in capsys.readouterr().err
    assert list((sandbox / "work").iterdir()) == []


def test_terminal_lists_unpriced_models_and_skipped_archives(sandbox, capsys, monkeypatch):
    add_claude(sandbox, model="mystery-9")
    compress(rollout(sandbox / "codex", "zip", [codex_call("2026-05-03T02:00:00Z", 30, 30, 0, 3)]))
    monkeypatch.setattr(streams, "_stdlib_zstd", lambda: None)
    monkeypatch.setattr(streams.shutil, "which", lambda _: None)
    cli.main(["--receipt"])
    out = capsys.readouterr().out
    assert "mystery-9" in out and "无价目" in out
    assert "1 个" in out and ".zst" in out
    page = (sandbox / "work" / f"token-receipt-{THIS_YEAR}.html").read_text(encoding="utf-8")
    assert "1 个压缩文件" in page


@pytest.mark.parametrize("others", [0, 1])
def test_archive_already_read_from_its_plain_copy_is_not_listed_as_missing(sandbox, capsys, monkeypatch, others):
    """终端和小票上的「没算进去」只数真没读到的。"""
    lines = [codex_turn("gpt-6-sol"), codex_call(f"{THIS_YEAR}-01-02T03:00:00Z", 10, 10, 0, 1)]
    compress(rollout(sandbox / "codex", "both", lines))
    rollout(sandbox / "codex", "both", lines)
    for _ in range(others):
        compress(rollout(sandbox / "codex", "zip", lines))
    monkeypatch.setattr(streams, "_stdlib_zstd", lambda: None)
    monkeypatch.setattr(streams.shutil, "which", lambda _: None)
    cli.main(["--receipt"])
    out = capsys.readouterr().out
    page = (sandbox / "work" / f"token-receipt-{THIS_YEAR}.html").read_text(encoding="utf-8")
    assert ("有 1 个 .zst 压缩文件没算进去" in out, "另有 1 个压缩文件没算进去" in page) == (bool(others),) * 2
    if not others:
        assert ".zst" not in out and "个压缩文件没算进去" not in page


def test_existing_commands_do_not_load_the_receipt(sandbox):
    import subprocess
    import sys

    # 价格表、读 .zst 和工作进程是共用的；小票自己的统计和页面不该跟着加载
    code = ("import sys, cc_stats.cli; own = ('command', 'page', 'readers', 'scanner', 'summary'); "
            "sys.exit(any(f'cc_stats.receipt.{name}' in sys.modules for name in own))")
    assert subprocess.run([sys.executable, "-c", code], cwd=str(sandbox / "work"),
                          env={"PYTHONPATH": str(__import__('pathlib').Path(cli.__file__).parents[1])}).returncode == 0
