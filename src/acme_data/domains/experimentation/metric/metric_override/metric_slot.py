"""Metric slots: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class MetricSlotStatus(StrEnum):
    """Where a metric slot is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class MetricSlot:
    """The record of a metric slot and its current status."""

    code: str
    name: str
    column: str
    label: str
    grace_days: int
    tags: list[str]
    dataset_id: str
    attributes: dict[str, str]
    contact_email: str
    status: MetricSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MetricSlotStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: MetricSlotStatus) -> bool:
        match self.status:
            case MetricSlotStatus.CREATED:
                match next_:
                    case MetricSlotStatus.RETIRED:
                        return True
                return False
            case MetricSlotStatus.VALIDATED:
                return next_ == MetricSlotStatus.PUBLISHED
            case MetricSlotStatus.PUBLISHED:
                match next_:
                    case MetricSlotStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: MetricSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"metric slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.name}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return float(self.grace_days)

    def copy(self) -> MetricSlot:
        return MetricSlot(
            code=self.code,
            name=self.name,
            column=self.column,
            label=self.label,
            grace_days=self.grace_days,
            tags=self.tags,
            dataset_id=self.dataset_id,
            attributes=self.attributes,
            contact_email=self.contact_email,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_metric_slot(code: str, name: str) -> MetricSlot:
    """Starts a metric slot in status created."""
    return MetricSlot(
        code=code,
        name=name,
        column="",
        label="",
        grace_days=0,
        tags=[],
        dataset_id="",
        attributes={},
        contact_email="",
        status=MetricSlotStatus.CREATED,
    )


class MetricSlotRule(Protocol):
    """A rule a metric slot must pass. Check returns its problems, or none."""

    def check(self, item: MetricSlot) -> list[str]: ...


@dataclass
class MetricSlotColumnLengthRule:
    max_length: int

    def check(self, item: MetricSlot) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MetricSlotAllowedLabelRule:
    allowed: list[str]

    def check(self, item: MetricSlot) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is out of range"]
        return []


@dataclass
class MetricSlotNameLengthRule:
    max_length: int

    def check(self, item: MetricSlot) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MetricSlotValidator:
    """Runs every rule of a metric slot."""

    rules: list[MetricSlotRule]

    def validate(self, item: MetricSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: MetricSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MetricSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_metric_slot_validator() -> MetricSlotValidator:
    return MetricSlotValidator(
        rules=[MetricSlotColumnLengthRule(max_length=32), MetricSlotAllowedLabelRule(allowed=["adaptive", "primary"]), MetricSlotNameLengthRule(max_length=80)],
    )


class MetricSlotStore(Protocol):
    """Keeps metric slots by code."""

    def find(self, code: str) -> MetricSlot | None: ...

    def save(self, item: MetricSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MetricSlot]: ...


@dataclass
class MemoryMetricSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MetricSlot]
    order: list[str]

    def find(self, code: str) -> MetricSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MetricSlot) -> None:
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

    def list(self) -> list[MetricSlot]:
        out: list[MetricSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_metric_slot_store() -> MetricSlotStore:
    return MemoryMetricSlotStore(items={}, order=[])


@dataclass
class CachedMetricSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMetricSlotStore
    entries: dict[str, MetricSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MetricSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MetricSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MetricSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MetricSlot]:
        return self.inner.list()


def new_cached_metric_slot_store(inner: MemoryMetricSlotStore, ttl: int, clock: Clock) -> MetricSlotStore:
    return CachedMetricSlotStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MetricSlotQuery:
    """Selects metric slots. Empty fields match all."""

    name: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: MetricSlot) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MetricSlot]) -> list[MetricSlot]:
        matched: list[MetricSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_metric_slots(store: MetricSlotStore, query: MetricSlotQuery) -> list[MetricSlot]:
    return query.apply(store.list())


class MetricSlotAdjuster(Protocol):
    """One step of the metric slot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MetricSlot, value: float) -> float: ...


@dataclass
class CapMetricSlotAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: MetricSlot, value: float) -> float:
        return min(value, self.cap)


@dataclass
class NameMetricSlotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: MetricSlot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingMetricSlotAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: MetricSlot, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentMetricSlotAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: MetricSlot, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MetricSlotGraceDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus grace days times {self.weight}"

    def adjust(self, item: MetricSlot, value: float) -> float:
        return value + float(item.grace_days) * self.weight


@dataclass
class TieredMetricSlotAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: MetricSlot, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MetricSlotEngine:
    """Runs the metric slot steps in order and keeps a trace of each."""

    steps: list[MetricSlotAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: MetricSlot) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[MetricSlot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_metric_slot_engine() -> MetricSlotEngine:
    return MetricSlotEngine(
        steps=[CapMetricSlotAdjuster(cap=5773.0), NameMetricSlotAdjuster(factors={"retail": 1.29, "north": 1.26}), RoundingMetricSlotAdjuster(step=0.5), PercentMetricSlotAdjuster(percent=-4.9), MetricSlotGraceDaysOffsetAdjuster(weight=0.14), TieredMetricSlotAdjuster(bounds=[3588.0, 3696.0, 3922.0, 8544.0], rates=[1.08, 0.99, 0.91, 1.06])],
        trace=[],
        floor=4.6,
        ceiling=72053.6,
    )


@dataclass
class MetricSlotView:
    """How screens and exports show a metric slot."""

    code: str
    name: str
    column_text: str
    label: str
    grace_days: str
    dataset_id_text: str
    contact_email: str
    status_label: str


def to_metric_slot_view(item: MetricSlot) -> MetricSlotView:
    return MetricSlotView(
        code=item.code,
        name=item.name,
        column_text=item.column,
        label=truncate(item.label, 120),
        grace_days=str(item.grace_days),
        dataset_id_text=item.dataset_id,
        contact_email=item.contact_email,
        status_label=f"{item.status}".upper(),
    )


def to_metric_slot_views(items: list[MetricSlot]) -> list[MetricSlotView]:
    views: list[MetricSlotView] = []
    for item in items:
        views.append(to_metric_slot_view(item))
    return views


def sum_metric_slot_view(view: MetricSlotView) -> float:
    parsed_grace_days = int(view.grace_days)
    return float(parsed_grace_days)


@dataclass
class MetricSlotCoordinator:
    """Moves metric slots through their life cycle and keeps a journal of what it did."""

    store: MetricSlotStore
    validator: MetricSlotValidator
    clock: Clock
    journal: list[str]
    engine: MetricSlotEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"metric slot {code} not found")
        self.validator.require_valid(item)
        item.move_to(MetricSlotStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"metric slot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(MetricSlotStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"metric slot {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_metric_slot_coordinator(store: MetricSlotStore, clock: Clock) -> MetricSlotCoordinator:
    return MetricSlotCoordinator(
        store=store,
        validator=default_metric_slot_validator(),
        clock=clock,
        journal=[],
        engine=default_metric_slot_engine(),
    )


def metric_slot_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def probe_metric_slot() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("metric-slot")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
