"""导出会话为 Markdown 格式，方便分享"""

from __future__ import annotations

from datetime import datetime, timezone
from functools import partial
from pathlib import Path

from .batches import map_files
from .codex_files import is_rollout
from .parser import Session, agy_transcript_home
from .sources import AGY_DISPLAY_NAME, SourceKind, collect_session_files, parse_file

_FIRST_SEARCH_BATCH = 32


def _extract_text(content) -> str:
    """从 content 中提取纯文本"""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for block in content:
            if isinstance(block, dict):
                if block.get("type") == "text":
                    parts.append(block.get("text", ""))
                elif block.get("type") == "tool_use":
                    name = block.get("name", "")
                    parts.append(f"[Tool: {name}]")
                elif block.get("type") == "tool_result":
                    # 跳过工具返回
                    continue
            elif isinstance(block, str):
                parts.append(block)
        return "\n".join(parts)
    return str(content)


def _fmt_ts(ts_str: str) -> str:
    """格式化时间戳"""
    if not ts_str:
        return ""
    try:
        dt = datetime.fromisoformat(ts_str.replace("Z", "+00:00"))
        return dt.astimezone().strftime("%H:%M:%S")
    except (ValueError, TypeError):
        return ""


def export_session(session: Session, include_tools: bool = False) -> str:
    """将会话导出为 Markdown"""
    lines: list[str] = []

    # 标题
    start_ts = ""
    for msg in session.messages:
        if msg.timestamp:
            try:
                dt = datetime.fromisoformat(msg.timestamp.replace("Z", "+00:00"))
                start_ts = dt.astimezone().strftime("%Y-%m-%d %H:%M")
            except (ValueError, TypeError):
                pass
            break

    is_agy = session.source == SourceKind.AGY.value
    platform = AGY_DISPLAY_NAME if is_agy else "Claude Code"
    assistant = "Antigravity" if is_agy else "Claude"
    lines.append(f"# {platform} 对话记录")
    lines.append(f"")
    if start_ts:
        lines.append(f"**时间:** {start_ts}")
    if session.project_path:
        project_name = Path(session.project_path).name
        lines.append(f"**项目:** {project_name}")
    lines.append(f"**会话 ID:** `{session.session_id[:12]}...`")
    lines.append(f"")
    lines.append(f"---")
    lines.append(f"")

    for msg in session.messages:
        # 跳过工具返回和 meta 消息
        if msg.is_tool_result or msg.is_meta:
            continue

        text = _extract_text(msg.content).strip()
        if not text:
            continue

        # 跳过纯工具调用（没有文本输出的 assistant 消息）
        if msg.role == "assistant" and text.startswith("[Tool:") and "\n" not in text:
            if not include_tools:
                continue

        time_str = _fmt_ts(msg.timestamp)
        time_suffix = f" `{time_str}`" if time_str else ""

        if msg.role == "user":
            lines.append(f"### You{time_suffix}")
            lines.append(f"")
            lines.append(text)
            lines.append(f"")
        elif msg.role == "assistant":
            model = msg.model or ""
            model_suffix = f" ({model})" if model else ""
            lines.append(f"### {assistant}{model_suffix}{time_suffix}")
            lines.append(f"")
            lines.append(text)
            lines.append(f"")

    lines.append(f"---")
    lines.append(f"*Exported by [cc-statistics](https://github.com/androidZzT/cc-statistics)*")

    return "\n".join(lines)


def _mentions(needle: str, path: Path) -> bool:
    try:
        return any(needle in _extract_text(msg.content).lower() for msg in parse_file(path).messages)
    except Exception:  # 坏文件里找不到就算没有
        return False


def _find_by_content(keyword: str, newest_first: list[Path]) -> Path | None:
    """最近的一个提到 keyword 的会话。一批批往前找，找到就停；Codex 归档多，每批比上一批大。"""
    mentions = partial(_mentions, keyword.lower())
    start, size = 0, _FIRST_SEARCH_BATCH
    while batch := newest_first[start:start + size]:
        found = {path for path, hit in map_files(mentions, filter(is_rollout, batch)) if hit}
        for path in batch:
            if path in found or (not is_rollout(path) and mentions(path)):
                return path
        start, size = start + size, size * 2
    return None


def find_and_export(keyword: str, output: str | None = None,
                    include_tools: bool = False, *, source: SourceKind | None = None) -> str | None:
    """查找会话并导出

    Args:
        keyword: 会话 ID 前缀 或 搜索关键词
        output: 输出文件路径（None 则输出到 stdout）
        include_tools: 是否包含工具调用
    """
    all_files: list[Path] = collect_session_files(source=source)

    # 先按 session ID 前缀匹配
    matched = None
    for f in all_files:
        session_id = f.parents[2].name if agy_transcript_home(f) is not None else f.stem
        if session_id.startswith(keyword):
            matched = f
            break

    # 再按内容搜索
    if not matched:
        matched = _find_by_content(keyword, sorted(all_files, key=lambda p: p.stat().st_mtime, reverse=True))

    if not matched:
        return None

    session = parse_file(matched)
    md = export_session(session, include_tools=include_tools)

    if output:
        Path(output).write_text(md, encoding="utf-8")
        return output
    return md
