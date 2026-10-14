"""Snapshot exceptions: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.text import normalize


class SnapshotExceptionStatus(StrEnum):
    """Where a snapshot exception is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class SnapshotException:
    """A snapshot exception. Its code is unique within a tenant."""

    code: str
    name: str
    country: str
    budget: float
    column: str
    unit: str
    starts_at: int
    margin: float
    status: SnapshotExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SnapshotExceptionStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: SnapshotExceptionStatus) -> bool:
        match self.status:
            case SnapshotExceptionStatus.IDLE:
                match next_:
                    case SnapshotExceptionStatus.DRAINING | SnapshotExceptionStatus.STOPPED:
                        return True
                return False
            case SnapshotExceptionStatus.WARMING:
                match next_:
                    case SnapshotExceptionStatus.STOPPED:
                        return True
                return False
            case SnapshotExceptionStatus.READY:
                return next_ == SnapshotExceptionStatus.DRAINING
            case SnapshotExceptionStatus.DRAINING:
                return next_ == SnapshotExceptionStatus.STOPPED
        return False

    def move_to(self, next_: SnapshotExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"snapshot exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def net_volume(self) -> float:
        return round(self.budget - float(self.starts_at), 2)

    def copy(self) -> SnapshotException:
        return SnapshotException(
            code=self.code,
            name=self.name,
            country=self.country,
            budget=self.budget,
            column=self.column,
            unit=self.unit,
            starts_at=self.starts_at,
            margin=self.margin,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_snapshot_exception(code: str, name: str) -> SnapshotException:
    """Starts a snapshot exception in status idle."""
    return SnapshotException(
        code=code,
        name=name,
        country="",
        budget=0.0,
        column="",
        unit="",
        starts_at=0,
        margin=0.0,
        status=SnapshotExceptionStatus.IDLE,
    )


class SnapshotExceptionRule(Protocol):
    """A rule a snapshot exception must pass. Check returns its problems, or none."""

    def check(self, item: SnapshotException) -> list[str]: ...


@dataclass
class SnapshotExceptionRequiredCountryRule:
    message: str

    def check(self, item: SnapshotException) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class SnapshotExceptionCountryLengthRule:
    max_length: int

    def check(self, item: SnapshotException) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SnapshotExceptionMarginRangeRule:
    min: float
    max: float

    def check(self, item: SnapshotException) -> list[str]:
        value = item.margin
        if value < self.min or value > self.max:
            return [f"margin {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SnapshotExceptionStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: SnapshotException) -> list[str]:
        value = item.starts_at
        if value < self.min or value > self.max:
            return [f"starts at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SnapshotExceptionValidator:
    """Runs every rule of a snapshot exception."""

    rules: list[SnapshotExceptionRule]

    def validate(self, item: SnapshotException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SnapshotException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SnapshotException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_snapshot_exception_validator() -> SnapshotExceptionValidator:
    return SnapshotExceptionValidator(
        rules=[SnapshotExceptionRequiredCountryRule(message="snapshot exception needs a value"), SnapshotExceptionCountryLengthRule(max_length=255), SnapshotExceptionMarginRangeRule(min=4.5, max=2271.1), SnapshotExceptionStartsAtRangeRule(min=32, max=64)],
    )


class SnapshotExceptionStore(Protocol):
    """Keeps snapshot exceptions by code."""

    def find(self, code: str) -> SnapshotException | None: ...

    def save(self, item: SnapshotException) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SnapshotException]: ...


@dataclass
class MemorySnapshotExceptionStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SnapshotException]
    order: list[str]

    def find(self, code: str) -> SnapshotException | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SnapshotException) -> None:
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

    def list(self) -> list[SnapshotException]:
        out: list[SnapshotException] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_snapshot_exception_store() -> SnapshotExceptionStore:
    return MemorySnapshotExceptionStore(items={}, order=[])


@dataclass
class CachedSnapshotExceptionStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySnapshotExceptionStore
    entries: dict[str, SnapshotException]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SnapshotException | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SnapshotException | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SnapshotException) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SnapshotException]:
        return self.inner.list()


