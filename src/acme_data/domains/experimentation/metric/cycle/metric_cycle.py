"""Metric cycles: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class MetricCycleStatus(StrEnum):
    """Where a metric cycle is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class MetricCycle:
    """A metric cycle as the metric team keeps it."""

    code: str
    title: str
    currency: str
    feature_name: str
    label: str
    retries: int
    minimum: float
    timezone: str
    capacity: int
    ceiling: float
    status: MetricCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MetricCycleStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: MetricCycleStatus) -> bool:
        match self.status:
            case MetricCycleStatus.REQUESTED:
                match next_:
                    case MetricCycleStatus.EXPIRED:
                        return True
                return False
            case MetricCycleStatus.GRANTED:
                return next_ == MetricCycleStatus.REVOKED
            case MetricCycleStatus.REVOKED:
                match next_:
                    case MetricCycleStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: MetricCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"metric cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.title}"

    def effective_value(self) -> float:
        return round(self.minimum + self.ceiling, 2)

    def copy(self) -> MetricCycle:
        return MetricCycle(
            code=self.code,
            title=self.title,
            currency=self.currency,
            feature_name=self.feature_name,
            label=self.label,
            retries=self.retries,
            minimum=self.minimum,
            timezone=self.timezone,
            capacity=self.capacity,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_metric_cycle(code: str, title: str) -> MetricCycle:
    """Starts a metric cycle in status requested."""
    return MetricCycle(
        code=code,
        title=title,
        currency="",
        feature_name="",
        label="",
        retries=0,
        minimum=0.0,
        timezone="",
        capacity=0,
        ceiling=0.0,
        status=MetricCycleStatus.REQUESTED,
    )


class MetricCycleRule(Protocol):
    """A rule a metric cycle must pass. Check returns its problems, or none."""

    def check(self, item: MetricCycle) -> list[str]: ...


@dataclass
class MetricCycleAllowedTitleRule:
    allowed: list[str]

    def check(self, item: MetricCycle) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is missing"]
        return []


@dataclass
class MetricCycleRequiredTitleRule:
    message: str

    def check(self, item: MetricCycle) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class MetricCycleRequiredCurrencyRule:
    message: str

    def check(self, item: MetricCycle) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class MetricCycleValidator:
    """Runs every rule of a metric cycle."""

    rules: list[MetricCycleRule]

    def validate(self, item: MetricCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: MetricCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MetricCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_metric_cycle_validator() -> MetricCycleValidator:
    return MetricCycleValidator(
        rules=[MetricCycleAllowedTitleRule(allowed=[]), MetricCycleRequiredTitleRule(message="metric cycle needs this field"), MetricCycleRequiredCurrencyRule(message="metric cycle needs an entry")],
    )


class MetricCycleStore(Protocol):
    """Keeps metric cycles by code."""

    def find(self, code: str) -> MetricCycle | None: ...

    def save(self, item: MetricCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MetricCycle]: ...


@dataclass
class MemoryMetricCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MetricCycle]
    order: list[str]

    def find(self, code: str) -> MetricCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MetricCycle) -> None:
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

    def list(self) -> list[MetricCycle]:
        out: list[MetricCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_metric_cycle_store() -> MetricCycleStore:
    return MemoryMetricCycleStore(items={}, order=[])


@dataclass
class CachedMetricCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMetricCycleStore
    entries: dict[str, MetricCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MetricCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MetricCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MetricCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MetricCycle]:
        return self.inner.list()


def new_cached_metric_cycle_store(inner: MemoryMetricCycleStore, ttl: int, clock: Clock) -> MetricCycleStore:
    return CachedMetricCycleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MetricCycleQuery:
    """Selects metric cycles. Empty fields match all."""

    title: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: MetricCycle) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MetricCycle]) -> list[MetricCycle]:
        matched: list[MetricCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_metric_cycles(store: MetricCycleStore, query: MetricCycleQuery) -> list[MetricCycle]:
    return query.apply(store.list())


@dataclass
class MetricCycleView:
    """How screens and exports show a metric cycle."""

    code: str
    title: str
    currency_text: str
    feature_name: str
    label: str
    retries: str
    minimum_text: str
    timezone: str
    capacity_text: str
    ceiling: str
    status_label: str


def to_metric_cycle_view(item: MetricCycle) -> MetricCycleView:
    return MetricCycleView(
        code=item.code,
        title=item.title,
        currency_text=item.currency,
        feature_name=item.feature_name,
        label=item.label,
        retries=str(item.retries),
        minimum_text=format(item.minimum, ".2f"),
        timezone=item.timezone,
        capacity_text=str(item.capacity),
        ceiling=format(item.ceiling, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_metric_cycle_views(items: list[MetricCycle]) -> list[MetricCycleView]:
    views: list[MetricCycleView] = []
    for item in items:
        views.append(to_metric_cycle_view(item))
    return views


def sum_metric_cycle_view(view: MetricCycleView) -> float:
    parsed_retries = int(view.retries)
    parsed_minimum = float(view.minimum_text)
    parsed_capacity = int(view.capacity_text)
    return float(parsed_retries) + parsed_minimum + float(parsed_capacity)


@dataclass
class MetricCycleWorkflow:
    """Moves metric cycles through their life cycle and keeps a journal of what it did."""

    store: MetricCycleStore
    validator: MetricCycleValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"metric cycle {code} not found")
        self.validator.require_valid(item)
        item.move_to(MetricCycleStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"metric cycle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(MetricCycleStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_metric_cycle_workflow(store: MetricCycleStore, clock: Clock) -> MetricCycleWorkflow:
    return MetricCycleWorkflow(store=store, validator=default_metric_cycle_validator(), clock=clock, journal=[])


def metric_cycle_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def probe_metric_cycle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("metric-cycle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
