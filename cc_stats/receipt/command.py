"""cc-stats --receipt 的执行：扫描、打印结果、写文件。"""

from __future__ import annotations

import os
import sys
import tempfile
from datetime import date
from pathlib import Path

from cc_stats.parser import find_cursor_sessions, find_gemini_sessions
from cc_stats.sources import SourceKind, cursor_state_db, gemini_home

from .model_names import merge_by_name
from .page import MARKER, build_sheets, format_money, format_tokens, render_html
from .prices import PRICES_CHECKED_ON
from .scanner import SUPPORTED, ScanResult, scan
from .summary import Summary, summarize
from .workers import WorkerLost

_FIRST_YEAR = 2020
_MARKER_WINDOW = 4096


def usage_error(year: int, source: SourceKind | None, today: date) -> str | None:
    """参数不对时给一句能照着改的话。year 为 0 表示当年。"""
    if year and not _FIRST_YEAR <= year <= today.year:
        return f"--receipt 的年份要在 {_FIRST_YEAR} 到 {today.year} 之间"
    if source not in (None, SourceKind.ALL, *SUPPORTED):
        allowed = " / ".join(kind.value for kind in SUPPORTED)
        return f"{source.value} 的本机记录里没有可靠的 token 数，小票只支持 {allowed}"
    return None


def run_receipt(year: int, source: SourceKind | None, output: str | None) -> int:
    """返回退出码。"""
    today = date.today()
    year = year or today.year
    try:
        target = _target_path(output, year)
        found = _scan(SUPPORTED if source in (None, SourceKind.ALL) else (source,))
        summary = summarize(found.calls(), year)
        if not summary.total.tokens:
            print(f"没有找到 {year} 年的 token 记录，没有打印小票。", file=sys.stderr)
            _print_gaps(found, summary, source, stream=sys.stderr)
            return 1
        sheets = build_sheets(summary, today=today, skipped_zst=found.skipped_zst)
        _write(target, render_html(sheets))
    except KeyboardInterrupt:
        print("\n已取消，没有打印小票。", file=sys.stderr)
        return 130
    except WorkerLost:
        print("读记录的进程被系统中断了，多半是内存不够。没有打印小票，请关掉一些程序再试。", file=sys.stderr)
        return 1
    except OSError as exc:
        print(f"小票没有写成: {exc}", file=sys.stderr)
        return 1
    _print_summary(summary)
    _print_gaps(found, summary, source, stream=sys.stdout)
    print(f"\n小票已存到 {target}\n双击打开，每张都能存成图片。")
    return 0


# ── 扫描与进度 ───────────────────────────────────────────

def _scan(sources: tuple[SourceKind, ...]) -> ScanResult:
    progress = _Progress()
    print("正在读本机记录，只统计 token 数…", file=sys.stderr, flush=True)
    try:
        return scan(sources, progress=progress)
    finally:
        progress.close()


class _Progress:
    """终端里原地刷新百分比；输出被重定向时不刷屏。"""

    def __init__(self) -> None:
        self._live = sys.stderr.isatty()
        self._shown = -1

    def __call__(self, done: int, total: int) -> None:
        percent = done * 100 // total if total else 100
        if not self._live or percent == self._shown:
            return
        self._shown = percent
        filled = percent // 5
        bar = "█" * filled + "░" * (20 - filled)
        print(f"\r  {bar} {percent:3d}%  {done / 1e9:.1f} / {total / 1e9:.1f} GB", end="", file=sys.stderr, flush=True)

    def close(self) -> None:
        if self._shown >= 0:
            print(file=sys.stderr)


# ── 终端输出 ─────────────────────────────────────────────

