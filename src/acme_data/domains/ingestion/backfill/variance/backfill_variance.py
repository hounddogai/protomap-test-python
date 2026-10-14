"""Backfill variances: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize


class BackfillVarianceStatus(StrEnum):
    """Where a backfill variance is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class BackfillVariance:
    """One backfill variance, with what the planners need to act on it."""

    code: str
    label: str
    region: str
    freshness_hours: int
    dataset_id: str
    floor_value: float
    notes: str
    batch_size: int
    active: bool
    column: str
    status: BackfillVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BackfillVarianceStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: BackfillVarianceStatus) -> bool:
        match self.status:
            case BackfillVarianceStatus.PROPOSED:
                return next_ == BackfillVarianceStatus.REJECTED
            case BackfillVarianceStatus.APPROVED:
                return next_ == BackfillVarianceStatus.REJECTED
            case BackfillVarianceStatus.REJECTED:
                match next_:
                    case BackfillVarianceStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: BackfillVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"backfill variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def weighted_value(self) -> float:
        return round(float(self.batch_size) * self.floor_value, 2)

    def copy(self) -> BackfillVariance:
        return BackfillVariance(
            code=self.code,
            label=self.label,
            region=self.region,
            freshness_hours=self.freshness_hours,
            dataset_id=self.dataset_id,
            floor_value=self.floor_value,
            notes=self.notes,
            batch_size=self.batch_size,
            active=self.active,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_backfill_variance(code: str, label: str) -> BackfillVariance:
    """Starts a backfill variance in status proposed."""
    return BackfillVariance(
        code=code,
        label=label,
        region="",
        freshness_hours=0,
        dataset_id="",
        floor_value=0.0,
        notes="",
        batch_size=0,
        active=False,
        column="",
        status=BackfillVarianceStatus.PROPOSED,
    )


class BackfillVarianceRule(Protocol):
    """A rule a backfill variance must pass. Check returns its problems, or none."""

    def check(self, item: BackfillVariance) -> list[str]: ...


@dataclass
class BackfillVarianceCodePrefixRule:
    prefix: str

    def check(self, item: BackfillVariance) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BackfillVarianceRequiredRegionRule:
    message: str

    def check(self, item: BackfillVariance) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class BackfillVarianceFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: BackfillVariance) -> list[str]:
        value = item.floor_value
        problems: list[str] = []
        if value < self.min:
            problems.append(f"floor value {value} is below {self.min}")
        if value > self.max:
            problems.append(f"floor value {value} is above {self.max}")
        return problems


@dataclass
class BackfillVarianceValidator:
    """Runs every rule of a backfill variance."""

    rules: list[BackfillVarianceRule]

    def validate(self, item: BackfillVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BackfillVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BackfillVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_backfill_variance_validator() -> BackfillVarianceValidator:
    return BackfillVarianceValidator(
        rules=[BackfillVarianceCodePrefixRule(prefix="OPS"), BackfillVarianceRequiredRegionRule(message="backfill variance needs an entry"), BackfillVarianceFloorValueRangeRule(min=8.2, max=2304.5)],
    )


class BackfillVarianceStore(Protocol):
    """Keeps backfill variances by code."""

    def find(self, code: str) -> BackfillVariance | None: ...

    def save(self, item: BackfillVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BackfillVariance]: ...


@dataclass
class MemoryBackfillVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BackfillVariance]
    order: list[str]

    def find(self, code: str) -> BackfillVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BackfillVariance) -> None:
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

    def list(self) -> list[BackfillVariance]:
        out: list[BackfillVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_backfill_variance_store() -> BackfillVarianceStore:
    return MemoryBackfillVarianceStore(items={}, order=[])


@dataclass
class CachedBackfillVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBackfillVarianceStore
    entries: dict[str, BackfillVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BackfillVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BackfillVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BackfillVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BackfillVariance]:
        return self.inner.list()


def new_cached_backfill_variance_store(
    inner: MemoryBackfillVarianceStore,
    ttl: int,
    clock: Clock,
) -> BackfillVarianceStore:
    return CachedBackfillVarianceStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class BackfillVarianceQuery:
    """Selects backfill variances. Empty fields match all."""

    region: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: BackfillVariance) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BackfillVariance]) -> list[BackfillVariance]:
        matched: list[BackfillVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_backfill_variances(store: BackfillVarianceStore, query: BackfillVarianceQuery) -> list[BackfillVariance]:
    return query.apply(store.list())


class BackfillVarianceStep(Protocol):
    """One step of the backfill variance calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BackfillVariance, value: float) -> float: ...


@dataclass
class BackfillVarianceFloorValueOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus floor value times {self.weight}"

    def adjust(self, item: BackfillVariance, value: float) -> float:
        return value + item.floor_value * self.weight


@dataclass
class CapBackfillVarianceAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BackfillVariance, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RegionBackfillVarianceAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: BackfillVariance, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class BackfillVarianceEngine:
    """Runs the backfill variance steps in order and keeps a trace of each."""

    steps: list[BackfillVarianceStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: BackfillVariance) -> float:
        current = item.weighted_value()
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

    def evaluate_all(self, items: list[BackfillVariance]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_backfill_variance_engine() -> BackfillVarianceEngine:
    return BackfillVarianceEngine(
        steps=[BackfillVarianceFloorValueOffsetAdjuster(weight=0.04), CapBackfillVarianceAdjuster(cap=39190.0), RegionBackfillVarianceAdjuster(factors={"south": 1.11})],
        trace=[],
        floor=1.4,
        ceiling=2486.2,
    )


@dataclass
class BackfillVarianceCoordinator:
    """Moves backfill variances through their life cycle and keeps a journal of what it did."""

    store: BackfillVarianceStore
    validator: BackfillVarianceValidator
    clock: Clock
    journal: list[str]
    engine: BackfillVarianceEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"backfill variance {code} not found")
        self.validator.require_valid(item)
        item.move_to(BackfillVarianceStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"backfill variance {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BackfillVarianceStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"backfill variance {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_backfill_variance_coordinator(store: BackfillVarianceStore, clock: Clock) -> BackfillVarianceCoordinator:
    return BackfillVarianceCoordinator(
        store=store,
        validator=default_backfill_variance_validator(),
        clock=clock,
        journal=[],
        engine=default_backfill_variance_engine(),
    )


def normalize_backfill_variance_code(code: str) -> str:
    """Puts a backfill variance code in its canonical BV- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BV-"):
        return clean
    return f"BV-{clean.replace(' ', '-')}"


def classify_backfill_variance(score: float) -> str:
    """Names the band a backfill variance score falls in."""
    if score < 7.5:
        return "high"
    if score < 27.0:
        return "watch"
    if score < 52.6:
        return "critical"
    return "low"


def backfill_variance_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600
