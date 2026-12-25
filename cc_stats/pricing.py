"""统一模型定价与匹配逻辑。"""

from __future__ import annotations

from typing import Any, TypedDict

from .receipt.prices import PRICES, Price, find_price


class Pricing(TypedDict):
    """USD per 1M tokens."""

    input: float
    output: float
    cache_read: float
    cache_create: float


# 价格数据只有一份：cc_stats/receipt/prices.py（2026-12-24 对着官网核过）。
# Mac App 的 CostEstimator.swift 要跟着改，tests/test_pricing_table.py 会比对两边。
#
# 现有统计是按模型汇总后再算钱，分不出长上下文、1 小时缓存写和 fast 模式，
# 所以只取标准档：短上下文、5 分钟缓存写、不加速。


def _standard_rate(price: Price) -> Pricing:
    base = price.base
    return {
        "input": base.fresh,
        "output": base.output,
        "cache_read": base.read,
        "cache_create": base.write_5m,
    }


# 历史模型：小票的表里没有，旧会话还会用到，沿用 2026-06-10 核过的价
_HISTORICAL: dict[str, Pricing] = {
    "claude-haiku-legacy": {"input": 0.8, "output": 4.0, "cache_read": 0.08, "cache_create": 1.0},
    "gpt-5.5-pro": {"input": 30.00, "output": 180.00, "cache_read": 30.00, "cache_create": 30.00},
    "gpt-5.4-pro": {"input": 30.00, "output": 180.00, "cache_read": 30.00, "cache_create": 30.00},
    "chat-latest": {"input": 5.00, "output": 30.00, "cache_read": 0.50, "cache_create": 5.00},
    "gpt-5.3-chat-latest": {"input": 5.00, "output": 30.00, "cache_read": 0.50, "cache_create": 5.00},
    "gpt-4o": {"input": 2.50, "output": 10.00, "cache_read": 1.25, "cache_create": 2.50},
    "gpt-4o-mini": {"input": 0.15, "output": 0.60, "cache_read": 0.075, "cache_create": 0.15},
    "o1": {"input": 15.00, "output": 60.00, "cache_read": 7.50, "cache_create": 15.00},
    "o3": {"input": 10.00, "output": 40.00, "cache_read": 2.50, "cache_create": 10.00},
    "o3-mini": {"input": 1.10, "output": 4.40, "cache_read": 0.55, "cache_create": 1.10},
    "o4-mini": {"input": 1.10, "output": 4.40, "cache_read": 0.55, "cache_create": 1.10},
    "gemini-2.0-flash": {"input": 0.10, "output": 0.40, "cache_read": 0.025, "cache_create": 0.10},
}

MODEL_PRICING: dict[str, Pricing] = {
    **{name: _standard_rate(price) for name, price in PRICES.items()},
    **_HISTORICAL,
}


def match_model_pricing(model: str) -> Pricing:
    """根据模型名匹配单价，未知模型按同厂商主力模型保守回退。"""
    known = find_price(model)  # 整名对得上（剥掉日期、档位后缀）才算认得，长短名字不会互相抢
    if known is not None:
        return _standard_rate(known)
    return _fallback_pricing(model.lower())


