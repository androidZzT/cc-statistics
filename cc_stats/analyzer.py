"""分析会话数据，计算各项工程指标"""

from __future__ import annotations

import os
import subprocess
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, NamedTuple

from .parser import Message, Session, ToolCall
from .pricing import match_model_pricing

# 文件扩展名 → 语言映射
EXT_TO_LANG: dict[str, str] = {
    ".py": "Python",
    ".js": "JavaScript",
    ".ts": "TypeScript",
    ".tsx": "TypeScript (JSX)",
    ".jsx": "JavaScript (JSX)",
    ".java": "Java",
    ".kt": "Kotlin",
    ".kts": "Kotlin Script",
    ".swift": "Swift",
    ".go": "Go",
    ".rs": "Rust",
    ".c": "C",
    ".cpp": "C++",
    ".h": "C/C++ Header",
    ".m": "Objective-C",
    ".mm": "Objective-C++",
    ".cs": "C#",
    ".rb": "Ruby",
    ".php": "PHP",
    ".scala": "Scala",
    ".sh": "Shell",
    ".bash": "Shell",
    ".zsh": "Shell",
    ".html": "HTML",
    ".css": "CSS",
    ".scss": "SCSS",
    ".less": "Less",
    ".json": "JSON",
    ".yaml": "YAML",
    ".yml": "YAML",
    ".toml": "TOML",
    ".xml": "XML",
    ".sql": "SQL",
    ".md": "Markdown",
    ".r": "R",
    ".lua": "Lua",
    ".dart": "Dart",
    ".vue": "Vue",
    ".svelte": "Svelte",
    ".gradle": "Gradle",
}

# 工具说明
TOOL_DESCRIPTIONS: dict[str, str] = {
    "Bash": "执行 Shell 命令",
    "Read": "读取文件内容",
    "Write": "创建/覆写文件",
    "Edit": "编辑文件（精确替换）",
    "Glob": "按模式搜索文件",
    "Grep": "按内容搜索文件",
    "Agent": "启动子代理执行子任务",
    "Skill": "调用技能/Slash命令",
    "WebFetch": "抓取网页内容",
    "WebSearch": "搜索互联网",
    "NotebookEdit": "编辑 Jupyter Notebook",
    "LSP": "调用语言服务器",
    "TodoWrite": "写入待办事项",
    "AskUserQuestion": "向用户提问",
    "TaskCreate": "创建任务",
    "TaskUpdate": "更新任务状态",
    "TaskGet": "获取任务信息",
    "TaskList": "列出任务",
    "TaskOutput": "获取任务输出",
    "TaskStop": "停止任务",
    "ToolSearch": "搜索可用工具",
    "SendMessage": "向子代理发送消息",
}

# 活跃时间判定：两条消息间隔超过此值视为"不活跃"
IDLE_THRESHOLD = timedelta(minutes=5)


def parse_timestamp(ts: str) -> datetime | None:
    """解析 ISO 格式或毫秒时间戳"""
    if not ts:
        return None
    try:
        if isinstance(ts, (int, float)) or ts.isdigit():
            return datetime.fromtimestamp(int(ts) / 1000, tz=timezone.utc)
        # ISO format
        ts = ts.replace("Z", "+00:00")
        return datetime.fromisoformat(ts)
    except (ValueError, OSError):
        return None


def model_name(message: Message) -> str:
    """用量记在哪个模型名下；没写清楚的归到 unknown。"""
    model = message.model or ""
    return "unknown" if not model or model.startswith("<") else model


def _get_local_date(ts: str) -> str | None:
    """从消息时间戳提取本地日期字符串 (YYYY-MM-DD)"""
    dt = parse_timestamp(ts)
    if dt is None:
        return None
    return dt.astimezone().strftime("%Y-%m-%d")


def _get_local_minute(ts: str) -> str | None:
    """从消息时间戳提取本地分钟字符串 (YYYY-MM-DD HH:MM)"""
    dt = parse_timestamp(ts)
    if dt is None:
        return None
    return dt.astimezone().strftime("%Y-%m-%d %H:%M")


def _detect_lang(file_path: str) -> str:
    """根据文件扩展名检测编程语言"""
    _, ext = os.path.splitext(file_path)
    return EXT_TO_LANG.get(ext.lower(), f"Other ({ext})" if ext else "Unknown")


def _count_lines(text: str) -> int:
    """统计文本行数（不含末尾空行）"""
    if not text:
        return 0
    return len(text.rstrip("\n").split("\n"))


