"""把去重后的每次请求汇总成小票要用的数。"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from .prices import price_call
from .records import Call


@dataclass(frozen=True)
class Amount:
    calls: int = 0
    fresh: int = 0
    write: int = 0
    read: int = 0
    output: int = 0
    usd: float = 0.0
    no_cache_usd: float = 0.0

    @property
    def tokens(self) -> int:
        return self.fresh + self.write + self.read + self.output


@dataclass(frozen=True)
class Summary:
    year: int
    total: Amount = Amount()
    tools: dict[str, Amount] = field(default_factory=dict)
    models: dict[str, Amount] = field(default_factory=dict)
    months: dict[int, Amount] = field(default_factory=dict)
    days: dict[date, Amount] = field(default_factory=dict)
    hours: dict[int, Amount] = field(default_factory=dict)
    longest_session_tokens: int = 0
    unpriced: dict[str, int] = field(default_factory=dict)

    @property
    def active_days(self) -> int:
        return len(self.days)

    @property
    def first_day(self) -> date | None:
        return min(self.days, default=None)

    @property
    def last_day(self) -> date | None:
        return max(self.days, default=None)

    @property
    def longest_streak(self) -> int:
        best = current = 0
        previous: date | None = None
        for day in sorted(self.days):
            follows = previous is not None and day - previous == timedelta(days=1)
            current = current + 1 if follows else 1
            best = max(best, current)
            previous = day
        return best


class _Totals:
    """按一个维度累加。几十万条都要过一遍，用列表原地加，最后再冻成 Amount。"""

    def __init__(self) -> None:
        self._rows: dict = {}

    def add(self, key: object, values: tuple[float, ...]) -> None:
        row = self._rows.get(key)
        if row is None:
            self._rows[key] = list(values)
            return
        for index, value in enumerate(values):
            row[index] += value

    def freeze(self) -> dict:
        return {key: Amount(*row) for key, row in sorted(self._rows.items())}


def summarize(calls: Iterable[tuple[str, Call]], year: int, *, until: date | None = None) -> Summary:
    """按本地时区汇总某一年；until 是含当天的截止日，对账用。"""
    totals = {name: _Totals() for name in ("all", "tools", "models", "months", "days", "hours")}
    sessions: dict[tuple[str, bytes], int] = {}
    unpriced: dict[str, int] = {}

    for tool, call in calls:
        moment = datetime.fromtimestamp(call.time)
        day = moment.date()
        if day.year != year or (until is not None and day > until):
            continue
        cost = price_call(call)
        if cost is None and call.tokens:
            unpriced[call.model] = unpriced.get(call.model, 0) + call.tokens
        values = (
            1, call.fresh, call.write_5m + call.write_1h, call.read, call.output,
            *(cost or (0.0, 0.0)),
        )
        for name, key in (
            ("all", ""), ("tools", tool), ("models", call.model),
            ("months", day.month), ("days", day), ("hours", moment.hour),
        ):
            totals[name].add(key, values)
        session = (tool, call.session)
        sessions[session] = sessions.get(session, 0) + call.tokens

    return Summary(
        year=year,
        total=totals["all"].freeze().get("", Amount()),
        tools=totals["tools"].freeze(),
        models=totals["models"].freeze(),
        months=totals["months"].freeze(),
        days=totals["days"].freeze(),
        hours=totals["hours"].freeze(),
        longest_session_tokens=max(sessions.values(), default=0),
        unpriced=unpriced,
    )
