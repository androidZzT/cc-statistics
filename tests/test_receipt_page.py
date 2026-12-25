"""年度小票：汇总、文案、排版数据和隐私。"""

from __future__ import annotations

import json
import re
import time
from datetime import date, datetime

import pytest

from cc_stats.receipt import page
from cc_stats.receipt.model_names import display_model
from cc_stats.receipt.page import (
    build_sheets,
    format_percent,
    format_tokens,
    render_html,
)
from cc_stats.receipt.records import Call
from cc_stats.receipt.summary import summarize

TODAY = date(2026, 12, 24)


@pytest.fixture(autouse=True)
def shanghai(monkeypatch):
    monkeypatch.setenv("TZ", "Asia/Shanghai")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


def at(text: str) -> float:
    return datetime.fromisoformat(text).timestamp()


def call(when: str, *, tool="Codex", model="gpt-6-sol", session=b"s1", fresh=0, read=0, out=0, w5=0):
    return tool, Call(at(when), model, session, fresh, w5, 0, read, out, False)


def sheets(calls, *, today=TODAY, year=2026, **kwargs):
    return build_sheets(summarize(calls, year), today=today, **kwargs)["sheets"]


BUSY = [
    call("2026-04-15 11:20", fresh=20_000_000, read=700_000_000, out=5_000_000),
    call("2026-04-16 02:00", session=b"s2", read=100_000_000, out=1_000_000),
    call("2026-12-24 11:00", tool="Claude Code", model="claude-opus-5-5", session=b"s3",
         read=1_900_000_000, w5=8_000_000, out=9_000_000),
]


# ── 汇总 ─────────────────────────────────────────────────

def test_summary_records_days_streak_and_longest_session():
    result = summarize([
        *BUSY,
        call("2026-04-17 09:00", session=b"s1", out=1),
    ], 2026)
    assert result.active_days == 4
    assert (result.first_day, result.last_day) == (date(2026, 4, 15), date(2026, 12, 24))
    assert result.longest_streak == 3
    assert result.longest_session_tokens == 1_917_000_000


def test_until_cuts_off_after_that_day():
    result = summarize(BUSY, 2026, until=date(2026, 12, 23))
    assert result.last_day == date(2026, 4, 16)


def test_unknown_model_is_listed_and_not_priced():
    result = summarize([call("2026-05-01 10:00", model="mystery-9", fresh=500)], 2026)
    assert result.unpriced == {"mystery-9": 500}
    assert result.total.usd == 0
    bill = sheets([call("2026-05-01 10:00", model="mystery-9", fresh=500)])[6]
    assert bill["pay"] == "无价目"


# ── 数字写法 ─────────────────────────────────────────────

@pytest.mark.parametrize("value,text", [
    (0, "0"), (9_999, "9,999"), (12_345, "1.2 万"), (99_999_999, "1.0 亿"),
    (184_530_000_00, "184.5 亿"), (583_034_161_209, "5,830.3 亿"),
])
def test_format_tokens(value, text):
    assert format_tokens(value) == text


@pytest.mark.parametrize("part,whole,text", [
    (0, 10, "0.0"), (1, 1_000_000, "<0.1"), (999_999, 1_000_000, "99.9"), (10, 10, "100.0"), (97, 100, "97.0"),
])
def test_format_percent_never_rounds_to_a_lie(part, whole, text):
    assert format_percent(part, whole) == text


@pytest.mark.parametrize("raw,shown", [
    ("/Users/someone/models/qwen.gguf", "qwen.gguf"),
    ("C:\\Users\\someone\\m.bin", "m.bin"),
    ("anthropic/claude-opus-5-5", "claude-opus-5-5"),
    ("", "未记名模型"),
    ("a\x00b\nc", "abc"),
    ("ft:gpt-5.5:acme-corp:secret-proj:abc", "ft:gpt-5.5"),
    ("someone@example.com:my-model", "my-model"),
    ("api.example.com:8080:my-model", "my-model"),
    ("https://example.com", "未记名模型"),
    ("http://models.acme.xyz", "未记名模型"),
    ("https://llm.acme.internal:8443/v1/qwen4-coder", "qwen4-coder"),
    ("https://llm.acme.internal:8443", "未记名模型"),
    ("http://alice-mbp:8000", "未记名模型"),
    ("localhost:11434", "未记名模型"),
    ("10.1.2.3:8000:qwen", "qwen"),
    ("alice@acme.co:qwen", "qwen"),
    ("www.example.me", "未记名模型"),
    ("openai:ft:gpt-5.5:acme-corp:x", "ft:gpt-5.5"),
    ("FT:gpt-5.5:acme-corp:x", "ft:gpt-5.5"),
    ("/Users/alice", "未记名模型"),
    ("/home/alice/", "未记名模型"),
    ("us.anthropic.claude-sonnet-4-5-20250929-v1:0", "us.anthropic.claude-sonnet-4-5-20250929-v1:0"),
    ("llama3.3:70b-instruct-q4_K_M", "llama3.3:70b-instruct-q4_K_M"),
    ("gemini-4-hydrogen-tiered-high", "gemini-4-hydrogen-tiered-high"),
    ("claude-opus-5-5[1m]", "claude-opus-5-5[1m]"),
    ("claude-opus-4-5@20251101", "claude-opus-4-5@20251101"),
    ("qwen3.5-27b.gguf", "qwen3.5-27b.gguf"),
])
def test_model_names_are_cleaned_before_printing(raw, shown):
    assert display_model(raw) == shown


def test_absurdly_long_model_name_does_not_stall():
    started = time.perf_counter()
    assert len(display_model("a.b@" * 100_000)) <= 80
    assert time.perf_counter() - started < 0.2


# ── 文案 ─────────────────────────────────────────────────

def test_cover_uses_current_year_wording():
    cover = sheets(BUSY)[0]
    assert cover["title"] == ["2026 Token", "账单小票"]
    assert cover["sub"] == "我这台电脑今年用 AI 的记录"
    assert cover["rows"] == [["账期", "04-15 至 12-24"], ["有记录", "3 天"], ["调用", "3 次"]]
    assert cover["total"] == "2,743,000,000"
    assert cover["barcode"] == "2743000000"
    assert cover["printed"] == "由 cc-statistics 打印"


def test_cover_names_the_year_when_it_is_not_this_year():
    cover = sheets(BUSY, today=date(2027, 1, 5))[0]
    assert cover["sub"] == "我这台电脑2026 年用 AI 的记录"


def test_tools_sheet_copy():
    many = sheets(BUSY)[1]
    assert many["title"] == "用了2款AI工具"
    assert many["note"] == ["用得最多：Claude Code", "占了全部用量的 69.9%"]
    assert many["unit"] == "亿 TOKEN"
    assert [row["name"] for row in many["rows"]] == ["Claude Code", "Codex"]
    one = sheets(BUSY[:2])[1]
    assert one["title"] == "只用了一款AI工具"
    assert one["note"] == ["这台电脑只查到这一款", "记录全来自 Codex"]


def test_months_sheet_copy():
    last = sheets(BUSY)[2]
    assert last["title"] == "最近这个月最多"
    assert last["note"] == ["按月记账，最多就是最近这月", "12月 用了 19.2亿"]
    assert [row["label"] for row in last["rows"]] == [f"{m} 月" for m in range(4, 13)]
    mid = sheets([*BUSY[:2], call("2026-06-01 10:00", out=5)])[2]
    assert mid["title"] == "单月最高记录"
    assert mid["note"][0] == "按月记账，最高在 4月"
    assert sheets(BUSY[:2])[2]["title"] == "只查到一个月"
    past = sheets(BUSY, today=date(2027, 3, 1))[2]
    assert past["title"] == "单月最高记录"
    # 十月之后没再用过：四月到十月里十月最高，但它不是「最近这个月」
    stale = sheets([*BUSY[:1], call("2026-10-01 10:00", read=900_000_000)])[2]
    assert stale["title"] == "单月最高记录"
    assert stale["note"][0] == "按月记账，最高在 10月"


def test_mix_sheet_copy_and_cells():
    high = sheets(BUSY)[3]
    assert high["title"] == "大头都在重读对话"
    assert high["note"][1] == "重读就占98.4%，新写占0.5%"
    assert sum(high["cells"]) == 1000
    low = sheets([call("2026-05-01 10:00", fresh=90, read=5, out=5)])[3]
    assert low["title"] == "账单拆开看明细"
    assert low["note"][1] == "重读占5.0%，新写的占5.0%"


def test_models_sheet_copy():
    many = sheets(BUSY)[4]
    assert many["title"] == "用了2个AI模型"
    assert many["note"] == ["第一名：claude-opus-5-5", "单这一个用了 19.2亿"]
    one = sheets(BUSY[:2])[4]
    assert one["title"] == "只用了一个AI模型"
    assert one["note"][1] == "全是 gpt-6-sol"
    crowd = [call("2026-05-01 10:00", model=f"model-{i}", out=100 - i) for i in range(9)]
    assert len(sheets(crowd)[4]["rows"]) == 5
    assert sheets(crowd)[4]["title"] == "用了9个AI模型"


