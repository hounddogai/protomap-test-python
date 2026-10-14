"""View rules: the record, its stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ViewRuleStatus(StrEnum):
    """Where a view rule is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ViewRule:
    """The record of a view rule and its current status."""

    code: str
    title: str
    freshness_hours: int
    tags: list[str]
    reviewer: str
    owner_id: str
    phone: str
    status: ViewRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ViewRuleStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ViewRuleStatus) -> bool:
        match self.status:
            case ViewRuleStatus.DRAFT:
                match next_:
                    case ViewRuleStatus.PENDING | ViewRuleStatus.CLOSED:
                        return True
                return False
            case ViewRuleStatus.PENDING:
                return next_ == ViewRuleStatus.SUSPENDED
            case ViewRuleStatus.ACTIVE:
                return next_ == ViewRuleStatus.SUSPENDED
            case ViewRuleStatus.SUSPENDED:
                match next_:
                    case ViewRuleStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: ViewRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"view rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'view rule'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def measured_value(self) -> float:
        return float(self.freshness_hours)

    def copy(self) -> ViewRule:
        return ViewRule(
            code=self.code,
            title=self.title,
            freshness_hours=self.freshness_hours,
            tags=self.tags,
            reviewer=self.reviewer,
            owner_id=self.owner_id,
            phone=self.phone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_view_rule(code: str, title: str) -> ViewRule:
    """Starts a view rule in status draft."""
    return ViewRule(
        code=code,
        title=title,
        freshness_hours=0,
        tags=[],
        reviewer="",
        owner_id="",
        phone="",
        status=ViewRuleStatus.DRAFT,
    )


class ViewRuleStore(Protocol):
    """Keeps view rules by code."""

    def find(self, code: str) -> ViewRule | None: ...

    def save(self, item: ViewRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ViewRule]: ...


@dataclass
class MemoryViewRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ViewRule]
    order: list[str]

    def find(self, code: str) -> ViewRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ViewRule) -> None:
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

    def list(self) -> list[ViewRule]:
        out: list[ViewRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_view_rule_store() -> ViewRuleStore:
    return MemoryViewRuleStore(items={}, order=[])


@dataclass
class CachedViewRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryViewRuleStore
    entries: dict[str, ViewRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ViewRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ViewRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ViewRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ViewRule]:
        return self.inner.list()


def new_cached_view_rule_store(inner: MemoryViewRuleStore, ttl: int, clock: Clock) -> ViewRuleStore:
    return CachedViewRuleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ViewRuleQuery:
    """Selects view rules. Empty fields match all."""

    title: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: ViewRule) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ViewRule]) -> list[ViewRule]:
        matched: list[ViewRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_view_rules(store: ViewRuleStore, query: ViewRuleQuery) -> list[ViewRule]:
    return query.apply(store.list())


class ViewRuleModifier(Protocol):
    """One step of the view rule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ViewRule, value: float) -> float: ...


@dataclass
class PercentViewRuleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ViewRule, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumViewRuleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ViewRule, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TitleViewRuleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: ViewRule, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedViewRuleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ViewRule, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingViewRuleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ViewRule, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapViewRuleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ViewRule, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ViewRuleEngine:
    """Runs the view rule steps in order and keeps a trace of each."""

    steps: list[ViewRuleModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ViewRule) -> float:
        current = item.measured_value()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ViewRule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_view_rule_engine(flags: Registry) -> ViewRuleEngine:
    return ViewRuleEngine(
        steps=[PercentViewRuleAdjuster(percent=12.5), MinimumViewRuleAdjuster(minimum=39.4), TitleViewRuleAdjuster(factors={"retail": 1.37, "online": 1.24, "east": 1.15}), FlaggedViewRuleAdjuster(flags=flags, flag="view-rule-default", percent=-5.9), RoundingViewRuleAdjuster(step=0.25), CapViewRuleAdjuster(cap=5673.0)],
        trace=[],
        floor=3.1,
        ceiling=44658.8,
    )


@dataclass
class ViewRuleReport:
    """Totals of view rules by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_view_rule_report(title: str, items: list[ViewRule], clock: Clock) -> ViewRuleReport:
    groups: dict[str, list[ViewRule]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ViewRule] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return ViewRuleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def view_rule_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def classify_view_rule(score: float) -> str:
    """Names the band a view rule score falls in."""
    if score < 41.4:
        return "ok"
    if score < 80.1:
        return "medium"
    return "low"


def merge_view_rule_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def view_rule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600