def _print_summary(summary: Summary) -> None:
    total = summary.total
    print(f"\n{summary.year} 年 Token 账单")
    print(f"  合计      {total.tokens:,} token（{format_tokens(total.tokens)}）")
    print(f"  有记录    {summary.active_days:,} 天，{summary.first_day} 到 {summary.last_day}")
    print(f"  调用      {total.calls:,} 次")
    for name, amount in sorted(summary.tools.items(), key=lambda item: -item[1].tokens):
        print(f"            {name} {format_tokens(amount.tokens)}")
    print(f"  折算金额  {format_money(total.usd)}（按 {PRICES_CHECKED_ON} 官网 API 价，不是实付）")


def _print_gaps(found: ScanResult, summary: Summary, source: SourceKind | None, *, stream) -> None:
    """没算进去的都说清楚。"""
    notes = []
    if summary.unpriced:
        ranked = merge_by_name(summary.unpriced)
        names = "、".join(f"{name}（{format_tokens(tokens)}）" for name, tokens in ranked)
        notes.append(f"无价目的模型，token 算了、钱没算: {names}")
    if found.skipped_zst:
        notes.append(f"有 {found.skipped_zst:,} 个 .zst 压缩文件没算进去：装上 zstd 命令或用 Python 3.14+ 再打一次")
    if found.damaged_files:
        notes.append(f"有 {found.damaged_files:,} 个文件读不完整，只算了读得出的部分")
    if found.bad_lines:
        notes.append(f"跳过了 {found.bad_lines:,} 条坏记录")
    if found.undated:
        notes.append(f"跳过了 {found.undated:,} 条没有时间的记录")
    if source in (None, SourceKind.ALL) and _has_unsupported_records():
        notes.append("Gemini CLI 和 Cursor 的记录里没有可靠的 token 数，没算进去")
    if notes:
        print("  说明      " + "\n            ".join(notes), file=stream)


def _has_unsupported_records() -> bool:
    return bool(
        find_gemini_sessions(gemini_home_dir=gemini_home())
        or find_cursor_sessions(cursor_state_db_path=cursor_state_db())
    )


# ── 写文件 ───────────────────────────────────────────────

def _target_path(output: str | None, year: int) -> Path:
    """先检查能不能写，免得扫完一两分钟才报错。"""
    default = f"token-receipt-{year}.html"
    try:
        target = Path(output).expanduser() if output else Path(default)
    except RuntimeError as exc:
        raise FileNotFoundError(f"找不到这个主目录: {output}") from exc
    if target.is_dir() or (output and not os.path.basename(output)):  # 斜杠结尾说的是文件夹
        target = target / default
    # 是快捷链接就写到它指的文件里，不把链接本身换掉
    target = _follow_link(target) if target.is_symlink() else target.absolute()
    if not target.parent.is_dir():
        raise FileNotFoundError(f"文件夹不存在: {target.parent}")
    _refuse_other_files(target)
    try:
        with tempfile.TemporaryFile(dir=target.parent):
            pass
    except OSError as exc:
        raise OSError(f"{target.parent} 里写不了文件（{exc.strerror or exc}）") from exc
    return target


def _follow_link(link: Path) -> Path:
    try:
        target = link.resolve()
    except (OSError, RuntimeError):  # 3.12 及以前，链接绕圈会直接报错
        target = link
    if target.is_symlink():
        raise OSError(f"{link} 是个绕回自己的链接")
    return target


def _refuse_other_files(target: Path) -> None:
    """只覆盖自己以前打的小票。"""
    if not target.exists():
        return
    with open(target, "rb") as stream:
        if MARKER.encode() not in stream.read(_MARKER_WINDOW):
            raise FileExistsError(f"{target} 已经存在，而且不是小票，请用 --output 换个名字")


def _write(target: Path, page: str) -> None:
    """先写临时文件再换名，写到一半出错也不会留下半张小票。"""
    temporary = target.with_name(f".{target.name}.{os.getpid()}.tmp")
    try:
        with open(temporary, "x", encoding="utf-8") as stream:
            stream.write(page)
        _refuse_other_files(target)  # 扫描要十几秒，这期间可能有人存了同名文件
        os.replace(temporary, target)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise
