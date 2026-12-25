"""把汇总数写成 8 张小票上的字，并拼成一个离线 HTML。

数字怎么写、选哪句文案都在这里定；template/ 里的脚本只负责画。
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from datetime import date
from functools import lru_cache
from importlib.resources import files
from typing import Any

from .model_names import merge_by_name
from .prices import PRICES_CHECKED_ON
from .summary import Amount, Summary

COMMAND = "cc-stats --receipt"
# 写进 HTML 头部，重打时靠它认出是自己的旧文件
MARKER = '<meta name="generator" content="cc-statistics receipt">'

_YI, _WAN = 100_000_000, 10_000
_CELLS = 1000
_TOP_MODELS = 5
_NIGHT_HOURS = range(6)
_STAMP = "折算非实付"
_NO_PRICE = "无价目"
_WORTH_NOTING = 0.01  # 没价目的用量到了总量的这个比例，才占图上一行
_SCRIPTS = ("paper.js", "draw.js", "sheets.js", "app.js")


# ── 数字写法 ─────────────────────────────────────────────

def _unit_for(largest: int) -> tuple[int, str]:
    if largest >= _YI:
        return _YI, "亿"
    if largest >= _WAN:
        return _WAN, "万"
    return 1, ""


def _in_unit(value: int, unit: int, digits: int) -> str:
    if unit == 1:
        return f"{value:,}"
    smallest = 10**-digits
    if 0 < value / unit < smallest:
        return f"<{smallest:.{digits}f}"
    return f"{value / unit:,.{digits}f}"


def format_tokens(value: int) -> str:
    unit, name = _unit_for(value)
    if unit == _WAN and round(value / _WAN, 1) >= _WAN:  # 9999.99 万写成 1.0 亿
        unit, name = _YI, "亿"
    return f"{_in_unit(value, unit, 1)} {name}".strip()


def format_percent(part: int, whole: int) -> str:
    """不是零就不写成 0.0，不是全部就不写成 100.0。"""
    percent = part / whole * 100 if whole else 0.0
    if 0 < percent < 0.1:
        return "<0.1"
    if part < whole and round(percent, 1) >= 100:
        return "99.9"
    return f"{percent:.1f}"


def format_money(value: float, *, cents: bool | None = None) -> str:
    if 0 < value < 0.01:
        return "<$0.01"
    cents = value < 100 if cents is None else cents
    return f"${value:,.2f}" if cents else f"${value:,.0f}"


def _day(day: date) -> str:
    return day.strftime("%m-%d")


# ── 文案 ─────────────────────────────────────────────────

@lru_cache(maxsize=1)
def _copy() -> dict[str, Any]:
    return json.loads(_template("copy.json"))


def _template(name: str) -> str:
    return (files(__package__) / "template" / name).read_text(encoding="utf-8")


def _lines(text: str, **values: object) -> list[str]:
    """` / ` 是换行。先断行再填值，免得值里带斜杠也被断开。"""
    return [line.format(**values) for line in text.split(" / ")]


def _heading(page: str, variant: str, **values: object) -> dict[str, Any]:
    text = _copy()[page][variant]
    return {"title": text["title"].format(**values), "note": _lines(text["note"], **values)}


def _compact(value: int) -> str:
    return format_tokens(value).replace(" ", "")


def _top(amounts: dict, by: str = "tokens"):
    return max(amounts, key=lambda key: getattr(amounts[key], by))


# ── 8 张小票 ─────────────────────────────────────────────

def build_sheets(summary: Summary, *, today: date, skipped_zst: int = 0) -> dict[str, Any]:
    """画图脚本需要的全部内容。只放会印出来的字，不放原始记录里的任何标识。"""
    return {
        "year": summary.year,
        "sheets": [
            _cover(summary, today),
            _tools(summary),
            _months(summary, today),
            _mix(summary.total),
            _models(summary),
            _hours(summary),
            _bill(summary, today),
            _notes(summary, skipped_zst),
        ],
    }


def _cover(summary: Summary, today: date) -> dict[str, Any]:
    text = _copy()["p1"]
    first, last = _day(summary.first_day), _day(summary.last_day)
    sub = text["sub"]
    if summary.year != today.year:
        sub = sub.replace("今年", f"{summary.year} 年")
    return {
        "kind": "cover",
        "title": _lines(text["title"], year=summary.year),
        "sub": sub,
        "rows": [
            ["账期", first if first == last else f"{first} 至 {last}"],
            ["有记录", f"{summary.active_days:,} 天"],
            ["调用", f"{summary.total.calls:,} 次"],
        ],
        "total": f"{summary.total.tokens:,}",
        "barcode": _barcode(summary.total.tokens),
        "printed": "由 cc-statistics 打印",
    }


def _barcode(value: int) -> str:
    """Code 128-C 两位一组，位数要凑成双数。"""
    digits = str(value)
    return digits.zfill(len(digits) + len(digits) % 2)


def _ranked(amounts: dict[str, Amount]) -> list[tuple[str, Amount]]:
    used = [(name, amount) for name, amount in amounts.items() if amount.tokens]
    return sorted(used, key=lambda item: item[1].tokens, reverse=True)


def _tools(summary: Summary) -> dict[str, Any]:
    ranked = _ranked(summary.tools)
    name, largest = ranked[0]
    unit, unit_name = _unit_for(largest.tokens)
    share = format_percent(largest.tokens, summary.total.tokens)
    return {
        "kind": "tools",
        **_heading("p2", "one" if len(ranked) == 1 else "many", n=len(ranked), tool=name, pct=share),
        "unit": f"{unit_name} TOKEN".strip(),
        "rows": [
            {
                "name": tool,
                "calls": f"{amount.calls:,}",
                "amount": _in_unit(amount.tokens, unit, 2),
                "ratio": amount.tokens / largest.tokens,
            }
            for tool, amount in ranked
        ],
        "total": f"{_in_unit(summary.total.tokens, unit, 2)} {unit_name}".strip(),
    }


def _months(summary: Summary, today: date) -> dict[str, Any]:
    months = {month: amount for month, amount in summary.months.items() if amount.tokens}
    peak = _top(months)
    first, last = min(months), max(months)
    if len(months) == 1:
        variant = "single"
    elif (summary.year, peak) == (today.year, today.month):
        variant = "peak_last"
    else:
        variant = "peak_mid"
    largest = months[peak].tokens
    unit, unit_name = _unit_for(largest)
    used = {month: months.get(month, Amount()).tokens for month in range(first, last + 1)}
    return {
        "kind": "months",
        **_heading("p3", variant, month=f"{peak}月", token=_compact(largest)),
        "unit": f"单位：{unit_name} token".replace("： ", "："),
        "rows": [
            {
                "label": f"{month} 月",
                "amount": _in_unit(tokens, unit, 1),
                "ratio": tokens / largest,
                "peak": month == peak,
            }
            for month, tokens in used.items()
        ],
    }


def _mix(total: Amount) -> dict[str, Any]:
    parts = [("缓存读", total.read), ("新输入", total.fresh), ("缓存写", total.write), ("AI 写出来的", total.output)]
    read, written = (format_percent(value, total.tokens) for value in (total.read, total.output))
    return {
        "kind": "mix",
        **_heading("p4", "high" if total.read * 2 > total.tokens else "low", read=read, out=written),
        "cells": _share_cells([value for _, value in parts]),
        "caption": "1 格 = 总量的千分之一",
        "legend": [[label, f"{format_percent(value, total.tokens)}%"] for label, value in parts],
    }


def _share_cells(values: list[int]) -> list[int]:
    """按比例分 1000 格，零头给余数最大的，保证总和正好。"""
    whole = sum(values)
    cells = [value * _CELLS // whole for value in values]
    by_remainder = sorted(range(len(values)), key=lambda i: values[i] * _CELLS % whole, reverse=True)
    extra = set(by_remainder[: _CELLS - sum(cells)])
    return [count + (index in extra) for index, count in enumerate(cells)]


def _models(summary: Summary) -> dict[str, Any]:
    ranked = merge_by_name({model: amount.tokens for model, amount in summary.models.items()})
    name, largest = ranked[0]
    return {
        "kind": "models",
        **_heading(
            "p5",
            "one" if len(ranked) == 1 else "many",
            n=len(ranked),
            model=name,
            token=_compact(largest),
        ),
        "rows": [
            {"name": model, "amount": format_tokens(tokens), "ratio": tokens / largest}
            for model, tokens in ranked[:_TOP_MODELS]
        ],
    }


def _hours(summary: Summary) -> dict[str, Any]:
    tokens = [summary.hours.get(hour, Amount()).tokens for hour in range(24)]
    peak = tokens.index(max(tokens))
    night = sum(tokens[hour] for hour in _NIGHT_HOURS)
    busiest, priciest = _top(summary.days), _top_cost(summary.days)
    return {
        "kind": "hours",
        **_heading("p6", "night" if night else "day", h1=peak, h2=peak + 1, night=_compact(night)),
        "ratios": [value / tokens[peak] for value in tokens],
        "peak": peak,
        "axis": [peak, *(hour for hour in (0, 6, 18, 23) if abs(hour - peak) >= 2)],
        "rows": [
            [f"最忙一天 {_day(busiest)}", format_tokens(summary.days[busiest].tokens)],
            [f"最贵一天 {_day(priciest)}", _cost(summary.days[priciest], "折 ")],
            ["最长一个对话", format_tokens(summary.longest_session_tokens)],
            ["连续没断过", f"{summary.longest_streak:,} 天"],
        ],
    }


def _top_cost(amounts: dict):
    """花钱最多的那个；全都没价目时退回用量最多的。"""
    return max(amounts, key=lambda key: (amounts[key].usd, amounts[key].tokens))


def _cost(amount: Amount, prefix: str = "") -> str:
    """有用量却是 0 元，只可能是模型没有价目，不能印成免费。"""
    return f"{prefix}{format_money(amount.usd)}" if amount.usd or not amount.tokens else _NO_PRICE


def _bill(summary: Summary, today: date) -> dict[str, Any]:
    month, day = _top(summary.months), _top_cost(summary.days)
    checked = _day(PRICES_CHECKED_ON) if PRICES_CHECKED_ON.year == today.year else PRICES_CHECKED_ON.isoformat()
    rows, pay = _bill_rows(summary.total)
    return {
        "kind": "bill",
        **_heading("p7", "one"),
        "rows": rows,
        "label": [f"按 {checked} 官网", "API 价折算"],
        "pay": pay,
        "table": [
            ["用量最大的月", f"{month} 月", _cost(summary.months[month])],
            ["最贵的一天", _day(day), _cost(summary.days[day])],
        ],
        "stamp": _STAMP,
    }


def _bill_rows(total: Amount) -> tuple[list[list[str]], str]:
    """先各自取整再相减，让小票上的三个数能对上。"""
    if not total.usd:
        return [["没有缓存的价", _NO_PRICE], ["缓存省下", _NO_PRICE]], _NO_PRICE
    cents = total.usd < 100
    digits = 2 if cents else 0
    full, pay = round(total.no_cache_usd, digits), round(total.usd, digits)
    saved = round(full - pay, digits)
    difference = format_money(abs(saved), cents=cents)
    if saved < 0:
        second = ["缓存多花", f"+{difference}"]
    else:
        second = ["缓存省下", f"-{difference}" if saved else difference]
    # 不到一分钱会取整成 0，这时按原数写成「<$0.01」
    shown = [format_money(rounded or exact, cents=cents) for rounded, exact in ((full, total.no_cache_usd), (pay, total.usd))]
    return [["没有缓存的价", shown[0]], second], shown[1]


def _notes(summary: Summary, skipped_zst: int) -> dict[str, Any]:
    text = _copy()["p8"]
    return {
        "kind": "notes",
        "title": text["title"],
        "rules": [_lines(rule) for rule in text["rules"]],
        "notices": _notices(summary, skipped_zst),
        "footer": text["footer"],
        "barcode": _barcode(summary.total.tokens),
        "number": f"{summary.total.tokens:,}",
        "cta": text["cta"],
        "command": COMMAND,
    }


def _notices(summary: Summary, skipped_zst: int) -> list[str]:
    """会让人误读总数或总价的缺口，在图上也说一声。"""
    unpriced = sum(summary.unpriced.values())
    # 全都没价目时账单联本身就写着「无价目」，不用再说
    misleading = summary.total.usd and unpriced >= summary.total.tokens * _WORTH_NOTING
    return [
        *([f"另有 {skipped_zst:,} 个压缩文件没算进去"] if skipped_zst else []),
        *([f"另有 {format_tokens(unpriced)} token {_NO_PRICE}，没算钱"] if misleading else []),
    ]


# ── HTML ─────────────────────────────────────────────────

def render_html(sheets: dict[str, Any]) -> str:
    return _fill(
        _template("receipt.html"),
        {
            "marker": MARKER,
            "year": str(int(sheets["year"])),
            "style": _template("receipt.css"),
            "data": _script_json(sheets),
            "script": "\n".join(_template(name) for name in _SCRIPTS),
        }.items(),
    )


def _fill(template: str, values: Iterable[tuple[str, str]]) -> str:
    """一次扫描填完占位符，填进去的内容不会再被当成占位符。"""
    table = dict(values)
    return re.sub(r"\{\{(\w+)\}\}", lambda match: table[match[1]], template)


def _script_json(value: object) -> str:
    """嵌进 <script> 的 JSON：模型名是外部输入，不能提前闭合标签。"""
    text = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    escapes = {"<": "\\u003c", ">": "\\u003e", "&": "\\u0026", "\u2028": "\\u2028", "\u2029": "\\u2029"}
    return "".join(escapes.get(ch, ch) for ch in text)
