"""年度小票：按每次请求算价。"""

from __future__ import annotations

import pytest

from cc_stats.receipt.prices import find_price, price_call
from cc_stats.receipt.records import Call

M = 1_000_000


def call(model: str, *, fresh=0, w5=0, w1=0, read=0, out=0, fast=False) -> Call:
    return Call(0.0, model, b"", fresh, w5, w1, read, out, fast)


def usd(model: str, **kwargs) -> float:
    return price_call(call(model, **kwargs)).usd


def test_claude_cache_writes_have_two_prices():
    assert usd("claude-opus-5-5", fresh=M, w5=M, w1=M, read=M, out=M) == pytest.approx(4 + 5 + 8 + 0.2 + 20)


def test_claude_fast_doubles_the_whole_request():
    assert usd("claude-opus-5-6", fresh=M, read=M, out=M, fast=True) == pytest.approx(2 * (4 + 0.2 + 20))


def test_fast_without_a_listed_fast_price_uses_standard():
    assert usd("claude-sonnet-5", out=M, fast=True) == pytest.approx(10)


def test_haiku_long_prompt_tier_counts_cache():
    assert usd("claude-haiku-5-5", read=100_000) == pytest.approx(0.1 * 0.01)
    assert usd("claude-haiku-5-5", read=100_000, fresh=1) == pytest.approx((100_000 * 0.05 + 0.5) / M)


def test_gpt_long_context_tier_counts_cached_input():
    assert usd("gpt-6.1-sol", fresh=2_000, read=270_000, out=1000) == pytest.approx(
        (2_000 * 2 + 270_000 * 0.1 + 1000 * 10) / M)
    assert usd("gpt-6.1-sol", fresh=2_001, read=270_000, out=1000) == pytest.approx(
        (2_001 * 4 + 270_000 * 0.2 + 1000 * 15) / M)


def test_price_without_cache_charges_all_input_at_plain_rate():
    price = price_call(call("claude-opus-5-5", fresh=M, w5=M, w1=M, read=M, out=M))
    assert price.no_cache_usd == pytest.approx(4 * 4 + 20)


@pytest.mark.parametrize("name,same_as", [
    ("claude-haiku-4-5-20251001", "claude-haiku-4-5"),
    ("us.anthropic.claude-sonnet-4-5-20250929-v1:0", "claude-sonnet-4-5"),
    ("anthropic/claude-opus-4.8", "claude-opus-4-8"),
    ("claude-opus-5-5[1m]", "claude-opus-5-5"),
    ("claude-opus-5-5-medium", "claude-opus-5-5"),
    ("gemini-4-hydrogen-tiered-xhigh", "gemini-4-hydrogen"),
    ("GPT-6-Sol", "gpt-6-sol"),
])
def test_known_spellings_share_a_price(name, same_as):
    assert find_price(same_as) is not None
    assert find_price(name) == find_price(same_as)


def test_similar_names_keep_their_own_price():
    assert find_price("gpt-5.1-codex-max") is not None
    assert find_price("gpt-5.1-codex-mini") != find_price("gpt-5.1-codex")
    assert find_price("claude-opus-4-1") != find_price("claude-opus-4-8")
    assert find_price("claude-opus-4-20250514") == find_price("claude-opus-4")


@pytest.mark.parametrize("name", [
    "", "codex-auto-review", "gpt-7", "gpt-6.4-sol", "gpt-6-sol-law", "claude-opus-5-9",
    "claude-opus-6", "gemini-5-neon", "deepseek-v4", "my-gpt-5.5-finetune",
])
def test_unknown_models_have_no_price(name):
    assert find_price(name) is None
    assert price_call(call(name, fresh=M)) is None
