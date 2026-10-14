"""Scheduled purpose forecasts: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class ScheduledPurposeForecastStatus(StrEnum):
    """Where a scheduled purpose forecast is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ScheduledPurposeForecast:
    """A scheduled purpose forecast as the purpose team keeps it."""

    code: str
    title: str
    quantity: int
    updated_at: int
    grace_days: int
    ratio: float
    floor_value: float
    pinned: bool
    created_at: int
    capacity: int
    tags: list[str]
    status: ScheduledPurposeForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledPurposeForecastStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ScheduledPurposeForecastStatus) -> bool:
        match self.status:
            case ScheduledPurposeForecastStatus.DRAFT:
                match next_:
                    case ScheduledPurposeForecastStatus.ACTIVE | ScheduledPurposeForecastStatus.CLOSED:
                        return True
                return False
            case ScheduledPurposeForecastStatus.PENDING:
                return next_ == ScheduledPurposeForecastStatus.SUSPENDED or next_ == ScheduledPurposeForecastStatus.CLOSED
            case ScheduledPurposeForecastStatus.ACTIVE:
                return next_ == ScheduledPurposeForecastStatus.SUSPENDED or next_ == ScheduledPurposeForecastStatus.CLOSED
            case ScheduledPurposeForecastStatus.SUSPENDED:
                return next_ == ScheduledPurposeForecastStatus.CLOSED
        return False

    def move_to(self, next_: ScheduledPurposeForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled purpose forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_load(self) -> float:
        return round(self.floor_value - self.ratio, 2)

    def copy(self) -> ScheduledPurposeForecast:
        return ScheduledPurposeForecast(
            code=self.code,
            title=self.title,
            quantity=self.quantity,
            updated_at=self.updated_at,
            grace_days=self.grace_days,
            ratio=self.ratio,
            floor_value=self.floor_value,
            pinned=self.pinned,
            created_at=self.created_at,
            capacity=self.capacity,
            tags=self.tags,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_scheduled_purpose_forecast(code: str, title: str) -> ScheduledPurposeForecast:
    """Starts a scheduled purpose forecast in status draft."""
    return ScheduledPurposeForecast(
        code=code,
        title=title,
        quantity=0,
        updated_at=0,
        grace_days=0,
        ratio=0.0,
        floor_value=0.0,
        pinned=False,
        created_at=0,
        capacity=0,
        tags=[],
        status=ScheduledPurposeForecastStatus.DRAFT,
    )


class ScheduledPurposeForecastRule(Protocol):
    """A rule a scheduled purpose forecast must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledPurposeForecast) -> list[str]: ...


@dataclass
class ScheduledPurposeForecastGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledPurposeForecast) -> list[str]:
        value = item.grace_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"grace days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"grace days {value} is above {self.max}")
        return problems


@dataclass
class ScheduledPurposeForecastQuantityRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledPurposeForecast) -> list[str]:
        value = item.quantity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"quantity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"quantity {value} is above {self.max}")
        return problems


@dataclass
class ScheduledPurposeForecastPinnedGuardRule:
    limit: int

    def check(self, item: ScheduledPurposeForecast) -> list[str]:
        if item.pinned and item.quantity > self.limit:
            return [f"quantity {item.quantity} exceeds {self.limit} while pinned"]
        return []


@dataclass
class ScheduledPurposeForecastCodePrefixRule:
    prefix: str

    def check(self, item: ScheduledPurposeForecast) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ScheduledPurposeForecastValidator:
    """Runs every rule of a scheduled purpose forecast."""

    rules: list[ScheduledPurposeForecastRule]

    def validate(self, item: ScheduledPurposeForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledPurposeForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledPurposeForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_purpose_forecast_validator() -> ScheduledPurposeForecastValidator:
    return ScheduledPurposeForecastValidator(
        rules=[ScheduledPurposeForecastGraceDaysRangeRule(min=32, max=86400), ScheduledPurposeForecastQuantityRangeRule(min=16, max=120), ScheduledPurposeForecastPinnedGuardRule(limit=16), ScheduledPurposeForecastCodePrefixRule(prefix="ACM")],
    )


class ScheduledPurposeForecastStore(Protocol):
    """Keeps scheduled purpose forecasts by code."""

    def find(self, code: str) -> ScheduledPurposeForecast | None: ...

    def save(self, item: ScheduledPurposeForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledPurposeForecast]: ...


@dataclass
class MemoryScheduledPurposeForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledPurposeForecast]
    order: list[str]

    def find(self, code: str) -> ScheduledPurposeForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledPurposeForecast) -> None:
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

    def list(self) -> list[ScheduledPurposeForecast]:
        out: list[ScheduledPurposeForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_purpose_forecast_store() -> ScheduledPurposeForecastStore:
    return MemoryScheduledPurposeForecastStore(items={}, order=[])


@dataclass
class CachedScheduledPurposeForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledPurposeForecastStore
    entries: dict[str, ScheduledPurposeForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledPurposeForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledPurposeForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledPurposeForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledPurposeForecast]:
        return self.inner.list()


def new_cached_scheduled_purpose_forecast_store(
    inner: MemoryScheduledPurposeForecastStore,
    ttl: int,
    clock: Clock,
) -> ScheduledPurposeForecastStore:
    return CachedScheduledPurposeForecastStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledPurposeForecastQuery:
    """Selects scheduled purpose forecasts. Empty fields match all."""

    title: str
    min_floor_value: float
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledPurposeForecast) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.floor_value < self.min_floor_value:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledPurposeForecast]) -> list[ScheduledPurposeForecast]:
        matched: list[ScheduledPurposeForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_purpose_forecasts(
    store: ScheduledPurposeForecastStore,
    query: ScheduledPurposeForecastQuery,
) -> list[ScheduledPurposeForecast]:
    return query.apply(store.list())


class ScheduledPurposeForecastModifier(Protocol):
    """One step of the scheduled purpose forecast calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledPurposeForecast, value: float) -> float: ...


@dataclass
class TieredScheduledPurposeForecastAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ScheduledPurposeForecast, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapScheduledPurposeForecastAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduledPurposeForecast, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumScheduledPurposeForecastAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduledPurposeForecast, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingScheduledPurposeForecastAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduledPurposeForecast, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentScheduledPurposeForecastAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ScheduledPurposeForecast, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedScheduledPurposeForecastAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduledPurposeForecast, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ScheduledPurposeForecastEngine:
    """Runs the scheduled purpose forecast steps in order and keeps a trace of each."""

    steps: list[ScheduledPurposeForecastModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ScheduledPurposeForecast) -> float:
        current = item.effective_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduledPurposeForecast]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_scheduled_purpose_forecast_engine(flags: Registry) -> ScheduledPurposeForecastEngine:
    return ScheduledPurposeForecastEngine(
        steps=[TieredScheduledPurposeForecastAdjuster(bounds=[5458.0, 7706.0, 8747.0, 9248.0], rates=[0.96, 1.03, 0.94, 0.91]), CapScheduledPurposeForecastAdjuster(cap=11008.0), MinimumScheduledPurposeForecastAdjuster(minimum=22.8), RoundingScheduledPurposeForecastAdjuster(step=1.0), PercentScheduledPurposeForecastAdjuster(percent=1.5), FlaggedScheduledPurposeForecastAdjuster(flags=flags, flag="scheduled-purpose-forecast-rolling", percent=7.5)],
        trace=[],
        floor=1.3,
        ceiling=44880.5,
    )


