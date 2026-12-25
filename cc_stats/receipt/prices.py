"""价目表，以及小票的算法：按每次请求算钱，认不出的模型不给价。

2026-12-24 对着官网核过：
- Anthropic: https://platform.claude.com/docs/en/about-claude/pricing
- OpenAI:    https://developers.openai.com/api/docs/pricing（已下线的旧款看各自的模型页）
- Google:    https://ai.google.dev/gemini-api/docs/pricing
             https://cloud.google.com/vertex-ai/generative-ai/pricing

价格数据只有这一份：cc_stats/pricing.py 从这里取标准档，Mac App 的 CostEstimator.swift 要跟着改。
"""

from __future__ import annotations

import re
from datetime import date
from typing import NamedTuple

from .records import Call

PRICES_CHECKED_ON = date(2026, 12, 24)
_MILLION = 1_000_000


class Rate(NamedTuple):
    """每百万 token 的美元价。"""

    fresh: float
    write_5m: float
    write_1h: float
    read: float
    output: float


class Price(NamedTuple):
    base: Rate
    long: Rate | None = None
    long_over: int = 0  # 整个提示（含缓存）超过这个数，整次请求按 long 算
    fast: float = 1.0  # fast 模式的倍数；官网没列 fast 价的模型按标准价


class Cost(NamedTuple):
    usd: float
    no_cache_usd: float


def _claude(fresh: float, read: float, output: float, fast: float = 1.0) -> Price:
    return Price(_claude_rate(fresh, read, output), fast=fast)


def _claude_rate(fresh: float, read: float, output: float) -> Rate:
    return Rate(fresh, fresh * 1.25, fresh * 2, read, output)


def _gpt(fresh: float, read: float, output: float, *, long: bool = False, write: bool = False) -> Price:
    """long：超过 272K 输入时输入、缓存 ×2，输出 ×1.5。write：官网单列了缓存写的价。"""
    base = Rate(fresh, *((fresh * 1.25, fresh * 2.5) if write else (fresh, fresh)), read, output)
    if not long:
        return Price(base)
    return Price(base, Rate(*(x * 2 for x in base[:4]), output * 1.5), 272_000)


def _gemini(fresh: float, read: float, output: float) -> Price:
    return Price(Rate(fresh, fresh, fresh, read, output))


def _gemini_tiered(low: Rate, high: Rate) -> Price:
    return Price(low, high, 200_000)


