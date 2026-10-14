"""Seasonal rule set items: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class SeasonalRuleSetItemStatus(StrEnum):
    """Where a seasonal rule set item is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class SeasonalRuleSetItem:
    """A seasonal rule set item as the rule set team keeps it."""

    code: str
    label: str
    rate: float
    batch_size: int
    title: str
    source: str
    minimum: float
    null_ratio: float
    attributes: dict[str, str]
    budget: float
    category: str
    status: SeasonalRuleSetItemStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalRuleSetItemStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: SeasonalRuleSetItemStatus) -> bool:
        match self.status:
            case SeasonalRuleSetItemStatus.DRAFT:
                return next_ == SeasonalRuleSetItemStatus.ACTIVE or next_ == SeasonalRuleSetItemStatus.CLOSED
            case SeasonalRuleSetItemStatus.PENDING:
                match next_:
                    case SeasonalRuleSetItemStatus.ACTIVE | SeasonalRuleSetItemStatus.SUSPENDED:
                        return True
                return False
            case SeasonalRuleSetItemStatus.ACTIVE:
                return next_ == SeasonalRuleSetItemStatus.SUSPENDED or next_ == SeasonalRuleSetItemStatus.CLOSED
            case SeasonalRuleSetItemStatus.SUSPENDED:
                return next_ == SeasonalRuleSetItemStatus.CLOSED
        return False

    def move_to(self, next_: SeasonalRuleSetItemStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal rule set item {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'seasonal rule set item'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def adjusted_total(self) -> float:
        return round(self.minimum * self.rate, 2)

    def copy(self) -> SeasonalRuleSetItem:
        return SeasonalRuleSetItem(
            code=self.code,
            label=self.label,
            rate=self.rate,
            batch_size=self.batch_size,
            title=self.title,
            source=self.source,
            minimum=self.minimum,
            null_ratio=self.null_ratio,
            attributes=self.attributes,
            budget=self.budget,
            category=self.category,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_seasonal_rule_set_item(code: str, label: str) -> SeasonalRuleSetItem:
    """Starts a seasonal rule set item in status draft."""
    return SeasonalRuleSetItem(
        code=code,
        label=label,
        rate=0.0,
        batch_size=0,
        title="",
        source="",
        minimum=0.0,
        null_ratio=0.0,
        attributes={},
        budget=0.0,
        category="",
        status=SeasonalRuleSetItemStatus.DRAFT,
    )


class SeasonalRuleSetItemRule(Protocol):
    """A rule a seasonal rule set item must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalRuleSetItem) -> list[str]: ...


@dataclass
class SeasonalRuleSetItemRequiredSourceRule:
    message: str

    def check(self, item: SeasonalRuleSetItem) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalRuleSetItemRequiredCodeRule:
    message: str

    def check(self, item: SeasonalRuleSetItem) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalRuleSetItemRequiredLabelRule:
    message: str

    def check(self, item: SeasonalRuleSetItem) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalRuleSetItemRequiredTitleRule:
    message: str

    def check(self, item: SeasonalRuleSetItem) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalRuleSetItemValidator:
    """Runs every rule of a seasonal rule set item."""

    rules: list[SeasonalRuleSetItemRule]

    def validate(self, item: SeasonalRuleSetItem) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SeasonalRuleSetItem) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalRuleSetItem]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_rule_set_item_validator() -> SeasonalRuleSetItemValidator:
    return SeasonalRuleSetItemValidator(
        rules=[SeasonalRuleSetItemRequiredSourceRule(message="seasonal rule set item needs a value"), SeasonalRuleSetItemRequiredCodeRule(message="seasonal rule set item needs a value"), SeasonalRuleSetItemRequiredLabelRule(message="seasonal rule set item needs this field"), SeasonalRuleSetItemRequiredTitleRule(message="seasonal rule set item needs this field")],
    )


class SeasonalRuleSetItemStore(Protocol):
    """Keeps seasonal rule set items by code."""

    def find(self, code: str) -> SeasonalRuleSetItem | None: ...

    def save(self, item: SeasonalRuleSetItem) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalRuleSetItem]: ...


@dataclass
class MemorySeasonalRuleSetItemStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalRuleSetItem]
    order: list[str]

    def find(self, code: str) -> SeasonalRuleSetItem | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalRuleSetItem) -> None:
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

    def list(self) -> list[SeasonalRuleSetItem]:
        out: list[SeasonalRuleSetItem] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_rule_set_item_store() -> SeasonalRuleSetItemStore:
    return MemorySeasonalRuleSetItemStore(items={}, order=[])


@dataclass
class CachedSeasonalRuleSetItemStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalRuleSetItemStore
    entries: dict[str, SeasonalRuleSetItem]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalRuleSetItem | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalRuleSetItem | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalRuleSetItem) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalRuleSetItem]:
        return self.inner.list()


def new_cached_seasonal_rule_set_item_store(
    inner: MemorySeasonalRuleSetItemStore,
    ttl: int,
    clock: Clock,
) -> SeasonalRuleSetItemStore:
    return CachedSeasonalRuleSetItemStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalRuleSetItemQuery:
    """Selects seasonal rule set items. Empty fields match all."""

    source: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalRuleSetItem) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalRuleSetItem]) -> list[SeasonalRuleSetItem]:
        matched: list[SeasonalRuleSetItem] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_rule_set_items(
    store: SeasonalRuleSetItemStore,
    query: SeasonalRuleSetItemQuery,
) -> list[SeasonalRuleSetItem]:
    return query.apply(store.list())


class SeasonalRuleSetItemAdjuster(Protocol):
    """One step of the seasonal rule set item calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalRuleSetItem, value: float) -> float: ...


@dataclass
class TieredSeasonalRuleSetItemAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SeasonalRuleSetItem, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class SourceSeasonalRuleSetItemAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: SeasonalRuleSetItem, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentSeasonalRuleSetItemAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SeasonalRuleSetItem, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapSeasonalRuleSetItemAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SeasonalRuleSetItem, value: float) -> float:
        return min(value, self.cap)


@dataclass
class SeasonalRuleSetItemBudgetOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus budget times {self.weight}"

    def adjust(self, item: SeasonalRuleSetItem, value: float) -> float:
        return value + item.budget * self.weight


@dataclass
class SeasonalRuleSetItemEngine:
    """Runs the seasonal rule set item steps in order and keeps a trace of each."""

    steps: list[SeasonalRuleSetItemAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: SeasonalRuleSetItem) -> float:
        current = item.adjusted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SeasonalRuleSetItem]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_seasonal_rule_set_item_engine() -> SeasonalRuleSetItemEngine:
    return SeasonalRuleSetItemEngine(
        steps=[TieredSeasonalRuleSetItemAdjuster(bounds=[1953.0, 3601.0, 5904.0, 9525.0], rates=[1.0, 1.17, 1.01, 0.86]), SourceSeasonalRuleSetItemAdjuster(factors={"north": 1.05, "central": 0.97, "south": 0.87}), PercentSeasonalRuleSetItemAdjuster(percent=-22.5), CapSeasonalRuleSetItemAdjuster(cap=46139.0), SeasonalRuleSetItemBudgetOffsetAdjuster(weight=0.82)],
        trace=[],
        floor=1.5,
        ceiling=44276.4,
    )