@dataclass
class ScheduledPurposeForecastView:
    """How screens and exports show a scheduled purpose forecast."""

    code: str
    title: str
    quantity: str
    updated_at: str
    grace_days: str
    ratio_text: str
    floor_value: str
    pinned: str
    created_at: str
    capacity_text: str
    status_label: str


def to_scheduled_purpose_forecast_view(item: ScheduledPurposeForecast) -> ScheduledPurposeForecastView:
    return ScheduledPurposeForecastView(
        code=item.code,
        title=truncate(item.title, 80),
        quantity=str(item.quantity),
        updated_at=str(item.updated_at),
        grace_days=str(item.grace_days),
        ratio_text=format(item.ratio, ".2f"),
        floor_value=format(item.floor_value, ".2f"),
        pinned=f"{item.pinned}",
        created_at=str(item.created_at),
        capacity_text=str(item.capacity),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_purpose_forecast_views(
    items: list[ScheduledPurposeForecast],
) -> list[ScheduledPurposeForecastView]:
    views: list[ScheduledPurposeForecastView] = []
    for item in items:
        views.append(to_scheduled_purpose_forecast_view(item))
    return views


def sum_scheduled_purpose_forecast_view(view: ScheduledPurposeForecastView) -> float:
    parsed_quantity = int(view.quantity)
    parsed_updated_at = int(view.updated_at)
    parsed_grace_days = int(view.grace_days)
    return float(parsed_quantity) + float(parsed_updated_at) + float(parsed_grace_days)


@dataclass
class ScheduledPurposeForecastCoordinator:
    """Moves scheduled purpose forecasts through their life cycle and keeps a journal of what it did."""

    store: ScheduledPurposeForecastStore
    validator: ScheduledPurposeForecastValidator
    clock: Clock
    journal: list[str]
    engine: ScheduledPurposeForecastEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled purpose forecast {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledPurposeForecastStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled purpose forecast {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledPurposeForecastStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled purpose forecast {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_scheduled_purpose_forecast_coordinator(
    store: ScheduledPurposeForecastStore,
    clock: Clock,
    flags: Registry,
) -> ScheduledPurposeForecastCoordinator:
    return ScheduledPurposeForecastCoordinator(
        store=store,
        validator=default_scheduled_purpose_forecast_validator(),
        clock=clock,
        journal=[],
        engine=default_scheduled_purpose_forecast_engine(flags),
    )


def classify_scheduled_purpose_forecast(score: float) -> str:
    """Names the band a scheduled purpose forecast score falls in."""
    if score < 39.7:
        return "high"
    if score < 83.7:
        return "medium"
    return "elevated"


def scheduled_purpose_forecast_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 59005.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 59005.0:
            break
        spent += amount
        accepted += 1
    return accepted