PRICES: dict[str, Price] = {
    # Anthropic：缓存写 5 分钟 ×1.25，1 小时 ×2
    "claude-fable-5-2": _claude(8, 0.20, 40, fast=2),
    "claude-mythos-5-2": _claude(8, 0.20, 40, fast=2),
    "claude-fable-5-1": _claude(10, 0.25, 50),
    "claude-mythos-5-1": _claude(10, 0.25, 50),
    "claude-fable-5": _claude(10, 1.00, 50),
    "claude-mythos-5": _claude(10, 1.00, 50),
    "claude-opus-5-6": _claude(4, 0.20, 20, fast=2),
    "claude-opus-5-5": _claude(4, 0.20, 20, fast=2),
    "claude-opus-5": _claude(5, 0.50, 25, fast=2),
    "claude-opus-4-8": _claude(5, 0.50, 25),
    "claude-opus-4-7": _claude(5, 0.50, 25),
    "claude-opus-4-6": _claude(5, 0.50, 25),
    "claude-opus-4-5": _claude(5, 0.50, 25),
    "claude-opus-4-1": _claude(15, 1.50, 75),
    "claude-opus-4": _claude(15, 1.50, 75),
    "claude-sonnet-5-6": _claude(2, 0.10, 10),
    "claude-sonnet-5-5": _claude(2, 0.10, 10),
    "claude-sonnet-5": _claude(2, 0.20, 10),
    "claude-sonnet-4-6": _claude(3, 0.30, 15),
    "claude-sonnet-4-5": _claude(3, 0.30, 15),
    "claude-sonnet-4": _claude(3, 0.30, 15),
    "claude-haiku-5-5": Price(_claude_rate(0.10, 0.01, 0.50), _claude_rate(0.50, 0.05, 2.50), 100_000),
    "claude-haiku-4-5": _claude(1, 0.10, 5),
    # OpenAI
    "gpt-6.3-astra": _gpt(8, 0.40, 40, long=True, write=True),
    "gpt-6.2-astra": _gpt(8, 0.40, 40, long=True, write=True),
    "gpt-6-astra": _gpt(10, 1.00, 50, long=True, write=True),
    "gpt-6.2-sol": _gpt(2, 0.10, 10, long=True, write=True),
    "gpt-6.1-sol": _gpt(2, 0.10, 10, long=True, write=True),
    "gpt-6-sol": _gpt(2, 0.20, 10, long=True, write=True),
    "gpt-6.1-terra": _gpt(1, 0.05, 5, long=True, write=True),
    "gpt-6-luna": _gpt(0.10, 0.01, 0.50, long=True, write=True),
    "gpt-5.6-sol": _gpt(5, 0.50, 30, long=True, write=True),
    "gpt-5.6-terra": _gpt(2, 0.20, 12, long=True, write=True),
    "gpt-5.6-luna": _gpt(0.20, 0.02, 1.20, long=True, write=True),
    "gpt-5.5": _gpt(5, 0.50, 30, long=True),
    "gpt-5.4": _gpt(2.50, 0.25, 15, long=True),
    "gpt-5.4-mini": _gpt(0.75, 0.075, 4.50),
    "gpt-5.4-nano": _gpt(0.20, 0.02, 1.25),
    "gpt-5.3-codex": _gpt(1.75, 0.175, 14),
    "gpt-5.2-codex": _gpt(1.75, 0.175, 14),
    "gpt-5.2": _gpt(1.75, 0.175, 14),
    "gpt-5.1-codex-max": _gpt(1.25, 0.125, 10),
    "gpt-5.1-codex-mini": _gpt(0.25, 0.025, 2),
    "gpt-5.1-codex": _gpt(1.25, 0.125, 10),
    "gpt-5.1": _gpt(1.25, 0.125, 10),
    "gpt-5-codex": _gpt(1.25, 0.125, 10),
    "gpt-5-mini": _gpt(0.25, 0.025, 2),
    "gpt-5": _gpt(1.25, 0.125, 10),
    "codex-mini": _gpt(1.50, 0.375, 6),
    # Google
    "gemini-4-argon": _gemini(4, 0.20, 20),
    "gemini-4-carbon": _gemini(4, 0.20, 20),
    "gemini-4-neon": _gemini(3, 0.15, 15),
    "gemini-4-neon-s": _gemini(3, 0.15, 15),  # 官网没单列，Antigravity 里的 neon 变体
    "gemini-4-hydrogen": _gemini(1.50, 0.075, 7.50),
    "gemini-helium": _gemini(1.50, 0.075, 7.50),
    "gemini-3.8-flash": _gemini(0.75, 0.075, 3.75),
    "gemini-3.6-flash": _gemini(0.75, 0.075, 3.75),
    "gemini-3.5-flash": _gemini(1.50, 0.15, 9),
    "gemini-3.5-flash-lite": _gemini(0.30, 0.03, 2.50),
    "gemini-3.1-pro": _gemini_tiered(Rate(2, 2, 2, 0.20, 12), Rate(4, 4, 4, 0.40, 18)),
    "gemini-3.1-flash-lite": _gemini(0.25, 0.025, 1.50),
    "gemini-3-flash": _gemini(0.50, 0.05, 3),
    "gemini-2.5-pro": _gemini_tiered(Rate(1.25, 1.25, 1.25, 0.125, 10), Rate(2.50, 2.50, 2.50, 0.25, 15)),
    "gemini-2.5-flash": _gemini(0.30, 0.03, 2.50),
    "gemini-2.5-flash-lite": _gemini(0.10, 0.01, 0.40),
}

# 名字后面不影响单价的尾巴，一次剥一个：上下文标记、云厂商版本、日期、思考档位、预览标记
_SUFFIX = re.compile(
    r"(?:\[[^\]]*\]|-v\d+(?::\d+)?|[-@]20\d{6}|-20\d{2}-\d{2}-\d{2}"
    r"|-(?:minimal|low|medium|high|xhigh|max|tiered|thinking|preview|latest))$"
)
_CLOUD_PREFIX = re.compile(r"^(?:[a-z]{2,6}\.)?anthropic\.")


def find_price(model: str) -> Price | None:
    """整名对得上才给价。新出的、别家的、改过名的一律返回 None。"""
    name = _CLOUD_PREFIX.sub("", model.strip().lower().rsplit("/", 1)[-1])
    if name.startswith("claude"):
        name = name.replace(".", "-")
    while name:
        if name in PRICES:
            return PRICES[name]
        shorter = _SUFFIX.sub("", name)
        if shorter == name:
            return None
        name = shorter
    return None


def price_call(call: Call) -> Cost | None:
    price = find_price(call.model)
    if price is None:
        return None
    is_long = price.long is not None and call.prompt > price.long_over
    rate = price.long if is_long else price.base
    scale = (price.fast if call.fast else 1.0) / _MILLION
    output = call.output * rate.output
    paid = (
        call.fresh * rate.fresh
        + call.write_5m * rate.write_5m
        + call.write_1h * rate.write_1h
        + call.read * rate.read
    )
    return Cost((paid + output) * scale, (call.prompt * rate.fresh + output) * scale)
