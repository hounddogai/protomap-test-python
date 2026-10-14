"""Mapping metrics: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class MappingMetricStatus(StrEnum):
    """Where a mapping metric is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class MappingMetric:
    """The record of a mapping metric and its current status."""

    code: str
    label: str
    freshness_hours: int
    category: str
    quantity: int
    row_count: int
    pinned: bool
    reviewer: str
    country: str
    status: MappingMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MappingMetricStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: MappingMetricStatus) -> bool:
        match self.status:
            case MappingMetricStatus.IDLE:
                match next_:
                    case MappingMetricStatus.READY:
                        return True
                return False
            case MappingMetricStatus.WARMING:
                match next_:
                    case MappingMetricStatus.READY | MappingMetricStatus.STOPPED:
                        return True
                return False
            case MappingMetricStatus.READY:
                return next_ == MappingMetricStatus.STOPPED
            case MappingMetricStatus.DRAINING:
                return next_ == MappingMetricStatus.STOPPED
        return False

    def move_to(self, next_: MappingMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"mapping metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def adjusted_volume(self) -> float:
        return round(float(self.freshness_hours) + float(self.row_count), 2)

    def copy(self) -> MappingMetric:
        return MappingMetric(
            code=self.code,
            label=self.label,
            freshness_hours=self.freshness_hours,
            category=self.category,
            quantity=self.quantity,
            row_count=self.row_count,
            pinned=self.pinned,
            reviewer=self.reviewer,
            country=self.country,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_mapping_metric(code: str, label: str) -> MappingMetric:
    """Starts a mapping metric in status idle."""
    return MappingMetric(
        code=code,
        label=label,
        freshness_hours=0,
        category="",
        quantity=0,
        row_count=0,
        pinned=False,
        reviewer="",
        country="",
        status=MappingMetricStatus.IDLE,
    )


class MappingMetricRule(Protocol):
    """A rule a mapping metric must pass. Check returns its problems, or none."""

    def check(self, item: MappingMetric) -> list[str]: ...


@dataclass
class MappingMetricCodePrefixRule:
    prefix: str

    def check(self, item: MappingMetric) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class MappingMetricCodeLengthRule:
    max_length: int

    def check(self, item: MappingMetric) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MappingMetricAllowedCodeRule:
    allowed: list[str]

    def check(self, item: MappingMetric) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is below minimum"]
        return []


@dataclass
class MappingMetricPinnedGuardRule:
    limit: int

    def check(self, item: MappingMetric) -> list[str]:
        if item.pinned and item.freshness_hours > self.limit:
            return [f"freshness hours {item.freshness_hours} exceeds {self.limit} while pinned"]
        return []


@dataclass
class MappingMetricRequiredCodeRule:
    message: str

    def check(self, item: MappingMetric) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class MappingMetricRequiredLabelRule:
    message: str

    def check(self, item: MappingMetric) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class MappingMetricValidator:
    """Runs every rule of a mapping metric."""

    rules: list[MappingMetricRule]

    def validate(self, item: MappingMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: MappingMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MappingMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_mapping_metric_validator() -> MappingMetricValidator:
    return MappingMetricValidator(
        rules=[MappingMetricCodePrefixRule(prefix="ACM"), MappingMetricCodeLengthRule(max_length=3600), MappingMetricAllowedCodeRule(allowed=[]), MappingMetricPinnedGuardRule(limit=32), MappingMetricRequiredCodeRule(message="mapping metric needs this field"), MappingMetricRequiredLabelRule(message="mapping metric needs a value")],
    )


class MappingMetricStore(Protocol):
    """Keeps mapping metrics by code."""

    def find(self, code: str) -> MappingMetric | None: ...

    def save(self, item: MappingMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MappingMetric]: ...


@dataclass
class MemoryMappingMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MappingMetric]
    order: list[str]

    def find(self, code: str) -> MappingMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MappingMetric) -> None:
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

    def list(self) -> list[MappingMetric]:
        out: list[MappingMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_mapping_metric_store() -> MappingMetricStore:
    return MemoryMappingMetricStore(items={}, order=[])


@dataclass
class CachedMappingMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMappingMetricStore
    entries: dict[str, MappingMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MappingMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MappingMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MappingMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MappingMetric]:
        return self.inner.list()


def new_cached_mapping_metric_store(inner: MemoryMappingMetricStore, ttl: int, clock: Clock) -> MappingMetricStore:
    return CachedMappingMetricStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MappingMetricQuery:
    """Selects mapping metrics. Empty fields match all."""

    category: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: MappingMetric) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MappingMetric]) -> list[MappingMetric]:
        matched: list[MappingMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_mapping_metrics(store: MappingMetricStore, query: MappingMetricQuery) -> list[MappingMetric]:
    return query.apply(store.list())


class MappingMetricAdjuster(Protocol):
    """One step of the mapping metric calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MappingMetric, value: float) -> float: ...


@dataclass
class RoundingMappingMetricAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: MappingMetric, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapMappingMetricAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: MappingMetric, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MappingMetricQuantityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus quantity times {self.weight}"

    def adjust(self, item: MappingMetric, value: float) -> float:
        return value + float(item.quantity) * self.weight


@dataclass
class FlaggedMappingMetricAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: MappingMetric, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredMappingMetricAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: MappingMetric, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MappingMetricEngine:
    """Runs the mapping metric steps in order and keeps a trace of each."""

    steps: list[MappingMetricAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: MappingMetric) -> float:
        current = item.adjusted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[MappingMetric]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_mapping_metric_engine(flags: Registry) -> MappingMetricEngine:
    return MappingMetricEngine(
        steps=[RoundingMappingMetricAdjuster(step=0.25), CapMappingMetricAdjuster(cap=17638.0), MappingMetricQuantityOffsetAdjuster(weight=1.86), FlaggedMappingMetricAdjuster(flags=flags, flag="mapping-metric-batched", percent=2.9), TieredMappingMetricAdjuster(bounds=[122.0, 5839.0], rates=[0.85, 1.01])],
        trace=[],
        floor=3.7,
        ceiling=81943.6,
    )


@dataclass
class MappingMetricCoordinator:
    """Moves mapping metrics through their life cycle and keeps a journal of what it did."""

    store: MappingMetricStore
    validator: MappingMetricValidator
    clock: Clock
    journal: list[str]
    engine: MappingMetricEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"mapping metric {code} not found")
        self.validator.require_valid(item)
        item.move_to(MappingMetricStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"mapping metric {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(MappingMetricStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"mapping metric {code} not found")
        result = self.engine.run(item)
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


def new_mapping_metric_coordinator(
    store: MappingMetricStore,
    clock: Clock,
    flags: Registry,
) -> MappingMetricCoordinator:
    return MappingMetricCoordinator(
        store=store,
        validator=default_mapping_metric_validator(),
        clock=clock,
        journal=[],
        engine=default_mapping_metric_engine(flags),
    )


def mapping_metric_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def mapping_metric_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def probe_mapping_metric() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("mapping-metric")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def mapping_metric_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.83
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
