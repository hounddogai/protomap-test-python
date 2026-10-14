"""Rolling cursor rules: the record, its stores, calculation, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RollingCursorRuleStatus(StrEnum):
    """Where a rolling cursor rule is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class RollingCursorRule:
    """The record of a rolling cursor rule and its current status."""

    code: str
    label: str
    pinned: bool
    capacity: int
    updated_at: int
    status: RollingCursorRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingCursorRuleStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: RollingCursorRuleStatus) -> bool:
        match self.status:
            case RollingCursorRuleStatus.PROPOSED:
                match next_:
                    case RollingCursorRuleStatus.REJECTED:
                        return True
                return False
            case RollingCursorRuleStatus.APPROVED:
                return next_ == RollingCursorRuleStatus.WITHDRAWN
            case RollingCursorRuleStatus.REJECTED:
                return next_ == RollingCursorRuleStatus.WITHDRAWN
        return False

    def move_to(self, next_: RollingCursorRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling cursor rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def adjusted_exposure(self) -> float:
        return round(float(self.updated_at) * float(self.capacity), 2)

    def copy(self) -> RollingCursorRule:
        return RollingCursorRule(
            code=self.code,
            label=self.label,
            pinned=self.pinned,
            capacity=self.capacity,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_rolling_cursor_rule(code: str, label: str) -> RollingCursorRule:
    """Starts a rolling cursor rule in status proposed."""
    return RollingCursorRule(
        code=code,
        label=label,
        pinned=False,
        capacity=0,
        updated_at=0,
        status=RollingCursorRuleStatus.PROPOSED,
    )


class RollingCursorRuleStore(Protocol):
    """Keeps rolling cursor rules by code."""

    def find(self, code: str) -> RollingCursorRule | None: ...

    def save(self, item: RollingCursorRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingCursorRule]: ...


@dataclass
class MemoryRollingCursorRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingCursorRule]
    order: list[str]

    def find(self, code: str) -> RollingCursorRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingCursorRule) -> None:
        if item.code not in self.items:
            self.order.append(item.code)
        self.items[item.code] = item

    def remove(self, code: str) -> bool:
        if code not in self.items:
            return False
        self.items.pop(code, None)
        kept: list[str] = []
        for existing in self.order:
            if existing != code:
                kept.append(existing)
        self.order = kept
        return True

    def list(self) -> list[RollingCursorRule]:
        out: list[RollingCursorRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_cursor_rule_store() -> RollingCursorRuleStore:
    return MemoryRollingCursorRuleStore(items={}, order=[])


@dataclass
class CachedRollingCursorRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingCursorRuleStore
    entries: dict[str, RollingCursorRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingCursorRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingCursorRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingCursorRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingCursorRule]:
        return self.inner.list()


def new_cached_rolling_cursor_rule_store(
    inner: MemoryRollingCursorRuleStore,
    ttl: int,
    clock: Clock,
) -> RollingCursorRuleStore:
    return CachedRollingCursorRuleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class RollingCursorRuleQuery:
    """Selects rolling cursor rules. Empty fields match all."""

    label: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingCursorRule) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingCursorRule]) -> list[RollingCursorRule]:
        matched: list[RollingCursorRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_cursor_rules(
    store: RollingCursorRuleStore,
    query: RollingCursorRuleQuery,
) -> list[RollingCursorRule]:
    return query.apply(store.list())


class RollingCursorRuleStep(Protocol):
    """One step of the rolling cursor rule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingCursorRule, value: float) -> float: ...


@dataclass
class CapRollingCursorRuleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RollingCursorRule, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingRollingCursorRuleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RollingCursorRule, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedRollingCursorRuleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RollingCursorRule, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LabelRollingCursorRuleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: RollingCursorRule, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RollingCursorRuleEngine:
    """Runs the rolling cursor rule steps in order and keeps a trace of each."""

    steps: list[RollingCursorRuleStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: RollingCursorRule) -> float:
        current = item.adjusted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RollingCursorRule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_rolling_cursor_rule_engine(flags: Registry) -> RollingCursorRuleEngine:
    return RollingCursorRuleEngine(
        steps=[CapRollingCursorRuleAdjuster(cap=9458.0), RoundingRollingCursorRuleAdjuster(step=0.1), FlaggedRollingCursorRuleAdjuster(flags=flags, flag="rolling-cursor-rule-legacy", percent=-1.9), LabelRollingCursorRuleAdjuster(factors={"online": 1.24})],
        trace=[],
        floor=0.8,
        ceiling=19402.4,
    )


@dataclass
class RollingCursorRuleReport:
    """Totals of rolling cursor rules by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_rolling_cursor_rule_report(
    title: str,
    items: list[RollingCursorRule],
    clock: Clock,
) -> RollingCursorRuleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return RollingCursorRuleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_rolling_cursor_rule(score: float) -> str:
    """Names the band a rolling cursor rule score falls in."""
    if score < 3.2:
        return "high"
    if score < 49.9:
        return "ok"
    if score < 93.9:
        return "medium"
    return "minimal"


def rolling_cursor_rule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60
