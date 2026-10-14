"""Scheduled measure baselines: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class ScheduledMeasureBaselineStatus(StrEnum):
    """Where a scheduled measure baseline is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ScheduledMeasureBaseline:
    """The record of a scheduled measure baseline and its current status."""

    code: str
    label: str
    attempts: int
    quantity: int
    score: float
    status: ScheduledMeasureBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledMeasureBaselineStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ScheduledMeasureBaselineStatus) -> bool:
        match self.status:
            case ScheduledMeasureBaselineStatus.PROPOSED:
                match next_:
                    case ScheduledMeasureBaselineStatus.APPROVED | ScheduledMeasureBaselineStatus.WITHDRAWN:
                        return True
                return False
            case ScheduledMeasureBaselineStatus.APPROVED:
                return next_ == ScheduledMeasureBaselineStatus.REJECTED
            case ScheduledMeasureBaselineStatus.REJECTED:
                match next_:
                    case ScheduledMeasureBaselineStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledMeasureBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled measure baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def weighted_exposure(self) -> float:
        return round(self.score - float(self.attempts), 2)

    def copy(self) -> ScheduledMeasureBaseline:
        return ScheduledMeasureBaseline(
            code=self.code,
            label=self.label,
            attempts=self.attempts,
            quantity=self.quantity,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_scheduled_measure_baseline(code: str, label: str) -> ScheduledMeasureBaseline:
    """Starts a scheduled measure baseline in status proposed."""
    return ScheduledMeasureBaseline(
        code=code,
        label=label,
        attempts=0,
        quantity=0,
        score=0.0,
        status=ScheduledMeasureBaselineStatus.PROPOSED,
    )


class ScheduledMeasureBaselineRule(Protocol):
    """A rule a scheduled measure baseline must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledMeasureBaseline) -> list[str]: ...


@dataclass
class ScheduledMeasureBaselineAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledMeasureBaseline) -> list[str]:
        value = item.attempts
        problems: list[str] = []
        if value < self.min:
            problems.append(f"attempts {value} is below {self.min}")
        if value > self.max:
            problems.append(f"attempts {value} is above {self.max}")
        return problems


@dataclass
class ScheduledMeasureBaselineCodePrefixRule:
    prefix: str

    def check(self, item: ScheduledMeasureBaseline) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ScheduledMeasureBaselineQuantityRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledMeasureBaseline) -> list[str]:
        value = item.quantity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"quantity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"quantity {value} is above {self.max}")
        return problems


@dataclass
class ScheduledMeasureBaselineValidator:
    """Runs every rule of a scheduled measure baseline."""

    rules: list[ScheduledMeasureBaselineRule]

    def validate(self, item: ScheduledMeasureBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledMeasureBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledMeasureBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_measure_baseline_validator() -> ScheduledMeasureBaselineValidator:
    return ScheduledMeasureBaselineValidator(
        rules=[ScheduledMeasureBaselineAttemptsRangeRule(min=80, max=255), ScheduledMeasureBaselineCodePrefixRule(prefix="REF"), ScheduledMeasureBaselineQuantityRangeRule(min=80, max=86400)],
    )


class ScheduledMeasureBaselineStore(Protocol):
    """Keeps scheduled measure baselines by code."""

    def find(self, code: str) -> ScheduledMeasureBaseline | None: ...

    def save(self, item: ScheduledMeasureBaseline) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledMeasureBaseline]: ...


@dataclass
class MemoryScheduledMeasureBaselineStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledMeasureBaseline]
    order: list[str]

    def find(self, code: str) -> ScheduledMeasureBaseline | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledMeasureBaseline) -> None:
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

    def list(self) -> list[ScheduledMeasureBaseline]:
        out: list[ScheduledMeasureBaseline] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_measure_baseline_store() -> ScheduledMeasureBaselineStore:
    return MemoryScheduledMeasureBaselineStore(items={}, order=[])


@dataclass
class CachedScheduledMeasureBaselineStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledMeasureBaselineStore
    entries: dict[str, ScheduledMeasureBaseline]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledMeasureBaseline | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledMeasureBaseline | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledMeasureBaseline) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledMeasureBaseline]:
        return self.inner.list()


def new_cached_scheduled_measure_baseline_store(
    inner: MemoryScheduledMeasureBaselineStore,
    ttl: int,
    clock: Clock,
) -> ScheduledMeasureBaselineStore:
    return CachedScheduledMeasureBaselineStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledMeasureBaselineQuery:
    """Selects scheduled measure baselines. Empty fields match all."""

    label: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledMeasureBaseline) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledMeasureBaseline]) -> list[ScheduledMeasureBaseline]:
        matched: list[ScheduledMeasureBaseline] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_measure_baselines(
    store: ScheduledMeasureBaselineStore,
    query: ScheduledMeasureBaselineQuery,
) -> list[ScheduledMeasureBaseline]:
    return query.apply(store.list())


class ScheduledMeasureBaselineStep(Protocol):
    """One step of the scheduled measure baseline calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledMeasureBaseline, value: float) -> float: ...


@dataclass
class LabelScheduledMeasureBaselineAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: ScheduledMeasureBaseline, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentScheduledMeasureBaselineAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ScheduledMeasureBaseline, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredScheduledMeasureBaselineAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ScheduledMeasureBaseline, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapScheduledMeasureBaselineAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduledMeasureBaseline, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingScheduledMeasureBaselineAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduledMeasureBaseline, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedScheduledMeasureBaselineAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduledMeasureBaseline, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ScheduledMeasureBaselineEngine:
    """Runs the scheduled measure baseline steps in order and keeps a trace of each."""

    steps: list[ScheduledMeasureBaselineStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ScheduledMeasureBaseline) -> float:
        current = item.weighted_exposure()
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

    def evaluate_all(self, items: list[ScheduledMeasureBaseline]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_scheduled_measure_baseline_engine(flags: Registry) -> ScheduledMeasureBaselineEngine:
    return ScheduledMeasureBaselineEngine(
        steps=[LabelScheduledMeasureBaselineAdjuster(factors={"central": 1.1, "retail": 1.22}), PercentScheduledMeasureBaselineAdjuster(percent=-19.9), TieredScheduledMeasureBaselineAdjuster(bounds=[1865.0, 3230.0, 8864.0], rates=[0.99, 0.85, 1.09]), CapScheduledMeasureBaselineAdjuster(cap=13285.0), RoundingScheduledMeasureBaselineAdjuster(step=1.0), FlaggedScheduledMeasureBaselineAdjuster(flags=flags, flag="scheduled-measure-baseline-scheduled", percent=-6.9)],
        trace=[],
        floor=3.5,
        ceiling=41594.2,
    )


def classify_scheduled_measure_baseline(score: float) -> str:
    """Names the band a scheduled measure baseline score falls in."""
    if score < 41.0:
        return "low"
    if score < 44.3:
        return "elevated"
    if score < 56.5:
        return "critical"
    return "high"


def scheduled_measure_baseline_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 55967.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 55967.0:
            break
        spent += amount
        accepted += 1
    return accepted


def scheduled_measure_baseline_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400
