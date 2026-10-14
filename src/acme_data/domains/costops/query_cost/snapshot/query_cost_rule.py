"""Query cost rules: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class QueryCostRuleStatus(StrEnum):
    """Where a query cost rule is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class QueryCostRule:
    """The record of a query cost rule and its current status."""

    code: str
    label: str
    channel: str
    name: str
    watermark: int
    unit: str
    active: bool
    budget: float
    amount: float
    notes: str
    status: QueryCostRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QueryCostRuleStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: QueryCostRuleStatus) -> bool:
        match self.status:
            case QueryCostRuleStatus.OPEN:
                return next_ == QueryCostRuleStatus.IN_REVIEW or next_ == QueryCostRuleStatus.REOPENED
            case QueryCostRuleStatus.IN_REVIEW:
                return next_ == QueryCostRuleStatus.ARCHIVED
            case QueryCostRuleStatus.RESOLVED:
                match next_:
                    case QueryCostRuleStatus.ARCHIVED:
                        return True
                return False
            case QueryCostRuleStatus.REOPENED:
                match next_:
                    case QueryCostRuleStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: QueryCostRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"query cost rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'query cost rule'} {self.code}"

    def projected_volume(self) -> float:
        return round(float(self.watermark) + self.amount, 2)

    def copy(self) -> QueryCostRule:
        return QueryCostRule(
            code=self.code,
            label=self.label,
            channel=self.channel,
            name=self.name,
            watermark=self.watermark,
            unit=self.unit,
            active=self.active,
            budget=self.budget,
            amount=self.amount,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_query_cost_rule(code: str, label: str) -> QueryCostRule:
    """Starts a query cost rule in status open."""
    return QueryCostRule(
        code=code,
        label=label,
        channel="",
        name="",
        watermark=0,
        unit="",
        active=False,
        budget=0.0,
        amount=0.0,
        notes="",
        status=QueryCostRuleStatus.OPEN,
    )


class QueryCostRuleStore(Protocol):
    """Keeps query cost rules by code."""

    def find(self, code: str) -> QueryCostRule | None: ...

    def save(self, item: QueryCostRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[QueryCostRule]: ...


@dataclass
class MemoryQueryCostRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, QueryCostRule]
    order: list[str]

    def find(self, code: str) -> QueryCostRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: QueryCostRule) -> None:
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

    def list(self) -> list[QueryCostRule]:
        out: list[QueryCostRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_query_cost_rule_store() -> QueryCostRuleStore:
    return MemoryQueryCostRuleStore(items={}, order=[])


@dataclass
class CachedQueryCostRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryQueryCostRuleStore
    entries: dict[str, QueryCostRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> QueryCostRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> QueryCostRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: QueryCostRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[QueryCostRule]:
        return self.inner.list()


def new_cached_query_cost_rule_store(inner: MemoryQueryCostRuleStore, ttl: int, clock: Clock) -> QueryCostRuleStore:
    return CachedQueryCostRuleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class QueryCostRuleQuery:
    """Selects query cost rules. Empty fields match all."""

    channel: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: QueryCostRule) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[QueryCostRule]) -> list[QueryCostRule]:
        matched: list[QueryCostRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_query_cost_rules(store: QueryCostRuleStore, query: QueryCostRuleQuery) -> list[QueryCostRule]:
    return query.apply(store.list())


class QueryCostRuleFactor(Protocol):
    """One step of the query cost rule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: QueryCostRule, value: float) -> float: ...


@dataclass
class ChannelQueryCostRuleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: QueryCostRule, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredQueryCostRuleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: QueryCostRule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedQueryCostRuleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: QueryCostRule, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class QueryCostRuleBudgetOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus budget times {self.weight}"

    def adjust(self, item: QueryCostRule, value: float) -> float:
        return value + item.budget * self.weight


@dataclass
class QueryCostRuleEngine:
    """Runs the query cost rule steps in order and keeps a trace of each."""

    steps: list[QueryCostRuleFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: QueryCostRule) -> float:
        current = item.projected_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[QueryCostRule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_query_cost_rule_engine(flags: Registry) -> QueryCostRuleEngine:
    return QueryCostRuleEngine(
        steps=[ChannelQueryCostRuleAdjuster(factors={"central": 1.23}), TieredQueryCostRuleAdjuster(bounds=[594.0, 4258.0, 8246.0, 8661.0], rates=[0.97, 1.03, 1.14, 1.19]), FlaggedQueryCostRuleAdjuster(flags=flags, flag="query-cost-rule-adaptive", percent=-8.2), QueryCostRuleBudgetOffsetAdjuster(weight=1.61)],
        trace=[],
        floor=3.9,
        ceiling=83800.6,
    )


@dataclass
class QueryCostRuleView:
    """How screens and exports show a query cost rule."""

    code: str
    label: str
    channel_text: str
    name_text: str
    watermark_text: str
    unit: str
    active: str
    budget_text: str
    amount: str
    notes_text: str
    status_label: str


def to_query_cost_rule_view(item: QueryCostRule) -> QueryCostRuleView:
    return QueryCostRuleView(
        code=item.code,
        label=truncate(item.label, 40),
        channel_text=item.channel,
        name_text=item.name,
        watermark_text=str(item.watermark),
        unit=item.unit,
        active=f"{item.active}",
        budget_text=format(item.budget, ".2f"),
        amount=format(item.amount, ".2f"),
        notes_text=item.notes,
        status_label=f"{item.status}".upper(),
    )


def to_query_cost_rule_views(items: list[QueryCostRule]) -> list[QueryCostRuleView]:
    views: list[QueryCostRuleView] = []
    for item in items:
        views.append(to_query_cost_rule_view(item))
    return views


def sum_query_cost_rule_view(view: QueryCostRuleView) -> float:
    parsed_watermark = int(view.watermark_text)
    parsed_budget = float(view.budget_text)
    parsed_amount = float(view.amount)
    return float(parsed_watermark) + parsed_budget + parsed_amount


def query_cost_rule_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def normalize_query_cost_rule_code(code: str) -> str:
    """Puts a query cost rule code in its canonical QCR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("QCR-"):
        return clean
    return f"QCR-{clean.replace(' ', '-')}"