def _to_int(value: object) -> int:
    """Best-effort integer conversion for defensive JSONL parsing."""
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, (int, float)):
        return int(value)
    if isinstance(value, str):
        try:
            return int(float(value))
        except ValueError:
            return 0
    return 0


@dataclass
class CodeChange:
    file_path: str
    language: str
    added: int = 0
    removed: int = 0


@dataclass
class TokenUsage:
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_input_tokens: int = 0
    cache_creation_input_tokens: int = 0

    @property
    def total(self) -> int:
        return (
            self.input_tokens
            + self.output_tokens
            + self.cache_read_input_tokens
            + self.cache_creation_input_tokens
        )


@dataclass
class SkillUsage:
    """单个 Skill 的使用统计"""
    name: str
    call_count: int = 0
    success_count: int = 0
    error_count: int = 0
    unknown_count: int = 0  # 无法确定结果的调用
    hourly_dist: dict[int, int] = field(default_factory=dict)  # hour(0-23) -> count
    daily_dist: dict[str, int] = field(default_factory=dict)   # "YYYY-MM-DD" -> count


@dataclass
class SessionStats:
    """单个会话的统计结果"""
    session_id: str
    project_path: str

    # 1. 用户指令数
    user_message_count: int = 0

    # 2. 工具调用
    tool_call_total: int = 0
    tool_call_counts: dict[str, int] = field(default_factory=dict)

    # 3. 开发时长
    start_time: datetime | None = None
    end_time: datetime | None = None
    total_duration: timedelta = field(default_factory=timedelta)
    ai_duration: timedelta = field(default_factory=timedelta)       # AI 处理时长
    user_duration: timedelta = field(default_factory=timedelta)     # 用户活跃时长（审查/编码）
    active_duration: timedelta = field(default_factory=timedelta)   # ai + user
    turn_count: int = 0                                             # 对话轮次数

    # 4. 代码行数 (AI — 来自 Edit/Write 工具调用)
    code_changes: list[CodeChange] = field(default_factory=list)
    lines_by_lang: dict[str, dict[str, int]] = field(default_factory=dict)
    total_added: int = 0
    total_removed: int = 0

    # 4b. 代码行数 (Git — 会话期间的所有 commit)
    git_total_added: int = 0
    git_total_removed: int = 0
    git_lines_by_lang: dict[str, dict[str, int]] = field(default_factory=dict)
    git_commit_count: int = 0
    git_ai_commit_count: int = 0       # Co-Authored-By: Claude 的 commit 数
    git_ai_added: int = 0              # AI commit 的新增行数
    git_ai_removed: int = 0            # AI commit 的删除行数
    git_available: bool = False

    # 5. Token 消耗
    token_usage: TokenUsage = field(default_factory=TokenUsage)
    token_by_model: dict[str, TokenUsage] = field(default_factory=dict)

    # 6. Skill 使用统计
    skill_stats: dict[str, SkillUsage] = field(default_factory=dict)
    # Compact call records let range filters reuse analyzed sessions.
    skill_calls: list[tuple[datetime, str, bool | None]] = field(default_factory=list)

    # 7. 按日期分配的 Token（跨日 session 按消息时间戳归日）
    # key: "YYYY-MM-DD" 本地日期, value: 该日的 TokenUsage
    token_by_date: dict[str, TokenUsage] = field(default_factory=dict)

    # 7b. 按日期 + 模型分配的 Token，用于日期过滤后的模型拆分和费用估算
    # key: "YYYY-MM-DD" -> model -> TokenUsage
    token_by_model_by_date: dict[str, dict[str, TokenUsage]] = field(default_factory=dict)

    # 8. 按分钟分配的 Token（用于 usage quota 预测）
    # key: "YYYY-MM-DD HH:MM" 本地时间, value: 该分钟的 TokenUsage
    # 仅保留最近 30 分钟数据以控制内存
    token_by_minute: dict[str, TokenUsage] = field(default_factory=dict)

    # 9. 编码节奏分析
    # key: "morning"|"afternoon"|"evening"|"night"
    # value: {"session_count": int, "token_count": int, "active_minutes": float}
    coding_rhythm: dict[str, dict[str, int | float]] = field(default_factory=dict)

    # 10. 工作模式分布
    # key: "Exploration"|"Building"|"Execution", value: session count
    work_mode_distribution: dict[str, int] = field(default_factory=dict)


