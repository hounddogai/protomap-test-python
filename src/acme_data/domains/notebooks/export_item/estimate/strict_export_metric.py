"""Strict export metrics: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class StrictExportMetricStatus(StrEnum):
    """Where a strict export metric is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class StrictExportMetric:
    """A strict export metric. Its code is unique within a tenant."""

    code: str
    title: str
    floor_value: float
    segment: str
    unit: str
    source: str
    maximum: float
    priority: int
    contact_email: str
    budget: float
    batch_size: int
    status: StrictExportMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictExportMetricStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: StrictExportMetricStatus) -> bool:
        match self.status:
            case StrictExportMetricStatus.REQUESTED:
                return next_ == StrictExportMetricStatus.GRANTED or next_ == StrictExportMetricStatus.REVOKED
            case StrictExportMetricStatus.GRANTED:
                return next_ == StrictExportMetricStatus.REVOKED or next_ == StrictExportMetricStatus.EXPIRED
            case StrictExportMetricStatus.REVOKED:
                return next_ == StrictExportMetricStatus.EXPIRED
        return False

    def move_to(self, next_: StrictExportMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict export metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'strict export metric'} {self.code}"

    def net_load(self) -> float:
        return round(self.floor_value - self.budget, 2)

    def copy(self) -> StrictExportMetric:
        return StrictExportMetric(
            code=self.code,
            title=self.title,
            floor_value=self.floor_value,
            segment=self.segment,
            unit=self.unit,
            source=self.source,
            maximum=self.maximum,
            priority=self.priority,
            contact_email=self.contact_email,
            budget=self.budget,
            batch_size=self.batch_size,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_strict_export_metric(code: str, title: str) -> StrictExportMetric:
    """Starts a strict export metric in status requested."""
    return StrictExportMetric(
        code=code,
        title=title,
        floor_value=0.0,
        segment="",
        unit="",
        source="",
        maximum=0.0,
        priority=0,
        contact_email="",
        budget=0.0,
        batch_size=0,
        status=StrictExportMetricStatus.REQUESTED,
    )


class StrictExportMetricRule(Protocol):
    """A rule a strict export metric must pass. Check returns its problems, or none."""

    def check(self, item: StrictExportMetric) -> list[str]: ...


@dataclass
class StrictExportMetricRequiredTitleRule:
    message: str

    def check(self, item: StrictExportMetric) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictExportMetricUnitLengthRule:
    max_length: int

    def check(self, item: StrictExportMetric) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictExportMetricSegmentLengthRule:
    max_length: int

    def check(self, item: StrictExportMetric) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictExportMetricValidator:
    """Runs every rule of a strict export metric."""

    rules: list[StrictExportMetricRule]

    def validate(self, item: StrictExportMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StrictExportMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictExportMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_export_metric_validator() -> StrictExportMetricValidator:
    return StrictExportMetricValidator(
        rules=[StrictExportMetricRequiredTitleRule(message="strict export metric needs this field"), StrictExportMetricUnitLengthRule(max_length=16), StrictExportMetricSegmentLengthRule(max_length=64)],
    )


class StrictExportMetricStore(Protocol):
    """Keeps strict export metrics by code."""

    def find(self, code: str) -> StrictExportMetric | None: ...

    def save(self, item: StrictExportMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictExportMetric]: ...


@dataclass
class MemoryStrictExportMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictExportMetric]
    order: list[str]

    def find(self, code: str) -> StrictExportMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictExportMetric) -> None:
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

    def list(self) -> list[StrictExportMetric]:
        out: list[StrictExportMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_export_metric_store() -> StrictExportMetricStore:
    return MemoryStrictExportMetricStore(items={}, order=[])


@dataclass
class CachedStrictExportMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictExportMetricStore
    entries: dict[str, StrictExportMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictExportMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictExportMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictExportMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictExportMetric]:
        return self.inner.list()


def new_cached_strict_export_metric_store(
    inner: MemoryStrictExportMetricStore,
    ttl: int,
    clock: Clock,
) -> StrictExportMetricStore:
    return CachedStrictExportMetricStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictExportMetricQuery:
    """Selects strict export metrics. Empty fields match all."""

    segment: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: StrictExportMetric) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictExportMetric]) -> list[StrictExportMetric]:
        matched: list[StrictExportMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_export_metrics(
    store: StrictExportMetricStore,
    query: StrictExportMetricQuery,
) -> list[StrictExportMetric]:
    return query.apply(store.list())


class StrictExportMetricAdjuster(Protocol):
    """One step of the strict export metric calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictExportMetric, value: float) -> float: ...


@dataclass
class TieredStrictExportMetricAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StrictExportMetric, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class StrictExportMetricFloorValueOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus floor value times {self.weight}"

    def adjust(self, item: StrictExportMetric, value: float) -> float:
        return value + item.floor_value * self.weight


@dataclass
class CapStrictExportMetricAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StrictExportMetric, value: float) -> float:
        return min(value, self.cap)


@dataclass
class SegmentStrictExportMetricAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: StrictExportMetric, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class StrictExportMetricEngine:
    """Runs the strict export metric steps in order and keeps a trace of each."""

    steps: list[StrictExportMetricAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: StrictExportMetric) -> float:
        current = item.net_load()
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

    def evaluate_all(self, items: list[StrictExportMetric]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_strict_export_metric_engine() -> StrictExportMetricEngine:
    return StrictExportMetricEngine(
        steps=[TieredStrictExportMetricAdjuster(bounds=[4240.0, 6323.0], rates=[1.06, 1.06]), StrictExportMetricFloorValueOffsetAdjuster(weight=0.9), CapStrictExportMetricAdjuster(cap=9054.0), SegmentStrictExportMetricAdjuster(factors={"west": 1.19, "online": 1.38, "retail": 1.17})],
        trace=[],
        floor=2.1,
        ceiling=81914.4,
    )


@dataclass
class StrictExportMetricService:
    """Moves strict export metrics through their life cycle and keeps a journal of what it did."""

    store: StrictExportMetricStore
    validator: StrictExportMetricValidator
    clock: Clock
    journal: list[str]
    engine: StrictExportMetricEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict export metric {code} not found")
        self.validator.require_valid(item)
        item.move_to(StrictExportMetricStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict export metric {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StrictExportMetricStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict export metric {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_strict_export_metric_service(store: StrictExportMetricStore, clock: Clock) -> StrictExportMetricService:
    return StrictExportMetricService(
        store=store,
        validator=default_strict_export_metric_validator(),
        clock=clock,
        journal=[],
        engine=default_strict_export_metric_engine(),
    )


def probe_strict_export_metric() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("strict-export-metric")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def strict_export_metric_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def strict_export_metric_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def normalize_strict_export_metric_code(code: str) -> str:
    """Puts a strict export metric code in its canonical SEM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SEM-"):
        return clean
    return f"SEM-{clean.replace(' ', '-')}"
