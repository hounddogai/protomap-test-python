"""Primary snapshot segments: the record, its validation rules, stores, calculation, views, reports, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.export_item.override_item.export_audit import ExportAudit
from acme_data.domains.notebooks.export_item.override_item.global_export_manifest import (
    global_export_manifest_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PrimarySnapshotSegmentStatus(StrEnum):
    """Where a primary snapshot segment is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class PrimarySnapshotSegment:
    """One primary snapshot segment, with what the planners need to act on it."""

    code: str
    name: str
    accuracy: float
    expires_at: int
    grace_days: int
    status: PrimarySnapshotSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimarySnapshotSegmentStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: PrimarySnapshotSegmentStatus) -> bool:
        match self.status:
            case PrimarySnapshotSegmentStatus.CREATED:
                match next_:
                    case PrimarySnapshotSegmentStatus.PUBLISHED:
                        return True
                return False
            case PrimarySnapshotSegmentStatus.VALIDATED:
                match next_:
                    case PrimarySnapshotSegmentStatus.PUBLISHED | PrimarySnapshotSegmentStatus.RETIRED:
                        return True
                return False
            case PrimarySnapshotSegmentStatus.PUBLISHED:
                match next_:
                    case PrimarySnapshotSegmentStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimarySnapshotSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary snapshot segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def weighted_volume(self) -> float:
        return round(float(self.grace_days) * float(self.expires_at), 2)

    def copy(self) -> PrimarySnapshotSegment:
        return PrimarySnapshotSegment(
            code=self.code,
            name=self.name,
            accuracy=self.accuracy,
            expires_at=self.expires_at,
            grace_days=self.grace_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_primary_snapshot_segment(code: str, name: str) -> PrimarySnapshotSegment:
    """Starts a primary snapshot segment in status created."""
    return PrimarySnapshotSegment(
        code=code,
        name=name,
        accuracy=0.0,
        expires_at=0,
        grace_days=0,
        status=PrimarySnapshotSegmentStatus.CREATED,
    )


class PrimarySnapshotSegmentRule(Protocol):
    """A rule a primary snapshot segment must pass. Check returns its problems, or none."""

    def check(self, item: PrimarySnapshotSegment) -> list[str]: ...


@dataclass
class PrimarySnapshotSegmentAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: PrimarySnapshotSegment) -> list[str]:
        value = item.accuracy
        if value < self.min or value > self.max:
            return [f"accuracy {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimarySnapshotSegmentNameLengthRule:
    max_length: int

    def check(self, item: PrimarySnapshotSegment) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimarySnapshotSegmentRequiredNameRule:
    message: str

    def check(self, item: PrimarySnapshotSegment) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimarySnapshotSegmentRequiredCodeRule:
    message: str

    def check(self, item: PrimarySnapshotSegment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimarySnapshotSegmentAllowedNameRule:
    allowed: list[str]

    def check(self, item: PrimarySnapshotSegment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is above maximum"]
        return []


@dataclass
class PrimarySnapshotSegmentExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: PrimarySnapshotSegment) -> list[str]:
        value = item.expires_at
        if value < self.min or value > self.max:
            return [f"expires at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimarySnapshotSegmentValidator:
    """Runs every rule of a primary snapshot segment."""

    rules: list[PrimarySnapshotSegmentRule]

    def validate(self, item: PrimarySnapshotSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimarySnapshotSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimarySnapshotSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_snapshot_segment_validator() -> PrimarySnapshotSegmentValidator:
    return PrimarySnapshotSegmentValidator(
        rules=[PrimarySnapshotSegmentAccuracyRangeRule(min=9.4, max=4305.3), PrimarySnapshotSegmentNameLengthRule(max_length=32), PrimarySnapshotSegmentRequiredNameRule(message="primary snapshot segment needs a value"), PrimarySnapshotSegmentRequiredCodeRule(message="primary snapshot segment needs an entry"), PrimarySnapshotSegmentAllowedNameRule(allowed=[]), PrimarySnapshotSegmentExpiresAtRangeRule(min=16, max=255)],
    )


class PrimarySnapshotSegmentStore(Protocol):
    """Keeps primary snapshot segments by code."""

    def find(self, code: str) -> PrimarySnapshotSegment | None: ...

    def save(self, item: PrimarySnapshotSegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimarySnapshotSegment]: ...


@dataclass
class MemoryPrimarySnapshotSegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimarySnapshotSegment]
    order: list[str]

    def find(self, code: str) -> PrimarySnapshotSegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimarySnapshotSegment) -> None:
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

    def list(self) -> list[PrimarySnapshotSegment]:
        out: list[PrimarySnapshotSegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_snapshot_segment_store() -> PrimarySnapshotSegmentStore:
    return MemoryPrimarySnapshotSegmentStore(items={}, order=[])


@dataclass
class CachedPrimarySnapshotSegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimarySnapshotSegmentStore
    entries: dict[str, PrimarySnapshotSegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimarySnapshotSegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimarySnapshotSegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimarySnapshotSegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimarySnapshotSegment]:
        return self.inner.list()


def new_cached_primary_snapshot_segment_store(
    inner: MemoryPrimarySnapshotSegmentStore,
    ttl: int,
    clock: Clock,
) -> PrimarySnapshotSegmentStore:
    return CachedPrimarySnapshotSegmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimarySnapshotSegmentQuery:
    """Selects primary snapshot segments. Empty fields match all."""

    name: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimarySnapshotSegment) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimarySnapshotSegment]) -> list[PrimarySnapshotSegment]:
        matched: list[PrimarySnapshotSegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_snapshot_segments(
    store: PrimarySnapshotSegmentStore,
    query: PrimarySnapshotSegmentQuery,
) -> list[PrimarySnapshotSegment]:
    return query.apply(store.list())


class PrimarySnapshotSegmentModifier(Protocol):
    """One step of the primary snapshot segment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimarySnapshotSegment, value: float) -> float: ...


@dataclass
class MinimumPrimarySnapshotSegmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PrimarySnapshotSegment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredPrimarySnapshotSegmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PrimarySnapshotSegment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedPrimarySnapshotSegmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PrimarySnapshotSegment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingPrimarySnapshotSegmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PrimarySnapshotSegment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class NamePrimarySnapshotSegmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: PrimarySnapshotSegment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapPrimarySnapshotSegmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PrimarySnapshotSegment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PrimarySnapshotSegmentEngine:
    """Runs the primary snapshot segment steps in order and keeps a trace of each."""

    steps: list[PrimarySnapshotSegmentModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: PrimarySnapshotSegment) -> float:
        current = item.weighted_volume()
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

    def evaluate_all(self, items: list[PrimarySnapshotSegment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_primary_snapshot_segment_engine(flags: Registry) -> PrimarySnapshotSegmentEngine:
    return PrimarySnapshotSegmentEngine(
        steps=[MinimumPrimarySnapshotSegmentAdjuster(minimum=4.6), TieredPrimarySnapshotSegmentAdjuster(bounds=[7674.0, 7799.0], rates=[0.94, 0.97]), FlaggedPrimarySnapshotSegmentAdjuster(flags=flags, flag="primary-snapshot-segment-rolling", percent=-4.2), RoundingPrimarySnapshotSegmentAdjuster(step=5.0), NamePrimarySnapshotSegmentAdjuster(factors={"north": 0.93, "retail": 0.73}), CapPrimarySnapshotSegmentAdjuster(cap=36745.0)],
        trace=[],
        floor=1.8,
        ceiling=12726.9,
    )


@dataclass
class PrimarySnapshotSegmentView:
    """How screens and exports show a primary snapshot segment."""

    code: str
    name: str
    accuracy: str
    expires_at: str
    grace_days_text: str
    status_label: str


def to_primary_snapshot_segment_view(item: PrimarySnapshotSegment) -> PrimarySnapshotSegmentView:
    return PrimarySnapshotSegmentView(
        code=truncate(item.code, 80),
        name=truncate(item.name, 80),
        accuracy=format(item.accuracy, ".2f"),
        expires_at=str(item.expires_at),
        grace_days_text=str(item.grace_days),
        status_label=f"{item.status}".upper(),
    )


def to_primary_snapshot_segment_views(items: list[PrimarySnapshotSegment]) -> list[PrimarySnapshotSegmentView]:
    views: list[PrimarySnapshotSegmentView] = []
    for item in items:
        views.append(to_primary_snapshot_segment_view(item))
    return views


def sum_primary_snapshot_segment_view(view: PrimarySnapshotSegmentView) -> float:
    parsed_accuracy = float(view.accuracy)
    parsed_expires_at = int(view.expires_at)
    parsed_grace_days = int(view.grace_days_text)
    return parsed_accuracy + float(parsed_expires_at) + float(parsed_grace_days)


@dataclass
class PrimarySnapshotSegmentReport:
    """Totals of primary snapshot segments by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_primary_snapshot_segment_report(
    title: str,
    items: list[PrimarySnapshotSegment],
    clock: Clock,
) -> PrimarySnapshotSegmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_volume()
        counts[key] = counts.get(key, 0) + 1
    return PrimarySnapshotSegmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PrimarySnapshotSegmentService:
    """Moves primary snapshot segments through their life cycle and keeps a journal of what it did."""

    store: PrimarySnapshotSegmentStore
    validator: PrimarySnapshotSegmentValidator
    clock: Clock
    journal: list[str]
    engine: PrimarySnapshotSegmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary snapshot segment {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimarySnapshotSegmentStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary snapshot segment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimarySnapshotSegmentStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary snapshot segment {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_primary_snapshot_segment_service(
    store: PrimarySnapshotSegmentStore,
    clock: Clock,
    flags: Registry,
) -> PrimarySnapshotSegmentService:
    return PrimarySnapshotSegmentService(
        store=store,
        validator=default_primary_snapshot_segment_validator(),
        clock=clock,
        journal=[],
        engine=default_primary_snapshot_segment_engine(flags),
    )


def merge_primary_snapshot_segment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def primary_snapshot_segment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.33
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_export_audits_for_segment(items: list[ExportAudit]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_exposure()
    return totals


def derive_primary_snapshot_segments_from_audit(items: list[ExportAudit]) -> list[PrimarySnapshotSegment]:
    out: list[PrimarySnapshotSegment] = []
    for item in items:
        derived = new_primary_snapshot_segment(item.code + "-copy", item.label())
        out.append(derived)
    return out


def derive_primary_snapshot_segment(item: PrimarySnapshotSegment) -> float:
    return global_export_manifest_weight(9, True)
