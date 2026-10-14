"""Notebook forecasts: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class NotebookForecastStatus(StrEnum):
    """Where a notebook forecast is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class NotebookForecast:
    """One notebook forecast, with what the planners need to act on it."""

    code: str
    name: str
    created_at: int
    checksum: str
    grace_days: int
    status: NotebookForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case NotebookForecastStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: NotebookForecastStatus) -> bool:
        match self.status:
            case NotebookForecastStatus.DRAFT:
                return next_ == NotebookForecastStatus.ACTIVE or next_ == NotebookForecastStatus.CLOSED
            case NotebookForecastStatus.PENDING:
                return next_ == NotebookForecastStatus.ACTIVE or next_ == NotebookForecastStatus.CLOSED
            case NotebookForecastStatus.ACTIVE:
                return next_ == NotebookForecastStatus.SUSPENDED or next_ == NotebookForecastStatus.CLOSED
            case NotebookForecastStatus.SUSPENDED:
                return next_ == NotebookForecastStatus.CLOSED
        return False

    def move_to(self, next_: NotebookForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"notebook forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{'notebook forecast'} {self.code}"

    def adjusted_exposure(self) -> float:
        return round(float(self.created_at) * float(self.grace_days), 2)

    def copy(self) -> NotebookForecast:
        return NotebookForecast(
            code=self.code,
            name=self.name,
            created_at=self.created_at,
            checksum=self.checksum,
            grace_days=self.grace_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_notebook_forecast(code: str, name: str) -> NotebookForecast:
    """Starts a notebook forecast in status draft."""
    return NotebookForecast(
        code=code,
        name=name,
        created_at=0,
        checksum="",
        grace_days=0,
        status=NotebookForecastStatus.DRAFT,
    )


class NotebookForecastRule(Protocol):
    """A rule a notebook forecast must pass. Check returns its problems, or none."""

    def check(self, item: NotebookForecast) -> list[str]: ...


@dataclass
class NotebookForecastChecksumLengthRule:
    max_length: int

    def check(self, item: NotebookForecast) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class NotebookForecastAllowedChecksumRule:
    allowed: list[str]

    def check(self, item: NotebookForecast) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.checksum) in self.allowed:
            return [f"checksum {item.checksum} is missing"]
        return []


@dataclass
class NotebookForecastRequiredNameRule:
    message: str

    def check(self, item: NotebookForecast) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class NotebookForecastValidator:
    """Runs every rule of a notebook forecast."""

    rules: list[NotebookForecastRule]

    def validate(self, item: NotebookForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: NotebookForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[NotebookForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_notebook_forecast_validator() -> NotebookForecastValidator:
    return NotebookForecastValidator(
        rules=[NotebookForecastChecksumLengthRule(max_length=80), NotebookForecastAllowedChecksumRule(allowed=["manual", "legacy", "pending"]), NotebookForecastRequiredNameRule(message="notebook forecast needs this field")],
    )


class NotebookForecastStore(Protocol):
    """Keeps notebook forecasts by code."""

    def find(self, code: str) -> NotebookForecast | None: ...

    def save(self, item: NotebookForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[NotebookForecast]: ...


@dataclass
class MemoryNotebookForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, NotebookForecast]
    order: list[str]

    def find(self, code: str) -> NotebookForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: NotebookForecast) -> None:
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

    def list(self) -> list[NotebookForecast]:
        out: list[NotebookForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_notebook_forecast_store() -> NotebookForecastStore:
    return MemoryNotebookForecastStore(items={}, order=[])


@dataclass
class CachedNotebookForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryNotebookForecastStore
    entries: dict[str, NotebookForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> NotebookForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> NotebookForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: NotebookForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[NotebookForecast]:
        return self.inner.list()


def new_cached_notebook_forecast_store(
    inner: MemoryNotebookForecastStore,
    ttl: int,
    clock: Clock,
) -> NotebookForecastStore:
    return CachedNotebookForecastStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class NotebookForecastQuery:
    """Selects notebook forecasts. Empty fields match all."""

    name: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: NotebookForecast) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[NotebookForecast]) -> list[NotebookForecast]:
        matched: list[NotebookForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_notebook_forecasts(store: NotebookForecastStore, query: NotebookForecastQuery) -> list[NotebookForecast]:
    return query.apply(store.list())


class NotebookForecastModifier(Protocol):
    """One step of the notebook forecast calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: NotebookForecast, value: float) -> float: ...


@dataclass
class MinimumNotebookForecastAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: NotebookForecast, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedNotebookForecastAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: NotebookForecast, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredNotebookForecastAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: NotebookForecast, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class NotebookForecastEngine:
    """Runs the notebook forecast steps in order and keeps a trace of each."""

    steps: list[NotebookForecastModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: NotebookForecast) -> float:
        current = item.adjusted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[NotebookForecast]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_notebook_forecast_engine(flags: Registry) -> NotebookForecastEngine:
    return NotebookForecastEngine(
        steps=[MinimumNotebookForecastAdjuster(minimum=33.5), FlaggedNotebookForecastAdjuster(flags=flags, flag="notebook-forecast-manual", percent=0.1), TieredNotebookForecastAdjuster(bounds=[5650.0, 9351.0], rates=[0.86, 0.96])],
        trace=[],
        floor=4.4,
        ceiling=71145.4,
    )


@dataclass
class NotebookForecastView:
    """How screens and exports show a notebook forecast."""

    code: str
    name: str
    created_at: str
    checksum: str
    grace_days: str
    status_label: str


def to_notebook_forecast_view(item: NotebookForecast) -> NotebookForecastView:
    return NotebookForecastView(
        code=item.code,
        name=item.name,
        created_at=str(item.created_at),
        checksum=item.checksum,
        grace_days=str(item.grace_days),
        status_label=f"{item.status}".upper(),
    )


def to_notebook_forecast_views(items: list[NotebookForecast]) -> list[NotebookForecastView]:
    views: list[NotebookForecastView] = []
    for item in items:
        views.append(to_notebook_forecast_view(item))
    return views


def sum_notebook_forecast_view(view: NotebookForecastView) -> float:
    parsed_created_at = int(view.created_at)
    parsed_grace_days = int(view.grace_days)
    return float(parsed_created_at) + float(parsed_grace_days)


@dataclass
class NotebookForecastService:
    """Moves notebook forecasts through their life cycle and keeps a journal of what it did."""

    store: NotebookForecastStore
    validator: NotebookForecastValidator
    clock: Clock
    journal: list[str]
    engine: NotebookForecastEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"notebook forecast {code} not found")
        self.validator.require_valid(item)
        item.move_to(NotebookForecastStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"notebook forecast {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(NotebookForecastStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"notebook forecast {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_notebook_forecast_service(
    store: NotebookForecastStore,
    clock: Clock,
    flags: Registry,
) -> NotebookForecastService:
    return NotebookForecastService(
        store=store,
        validator=default_notebook_forecast_validator(),
        clock=clock,
        journal=[],
        engine=default_notebook_forecast_engine(flags),
    )


def probe_notebook_forecast() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("notebook-forecast")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_notebook_forecast_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_notebook_forecast_code(code: str) -> str:
    """Puts a notebook forecast code in its canonical NF- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("NF-"):
        return clean
    return f"NF-{clean.replace(' ', '-')}"


def notebook_forecast_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 18679.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 18679.0:
            break
        spent += amount
        accepted += 1
    return accepted