def _fallback_pricing(lower: str) -> Pricing:
    """历史模型，以及表里没有的新名字：按名字里的关键词找，再按厂商回退。"""
    if lower == "agy-unknown":
        return {"input": 0.0, "output": 0.0, "cache_read": 0.0, "cache_create": 0.0}

    # OpenAI / Codex
    if "gpt-5.5-pro" in lower:
        return MODEL_PRICING["gpt-5.5-pro"]
    if "gpt-5.5" in lower:
        return MODEL_PRICING["gpt-5.5"]
    if "gpt-5.4-pro" in lower:
        return MODEL_PRICING["gpt-5.4-pro"]
    if "gpt-5.4-mini" in lower:
        return MODEL_PRICING["gpt-5.4-mini"]
    if "gpt-5.4-nano" in lower:
        return MODEL_PRICING["gpt-5.4-nano"]
    if "gpt-5.4" in lower:
        return MODEL_PRICING["gpt-5.4"]
    if "chat-latest" in lower:
        return MODEL_PRICING["chat-latest"]
    if "gpt-5.3-chat-latest" in lower:
        return MODEL_PRICING["gpt-5.3-chat-latest"]
    if "gpt-5.3-codex" in lower:
        return MODEL_PRICING["gpt-5.3-codex"]
    if "gpt-5" in lower and "codex" in lower:
        return MODEL_PRICING["gpt-5.3-codex"]
    if "gpt-5" in lower:
        return MODEL_PRICING["gpt-5.5"]
    if "gpt-4o-mini" in lower:
        return MODEL_PRICING["gpt-4o-mini"]
    if "gpt-4o" in lower:
        return MODEL_PRICING["gpt-4o"]
    if "o4-mini" in lower:
        return MODEL_PRICING["o4-mini"]
    if "o3-mini" in lower:
        return MODEL_PRICING["o3-mini"]
    if "o3" in lower:
        return MODEL_PRICING["o3"]
    if "o1" in lower:
        return MODEL_PRICING["o1"]

    # Gemini
    if "gemini-4-argon" in lower:
        return MODEL_PRICING["gemini-4-argon"]
    if "gemini-4-carbon" in lower:
        return MODEL_PRICING["gemini-4-carbon"]
    if "gemini-4-neon" in lower:
        return MODEL_PRICING["gemini-4-neon"]
    if "gemini-4-hydrogen" in lower:
        return MODEL_PRICING["gemini-4-hydrogen"]
    if "gemini-3.5-flash" in lower:
        return MODEL_PRICING["gemini-3.5-flash"]
    if "gemini-3.1-pro" in lower:
        return MODEL_PRICING["gemini-3.1-pro"]
    if "gemini-3.1-flash-lite" in lower:
        return MODEL_PRICING["gemini-3.1-flash-lite"]
    if "gemini-3-flash" in lower:
        return MODEL_PRICING["gemini-3-flash"]
    if "gemini-3" in lower:
        return MODEL_PRICING["gemini-3.5-flash"]
    if "gemini-2.5-pro" in lower:
        return MODEL_PRICING["gemini-2.5-pro"]
    if "gemini-2.5-flash-lite" in lower:
        return MODEL_PRICING["gemini-2.5-flash-lite"]
    if "gemini-2.5-flash" in lower:
        return MODEL_PRICING["gemini-2.5-flash"]
    if "gemini-2.0-flash" in lower:
        return MODEL_PRICING["gemini-2.0-flash"]
    if "gemini" in lower:
        return MODEL_PRICING["gemini-3.5-flash"]

    # Claude
    if "fable" in lower:
        return MODEL_PRICING["claude-fable-5"]
    if "mythos" in lower:
        return MODEL_PRICING["claude-mythos-5"]
    if "opus" in lower:
        if "4.8" in lower or "4-8" in lower:
            return MODEL_PRICING["claude-opus-4-8"]
        if "4.7" in lower or "4-7" in lower:
            return MODEL_PRICING["claude-opus-4-7"]
        if "4.6" in lower or "4-6" in lower:
            return MODEL_PRICING["claude-opus-4-6"]
        if "4.5" in lower or "4-5" in lower:
            return MODEL_PRICING["claude-opus-4-5"]
        if "4.1" in lower or "4-1" in lower:
            return MODEL_PRICING["claude-opus-4-1"]
        if "4" in lower:
            return MODEL_PRICING["claude-opus-4"]
        return MODEL_PRICING["claude-opus-4-8"]
    if "haiku" in lower:
        if "4.5" in lower or "4-5" in lower:
            return MODEL_PRICING["claude-haiku-4-5"]
        return MODEL_PRICING["claude-haiku-legacy"]
    if "sonnet" in lower:
        if "4.6" in lower or "4-6" in lower:
            return MODEL_PRICING["claude-sonnet-4-6"]
        if "4.5" in lower or "4-5" in lower:
            return MODEL_PRICING["claude-sonnet-4-5"]
        return MODEL_PRICING["claude-sonnet-4"]

    # 厂商回退（防止历史脏数据导致费用完全丢失）
    if "gpt" in lower or lower.startswith("o"):
        return MODEL_PRICING["gpt-5.5"]
    if "gemini" in lower:
        return MODEL_PRICING["gemini-3.5-flash"]
    return MODEL_PRICING["claude-sonnet-4-6"]


def is_claude_model(model: str) -> bool:
    lower = model.lower()
    return (
        "claude" in lower
        or "sonnet" in lower
        or "opus" in lower
        or "haiku" in lower
        or "fable" in lower
        or "mythos" in lower
    )


def estimate_cost_from_token_by_model(token_by_model: dict[str, Any]) -> float:
    """按 token_by_model 估算总费用。"""
    total = 0.0
    for model, usage in token_by_model.items():
        p = match_model_pricing(model)
        input_tokens = int(getattr(usage, "input_tokens", 0) or 0)
        output_tokens = int(getattr(usage, "output_tokens", 0) or 0)
        cache_read_tokens = int(getattr(usage, "cache_read_input_tokens", 0) or 0)
        cache_create_tokens = int(getattr(usage, "cache_creation_input_tokens", 0) or 0)

        total += input_tokens / 1_000_000 * p["input"]
        total += output_tokens / 1_000_000 * p["output"]
        total += cache_read_tokens / 1_000_000 * p["cache_read"]
        total += cache_create_tokens / 1_000_000 * p["cache_create"]
    return total