@dataclass
class SeasonalRuleSetItemView:
    """How screens and exports show a seasonal rule set item."""

    code: str
    label: str
    rate: str
    batch_size: str
    title: str
    source: str
    minimum_text: str
    null_ratio: str
    budget: str
    category: str
    status_label: str


def to_seasonal_rule_set_item_view(item: SeasonalRuleSetItem) -> SeasonalRuleSetItemView:
    return SeasonalRuleSetItemView(
        code=item.code,
        label=item.label,
        rate=format(item.rate, ".2f"),
        batch_size=str(item.batch_size),
        title=item.title,
        source=item.source,
        minimum_text=format(item.minimum, ".2f"),
        null_ratio=format(item.null_ratio, ".2f"),
        budget=format(item.budget, ".2f"),
        category=item.category,
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_rule_set_item_views(items: list[SeasonalRuleSetItem]) -> list[SeasonalRuleSetItemView]:
    views: list[SeasonalRuleSetItemView] = []
    for item in items:
        views.append(to_seasonal_rule_set_item_view(item))
    return views


def sum_seasonal_rule_set_item_view(view: SeasonalRuleSetItemView) -> float:
    parsed_rate = float(view.rate)
    parsed_batch_size = int(view.batch_size)
    parsed_minimum = float(view.minimum_text)
    return parsed_rate + float(parsed_batch_size) + parsed_minimum


def seasonal_rule_set_item_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.4
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_seasonal_rule_set_item_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def seasonal_rule_set_item_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