@dataclass
class CacheStats:
    """缓存命中率分析结果"""
    hit_rate: float = 0.0           # 0.0 - 1.0
    grade: str = "na"               # "excellent" | "good" | "fair" | "poor" | "na"
    grade_label: str = "N/A"        # 显示标签
    cache_read_tokens: int = 0
    total_input_tokens: int = 0     # input + cache_read（分母）
    savings_usd: float = 0.0        # 估算节省费用
    by_model: dict[str, float] = field(default_factory=dict)  # model -> hit_rate


def _cache_grade(hit_rate: float) -> tuple[str, str]:
    """根据命中率返回 (grade, grade_label)"""
    if hit_rate >= 0.80:
        return "excellent", "Excellent"
    if hit_rate >= 0.60:
        return "good", "Good"
    if hit_rate >= 0.40:
        return "fair", "Fair"
    return "poor", "Poor"


def compute_cache_stats(
    token_usage: TokenUsage,
    token_by_model: dict[str, TokenUsage],
) -> CacheStats:
    """从 TokenUsage 计算缓存命中率统计"""
    cache_read = token_usage.cache_read_input_tokens
    inp = token_usage.input_tokens
    total_input = inp + cache_read

    # 无缓存数据 → N/A
    if cache_read == 0:
        return CacheStats()

    hit_rate = cache_read / total_input if total_input > 0 else 0.0
    grade, grade_label = _cache_grade(hit_rate)

    # 节省费用估算：仅对 Claude 模型计算（按实际模型价差）
    # savings = cache_read_tokens * (input_price - cache_read_price) / 1M
    savings_usd = 0.0
    for model, usage in token_by_model.items():
        pricing = match_model_pricing(model)
        savings_per_million = max(pricing["input"] - pricing["cache_read"], 0.0)
        savings_usd += usage.cache_read_input_tokens * savings_per_million / 1_000_000

    # 按模型拆分命中率
    by_model: dict[str, float] = {}
    for model, usage in token_by_model.items():
        m_total = usage.input_tokens + usage.cache_read_input_tokens
        if m_total > 0 and usage.cache_read_input_tokens > 0:
            by_model[model] = usage.cache_read_input_tokens / m_total

    return CacheStats(
        hit_rate=hit_rate,
        grade=grade,
        grade_label=grade_label,
        cache_read_tokens=cache_read,
        total_input_tokens=total_input,
        savings_usd=savings_usd,
        by_model=by_model,
    )


@dataclass
class GitStats:
    total_added: int = 0
    total_removed: int = 0
    commit_count: int = 0
    ai_commit_count: int = 0
    ai_added: int = 0
    ai_removed: int = 0
    lines_by_lang: dict[str, dict[str, int]] = field(default_factory=dict)


# AI commit 检测关键词（commit message 中包含这些表示 AI 参与）
_AI_COMMIT_MARKERS = [
    "co-authored-by: claude",
    "co-authored-by: cursor",
    "co-authored-by: github copilot",
    "co-authored-by: codex",
    "co-authored-by: gemini",
    "generated by ai",
    "generated with claude",
    "generated by claude",
]


class _Commit(NamedTuple):
    time: int  # 提交时间，秒
    is_ai: bool
    changes: tuple[tuple[str, int, int], ...]  # 语言、新增、删除


_GIT_THREADS = 4
_GIT_MARGIN = timedelta(minutes=1)
_GIT_TIMEOUT_SECONDS = 30
_GIT_SHORT_TIMEOUT_SECONDS = 10


def _collect_git_stats(
    project_path: str,
    start_time: datetime,
    end_time: datetime,
) -> GitStats:
    """通过 git log 收集会话时间段内的 commit 变更统计，区分 AI/人工 commit"""
    return _sum_commits(_read_commits(project_path, start_time, end_time) or [])


def attach_git_stats(all_stats: list[SessionStats]) -> list[SessionStats]:
    """给一批会话补上 git 统计。一个仓库只跑一次 git log，再按各会话的时间段分。"""
    by_repo: dict[str, list[SessionStats]] = defaultdict(list)
    for stats in all_stats:
        if stats.project_path and stats.start_time and stats.end_time:
            by_repo[stats.project_path].append(stats)

    with ThreadPoolExecutor(_GIT_THREADS) as pool:
        commits = dict(zip(by_repo, pool.map(_commits_around, by_repo, by_repo.values())))
    return [_with_git(stats, commits.get(stats.project_path, [])) for stats in all_stats]


