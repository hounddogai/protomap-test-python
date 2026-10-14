"""Snapshot metrics: the record, its validation rules, stores, calculation, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.snapshot.snapshot_estimate.scheduled_snapshot_slot import (
    scheduled_snapshot_slot_weight,
)
from acme_data.domains.notebooks.snapshot.snapshot_estimate.strict_snapshot_estimate import StrictSnapshotEstimate
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SnapshotMetricStatus(StrEnum):
    """Where a snapshot metric is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class SnapshotMetric:
    """A snapshot metric. Its code is unique within a tenant."""

    code: str
    label: str
    title: str
    minimum: float
    timezone: str
    external_ref: str
    discount: float
    checksum: str
    status: SnapshotMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SnapshotMetricStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: SnapshotMetricStatus) -> bool:
        match self.status:
            case SnapshotMetricStatus.REQUESTED:
                match next_:
                    case SnapshotMetricStatus.GRANTED | SnapshotMetricStatus.EXPIRED:
                        return True
                return False
            case SnapshotMetricStatus.GRANTED:
                match next_:
                    case SnapshotMetricStatus.REVOKED | SnapshotMetricStatus.EXPIRED:
                        return True
                return False
            case SnapshotMetricStatus.REVOKED:
                return next_ == SnapshotMetricStatus.EXPIRED
        return False

    def move_to(self, next_: SnapshotMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"snapshot metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'snapshot metric'} {self.code}"

    def weighted_value(self) -> float:
        return round(self.minimum * self.discount, 2)

    def copy(self) -> SnapshotMetric:
        return SnapshotMetric(
            code=self.code,
            label=self.label,
            title=self.title,
            minimum=self.minimum,
            timezone=self.timezone,
            external_ref=self.external_ref,
            discount=self.discount,
            checksum=self.checksum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_snapshot_metric(code: str, label: str) -> SnapshotMetric:
    """Starts a snapshot metric in status requested."""
    return SnapshotMetric(
        code=code,
        label=label,
        title="",
        minimum=0.0,
        timezone="",
        external_ref="",
        discount=0.0,
        checksum="",
        status=SnapshotMetricStatus.REQUESTED,
    )


class SnapshotMetricRule(Protocol):
    """A rule a snapshot metric must pass. Check returns its problems, or none."""

    def check(self, item: SnapshotMetric) -> list[str]: ...


@dataclass
class SnapshotMetricRequiredTimezoneRule:
    message: str

    def check(self, item: SnapshotMetric) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class SnapshotMetricDiscountRangeRule:
    min: float
    max: float

    def check(self, item: SnapshotMetric) -> list[str]:
        value = item.discount
        if value < self.min or value > self.max:
            return [f"discount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SnapshotMetricAllowedChecksumRule:
    allowed: list[str]

    def check(self, item: SnapshotMetric) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.checksum) in self.allowed:
            return [f"checksum {item.checksum} is missing"]
        return []


@dataclass
class SnapshotMetricTimezoneLengthRule:
    max_length: int

    def check(self, item: SnapshotMetric) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SnapshotMetricCodeLengthRule:
    max_length: int

    def check(self, item: SnapshotMetric) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SnapshotMetricValidator:
    """Runs every rule of a snapshot metric."""

    rules: list[SnapshotMetricRule]

    def validate(self, item: SnapshotMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SnapshotMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SnapshotMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_snapshot_metric_validator() -> SnapshotMetricValidator:
    return SnapshotMetricValidator(
        rules=[SnapshotMetricRequiredTimezoneRule(message="snapshot metric needs this field"), SnapshotMetricDiscountRangeRule(min=1.0, max=1268.1), SnapshotMetricAllowedChecksumRule(allowed=["fallback", "strict", "lenient"]), SnapshotMetricTimezoneLengthRule(max_length=86400), SnapshotMetricCodeLengthRule(max_length=120)],
    )


class SnapshotMetricStore(Protocol):
    """Keeps snapshot metrics by code."""

    def find(self, code: str) -> SnapshotMetric | None: ...

    def save(self, item: SnapshotMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SnapshotMetric]: ...


@dataclass
class MemorySnapshotMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SnapshotMetric]
    order: list[str]

    def find(self, code: str) -> SnapshotMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SnapshotMetric) -> None:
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

    def list(self) -> list[SnapshotMetric]:
        out: list[SnapshotMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_snapshot_metric_store() -> SnapshotMetricStore:
    return MemorySnapshotMetricStore(items={}, order=[])


@dataclass
class CachedSnapshotMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySnapshotMetricStore
    entries: dict[str, SnapshotMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SnapshotMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SnapshotMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SnapshotMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SnapshotMetric]:
        return self.inner.list()


def new_cached_snapshot_metric_store(
    inner: MemorySnapshotMetricStore,
    ttl: int,
    clock: Clock,
) -> SnapshotMetricStore:
    return CachedSnapshotMetricStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class SnapshotMetricQuery:
    """Selects snapshot metrics. Empty fields match all."""

    label: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: SnapshotMetric) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SnapshotMetric]) -> list[SnapshotMetric]:
        matched: list[SnapshotMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_snapshot_metrics(store: SnapshotMetricStore, query: SnapshotMetricQuery) -> list[SnapshotMetric]:
    return query.apply(store.list())


class SnapshotMetricModifier(Protocol):
    """One step of the snapshot metric calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SnapshotMetric, value: float) -> float: ...


@dataclass
class CapSnapshotMetricAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SnapshotMetric, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedSnapshotMetricAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SnapshotMetric, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredSnapshotMetricAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SnapshotMetric, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class SnapshotMetricDiscountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus discount times {self.weight}"

    def adjust(self, item: SnapshotMetric, value: float) -> float:
        return value + item.discount * self.weight


@dataclass
class LabelSnapshotMetricAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: SnapshotMetric, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class SnapshotMetricEngine:
    """Runs the snapshot metric steps in order and keeps a trace of each."""

    steps: list[SnapshotMetricModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: SnapshotMetric) -> float:
        current = item.weighted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SnapshotMetric]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_snapshot_metric_engine(flags: Registry) -> SnapshotMetricEngine:
    return SnapshotMetricEngine(
        steps=[CapSnapshotMetricAdjuster(cap=47074.0), FlaggedSnapshotMetricAdjuster(flags=flags, flag="snapshot-metric-capped", percent=-8.8), TieredSnapshotMetricAdjuster(bounds=[2573.0, 4144.0, 9537.0], rates=[1.02, 1.13, 1.2]), SnapshotMetricDiscountOffsetAdjuster(weight=1.62), LabelSnapshotMetricAdjuster(factors={"retail": 1.24, "south": 0.74, "east": 0.71})],
        trace=[],
        floor=2.1,
        ceiling=91794.0,
    )


@dataclass
class SnapshotMetricReport:
    """Totals of snapshot metrics by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_snapshot_metric_report(title: str, items: list[SnapshotMetric], clock: Clock) -> SnapshotMetricReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_value()
        counts[key] = counts.get(key, 0) + 1
    return SnapshotMetricReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class SnapshotMetricCoordinator:
    """Moves snapshot metrics through their life cycle and keeps a journal of what it did."""

    store: SnapshotMetricStore
    validator: SnapshotMetricValidator
    clock: Clock
    journal: list[str]
    engine: SnapshotMetricEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"snapshot metric {code} not found")
        self.validator.require_valid(item)
        item.move_to(SnapshotMetricStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"snapshot metric {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SnapshotMetricStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"snapshot metric {code} not found")
        result = self.engine.price(item)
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


def new_snapshot_metric_coordinator(
    store: SnapshotMetricStore,
    clock: Clock,
    flags: Registry,
) -> SnapshotMetricCoordinator:
    return SnapshotMetricCoordinator(
        store=store,
        validator=default_snapshot_metric_validator(),
        clock=clock,
        journal=[],
        engine=default_snapshot_metric_engine(flags),
    )


def classify_snapshot_metric(score: float) -> str:
    """Names the band a snapshot metric score falls in."""
    if score < 36.8:
        return "medium"
    if score < 59.2:
        return "critical"
    return "ok"


def snapshot_metric_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def snapshot_metric_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.96
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_strict_snapshot_estimates_for_metric(items: list[StrictSnapshotEstimate]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_volume()
    return totals


def derive_snapshot_metrics_from_estimate(items: list[StrictSnapshotEstimate]) -> list[SnapshotMetric]:
    out: list[SnapshotMetric] = []
    for item in items:
        derived = new_snapshot_metric(item.code + "-plan", item.label())
        out.append(derived)
    return out


def apply_snapshot_metric(item: SnapshotMetric) -> float:
    return scheduled_snapshot_slot_weight(1, True)
