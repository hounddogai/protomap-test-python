"""Metric items: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class MetricItemStatus(StrEnum):
    """Where a metric item is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class MetricItem:
    """The record of a metric item and its current status."""

    code: str
    name: str
    feature_name: str
    ends_at: int
    ratio: float
    tags: list[str]
    pinned: bool
    freshness_hours: int
    model_id: str
    status: MetricItemStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MetricItemStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: MetricItemStatus) -> bool:
        match self.status:
            case MetricItemStatus.OPEN:
                return next_ == MetricItemStatus.RESOLVED
            case MetricItemStatus.IN_REVIEW:
                match next_:
                    case MetricItemStatus.RESOLVED | MetricItemStatus.REOPENED:
                        return True
                return False
            case MetricItemStatus.RESOLVED:
                return next_ == MetricItemStatus.REOPENED
            case MetricItemStatus.REOPENED:
                return next_ == MetricItemStatus.ARCHIVED
        return False

    def move_to(self, next_: MetricItemStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"metric item {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def adjusted_exposure(self) -> float:
        return round(float(self.ends_at) * float(self.freshness_hours), 2)

    def copy(self) -> MetricItem:
        return MetricItem(
            code=self.code,
            name=self.name,
            feature_name=self.feature_name,
            ends_at=self.ends_at,
            ratio=self.ratio,
            tags=self.tags,
            pinned=self.pinned,
            freshness_hours=self.freshness_hours,
            model_id=self.model_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_metric_item(code: str, name: str) -> MetricItem:
    """Starts a metric item in status open."""
    return MetricItem(
        code=code,
        name=name,
        feature_name="",
        ends_at=0,
        ratio=0.0,
        tags=[],
        pinned=False,
        freshness_hours=0,
        model_id="",
        status=MetricItemStatus.OPEN,
    )


class MetricItemRule(Protocol):
    """A rule a metric item must pass. Check returns its problems, or none."""

    def check(self, item: MetricItem) -> list[str]: ...


@dataclass
class MetricItemRatioRangeRule:
    min: float
    max: float

    def check(self, item: MetricItem) -> list[str]:
        value = item.ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ratio {value} is above {self.max}")
        return problems


@dataclass
class MetricItemCodeLengthRule:
    max_length: int

    def check(self, item: MetricItem) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MetricItemRequiredFeatureNameRule:
    message: str

    def check(self, item: MetricItem) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class MetricItemTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: MetricItem) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class MetricItemValidator:
    """Runs every rule of a metric item."""

    rules: list[MetricItemRule]

    def validate(self, item: MetricItem) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: MetricItem) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MetricItem]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_metric_item_validator() -> MetricItemValidator:
    return MetricItemValidator(
        rules=[MetricItemRatioRangeRule(min=1.7, max=675.0), MetricItemCodeLengthRule(max_length=16), MetricItemRequiredFeatureNameRule(message="metric item needs a value"), MetricItemTagsLimitRule(max_count=120, banned=[])],
    )


class MetricItemStore(Protocol):
    """Keeps metric items by code."""

    def find(self, code: str) -> MetricItem | None: ...

    def save(self, item: MetricItem) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MetricItem]: ...


@dataclass
class MemoryMetricItemStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MetricItem]
    order: list[str]

    def find(self, code: str) -> MetricItem | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MetricItem) -> None:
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

    def list(self) -> list[MetricItem]:
        out: list[MetricItem] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_metric_item_store() -> MetricItemStore:
    return MemoryMetricItemStore(items={}, order=[])


@dataclass
class CachedMetricItemStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMetricItemStore
    entries: dict[str, MetricItem]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MetricItem | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MetricItem | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MetricItem) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MetricItem]:
        return self.inner.list()


def new_cached_metric_item_store(inner: MemoryMetricItemStore, ttl: int, clock: Clock) -> MetricItemStore:
    return CachedMetricItemStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MetricItemQuery:
    """Selects metric items. Empty fields match all."""

    name: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: MetricItem) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MetricItem]) -> list[MetricItem]:
        matched: list[MetricItem] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_metric_items(store: MetricItemStore, query: MetricItemQuery) -> list[MetricItem]:
    return query.apply(store.list())


class MetricItemFactor(Protocol):
    """One step of the metric item calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MetricItem, value: float) -> float: ...


@dataclass
class TieredMetricItemAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: MetricItem, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumMetricItemAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: MetricItem, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class NameMetricItemAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: MetricItem, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingMetricItemAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: MetricItem, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MetricItemEngine:
    """Runs the metric item steps in order and keeps a trace of each."""

    steps: list[MetricItemFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: MetricItem) -> float:
        current = item.adjusted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[MetricItem]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_metric_item_engine() -> MetricItemEngine:
    return MetricItemEngine(
        steps=[TieredMetricItemAdjuster(bounds=[155.0, 2930.0], rates=[0.89, 0.99]), MinimumMetricItemAdjuster(minimum=14.9), NameMetricItemAdjuster(factors={"east": 1.21, "north": 1.17, "central": 1.03}), RoundingMetricItemAdjuster(step=5.0)],
        trace=[],
        floor=1.5,
        ceiling=68223.8,
    )


@dataclass
class MetricItemView:
    """How screens and exports show a metric item."""

    code: str
    name: str
    feature_name_text: str
    ends_at: str
    ratio: str
    pinned_text: str
    freshness_hours_text: str
    model_id: str
    status_label: str


def to_metric_item_view(item: MetricItem) -> MetricItemView:
    return MetricItemView(
        code=item.code,
        name=truncate(item.name, 64),
        feature_name_text=truncate(item.feature_name, 120),
        ends_at=str(item.ends_at),
        ratio=format(item.ratio, ".2f"),
        pinned_text=f"{item.pinned}",
        freshness_hours_text=str(item.freshness_hours),
        model_id=item.model_id,
        status_label=f"{item.status}".upper(),
    )


def to_metric_item_views(items: list[MetricItem]) -> list[MetricItemView]:
    views: list[MetricItemView] = []
    for item in items:
        views.append(to_metric_item_view(item))
    return views


def sum_metric_item_view(view: MetricItemView) -> float:
    parsed_ends_at = int(view.ends_at)
    parsed_ratio = float(view.ratio)
    parsed_freshness_hours = int(view.freshness_hours_text)
    return float(parsed_ends_at) + parsed_ratio + float(parsed_freshness_hours)


@dataclass
class MetricItemManager:
    """Moves metric items through their life cycle and keeps a journal of what it did."""

    store: MetricItemStore
    validator: MetricItemValidator
    clock: Clock
    journal: list[str]
    engine: MetricItemEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"metric item {code} not found")
        self.validator.require_valid(item)
        item.move_to(MetricItemStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"metric item {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(MetricItemStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"metric item {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_metric_item_manager(store: MetricItemStore, clock: Clock) -> MetricItemManager:
    return MetricItemManager(
        store=store,
        validator=default_metric_item_validator(),
        clock=clock,
        journal=[],
        engine=default_metric_item_engine(),
    )


def merge_metric_item_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def metric_item_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 53847.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 53847.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_metric_item() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("metric-item")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls
