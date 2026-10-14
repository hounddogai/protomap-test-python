"""Backfill agreements: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class BackfillAgreementStatus(StrEnum):
    """Where a backfill agreement is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class BackfillAgreement:
    """One backfill agreement, with what the planners need to act on it."""

    code: str
    name: str
    row_count: int
    locale: str
    ceiling: float
    duration_minutes: int
    accuracy: float
    weight: float
    notes: str
    grace_days: int
    label: str
    status: BackfillAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BackfillAgreementStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: BackfillAgreementStatus) -> bool:
        match self.status:
            case BackfillAgreementStatus.IDLE:
                match next_:
                    case BackfillAgreementStatus.STOPPED:
                        return True
                return False
            case BackfillAgreementStatus.WARMING:
                match next_:
                    case BackfillAgreementStatus.READY:
                        return True
                return False
            case BackfillAgreementStatus.READY:
                return next_ == BackfillAgreementStatus.STOPPED
            case BackfillAgreementStatus.DRAINING:
                match next_:
                    case BackfillAgreementStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: BackfillAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"backfill agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.name})"

    def effective_volume(self) -> float:
        return round(float(self.row_count) * self.weight, 2)

    def copy(self) -> BackfillAgreement:
        return BackfillAgreement(
            code=self.code,
            name=self.name,
            row_count=self.row_count,
            locale=self.locale,
            ceiling=self.ceiling,
            duration_minutes=self.duration_minutes,
            accuracy=self.accuracy,
            weight=self.weight,
            notes=self.notes,
            grace_days=self.grace_days,
            label=self.label,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_backfill_agreement(code: str, name: str) -> BackfillAgreement:
    """Starts a backfill agreement in status idle."""
    return BackfillAgreement(
        code=code,
        name=name,
        row_count=0,
        locale="",
        ceiling=0.0,
        duration_minutes=0,
        accuracy=0.0,
        weight=0.0,
        notes="",
        grace_days=0,
        label="",
        status=BackfillAgreementStatus.IDLE,
    )


class BackfillAgreementRule(Protocol):
    """A rule a backfill agreement must pass. Check returns its problems, or none."""

    def check(self, item: BackfillAgreement) -> list[str]: ...


@dataclass
class BackfillAgreementLocaleLengthRule:
    max_length: int

    def check(self, item: BackfillAgreement) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BackfillAgreementDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: BackfillAgreement) -> list[str]:
        value = item.duration_minutes
        if value < self.min or value > self.max:
            return [f"duration minutes {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BackfillAgreementCodePrefixRule:
    prefix: str

    def check(self, item: BackfillAgreement) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BackfillAgreementValidator:
    """Runs every rule of a backfill agreement."""

    rules: list[BackfillAgreementRule]

    def validate(self, item: BackfillAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BackfillAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BackfillAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_backfill_agreement_validator() -> BackfillAgreementValidator:
    return BackfillAgreementValidator(
        rules=[BackfillAgreementLocaleLengthRule(max_length=32), BackfillAgreementDurationMinutesRangeRule(min=64, max=1000), BackfillAgreementCodePrefixRule(prefix="ACM")],
    )


class BackfillAgreementStore(Protocol):
    """Keeps backfill agreements by code."""

    def find(self, code: str) -> BackfillAgreement | None: ...

    def save(self, item: BackfillAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BackfillAgreement]: ...


@dataclass
class MemoryBackfillAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BackfillAgreement]
    order: list[str]

    def find(self, code: str) -> BackfillAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BackfillAgreement) -> None:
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

    def list(self) -> list[BackfillAgreement]:
        out: list[BackfillAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_backfill_agreement_store() -> BackfillAgreementStore:
    return MemoryBackfillAgreementStore(items={}, order=[])


@dataclass
class CachedBackfillAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBackfillAgreementStore
    entries: dict[str, BackfillAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BackfillAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BackfillAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BackfillAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BackfillAgreement]:
        return self.inner.list()


def new_cached_backfill_agreement_store(
    inner: MemoryBackfillAgreementStore,
    ttl: int,
    clock: Clock,
) -> BackfillAgreementStore:
    return CachedBackfillAgreementStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class BackfillAgreementQuery:
    """Selects backfill agreements. Empty fields match all."""

    locale: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: BackfillAgreement) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BackfillAgreement]) -> list[BackfillAgreement]:
        matched: list[BackfillAgreement] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_backfill_agreements(
    store: BackfillAgreementStore,
    query: BackfillAgreementQuery,
) -> list[BackfillAgreement]:
    return query.apply(store.list())


class BackfillAgreementAdjuster(Protocol):
    """One step of the backfill agreement calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BackfillAgreement, value: float) -> float: ...


@dataclass
class CapBackfillAgreementAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BackfillAgreement, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingBackfillAgreementAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BackfillAgreement, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredBackfillAgreementAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BackfillAgreement, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentBackfillAgreementAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BackfillAgreement, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class BackfillAgreementWeightOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus weight times {self.weight}"

    def adjust(self, item: BackfillAgreement, value: float) -> float:
        return value + item.weight * self.weight


@dataclass
class MinimumBackfillAgreementAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BackfillAgreement, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class BackfillAgreementEngine:
    """Runs the backfill agreement steps in order and keeps a trace of each."""

    steps: list[BackfillAgreementAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: BackfillAgreement) -> float:
        current = item.effective_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BackfillAgreement]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_backfill_agreement_engine() -> BackfillAgreementEngine:
    return BackfillAgreementEngine(
        steps=[CapBackfillAgreementAdjuster(cap=5687.0), RoundingBackfillAgreementAdjuster(step=0.05), TieredBackfillAgreementAdjuster(bounds=[721.0, 7994.0], rates=[1.05, 0.89]), PercentBackfillAgreementAdjuster(percent=17.3), BackfillAgreementWeightOffsetAdjuster(weight=0.84), MinimumBackfillAgreementAdjuster(minimum=19.7)],
        trace=[],
        floor=2.3,
        ceiling=77454.0,
    )


def classify_backfill_agreement(score: float) -> str:
    """Names the band a backfill agreement score falls in."""
    if score < 25.0:
        return "ok"
    if score < 74.4:
        return "elevated"
    if score < 96.9:
        return "critical"
    return "high"


def backfill_agreement_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.3
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