def _commits_around(project_path: str, sessions: list[SessionStats]) -> list[_Commit]:
    """这些会话期间的提交，按时间排好。"""
    spans = _merged_spans([(s.start_time, s.end_time) for s in sessions if s.start_time and s.end_time])
    commits = _read_commits(project_path, spans[0][0], spans[-1][1], timeout=_GIT_TIMEOUT_SECONDS)
    if commits is None and len(spans) > 1:  # 仓库太大，整段一次查不完：只查有会话的那几段
        commits = [commit for start, end in spans for commit in _read_commits(project_path, start, end) or []]
    return sorted(commits or [], key=lambda commit: commit.time)


def _merged_spans(spans: list[tuple[datetime, datetime]]) -> list[tuple[datetime, datetime]]:
    """按时间排好，挨着的合成一段：查的时候前后各放宽 1 分钟，不合并会把同一个提交查出两次。"""
    merged: list[tuple[datetime, datetime]] = []
    for start, end in sorted(spans):
        if merged and start - merged[-1][1] <= 3 * _GIT_MARGIN:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def _with_git(stats: SessionStats, commits: list[_Commit]) -> SessionStats:
    if not commits or not stats.start_time or not stats.end_time:
        return stats
    since, until = _git_window(stats.start_time, stats.end_time)
    first = bisect_left(commits, int(since.timestamp()), key=lambda commit: commit.time)
    last = bisect_right(commits, int(until.timestamp()), key=lambda commit: commit.time)
    git = _sum_commits(commits[first:last])
    if not git.commit_count:
        return stats
    return replace(stats, **_git_fields(git))


def _git_fields(git: GitStats) -> dict[str, Any]:
    return {
        "git_available": True,
        "git_total_added": git.total_added,
        "git_total_removed": git.total_removed,
        "git_commit_count": git.commit_count,
        "git_ai_commit_count": git.ai_commit_count,
        "git_ai_added": git.ai_added,
        "git_ai_removed": git.ai_removed,
        "git_lines_by_lang": git.lines_by_lang,
    }


def _git_window(start_time: datetime, end_time: datetime) -> tuple[datetime, datetime]:
    """转为本地时间，前后各扩展 1 分钟避免边界问题"""
    return (start_time - _GIT_MARGIN).astimezone(), (end_time + _GIT_MARGIN).astimezone()


