"""Primary snapshot mappings: the record, its validation rules, stores, calculation, views, reports, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PrimarySnapshotMappingStatus(StrEnum):
    """Where a primary snapshot mapping is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class PrimarySnapshotMapping:
    """The record of a primary snapshot mapping and its current status."""

    code: str
    title: str
    bytes_scanned: int
    updated_at: int
    attributes: dict[str, str]
    budget: float
    owner_id: str
    status: PrimarySnapshotMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimarySnapshotMappingStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: PrimarySnapshotMappingStatus) -> bool:
        match self.status:
            case PrimarySnapshotMappingStatus.PROPOSED:
                match next_:
                    case PrimarySnapshotMappingStatus.APPROVED | PrimarySnapshotMappingStatus.WITHDRAWN:
                        return True
                return False
            case PrimarySnapshotMappingStatus.APPROVED:
                match next_:
                    case PrimarySnapshotMappingStatus.REJECTED | PrimarySnapshotMappingStatus.WITHDRAWN:
                        return True
                return False
            case PrimarySnapshotMappingStatus.REJECTED:
                return next_ == PrimarySnapshotMappingStatus.WITHDRAWN
        return False

    def move_to(self, next_: PrimarySnapshotMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary snapshot mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def effective_exposure(self) -> float:
        return round(float(self.updated_at) - self.budget, 2)

    def copy(self) -> PrimarySnapshotMapping:
        return PrimarySnapshotMapping(
            code=self.code,
            title=self.title,
            bytes_scanned=self.bytes_scanned,
            updated_at=self.updated_at,
            attributes=self.attributes,
            budget=self.budget,
            owner_id=self.owner_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_primary_snapshot_mapping(code: str, title: str) -> PrimarySnapshotMapping:
    """Starts a primary snapshot mapping in status proposed."""
    return PrimarySnapshotMapping(
        code=code,
        title=title,
        bytes_scanned=0,
        updated_at=0,
        attributes={},
        budget=0.0,
        owner_id="",
        status=PrimarySnapshotMappingStatus.PROPOSED,
    )


class PrimarySnapshotMappingRule(Protocol):
    """A rule a primary snapshot mapping must pass. Check returns its problems, or none."""

    def check(self, item: PrimarySnapshotMapping) -> list[str]: ...


@dataclass
class PrimarySnapshotMappingAllowedCodeRule:
    allowed: list[str]

    def check(self, item: PrimarySnapshotMapping) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is above maximum"]
        return []


@dataclass
class PrimarySnapshotMappingBudgetRangeRule:
    min: float
    max: float

    def check(self, item: PrimarySnapshotMapping) -> list[str]:
        value = item.budget
        if value < self.min or value > self.max:
            return [f"budget {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimarySnapshotMappingRequiredTitleRule:
    message: str

    def check(self, item: PrimarySnapshotMapping) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimarySnapshotMappingValidator:
    """Runs every rule of a primary snapshot mapping."""

    rules: list[PrimarySnapshotMappingRule]

    def validate(self, item: PrimarySnapshotMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimarySnapshotMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimarySnapshotMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_snapshot_mapping_validator() -> PrimarySnapshotMappingValidator:
    return PrimarySnapshotMappingValidator(
        rules=[PrimarySnapshotMappingAllowedCodeRule(allowed=[]), PrimarySnapshotMappingBudgetRangeRule(min=4.3, max=3876.3), PrimarySnapshotMappingRequiredTitleRule(message="primary snapshot mapping needs an entry")],
    )


class PrimarySnapshotMappingStore(Protocol):
    """Keeps primary snapshot mappings by code."""

    def find(self, code: str) -> PrimarySnapshotMapping | None: ...

    def save(self, item: PrimarySnapshotMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimarySnapshotMapping]: ...


@dataclass
class MemoryPrimarySnapshotMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimarySnapshotMapping]
    order: list[str]

    def find(self, code: str) -> PrimarySnapshotMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimarySnapshotMapping) -> None:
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

    def list(self) -> list[PrimarySnapshotMapping]:
        out: list[PrimarySnapshotMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_snapshot_mapping_store() -> PrimarySnapshotMappingStore:
    return MemoryPrimarySnapshotMappingStore(items={}, order=[])


@dataclass
class CachedPrimarySnapshotMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimarySnapshotMappingStore
    entries: dict[str, PrimarySnapshotMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimarySnapshotMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimarySnapshotMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimarySnapshotMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimarySnapshotMapping]:
        return self.inner.list()


def new_cached_primary_snapshot_mapping_store(
    inner: MemoryPrimarySnapshotMappingStore,
    ttl: int,
    clock: Clock,
) -> PrimarySnapshotMappingStore:
    return CachedPrimarySnapshotMappingStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimarySnapshotMappingQuery:
    """Selects primary snapshot mappings. Empty fields match all."""

    title: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimarySnapshotMapping) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimarySnapshotMapping]) -> list[PrimarySnapshotMapping]:
        matched: list[PrimarySnapshotMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_snapshot_mappings(
    store: PrimarySnapshotMappingStore,
    query: PrimarySnapshotMappingQuery,
) -> list[PrimarySnapshotMapping]:
    return query.apply(store.list())


class PrimarySnapshotMappingFactor(Protocol):
    """One step of the primary snapshot mapping calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimarySnapshotMapping, value: float) -> float: ...


@dataclass
class FlaggedPrimarySnapshotMappingAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PrimarySnapshotMapping, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredPrimarySnapshotMappingAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PrimarySnapshotMapping, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentPrimarySnapshotMappingAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PrimarySnapshotMapping, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PrimarySnapshotMappingBytesScannedOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus bytes scanned times {self.weight}"

    def adjust(self, item: PrimarySnapshotMapping, value: float) -> float:
        return value + float(item.bytes_scanned) * self.weight


@dataclass
class MinimumPrimarySnapshotMappingAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PrimarySnapshotMapping, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PrimarySnapshotMappingEngine:
    """Runs the primary snapshot mapping steps in order and keeps a trace of each."""

    steps: list[PrimarySnapshotMappingFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PrimarySnapshotMapping) -> float:
        current = item.effective_exposure()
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

    def evaluate_all(self, items: list[PrimarySnapshotMapping]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_primary_snapshot_mapping_engine(flags: Registry) -> PrimarySnapshotMappingEngine:
    return PrimarySnapshotMappingEngine(
        steps=[FlaggedPrimarySnapshotMappingAdjuster(flags=flags, flag="primary-snapshot-mapping-global", percent=-7.9), TieredPrimarySnapshotMappingAdjuster(bounds=[1294.0, 8248.0], rates=[1.1, 1.01]), PercentPrimarySnapshotMappingAdjuster(percent=-8.2), PrimarySnapshotMappingBytesScannedOffsetAdjuster(weight=1.42), MinimumPrimarySnapshotMappingAdjuster(minimum=29.9)],
        trace=[],
        floor=5.0,
        ceiling=66209.6,
    )


@dataclass
class PrimarySnapshotMappingView:
    """How screens and exports show a primary snapshot mapping."""

    code: str
    title: str
    bytes_scanned: str
    updated_at: str
    budget: str
    owner_id: str
    status_label: str


def to_primary_snapshot_mapping_view(item: PrimarySnapshotMapping) -> PrimarySnapshotMappingView:
    return PrimarySnapshotMappingView(
        code=item.code,
        title=truncate(item.title, 120),
        bytes_scanned=str(item.bytes_scanned),
        updated_at=str(item.updated_at),
        budget=format(item.budget, ".2f"),
        owner_id=truncate(item.owner_id, 80),
        status_label=f"{item.status}".upper(),
    )


def to_primary_snapshot_mapping_views(items: list[PrimarySnapshotMapping]) -> list[PrimarySnapshotMappingView]:
    views: list[PrimarySnapshotMappingView] = []
    for item in items:
        views.append(to_primary_snapshot_mapping_view(item))
    return views


def sum_primary_snapshot_mapping_view(view: PrimarySnapshotMappingView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_updated_at = int(view.updated_at)
    parsed_budget = float(view.budget)
    return float(parsed_bytes_scanned) + float(parsed_updated_at) + parsed_budget


@dataclass
class PrimarySnapshotMappingReport:
    """Totals of primary snapshot mappings by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_primary_snapshot_mapping_report(
    title: str,
    items: list[PrimarySnapshotMapping],
    clock: Clock,
) -> PrimarySnapshotMappingReport:
    groups: dict[str, list[PrimarySnapshotMapping]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PrimarySnapshotMapping] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_exposure()), 2)
        counts[key] = len(members)
    return PrimarySnapshotMappingReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_primary_snapshot_mapping_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_primary_snapshot_mapping(score: float) -> str:
    """Names the band a primary snapshot mapping score falls in."""
    if score < 19.2:
        return "minimal"
    if score < 33.9:
        return "watch"
    if score < 69.3:
        return "low"
    if score < 93.8:
        return "elevated"
    return "high"


def primary_snapshot_mapping_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.19
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def primary_snapshot_mapping_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60
