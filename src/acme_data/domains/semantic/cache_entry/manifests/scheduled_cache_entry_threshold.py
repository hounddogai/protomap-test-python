"""Scheduled cache entry thresholds: the record, its validation rules, stores, calculation, views, reports, workflow,
and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ScheduledCacheEntryThresholdStatus(StrEnum):
    """Where a scheduled cache entry threshold is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ScheduledCacheEntryThreshold:
    """The record of a scheduled cache entry threshold and its current status."""

    code: str
    label: str
    segment: str
    grace_days: int
    phone: str
    status: ScheduledCacheEntryThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledCacheEntryThresholdStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ScheduledCacheEntryThresholdStatus) -> bool:
        match self.status:
            case ScheduledCacheEntryThresholdStatus.DRAFT:
                return next_ == ScheduledCacheEntryThresholdStatus.ACTIVE
            case ScheduledCacheEntryThresholdStatus.PENDING:
                match next_:
                    case ScheduledCacheEntryThresholdStatus.SUSPENDED | ScheduledCacheEntryThresholdStatus.CLOSED:
                        return True
                return False
            case ScheduledCacheEntryThresholdStatus.ACTIVE:
                return next_ == ScheduledCacheEntryThresholdStatus.SUSPENDED
            case ScheduledCacheEntryThresholdStatus.SUSPENDED:
                return next_ == ScheduledCacheEntryThresholdStatus.CLOSED
        return False

    def move_to(self, next_: ScheduledCacheEntryThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled cache entry threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def measured_value(self) -> float:
        return float(self.grace_days)

    def copy(self) -> ScheduledCacheEntryThreshold:
        return ScheduledCacheEntryThreshold(
            code=self.code,
            label=self.label,
            segment=self.segment,
            grace_days=self.grace_days,
            phone=self.phone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_scheduled_cache_entry_threshold(code: str, label: str) -> ScheduledCacheEntryThreshold:
    """Starts a scheduled cache entry threshold in status draft."""
    return ScheduledCacheEntryThreshold(
        code=code,
        label=label,
        segment="",
        grace_days=0,
        phone="",
        status=ScheduledCacheEntryThresholdStatus.DRAFT,
    )


class ScheduledCacheEntryThresholdRule(Protocol):
    """A rule a scheduled cache entry threshold must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledCacheEntryThreshold) -> list[str]: ...


@dataclass
class ScheduledCacheEntryThresholdAllowedLabelRule:
    allowed: list[str]

    def check(self, item: ScheduledCacheEntryThreshold) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is missing"]
        return []


@dataclass
class ScheduledCacheEntryThresholdCodeLengthRule:
    max_length: int

    def check(self, item: ScheduledCacheEntryThreshold) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledCacheEntryThresholdRequiredLabelRule:
    message: str

    def check(self, item: ScheduledCacheEntryThreshold) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledCacheEntryThresholdGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledCacheEntryThreshold) -> list[str]:
        value = item.grace_days
        if value < self.min or value > self.max:
            return [f"grace days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduledCacheEntryThresholdSegmentLengthRule:
    max_length: int

    def check(self, item: ScheduledCacheEntryThreshold) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledCacheEntryThresholdValidator:
    """Runs every rule of a scheduled cache entry threshold."""

    rules: list[ScheduledCacheEntryThresholdRule]

    def validate(self, item: ScheduledCacheEntryThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledCacheEntryThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledCacheEntryThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_cache_entry_threshold_validator() -> ScheduledCacheEntryThresholdValidator:
    return ScheduledCacheEntryThresholdValidator(
        rules=[ScheduledCacheEntryThresholdAllowedLabelRule(allowed=["lenient", "manual", "pending"]), ScheduledCacheEntryThresholdCodeLengthRule(max_length=64), ScheduledCacheEntryThresholdRequiredLabelRule(message="scheduled cache entry threshold needs a value"), ScheduledCacheEntryThresholdGraceDaysRangeRule(min=255, max=1000), ScheduledCacheEntryThresholdSegmentLengthRule(max_length=64)],
    )


class ScheduledCacheEntryThresholdStore(Protocol):
    """Keeps scheduled cache entry thresholds by code."""

    def find(self, code: str) -> ScheduledCacheEntryThreshold | None: ...

    def save(self, item: ScheduledCacheEntryThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledCacheEntryThreshold]: ...


@dataclass
class MemoryScheduledCacheEntryThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledCacheEntryThreshold]
    order: list[str]

    def find(self, code: str) -> ScheduledCacheEntryThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledCacheEntryThreshold) -> None:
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

    def list(self) -> list[ScheduledCacheEntryThreshold]:
        out: list[ScheduledCacheEntryThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_cache_entry_threshold_store() -> ScheduledCacheEntryThresholdStore:
    return MemoryScheduledCacheEntryThresholdStore(items={}, order=[])


@dataclass
class CachedScheduledCacheEntryThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledCacheEntryThresholdStore
    entries: dict[str, ScheduledCacheEntryThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledCacheEntryThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledCacheEntryThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledCacheEntryThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledCacheEntryThreshold]:
        return self.inner.list()


def new_cached_scheduled_cache_entry_threshold_store(
    inner: MemoryScheduledCacheEntryThresholdStore,
    ttl: int,
    clock: Clock,
) -> ScheduledCacheEntryThresholdStore:
    return CachedScheduledCacheEntryThresholdStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledCacheEntryThresholdQuery:
    """Selects scheduled cache entry thresholds. Empty fields match all."""

    segment: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledCacheEntryThreshold) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledCacheEntryThreshold]) -> list[ScheduledCacheEntryThreshold]:
        matched: list[ScheduledCacheEntryThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_cache_entry_thresholds(
    store: ScheduledCacheEntryThresholdStore,
    query: ScheduledCacheEntryThresholdQuery,
) -> list[ScheduledCacheEntryThreshold]:
    return query.apply(store.list())


class ScheduledCacheEntryThresholdFactor(Protocol):
    """One step of the scheduled cache entry threshold calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledCacheEntryThreshold, value: float) -> float: ...


@dataclass
class MinimumScheduledCacheEntryThresholdAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduledCacheEntryThreshold, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentScheduledCacheEntryThresholdAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ScheduledCacheEntryThreshold, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredScheduledCacheEntryThresholdAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ScheduledCacheEntryThreshold, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ScheduledCacheEntryThresholdGraceDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus grace days times {self.weight}"

    def adjust(self, item: ScheduledCacheEntryThreshold, value: float) -> float:
        return value + float(item.grace_days) * self.weight


@dataclass
class RoundingScheduledCacheEntryThresholdAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduledCacheEntryThreshold, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ScheduledCacheEntryThresholdEngine:
    """Runs the scheduled cache entry threshold steps in order and keeps a trace of each."""

    steps: list[ScheduledCacheEntryThresholdFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ScheduledCacheEntryThreshold) -> float:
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

    def evaluate_all(self, items: list[ScheduledCacheEntryThreshold]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_scheduled_cache_entry_threshold_engine() -> ScheduledCacheEntryThresholdEngine:
    return ScheduledCacheEntryThresholdEngine(
        steps=[MinimumScheduledCacheEntryThresholdAdjuster(minimum=28.1), PercentScheduledCacheEntryThresholdAdjuster(percent=-21.9), TieredScheduledCacheEntryThresholdAdjuster(bounds=[472.0, 1318.0, 4855.0, 8022.0], rates=[0.91, 0.94, 0.89, 0.88]), ScheduledCacheEntryThresholdGraceDaysOffsetAdjuster(weight=1.35), RoundingScheduledCacheEntryThresholdAdjuster(step=5.0)],
        trace=[],
        floor=4.3,
        ceiling=9391.0,
    )


@dataclass
class ScheduledCacheEntryThresholdView:
    """How screens and exports show a scheduled cache entry threshold."""

    code: str
    label_text: str
    segment_text: str
    grace_days: str
    phone: str
    status_label: str


def to_scheduled_cache_entry_threshold_view(item: ScheduledCacheEntryThreshold) -> ScheduledCacheEntryThresholdView:
    return ScheduledCacheEntryThresholdView(
        code=item.code,
        label_text=item.label,
        segment_text=item.segment,
        grace_days=str(item.grace_days),
        phone=item.phone,
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_cache_entry_threshold_views(
    items: list[ScheduledCacheEntryThreshold],
) -> list[ScheduledCacheEntryThresholdView]:
    views: list[ScheduledCacheEntryThresholdView] = []
    for item in items:
        views.append(to_scheduled_cache_entry_threshold_view(item))
    return views


def sum_scheduled_cache_entry_threshold_view(view: ScheduledCacheEntryThresholdView) -> float:
    parsed_grace_days = int(view.grace_days)
    return float(parsed_grace_days)


@dataclass
class ScheduledCacheEntryThresholdReport:
    """Totals of scheduled cache entry thresholds by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_scheduled_cache_entry_threshold_report(
    title: str,
    items: list[ScheduledCacheEntryThreshold],
    clock: Clock,
) -> ScheduledCacheEntryThresholdReport:
    groups: dict[str, list[ScheduledCacheEntryThreshold]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ScheduledCacheEntryThreshold] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return ScheduledCacheEntryThresholdReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ScheduledCacheEntryThresholdDesk:
    """Moves scheduled cache entry thresholds through their life cycle and keeps a journal of what it did."""

    store: ScheduledCacheEntryThresholdStore
    validator: ScheduledCacheEntryThresholdValidator
    clock: Clock
    journal: list[str]
    engine: ScheduledCacheEntryThresholdEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled cache entry threshold {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledCacheEntryThresholdStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled cache entry threshold {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledCacheEntryThresholdStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled cache entry threshold {code} not found")
        result = self.engine.evaluate(item)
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


def new_scheduled_cache_entry_threshold_desk(
    store: ScheduledCacheEntryThresholdStore,
    clock: Clock,
) -> ScheduledCacheEntryThresholdDesk:
    return ScheduledCacheEntryThresholdDesk(
        store=store,
        validator=default_scheduled_cache_entry_threshold_validator(),
        clock=clock,
        journal=[],
        engine=default_scheduled_cache_entry_threshold_engine(),
    )


def scheduled_cache_entry_threshold_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.08
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def scheduled_cache_entry_threshold_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400
