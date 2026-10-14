"""Primary export allocations: the record, its validation rules, stores, calculation, views, reports, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.schedule.reservation.adaptive_schedule_manifest import (
    adaptive_schedule_manifest_weight,
)
from acme_data.domains.notebooks.schedule.reservation.legacy_schedule_batch import LegacyScheduleBatch
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PrimaryExportAllocationStatus(StrEnum):
    """Where a primary export allocation is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class PrimaryExportAllocation:
    """A primary export allocation as the export team keeps it."""

    code: str
    label: str
    contact_email: str
    attributes: dict[str, str]
    unit: str
    channel: str
    region: str
    grace_days: int
    status: PrimaryExportAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryExportAllocationStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: PrimaryExportAllocationStatus) -> bool:
        match self.status:
            case PrimaryExportAllocationStatus.PLANNED:
                return next_ == PrimaryExportAllocationStatus.SCHEDULED or next_ == PrimaryExportAllocationStatus.COMPLETED
            case PrimaryExportAllocationStatus.SCHEDULED:
                match next_:
                    case PrimaryExportAllocationStatus.COMPLETED | PrimaryExportAllocationStatus.CANCELLED:
                        return True
                return False
            case PrimaryExportAllocationStatus.IN_PROGRESS:
                match next_:
                    case PrimaryExportAllocationStatus.COMPLETED | PrimaryExportAllocationStatus.CANCELLED:
                        return True
                return False
            case PrimaryExportAllocationStatus.COMPLETED:
                match next_:
                    case PrimaryExportAllocationStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryExportAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary export allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return float(self.grace_days)

    def copy(self) -> PrimaryExportAllocation:
        return PrimaryExportAllocation(
            code=self.code,
            label=self.label,
            contact_email=self.contact_email,
            attributes=self.attributes,
            unit=self.unit,
            channel=self.channel,
            region=self.region,
            grace_days=self.grace_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_primary_export_allocation(code: str, label: str) -> PrimaryExportAllocation:
    """Starts a primary export allocation in status planned."""
    return PrimaryExportAllocation(
        code=code,
        label=label,
        contact_email="",
        attributes={},
        unit="",
        channel="",
        region="",
        grace_days=0,
        status=PrimaryExportAllocationStatus.PLANNED,
    )


class PrimaryExportAllocationRule(Protocol):
    """A rule a primary export allocation must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryExportAllocation) -> list[str]: ...


@dataclass
class PrimaryExportAllocationGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryExportAllocation) -> list[str]:
        value = item.grace_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"grace days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"grace days {value} is above {self.max}")
        return problems


@dataclass
class PrimaryExportAllocationCodeLengthRule:
    max_length: int

    def check(self, item: PrimaryExportAllocation) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryExportAllocationAllowedLabelRule:
    allowed: list[str]

    def check(self, item: PrimaryExportAllocation) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is expired"]
        return []


@dataclass
class PrimaryExportAllocationLabelLengthRule:
    max_length: int

    def check(self, item: PrimaryExportAllocation) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryExportAllocationValidator:
    """Runs every rule of a primary export allocation."""

    rules: list[PrimaryExportAllocationRule]

    def validate(self, item: PrimaryExportAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimaryExportAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryExportAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_export_allocation_validator() -> PrimaryExportAllocationValidator:
    return PrimaryExportAllocationValidator(
        rules=[PrimaryExportAllocationGraceDaysRangeRule(min=16, max=3600), PrimaryExportAllocationCodeLengthRule(max_length=1000), PrimaryExportAllocationAllowedLabelRule(allowed=["capped", "scheduled"]), PrimaryExportAllocationLabelLengthRule(max_length=86400)],
    )


class PrimaryExportAllocationStore(Protocol):
    """Keeps primary export allocations by code."""

    def find(self, code: str) -> PrimaryExportAllocation | None: ...

    def save(self, item: PrimaryExportAllocation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryExportAllocation]: ...


@dataclass
class MemoryPrimaryExportAllocationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryExportAllocation]
    order: list[str]

    def find(self, code: str) -> PrimaryExportAllocation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryExportAllocation) -> None:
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

    def list(self) -> list[PrimaryExportAllocation]:
        out: list[PrimaryExportAllocation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_export_allocation_store() -> PrimaryExportAllocationStore:
    return MemoryPrimaryExportAllocationStore(items={}, order=[])


@dataclass
class CachedPrimaryExportAllocationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryExportAllocationStore
    entries: dict[str, PrimaryExportAllocation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryExportAllocation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryExportAllocation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryExportAllocation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryExportAllocation]:
        return self.inner.list()


def new_cached_primary_export_allocation_store(
    inner: MemoryPrimaryExportAllocationStore,
    ttl: int,
    clock: Clock,
) -> PrimaryExportAllocationStore:
    return CachedPrimaryExportAllocationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryExportAllocationQuery:
    """Selects primary export allocations. Empty fields match all."""

    unit: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryExportAllocation) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryExportAllocation]) -> list[PrimaryExportAllocation]:
        matched: list[PrimaryExportAllocation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_export_allocations(
    store: PrimaryExportAllocationStore,
    query: PrimaryExportAllocationQuery,
) -> list[PrimaryExportAllocation]:
    return query.apply(store.list())


class PrimaryExportAllocationModifier(Protocol):
    """One step of the primary export allocation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryExportAllocation, value: float) -> float: ...