def new_cached_snapshot_exception_store(
    inner: MemorySnapshotExceptionStore,
    ttl: int,
    clock: Clock,
) -> SnapshotExceptionStore:
    return CachedSnapshotExceptionStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class SnapshotExceptionQuery:
    """Selects snapshot exceptions. Empty fields match all."""

    country: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: SnapshotException) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SnapshotException]) -> list[SnapshotException]:
        matched: list[SnapshotException] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_snapshot_exceptions(
    store: SnapshotExceptionStore,
    query: SnapshotExceptionQuery,
) -> list[SnapshotException]:
    return query.apply(store.list())


class SnapshotExceptionFactor(Protocol):
    """One step of the snapshot exception calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SnapshotException, value: float) -> float: ...


@dataclass
class FlaggedSnapshotExceptionAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SnapshotException, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumSnapshotExceptionAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SnapshotException, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredSnapshotExceptionAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SnapshotException, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentSnapshotExceptionAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SnapshotException, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SnapshotExceptionEngine:
    """Runs the snapshot exception steps in order and keeps a trace of each."""

    steps: list[SnapshotExceptionFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: SnapshotException) -> float:
        current = item.net_volume()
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

    def evaluate_all(self, items: list[SnapshotException]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_snapshot_exception_engine(flags: Registry) -> SnapshotExceptionEngine:
    return SnapshotExceptionEngine(
        steps=[FlaggedSnapshotExceptionAdjuster(flags=flags, flag="snapshot-exception-lenient", percent=-8.4), MinimumSnapshotExceptionAdjuster(minimum=5.8), TieredSnapshotExceptionAdjuster(bounds=[1273.0, 2962.0, 5554.0, 5606.0], rates=[0.96, 0.92, 1.13, 1.06]), PercentSnapshotExceptionAdjuster(percent=-14.3)],
        trace=[],
        floor=2.0,
        ceiling=80013.4,
    )


@dataclass
class SnapshotExceptionView:
    """How screens and exports show a snapshot exception."""

    code: str
    name: str
    country: str
    budget: str
    column: str
    unit: str
    starts_at_text: str
    margin: str
    status_label: str


def to_snapshot_exception_view(item: SnapshotException) -> SnapshotExceptionView:
    return SnapshotExceptionView(
        code=item.code,
        name=item.name,
        country=item.country,
        budget=format(item.budget, ".2f"),
        column=item.column,
        unit=item.unit,
        starts_at_text=str(item.starts_at),
        margin=format(item.margin, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_snapshot_exception_views(items: list[SnapshotException]) -> list[SnapshotExceptionView]:
    views: list[SnapshotExceptionView] = []
    for item in items:
        views.append(to_snapshot_exception_view(item))
    return views


def sum_snapshot_exception_view(view: SnapshotExceptionView) -> float:
    parsed_budget = float(view.budget)
    parsed_starts_at = int(view.starts_at_text)
    parsed_margin = float(view.margin)
    return parsed_budget + float(parsed_starts_at) + parsed_margin


@dataclass
class SnapshotExceptionManager:
    """Moves snapshot exceptions through their life cycle and keeps a journal of what it did."""

    store: SnapshotExceptionStore
    validator: SnapshotExceptionValidator
    clock: Clock
    journal: list[str]
    engine: SnapshotExceptionEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"snapshot exception {code} not found")
        self.validator.require_valid(item)
        item.move_to(SnapshotExceptionStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"snapshot exception {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SnapshotExceptionStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"snapshot exception {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_snapshot_exception_manager(
    store: SnapshotExceptionStore,
    clock: Clock,
    flags: Registry,
) -> SnapshotExceptionManager:
    return SnapshotExceptionManager(
        store=store,
        validator=default_snapshot_exception_validator(),
        clock=clock,
        journal=[],
        engine=default_snapshot_exception_engine(flags),
    )


def snapshot_exception_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 42869.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 42869.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_snapshot_exception(score: float) -> str:
    """Names the band a snapshot exception score falls in."""
    if score < 19.8:
        return "medium"
    if score < 61.9:
        return "critical"
    return "minimal"