def test_hours_sheet_copy():
    night = sheets(BUSY)[5]
    assert night["title"] == "凌晨也有记账"
    assert night["note"] == ["最忙时段是 11 到 12 点", "0到6点也有 1.0亿"]
    assert night["peak"] == 11
    assert len(night["ratios"]) == 24
    day = sheets(BUSY[2:])[5]
    assert day["title"] == "凌晨没有记账"
    late = sheets([call("2026-05-01 23:10", out=5)])[5]
    assert late["note"][0] == "最忙时段是 23 到 24 点"


def test_bill_sheet_adds_up_on_paper():
    bill = sheets(BUSY)[6]
    assert bill["title"] == "按官网价算总账"
    money = {label: int(re.sub(r"[^\d]", "", value)) for label, value in bill["rows"]}
    assert money["没有缓存的价"] - money["缓存省下"] == int(re.sub(r"[^\d]", "", bill["pay"]))
    assert bill["label"] == ["按 12-24 官网", "API 价折算"]
    assert [row[0] for row in bill["table"]] == ["用量最大的月", "最贵的一天"]
    assert bill["table"][0][1] == "12 月"
    assert bill["stamp"] == "折算非实付"


def test_bill_sheet_when_cache_costs_more_than_it_saves():
    calls = [call("2026-05-01 10:00", model="claude-opus-5-5", w5=1_000_000)]
    bill = sheets(calls)[6]
    assert bill["rows"] == [["没有缓存的价", "$4.00"], ["缓存多花", "+$1.00"]]
    assert bill["pay"] == "$5.00"


def test_bill_sheet_never_prints_zero_for_unpriced_usage():
    calls = [
        call("2026-05-01 10:00", model="mystery-9", read=900_000_000),
        call("2026-06-01 10:00", model="gpt-6-sol", out=1_000_000),
    ]
    bill = sheets(calls)[6]
    assert bill["table"] == [["用量最大的月", "5 月", "无价目"], ["最贵的一天", "06-01", "$10.00"]]


def test_bill_sheet_says_less_than_a_cent_everywhere():
    bill = sheets([call("2026-05-01 10:00", out=1)])[6]
    assert bill["pay"] == "<$0.01"
    assert bill["rows"] == [["没有缓存的价", "<$0.01"], ["缓存省下", "$0.00"]]


def test_bill_sheet_without_any_cache():
    bill = sheets([call("2026-05-01 10:00", out=1_000_000)])[6]
    assert bill["rows"] == [["没有缓存的价", "$10.00"], ["缓存省下", "$0.00"]]


def test_last_sheet_mentions_files_that_were_left_out():
    last = sheets(BUSY)[7]
    assert last["title"] == "对账须知"
    assert len(last["rules"]) == 3
    assert last["rules"][0] == ["只算这台电脑还留着的记录", "删掉的、别的电脑上的不算"]
    assert last["cta"] == "用 cc-statistics 打张自己的"
    assert last["command"] == "cc-stats --receipt"
    assert last["notices"] == []
    assert sheets(BUSY, skipped_zst=3)[7]["notices"] == ["另有 3 个压缩文件没算进去"]


def test_last_sheet_mentions_usage_that_has_no_price():
    """只有一部分模型没价目时，账单联的总价是少算的，图上得说一声。"""
    known = call("2026-05-01 10:00", out=100_000)
    unknown = call("2026-05-01 10:00", model="mystery-9", read=900_000_000)
    assert sheets([known, unknown])[7]["notices"] == ["另有 9.0 亿 token 无价目，没算钱"]
    # 不到百分之一，对总价没影响，只在终端说
    assert sheets([*BUSY, call("2026-05-01 10:00", model="mystery-9", read=189_000)])[7]["notices"] == []
    # 全都没价目时，账单联本身就写着「无价目」
    assert sheets([unknown])[7]["notices"] == []


def test_one_model_spelled_two_ways_is_one_row():
    page_five = sheets([
        call("2026-05-01 10:00", model="claude-opus-5-5", out=100),
        call("2026-05-01 11:00", model="anthropic/claude-opus-5-5", out=50),
        call("2026-05-01 12:00", model="gpt-6-sol", out=120),
    ])[4]
    assert page_five["title"] == "用了2个AI模型"
    assert [(row["name"], row["amount"]) for row in page_five["rows"]] == [("claude-opus-5-5", "150"), ("gpt-6-sol", "120")]


