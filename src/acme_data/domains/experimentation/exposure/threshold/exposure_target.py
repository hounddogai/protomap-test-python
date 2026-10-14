"""Exposure targets: the record, its validation rules, stores, calculation, reports, workflow, and policies."""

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


class ExposureTargetStatus(StrEnum):
    """Where a exposure target is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ExposureTarget:
    """A exposure target. Its code is unique within a tenant."""

    code: str
    title: str
    starts_at: int
    dataset_id: str
    partition: str
    limit: int
    status: ExposureTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExposureTargetStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ExposureTargetStatus) -> bool:
        match self.status:
            case ExposureTargetStatus.PROPOSED:
                match next_:
                    case ExposureTargetStatus.APPROVED:
                        return True
                return False
            case ExposureTargetStatus.APPROVED:
                return next_ == ExposureTargetStatus.WITHDRAWN
            case ExposureTargetStatus.REJECTED:
                return next_ == ExposureTargetStatus.WITHDRAWN
        return False

    def move_to(self, next_: ExposureTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"exposure target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{'exposure target'} {self.code}"

    def weighted_value(self) -> float:
        return round(float(self.limit) * float(self.starts_at), 2)

    def copy(self) -> ExposureTarget:
        return ExposureTarget(
            code=self.code,
            title=self.title,
            starts_at=self.starts_at,
            dataset_id=self.dataset_id,
            partition=self.partition,
            limit=self.limit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_exposure_target(code: str, title: str) -> ExposureTarget:
    """Starts a exposure target in status proposed."""
    return ExposureTarget(
        code=code,
        title=title,
        starts_at=0,
        dataset_id="",
        partition="",
        limit=0,
        status=ExposureTargetStatus.PROPOSED,
    )


class ExposureTargetRule(Protocol):
    """A rule a exposure target must pass. Check returns its problems, or none."""

    def check(self, item: ExposureTarget) -> list[str]: ...


@dataclass
class ExposureTargetStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: ExposureTarget) -> list[str]:
        value = item.starts_at
        if value < self.min or value > self.max:
            return [f"starts at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ExposureTargetPartitionLengthRule:
    max_length: int

    def check(self, item: ExposureTarget) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExposureTargetRequiredTitleRule:
    message: str

    def check(self, item: ExposureTarget) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ExposureTargetDatasetIdLengthRule:
    max_length: int

    def check(self, item: ExposureTarget) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExposureTargetRequiredDatasetIdRule:
    message: str

    def check(self, item: ExposureTarget) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class ExposureTargetValidator:
    """Runs every rule of a exposure target."""

    rules: list[ExposureTargetRule]

    def validate(self, item: ExposureTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ExposureTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExposureTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_exposure_target_validator() -> ExposureTargetValidator:
    return ExposureTargetValidator(
        rules=[ExposureTargetStartsAtRangeRule(min=120, max=3600), ExposureTargetPartitionLengthRule(max_length=3600), ExposureTargetRequiredTitleRule(message="exposure target needs an entry"), ExposureTargetDatasetIdLengthRule(max_length=255), ExposureTargetRequiredDatasetIdRule(message="exposure target needs this field")],
    )


class ExposureTargetStore(Protocol):
    """Keeps exposure targets by code."""

    def find(self, code: str) -> ExposureTarget | None: ...

    def save(self, item: ExposureTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExposureTarget]: ...


@dataclass
class MemoryExposureTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExposureTarget]
    order: list[str]

    def find(self, code: str) -> ExposureTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExposureTarget) -> None:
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

    def list(self) -> list[ExposureTarget]:
        out: list[ExposureTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_exposure_target_store() -> ExposureTargetStore:
    return MemoryExposureTargetStore(items={}, order=[])


@dataclass
class CachedExposureTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExposureTargetStore
    entries: dict[str, ExposureTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExposureTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExposureTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExposureTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExposureTarget]:
        return self.inner.list()


def new_cached_exposure_target_store(
    inner: MemoryExposureTargetStore,
    ttl: int,
    clock: Clock,
) -> ExposureTargetStore:
    return CachedExposureTargetStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ExposureTargetQuery:
    """Selects exposure targets. Empty fields match all."""

    title: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: ExposureTarget) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExposureTarget]) -> list[ExposureTarget]:
        matched: list[ExposureTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_exposure_targets(store: ExposureTargetStore, query: ExposureTargetQuery) -> list[ExposureTarget]:
    return query.apply(store.list())


class ExposureTargetFactor(Protocol):
    """One step of the exposure target calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExposureTarget, value: float) -> float: ...


@dataclass
class FlaggedExposureTargetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ExposureTarget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredExposureTargetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ExposureTarget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingExposureTargetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ExposureTarget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ExposureTargetEngine:
    """Runs the exposure target steps in order and keeps a trace of each."""

    steps: list[ExposureTargetFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ExposureTarget) -> float:
        current = item.weighted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ExposureTarget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_exposure_target_engine(flags: Registry) -> ExposureTargetEngine:
    return ExposureTargetEngine(
        steps=[FlaggedExposureTargetAdjuster(flags=flags, flag="exposure-target-seasonal", percent=-6.2), TieredExposureTargetAdjuster(bounds=[1994.0, 3736.0, 8361.0, 9404.0], rates=[0.89, 0.95, 1.01, 1.1]), RoundingExposureTargetAdjuster(step=5.0)],
        trace=[],
        floor=4.5,
        ceiling=6118.2,
    )


@dataclass
class ExposureTargetReport:
    """Totals of exposure targets by title."""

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


def build_exposure_target_report(title: str, items: list[ExposureTarget], clock: Clock) -> ExposureTargetReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_value()
        counts[key] = counts.get(key, 0) + 1
    return ExposureTargetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ExposureTargetDesk:
    """Moves exposure targets through their life cycle and keeps a journal of what it did."""

    store: ExposureTargetStore
    validator: ExposureTargetValidator
    clock: Clock
    journal: list[str]
    engine: ExposureTargetEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"exposure target {code} not found")
        self.validator.require_valid(item)
        item.move_to(ExposureTargetStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"exposure target {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ExposureTargetStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"exposure target {code} not found")
        result = self.engine.compute(item)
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


def new_exposure_target_desk(store: ExposureTargetStore, clock: Clock, flags: Registry) -> ExposureTargetDesk:
    return ExposureTargetDesk(
        store=store,
        validator=default_exposure_target_validator(),
        clock=clock,
        journal=[],
        engine=default_exposure_target_engine(flags),
    )


def normalize_exposure_target_code(code: str) -> str:
    """Puts a exposure target code in its canonical ET- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ET-"):
        return clean
    return f"ET-{clean.replace(' ', '-')}"


def classify_exposure_target(score: float) -> str:
    """Names the band a exposure target score falls in."""
    if score < 32.0:
        return "critical"
    if score < 42.7:
        return "low"
    if score < 94.9:
        return "watch"
    if score < 97.8:
        return "minimal"
    return "medium"


def exposure_target_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 13884.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 13884.0:
            break
        spent += amount
        accepted += 1
    return accepted
