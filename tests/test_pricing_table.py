"""价目表：Python 只有一份数据，Swift 那份必须和它一字不差。"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from cc_stats.pricing import MODEL_PRICING, match_model_pricing
from cc_stats.receipt.prices import PRICES

SWIFT_TABLE = Path(__file__).parents[1] / "cc_stats_app" / "swift" / "CostEstimator.swift"
_NUMBER = r"([0-9.]+)"
_SWIFT_ROW = re.compile(
    rf'"([^"]+)": ModelPricing\(inputPerMillion: {_NUMBER}, outputPerMillion: {_NUMBER}, '
    rf"cacheReadPerMillion: {_NUMBER}, cacheCreatePerMillion: {_NUMBER}\)"
)

# 6 月旧表里有、12 月新表里没有的历史模型：原价不能丢
HISTORICAL = {
    "claude-haiku-legacy": (0.8, 4.0, 0.08, 1.0),
    "gpt-5.5-pro": (30.0, 180.0, 30.0, 30.0),
    "gpt-5.4-pro": (30.0, 180.0, 30.0, 30.0),
    "chat-latest": (5.0, 30.0, 0.5, 5.0),
    "gpt-5.3-chat-latest": (5.0, 30.0, 0.5, 5.0),
    "gpt-4o": (2.5, 10.0, 1.25, 2.5),
    "gpt-4o-mini": (0.15, 0.6, 0.075, 0.15),
    "o1": (15.0, 60.0, 7.5, 15.0),
    "o3": (10.0, 40.0, 2.5, 10.0),
    "o3-mini": (1.1, 4.4, 0.55, 1.1),
    "o4-mini": (1.1, 4.4, 0.55, 1.1),
    "gemini-2.0-flash": (0.1, 0.4, 0.025, 0.1),
}


def quote(price) -> tuple[float, float, float, float]:
    return price["input"], price["output"], price["cache_read"], price["cache_create"]


def test_every_receipt_price_is_the_price_used_by_the_stats():
    for name, price in PRICES.items():
        base = price.base
        assert quote(match_model_pricing(name)) == (base.fresh, base.output, base.read, base.write_5m), name


@pytest.mark.parametrize("name", HISTORICAL)
def test_historical_models_keep_their_old_price(name):
    assert quote(match_model_pricing(name)) == HISTORICAL[name]


def test_python_table_is_receipt_prices_plus_history_and_nothing_else():
    assert set(MODEL_PRICING) == set(PRICES) | set(HISTORICAL)
    assert not set(PRICES) & set(HISTORICAL)


@pytest.mark.parametrize("name,same_as", [
    ("gpt-5.6-terra-2026-07-01", "gpt-5.6-terra"),
    ("gpt-5.6-luna-high", "gpt-5.6-luna"),
    ("openai/gpt-6.1-terra", "gpt-6.1-terra"),
    ("gpt-6-luna-20261101", "gpt-6-luna"),
    ("GPT-6.3-Astra", "gpt-6.3-astra"),
    ("gpt-5.4-mini-2026-03-05", "gpt-5.4-mini"),
    ("gpt-5.1-codex-mini", "gpt-5.1-codex-mini"),
    ("claude-opus-5-6-20261201", "claude-opus-5-6"),
    ("claude-opus-5.6", "claude-opus-5-6"),
    ("claude-sonnet-5-5[1m]", "claude-sonnet-5-5"),
    ("claude-fable-5-2", "claude-fable-5-2"),
    ("claude-haiku-5-5-20261110", "claude-haiku-5-5"),
    ("us.anthropic.claude-haiku-4-5-20251001-v1:0", "claude-haiku-4-5"),
    ("gemini-3.5-flash-lite", "gemini-3.5-flash-lite"),
    ("gemini-4-hydrogen-tiered-xhigh", "gemini-4-hydrogen"),
])
def test_long_names_are_not_swallowed_by_short_ones(name, same_as):
    assert match_model_pricing(name) == MODEL_PRICING[same_as]


@pytest.mark.parametrize("name,vendor_default", [
    ("gpt-7", "gpt-5.5"),
    ("gpt-6.4-sol", "gpt-5.5"),
    ("gpt-5.9", "gpt-5.5"),
    ("gpt-5.9-codex", "gpt-5.3-codex"),
    ("claude-opus-6", "claude-opus-4-8"),
    ("claude-opus-5-9", "claude-opus-4-8"),
    ("claude-sonnet-9", "claude-sonnet-4"),
    ("claude-3-5-haiku-20241022", "claude-haiku-legacy"),
    ("fable", "claude-fable-5"),
    ("mythos", "claude-mythos-5"),
    ("gemini-5-neon", "gemini-3.5-flash"),
    ("deepseek-v4", "claude-sonnet-4-6"),
    ("unknown", "claude-sonnet-4-6"),
])
def test_unknown_models_still_fall_back_to_the_vendor(name, vendor_default):
    assert match_model_pricing(name) == MODEL_PRICING[vendor_default]


def test_antigravity_without_a_model_name_is_free():
    assert set(match_model_pricing("agy-unknown").values()) == {0.0}


def test_swift_table_matches_python():
    rows = _SWIFT_ROW.findall(SWIFT_TABLE.read_text(encoding="utf-8"))
    swift = {name: tuple(map(float, numbers)) for name, *numbers in rows}
    assert len(rows) == len(swift), "Swift 表里有重名"
    python = {name: quote(price) for name, price in MODEL_PRICING.items()}
    assert swift.keys() == python.keys()
    for name, numbers in python.items():
        assert swift[name] == pytest.approx(numbers), name