def test_barcode_digits_are_even():
    assert sheets([call("2026-05-01 10:00", out=12_345)])[0]["barcode"] == "012345"


# 故意比实现宽：任何「字母.字母」结尾的词都当网址，不用同一份后缀名单自证清白
URL = re.compile(r"://|www\.|github|二维码|@|[a-z0-9-]\.[a-z]{2,}(?![\w-])|\d+\.\d+\.\d+\.\d+", re.I)
DRAWING = ("paper.js", "draw.js", "sheets.js")


def printed(value) -> list[str]:
    """小票数据里会被画出来的每一段字。"""
    if isinstance(value, dict):
        return [text for item in value.values() for text in printed(item)]
    if isinstance(value, list):
        return [text for item in value for text in printed(item)]
    return [str(value)]


def test_no_link_is_drawn_on_any_sheet():
    """用户会把图发到不许带外站网址的平台。连模型名里夹带的网址也不能印上去。"""
    names = ["https://api.example.com/v1", "example.xyz:my-model", "https://hub.example.travel", "someone@example.co:m"]
    calls = [*BUSY, *(call("2026-05-01 10:00", model=name, read=10**9 + i) for i, name in enumerate(names))]
    texts = printed(sheets(calls, skipped_zst=3))
    assert "用 cc-statistics 打张自己的" in texts and "由 cc-statistics 打印" in texts
    assert [text for text in texts if URL.search(text)] == []


def test_drawing_scripts_carry_no_link_of_their_own():
    for name in DRAWING:
        literals = re.findall(r"'[^'\n]*'|\"[^\"\n]*\"|`[^`]*`", page._template(name))
        words = [re.sub(r"\$\{[^}]*\}", "", text) for text in literals]
        assert words and [text for text in words if URL.search(text)] == [], name
    # 只有画图脚本能往图上写字，网页脚本不碰画布文字
    assert "fillText" not in page._template("app.js")


def test_project_link_lives_on_the_page_outside_the_sheets():
    shell = page._template("receipt.html")
    assert shell.count("github.com") == 1
    assert shell.index("</main>") < shell.index("github.com") < shell.index("</footer>")


# ── HTML ─────────────────────────────────────────────────

def html(calls) -> str:
    return render_html(build_sheets(summarize(calls, 2026), today=TODAY))


def test_html_is_one_offline_file():
    text = html(BUSY)
    assert "{{" not in text
    assert not re.search(r"<(?:script|img|link|iframe)[^>]+(?:src|href)\s*=\s*[\"']?(?:https?:)?//", text)
    assert "@import" not in text and "@font-face" not in text
    assert "foreignObject" not in text and "html2canvas" not in text
    assert "default-src 'none'" in text
    links = re.findall(r"https?://[^\s\"'<>)]+", text)
    assert set(links) == {"https://github.com/androidZzT/cc-statistics"}


def test_html_embeds_model_names_safely():
    text = html([call("2026-05-01 10:00", model="</script><script>alert(1)", out=5)])
    assert "<script>alert(1)" not in text


def test_html_has_no_private_data(tmp_path, monkeypatch):
    """路径、项目名、用户名、会话 ID、对话内容都不能进成品。"""
    from cc_stats.receipt.scanner import scan
    from cc_stats.sources import SourceKind

    from .receipt_fixtures import claude_call, codex_call, codex_meta, codex_turn, rollout, write_lines

    monkeypatch.setenv("CC_STATS_CODEX_HOME", str(tmp_path / "codex"))
    monkeypatch.setenv("CC_STATS_CLAUDE_PROJECTS_DIR", str(tmp_path / "claude"))
    rollout(tmp_path / "codex", "01a0-session-id", [
        codex_meta("01a0-session-id", "/Users/fake-person/secret-project"),
        codex_turn("/Users/fake-person/models/local.gguf"),
        codex_call("2026-05-01T02:00:00Z", 10, 10, 0, 1),
    ])
    write_lines(tmp_path / "claude" / "-Users-fake-person-secret-project" / "claude-session.jsonl", [
        claude_call("2026-05-01T02:00:00Z", "msg_private", request="req_private"),
    ])
    found = scan((SourceKind.CODEX, SourceKind.CLAUDE), workers=1)
    text = render_html(build_sheets(summarize(found.calls(), 2026), today=TODAY))
    assert "local.gguf" in text
    for secret in (
        "fake-person", "secret-project", "/Users/", str(tmp_path), "01a0-session-id",
        "claude-session", "msg_private", "req_private", "编造的对话",
    ):
        assert secret not in text, secret
