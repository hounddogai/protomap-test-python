"""Storage tier segments: the record, its validation rules, stores, calculation, views, reports, workflow, policies,
and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.query_cost.targets.query_cost_adjustment import query_cost_adjustment_weight
from acme_data.domains.costops.query_cost.targets.query_cost_target import QueryCostTarget
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class StorageTierSegmentStatus(StrEnum):
    """Where a storage tier segment is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class StorageTierSegment:
    """The record of a storage tier segment and its current status."""

    code: str
    name: str
    external_ref: str
    active: bool
    sample_rate: float
    attempts: int
    unit: str
    status: StorageTierSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StorageTierSegmentStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: StorageTierSegmentStatus) -> bool:
        match self.status:
            case StorageTierSegmentStatus.NEW:
                match next_:
                    case StorageTierSegmentStatus.QUEUED | StorageTierSegmentStatus.FAILED:
                        return True
                return False
            case StorageTierSegmentStatus.QUEUED:
                return next_ == StorageTierSegmentStatus.RUNNING or next_ == StorageTierSegmentStatus.FAILED
            case StorageTierSegmentStatus.RUNNING:
                match next_:
                    case StorageTierSegmentStatus.DONE | StorageTierSegmentStatus.FAILED:
                        return True
                return False
            case StorageTierSegmentStatus.DONE:
                return next_ == StorageTierSegmentStatus.FAILED
        return False

    def move_to(self, next_: StorageTierSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"storage tier segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'storage tier segment'} {self.code}"

    def adjusted_exposure(self) -> float:
        return round(self.sample_rate * float(self.attempts), 2)

    def copy(self) -> StorageTierSegment:
        return StorageTierSegment(
            code=self.code,
            name=self.name,
            external_ref=self.external_ref,
            active=self.active,
            sample_rate=self.sample_rate,
            attempts=self.attempts,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_storage_tier_segment(code: str, name: str) -> StorageTierSegment:
    """Starts a storage tier segment in status new."""
    return StorageTierSegment(
        code=code,
        name=name,
        external_ref="",
        active=False,
        sample_rate=0.0,
        attempts=0,
        unit="",
        status=StorageTierSegmentStatus.NEW,
    )


class StorageTierSegmentRule(Protocol):
    """A rule a storage tier segment must pass. Check returns its problems, or none."""

    def check(self, item: StorageTierSegment) -> list[str]: ...


@dataclass
class StorageTierSegmentSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: StorageTierSegment) -> list[str]:
        value = item.sample_rate
        if value < self.min or value > self.max:
            return [f"sample rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StorageTierSegmentRequiredUnitRule:
    message: str

    def check(self, item: StorageTierSegment) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class StorageTierSegmentRequiredCodeRule:
    message: str

    def check(self, item: StorageTierSegment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class StorageTierSegmentUnitLengthRule:
    max_length: int

    def check(self, item: StorageTierSegment) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StorageTierSegmentValidator:
    """Runs every rule of a storage tier segment."""

    rules: list[StorageTierSegmentRule]

    def validate(self, item: StorageTierSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StorageTierSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StorageTierSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_storage_tier_segment_validator() -> StorageTierSegmentValidator:
    return StorageTierSegmentValidator(
        rules=[StorageTierSegmentSampleRateRangeRule(min=0.6, max=3624.2), StorageTierSegmentRequiredUnitRule(message="storage tier segment needs this field"), StorageTierSegmentRequiredCodeRule(message="storage tier segment needs a value"), StorageTierSegmentUnitLengthRule(max_length=16)],
    )


class StorageTierSegmentStore(Protocol):
    """Keeps storage tier segments by code."""

    def find(self, code: str) -> StorageTierSegment | None: ...

    def save(self, item: StorageTierSegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StorageTierSegment]: ...


@dataclass
class MemoryStorageTierSegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StorageTierSegment]
    order: list[str]

    def find(self, code: str) -> StorageTierSegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StorageTierSegment) -> None:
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

    def list(self) -> list[StorageTierSegment]:
        out: list[StorageTierSegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_storage_tier_segment_store() -> StorageTierSegmentStore:
    return MemoryStorageTierSegmentStore(items={}, order=[])


@dataclass
class CachedStorageTierSegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStorageTierSegmentStore
    entries: dict[str, StorageTierSegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StorageTierSegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StorageTierSegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StorageTierSegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StorageTierSegment]:
        return self.inner.list()


def new_cached_storage_tier_segment_store(
    inner: MemoryStorageTierSegmentStore,
    ttl: int,
    clock: Clock,
) -> StorageTierSegmentStore:
    return CachedStorageTierSegmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StorageTierSegmentQuery:
    """Selects storage tier segments. Empty fields match all."""

    unit: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: StorageTierSegment) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StorageTierSegment]) -> list[StorageTierSegment]:
        matched: list[StorageTierSegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_storage_tier_segments(
    store: StorageTierSegmentStore,
    query: StorageTierSegmentQuery,
) -> list[StorageTierSegment]:
    return query.apply(store.list())


class StorageTierSegmentAdjuster(Protocol):
    """One step of the storage tier segment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StorageTierSegment, value: float) -> float: ...


@dataclass
class StorageTierSegmentAttemptsOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus attempts times {self.weight}"

    def adjust(self, item: StorageTierSegment, value: float) -> float:
        return value + float(item.attempts) * self.weight


@dataclass
class RoundingStorageTierSegmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StorageTierSegment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapStorageTierSegmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StorageTierSegment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumStorageTierSegmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StorageTierSegment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class UnitStorageTierSegmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: StorageTierSegment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class StorageTierSegmentEngine:
    """Runs the storage tier segment steps in order and keeps a trace of each."""

    steps: list[StorageTierSegmentAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: StorageTierSegment) -> float:
        current = item.adjusted_exposure()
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

    def evaluate_all(self, items: list[StorageTierSegment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_storage_tier_segment_engine() -> StorageTierSegmentEngine:
    return StorageTierSegmentEngine(
        steps=[StorageTierSegmentAttemptsOffsetAdjuster(weight=0.37), RoundingStorageTierSegmentAdjuster(step=5.0), CapStorageTierSegmentAdjuster(cap=7269.0), MinimumStorageTierSegmentAdjuster(minimum=25.8), UnitStorageTierSegmentAdjuster(factors={"west": 0.94})],
        trace=[],
        floor=4.5,
        ceiling=13593.7,
    )


@dataclass
class StorageTierSegmentView:
    """How screens and exports show a storage tier segment."""

    code: str
    name_text: str
    external_ref: str
    active_text: str
    sample_rate_text: str
    attempts: str
    unit: str
    status_label: str


def to_storage_tier_segment_view(item: StorageTierSegment) -> StorageTierSegmentView:
    return StorageTierSegmentView(
        code=item.code,
        name_text=item.name,
        external_ref=item.external_ref,
        active_text=f"{item.active}",
        sample_rate_text=format(item.sample_rate, ".2f"),
        attempts=str(item.attempts),
        unit=item.unit,
        status_label=f"{item.status}".upper(),
    )


def to_storage_tier_segment_views(items: list[StorageTierSegment]) -> list[StorageTierSegmentView]:
    views: list[StorageTierSegmentView] = []
    for item in items:
        views.append(to_storage_tier_segment_view(item))
    return views


def sum_storage_tier_segment_view(view: StorageTierSegmentView) -> float:
    parsed_sample_rate = float(view.sample_rate_text)
    parsed_attempts = int(view.attempts)
    return parsed_sample_rate + float(parsed_attempts)


@dataclass
class StorageTierSegmentReport:
    """Totals of storage tier segments by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_storage_tier_segment_report(
    title: str,
    items: list[StorageTierSegment],
    clock: Clock,
) -> StorageTierSegmentReport:
    groups: dict[str, list[StorageTierSegment]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[StorageTierSegment] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_exposure()), 2)
        counts[key] = len(members)
    return StorageTierSegmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class StorageTierSegmentDesk:
    """Moves storage tier segments through their life cycle and keeps a journal of what it did."""

    store: StorageTierSegmentStore
    validator: StorageTierSegmentValidator
    clock: Clock
    journal: list[str]
    engine: StorageTierSegmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"storage tier segment {code} not found")
        self.validator.require_valid(item)
        item.move_to(StorageTierSegmentStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"storage tier segment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StorageTierSegmentStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"storage tier segment {code} not found")
        result = self.engine.compute(item)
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


def new_storage_tier_segment_desk(store: StorageTierSegmentStore, clock: Clock) -> StorageTierSegmentDesk:
    return StorageTierSegmentDesk(
        store=store,
        validator=default_storage_tier_segment_validator(),
        clock=clock,
        journal=[],
        engine=default_storage_tier_segment_engine(),
    )


def merge_storage_tier_segment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def storage_tier_segment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.99
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_query_cost_targets_for_segment(items: list[QueryCostTarget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_storage_tier_segments_from_target(items: list[QueryCostTarget]) -> list[StorageTierSegment]:
    out: list[StorageTierSegment] = []
    for item in items:
        derived = new_storage_tier_segment(item.code + "-plan", item.label())
        out.append(derived)
    return out


def estimate_storage_tier_segment(item: StorageTierSegment) -> float:
    return query_cost_adjustment_weight(1, True)