@dataclass
class MinimumPrimaryExportAllocationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PrimaryExportAllocation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapPrimaryExportAllocationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PrimaryExportAllocation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PrimaryExportAllocationGraceDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus grace days times {self.weight}"

    def adjust(self, item: PrimaryExportAllocation, value: float) -> float:
        return value + float(item.grace_days) * self.weight


@dataclass
class RoundingPrimaryExportAllocationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PrimaryExportAllocation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedPrimaryExportAllocationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PrimaryExportAllocation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PrimaryExportAllocationEngine:
    """Runs the primary export allocation steps in order and keeps a trace of each."""

    steps: list[PrimaryExportAllocationModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: PrimaryExportAllocation) -> float:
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

    def evaluate_all(self, items: list[PrimaryExportAllocation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_primary_export_allocation_engine(flags: Registry) -> PrimaryExportAllocationEngine:
    return PrimaryExportAllocationEngine(
        steps=[MinimumPrimaryExportAllocationAdjuster(minimum=46.4), CapPrimaryExportAllocationAdjuster(cap=45806.0), PrimaryExportAllocationGraceDaysOffsetAdjuster(weight=1.33), RoundingPrimaryExportAllocationAdjuster(step=0.1), FlaggedPrimaryExportAllocationAdjuster(flags=flags, flag="primary-export-allocation-adaptive", percent=-6.2)],
        trace=[],
        floor=1.4,
        ceiling=80923.6,
    )


@dataclass
class PrimaryExportAllocationView:
    """How screens and exports show a primary export allocation."""

    code: str
    label_text: str
    contact_email: str
    unit: str
    channel: str
    region: str
    grace_days: str
    status_label: str


def to_primary_export_allocation_view(item: PrimaryExportAllocation) -> PrimaryExportAllocationView:
    return PrimaryExportAllocationView(
        code=item.code,
        label_text=item.label,
        contact_email=item.contact_email,
        unit=item.unit,
        channel=item.channel,
        region=item.region,
        grace_days=str(item.grace_days),
        status_label=f"{item.status}".upper(),
    )


def to_primary_export_allocation_views(items: list[PrimaryExportAllocation]) -> list[PrimaryExportAllocationView]:
    views: list[PrimaryExportAllocationView] = []
    for item in items:
        views.append(to_primary_export_allocation_view(item))
    return views


def sum_primary_export_allocation_view(view: PrimaryExportAllocationView) -> float:
    parsed_grace_days = int(view.grace_days)
    return float(parsed_grace_days)


@dataclass
class PrimaryExportAllocationReport:
    """Totals of primary export allocations by unit."""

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


def build_primary_export_allocation_report(
    title: str,
    items: list[PrimaryExportAllocation],
    clock: Clock,
) -> PrimaryExportAllocationReport:
    groups: dict[str, list[PrimaryExportAllocation]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PrimaryExportAllocation] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return PrimaryExportAllocationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def primary_export_allocation_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def merge_primary_export_allocation_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_legacy_schedule_batches_for_allocation(items: list[LegacyScheduleBatch]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_total()
    return totals


def derive_primary_export_allocations_from_batch(items: list[LegacyScheduleBatch]) -> list[PrimaryExportAllocation]:
    out: list[PrimaryExportAllocation] = []
    for item in items:
        derived = new_primary_export_allocation(item.code + "-next", item.label())
        out.append(derived)
    return out


def assign_primary_export_allocation(item: PrimaryExportAllocation) -> float:
    return adaptive_schedule_manifest_weight(7, True)