def _read_commits(
    project_path: str, start_time: datetime, end_time: datetime, *, timeout: int = _GIT_SHORT_TIMEOUT_SECONDS,
) -> list[_Commit] | None:
    """这段时间的提交；没查完就超时返回 None。"""
    repo_dir = Path(project_path)
    if not (repo_dir / ".git").exists():
        return []
    since, until = (moment.strftime("%Y-%m-%dT%H:%M:%S") for moment in _git_window(start_time, end_time))
    try:
        result = subprocess.run(
            [
                "git", "log",
                "--numstat",
                "--format=%x00%ct%n%B%x00",
                f"--since={since}",
                f"--until={until}",
            ],
            cwd=project_path,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return None
    except OSError:
        return []
    if result.returncode != 0:
        return []
    # 每个 commit 是 \0时间\n正文\0 加上后面的 numstat
    pieces = result.stdout.split("\x00")
    return [_parse_commit(header, numstat) for header, numstat in zip(pieces[1::2], pieces[2::2])]


def _parse_commit(header: str, numstat: str) -> _Commit:
    seconds, _, message = header.partition("\n")
    lower = message.lower()
    changes = []
    for line in numstat.splitlines():
        parts = line.strip().split("\t")
        if len(parts) == 3 and parts[0].isdigit() and parts[1].isdigit():  # 二进制文件是 "-"
            changes.append((_detect_lang(parts[2]), int(parts[0]), int(parts[1])))
    return _Commit(
        int(seconds) if seconds.isdigit() else 0,
        any(marker in lower for marker in _AI_COMMIT_MARKERS),
        tuple(changes),
    )


def _sum_commits(commits: list[_Commit]) -> GitStats:
    stats = GitStats(commit_count=len(commits), ai_commit_count=sum(commit.is_ai for commit in commits))
    by_lang: dict[str, dict[str, int]] = defaultdict(lambda: {"added": 0, "removed": 0})
    for commit in commits:
        for lang, added, removed in commit.changes:
            stats.total_added += added
            stats.total_removed += removed
            stats.ai_added += added if commit.is_ai else 0
            stats.ai_removed += removed if commit.is_ai else 0
            by_lang[lang]["added"] += added
            by_lang[lang]["removed"] += removed
    stats.lines_by_lang = dict(by_lang)
    return stats


def _time_period(hour: int) -> str:
    """将小时数映射到时段名称"""
    if 6 <= hour < 12:
        return "morning"
    if 12 <= hour < 18:
        return "afternoon"
    if 18 <= hour < 24:
        return "evening"
    return "night"


def classify_work_mode(user_message_count: int, total_added: int, total_removed: int) -> str:
    """根据 session 特征分类工作模式"""
    code_per_msg = (total_added + total_removed) / max(user_message_count, 1)
    if code_per_msg > 50:
        return "Execution"
    if code_per_msg < 5:
        return "Exploration"
    return "Building"


def analyze_session(session: Session, *, include_git: bool = True) -> SessionStats:
    """分析单个会话，返回统计结果"""
    stats = SessionStats(
        session_id=session.session_id,
        project_path=session.project_path,
    )

    # 构建 tool_use_id → is_error 映射（用于 Skill 成功率统计）
    tool_result_errors: dict[str, bool] = {}
    for msg in session.messages:
        if msg.role == "user" and msg.tool_results:
            tool_result_errors.update(msg.tool_results)

    # 构建带时间戳的消息序列，用于时长分析
    # timed_msgs: list of (datetime, role)
    # role: "user_real" = 真实用户消息, "user_tool" = 工具返回, "assistant"
    timed_msgs: list[tuple[datetime, str]] = []

    for msg in session.messages:
        ts = parse_timestamp(msg.timestamp)
        if not ts:
            continue

        if msg.role == "user":
            if msg.is_tool_result or msg.is_meta:
                timed_msgs.append((ts, "user_tool"))
            else:
                timed_msgs.append((ts, "user_real"))
        elif msg.role == "assistant" and not msg.is_usage_only:
            timed_msgs.append((ts, "assistant"))

        # -------- 1. 用户指令数 --------
        if msg.role == "user" and not msg.is_tool_result and not msg.is_meta:
            stats.user_message_count += 1

        # -------- 2. 工具调用 --------
        if msg.role == "assistant":
            for tc in msg.tool_calls:
                stats.tool_call_total += 1

                # 展开 Skill 和 MCP 工具为具体名称
                display_name = tc.name
                if tc.name == "Skill":
                    skill_name = tc.input.get("skill", "")
                    if skill_name:
                        display_name = f"Skill:{skill_name}"
                elif tc.name.startswith("mcp__"):
                    # mcp__server__method → MCP:server/method
                    parts = tc.name.split("__")
                    if len(parts) >= 3:
                        display_name = f"MCP:{parts[1]}/{parts[2]}"

                stats.tool_call_counts[display_name] = (
                    stats.tool_call_counts.get(display_name, 0) + 1
                )

                # -------- 6. Skill 使用统计 --------
                if tc.name == "Skill":
                    skill_name = tc.input.get("skill", "") or "unknown"
                    if skill_name not in stats.skill_stats:
                        stats.skill_stats[skill_name] = SkillUsage(name=skill_name)
                    su = stats.skill_stats[skill_name]
                    su.call_count += 1

                    # 成功/失败判定
                    if tc.tool_use_id and tc.tool_use_id in tool_result_errors:
                        if tool_result_errors[tc.tool_use_id]:
                            su.error_count += 1
                        else:
                            su.success_count += 1
                    else:
                        su.unknown_count += 1

                    # 时间分布
                    call_ts = parse_timestamp(tc.timestamp) or ts
                    stats.skill_calls.append((call_ts, skill_name, tool_result_errors.get(tc.tool_use_id)))
                    if call_ts:
                        local_ts = call_ts.astimezone()
                        hour = local_ts.hour
                        day = local_ts.strftime("%Y-%m-%d")
                        su.hourly_dist[hour] = su.hourly_dist.get(hour, 0) + 1
                        su.daily_dist[day] = su.daily_dist.get(day, 0) + 1

                # -------- 4. 代码行数（从 Edit/Write 工具提取） --------
                if tc.name == "Write":
                    # Claude: file_path/content; Gemini: file_path/content
                    fp = tc.input.get("file_path", "")
                    content = tc.input.get("content", "")
                    lang = _detect_lang(fp)
                    added = _count_lines(content)
                    change = CodeChange(
                        file_path=fp, language=lang, added=added, removed=0
                    )
                    stats.code_changes.append(change)

                elif tc.name == "Edit":
                    # Claude: file_path/old_string/new_string
                    # Gemini: target_file/code_edit (无 old/new 拆分)
                    fp = (
                        tc.input.get("file_path", "")
                        or tc.input.get("target_file", "")
                    )
                    old = tc.input.get("old_string", "")
                    new = tc.input.get("new_string", "")
                    if not old and not new:
                        # Gemini edit_file：只有 code_edit，按新增估算
                        code_edit = tc.input.get("code_edit", "")
                        new = code_edit
                    lang = _detect_lang(fp)
                    old_lines = _count_lines(old)
                    new_lines = _count_lines(new)
                    change = CodeChange(
                        file_path=fp,
                        language=lang,
                        added=new_lines,
                        removed=old_lines,
                    )
                    stats.code_changes.append(change)

            # -------- 5. Token 消耗 --------
            usage = msg.usage
            if usage:
                inp = _to_int(usage.get("input_tokens", 0))
                out = _to_int(usage.get("output_tokens", 0))
                cache_read = _to_int(usage.get("cache_read_input_tokens", 0))
                cache_create = _to_int(usage.get("cache_creation_input_tokens", 0))

                stats.token_usage.input_tokens += inp
                stats.token_usage.output_tokens += out
                stats.token_usage.cache_read_input_tokens += cache_read
                stats.token_usage.cache_creation_input_tokens += cache_create

                model = model_name(msg)
                if model not in stats.token_by_model:
                    stats.token_by_model[model] = TokenUsage()
                m = stats.token_by_model[model]
                m.input_tokens += inp
                m.output_tokens += out
                m.cache_read_input_tokens += cache_read
                m.cache_creation_input_tokens += cache_create

                # -------- 7. 按消息时间戳归日 --------
                local_date = _get_local_date(msg.timestamp)
                if local_date:
                    if local_date not in stats.token_by_date:
                        stats.token_by_date[local_date] = TokenUsage()
                    d = stats.token_by_date[local_date]
                    d.input_tokens += inp
                    d.output_tokens += out
                    d.cache_read_input_tokens += cache_read
                    d.cache_creation_input_tokens += cache_create

                    if local_date not in stats.token_by_model_by_date:
                        stats.token_by_model_by_date[local_date] = {}
                    by_model_for_day = stats.token_by_model_by_date[local_date]
                    if model not in by_model_for_day:
                        by_model_for_day[model] = TokenUsage()
                    dm = by_model_for_day[model]
                    dm.input_tokens += inp
                    dm.output_tokens += out
                    dm.cache_read_input_tokens += cache_read
                    dm.cache_creation_input_tokens += cache_create

                # -------- 8. 按分钟归集 Token（usage quota 用） --------
                local_minute = _get_local_minute(msg.timestamp)
                if local_minute:
                    if local_minute not in stats.token_by_minute:
                        stats.token_by_minute[local_minute] = TokenUsage()
                    m = stats.token_by_minute[local_minute]
                    m.input_tokens += inp
                    m.output_tokens += out
                    m.cache_read_input_tokens += cache_read
                    m.cache_creation_input_tokens += cache_create

    # 裁剪 token_by_minute 只保留最近 30 分钟
    if stats.token_by_minute:
        sorted_keys = sorted(stats.token_by_minute.keys())
        if len(sorted_keys) > 30:
            for k in sorted_keys[:-30]:
                del stats.token_by_minute[k]

    # -------- 3. 时长计算（基于对话轮次） --------
    # 一轮 = 用户发消息 → AI 处理（可能多次工具调用）→ AI 最终回复
    # AI 时长 = 每轮中从用户消息到 AI 最后一条响应
    # 用户时长 = 上一轮 AI 最后响应到本轮用户消息（超过阈值视为离开）
    # 按时间戳排序，避免 resumed 会话或 subagent 消息导致乱序产生负值
    timed_msgs.sort(key=lambda x: x[0])
    if timed_msgs:
        stats.start_time = timed_msgs[0][0]
        stats.end_time = timed_msgs[-1][0]

        ai_total = timedelta()
        user_total = timedelta()
        turn_count = 0

        # 将消息流切分为轮次：每遇到一条 user_real 开启新轮
        # turn_start: 本轮用户消息的时间
        # last_ai_end: 上一轮 AI 最后响应的时间
        turn_start: datetime | None = None
        turn_last_ai: datetime | None = None
        last_ai_end: datetime | None = None  # 上一轮结束

        for ts, role in timed_msgs:
            if role == "user_real":
                # 结算上一轮的 AI 时长
                if turn_start is not None and turn_last_ai is not None:
                    delta = turn_last_ai - turn_start
                    if delta.total_seconds() > 0:
                        ai_total += delta
                    turn_count += 1

                # 计算用户时长（上一轮 AI 结束 → 本轮用户消息）
                if last_ai_end is not None:
                    gap = ts - last_ai_end
                    if timedelta() < gap <= IDLE_THRESHOLD:
                        user_total += gap

                # 上一轮终点
                if turn_last_ai is not None:
                    last_ai_end = turn_last_ai

                turn_start = ts
                turn_last_ai = None
            elif role in ("assistant", "user_tool"):
                # AI 响应或工具返回，都算 AI 工作中
                turn_last_ai = ts

        # 结算最后一轮
        if turn_start is not None and turn_last_ai is not None:
            delta = turn_last_ai - turn_start
            if delta.total_seconds() > 0:
                ai_total += delta
            turn_count += 1

        stats.ai_duration = ai_total
        stats.user_duration = user_total
        stats.active_duration = ai_total + user_total
        # total_duration = 活跃时长（而非首尾差），避免 resume 会话跨天导致虚高
        stats.total_duration = ai_total + user_total
        stats.turn_count = turn_count

    # -------- 4. 按语言汇总 --------
    lang_stats: dict[str, dict[str, int]] = defaultdict(
        lambda: {"added": 0, "removed": 0}
    )
    for change in stats.code_changes:
        lang_stats[change.language]["added"] += change.added
        lang_stats[change.language]["removed"] += change.removed
        stats.total_added += change.added
        stats.total_removed += change.removed
    stats.lines_by_lang = dict(lang_stats)

    # -------- 4b. Git 变更统计 --------
    if include_git and stats.start_time and stats.end_time and session.project_path:
        git = _collect_git_stats(
            session.project_path, stats.start_time, stats.end_time
        )
        if git.commit_count > 0:
            stats = replace(stats, **_git_fields(git))

    # -------- 9. 编码节奏分析 --------
    if stats.start_time:
        period = _time_period(stats.start_time.astimezone().hour)
        active_mins = stats.active_duration.total_seconds() / 60.0
        stats.coding_rhythm = {
            period: {
                "session_count": 1,
                "token_count": stats.token_usage.total,
                "active_minutes": round(active_mins, 1),
            }
        }

    # -------- 10. 工作模式分类 --------
    mode = classify_work_mode(
        stats.user_message_count, stats.total_added, stats.total_removed
    )
    stats.work_mode_distribution = {mode: 1}

    return stats


def merge_stats(all_stats: list[SessionStats]) -> SessionStats:
    """合并多个会话的统计结果"""
    merged = SessionStats(session_id="merged", project_path="all")

    all_starts = []
    all_ends = []

    for s in all_stats:
        merged.skill_calls.extend(s.skill_calls)
        merged.user_message_count += s.user_message_count
        merged.tool_call_total += s.tool_call_total

        for name, count in s.tool_call_counts.items():
            merged.tool_call_counts[name] = merged.tool_call_counts.get(name, 0) + count

        merged.ai_duration += s.ai_duration
        merged.user_duration += s.user_duration
        merged.active_duration += s.active_duration
        merged.turn_count += s.turn_count

        if s.start_time:
            all_starts.append(s.start_time)
        if s.end_time:
            all_ends.append(s.end_time)

        merged.code_changes.extend(s.code_changes)
        merged.total_added += s.total_added
        merged.total_removed += s.total_removed

        for lang, counts in s.lines_by_lang.items():
            if lang not in merged.lines_by_lang:
                merged.lines_by_lang[lang] = {"added": 0, "removed": 0}
            merged.lines_by_lang[lang]["added"] += counts["added"]
            merged.lines_by_lang[lang]["removed"] += counts["removed"]

        # Git 变更
        if s.git_available:
            merged.git_available = True
            merged.git_total_added += s.git_total_added
            merged.git_total_removed += s.git_total_removed
            merged.git_commit_count += s.git_commit_count
            merged.git_ai_commit_count += s.git_ai_commit_count
            merged.git_ai_added += s.git_ai_added
            merged.git_ai_removed += s.git_ai_removed
            for lang, counts in s.git_lines_by_lang.items():
                if lang not in merged.git_lines_by_lang:
                    merged.git_lines_by_lang[lang] = {"added": 0, "removed": 0}
                merged.git_lines_by_lang[lang]["added"] += counts["added"]
                merged.git_lines_by_lang[lang]["removed"] += counts["removed"]

        # Skill 使用统计
        for name, su in s.skill_stats.items():
            if name not in merged.skill_stats:
                merged.skill_stats[name] = SkillUsage(name=name)
            m_su = merged.skill_stats[name]
            m_su.call_count += su.call_count
            m_su.success_count += su.success_count
            m_su.error_count += su.error_count
            m_su.unknown_count += su.unknown_count
            for h, c in su.hourly_dist.items():
                m_su.hourly_dist[h] = m_su.hourly_dist.get(h, 0) + c
            for d, c in su.daily_dist.items():
                m_su.daily_dist[d] = m_su.daily_dist.get(d, 0) + c

        merged.token_usage.input_tokens += s.token_usage.input_tokens
        merged.token_usage.output_tokens += s.token_usage.output_tokens
        merged.token_usage.cache_read_input_tokens += s.token_usage.cache_read_input_tokens
        merged.token_usage.cache_creation_input_tokens += s.token_usage.cache_creation_input_tokens

        # token_by_date 合并
        for date_key, tu in s.token_by_date.items():
            if date_key not in merged.token_by_date:
                merged.token_by_date[date_key] = TokenUsage()
            d = merged.token_by_date[date_key]
            d.input_tokens += tu.input_tokens
            d.output_tokens += tu.output_tokens
            d.cache_read_input_tokens += tu.cache_read_input_tokens
            d.cache_creation_input_tokens += tu.cache_creation_input_tokens

        # token_by_model_by_date 合并
        for date_key, model_map in s.token_by_model_by_date.items():
            if date_key not in merged.token_by_model_by_date:
                merged.token_by_model_by_date[date_key] = {}
            merged_model_map = merged.token_by_model_by_date[date_key]
            for model, usage in model_map.items():
                if model not in merged_model_map:
                    merged_model_map[model] = TokenUsage()
                dm = merged_model_map[model]
                dm.input_tokens += usage.input_tokens
                dm.output_tokens += usage.output_tokens
                dm.cache_read_input_tokens += usage.cache_read_input_tokens
                dm.cache_creation_input_tokens += usage.cache_creation_input_tokens

        for model, usage in s.token_by_model.items():
            if model not in merged.token_by_model:
                merged.token_by_model[model] = TokenUsage()
            m = merged.token_by_model[model]
            m.input_tokens += usage.input_tokens
            m.output_tokens += usage.output_tokens
            m.cache_read_input_tokens += usage.cache_read_input_tokens
            m.cache_creation_input_tokens += usage.cache_creation_input_tokens

        # token_by_minute 合并
        for minute_key, tu in s.token_by_minute.items():
            if minute_key not in merged.token_by_minute:
                merged.token_by_minute[minute_key] = TokenUsage()
            m = merged.token_by_minute[minute_key]
            m.input_tokens += tu.input_tokens
            m.output_tokens += tu.output_tokens
            m.cache_read_input_tokens += tu.cache_read_input_tokens
            m.cache_creation_input_tokens += tu.cache_creation_input_tokens

        # 编码节奏合并
        for period, data in s.coding_rhythm.items():
            if period not in merged.coding_rhythm:
                merged.coding_rhythm[period] = {
                    "session_count": 0, "token_count": 0, "active_minutes": 0.0,
                }
            mr = merged.coding_rhythm[period]
            mr["session_count"] += data["session_count"]
            mr["token_count"] += data["token_count"]
            mr["active_minutes"] = round(
                float(mr["active_minutes"]) + float(data["active_minutes"]), 1
            )

        # 工作模式合并
        for mode, count in s.work_mode_distribution.items():
            merged.work_mode_distribution[mode] = (
                merged.work_mode_distribution.get(mode, 0) + count
            )

    # 合并后裁剪 token_by_minute 只保留最近 30 分钟
    if merged.token_by_minute:
        sorted_keys = sorted(merged.token_by_minute.keys())
        if len(sorted_keys) > 30:
            for k in sorted_keys[:-30]:
                del merged.token_by_minute[k]

    if all_starts:
        merged.start_time = min(all_starts)
    if all_ends:
        merged.end_time = max(all_ends)
    # total_duration = 活跃时长之和，而非首尾差
    merged.total_duration = merged.active_duration

    return merged
