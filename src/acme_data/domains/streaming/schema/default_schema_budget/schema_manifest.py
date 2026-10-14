"""Schema manifests: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SchemaManifestStatus(StrEnum):
    """Where a schema manifest is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class SchemaManifest:
    """A schema manifest. Its code is unique within a tenant."""

    code: str
    label: str
    capacity: int
    name: str
    archived: bool
    expires_at: int
    priority: int
    visible: bool
    status: SchemaManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SchemaManifestStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: SchemaManifestStatus) -> bool:
        match self.status:
            case SchemaManifestStatus.PLANNED:
                return next_ == SchemaManifestStatus.IN_PROGRESS or next_ == SchemaManifestStatus.COMPLETED
            case SchemaManifestStatus.SCHEDULED:
                match next_:
                    case SchemaManifestStatus.COMPLETED | SchemaManifestStatus.CANCELLED:
                        return True
                return False
            case SchemaManifestStatus.IN_PROGRESS:
                return next_ == SchemaManifestStatus.COMPLETED or next_ == SchemaManifestStatus.CANCELLED
            case SchemaManifestStatus.COMPLETED:
                return next_ == SchemaManifestStatus.CANCELLED
        return False

    def move_to(self, next_: SchemaManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"schema manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def adjusted_load(self) -> float:
        return round(float(self.expires_at) * float(self.capacity), 2)

    def copy(self) -> SchemaManifest:
        return SchemaManifest(
            code=self.code,
            label=self.label,
            capacity=self.capacity,
            name=self.name,
            archived=self.archived,
            expires_at=self.expires_at,
            priority=self.priority,
            visible=self.visible,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_schema_manifest(code: str, label: str) -> SchemaManifest:
    """Starts a schema manifest in status planned."""
    return SchemaManifest(
        code=code,
        label=label,
        capacity=0,
        name="",
        archived=False,
        expires_at=0,
        priority=0,
        visible=False,
        status=SchemaManifestStatus.PLANNED,
    )


class SchemaManifestRule(Protocol):
    """A rule a schema manifest must pass. Check returns its problems, or none."""

    def check(self, item: SchemaManifest) -> list[str]: ...


@dataclass
class SchemaManifestNameLengthRule:
    max_length: int

    def check(self, item: SchemaManifest) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SchemaManifestCodeLengthRule:
    max_length: int

    def check(self, item: SchemaManifest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SchemaManifestArchivedGuardRule:
    limit: int

    def check(self, item: SchemaManifest) -> list[str]:
        if item.archived and item.capacity > self.limit:
            return [f"capacity {item.capacity} exceeds {self.limit} while archived"]
        return []


@dataclass
class SchemaManifestPriorityRangeRule:
    min: int
    max: int

    def check(self, item: SchemaManifest) -> list[str]:
        value = item.priority
        if value < self.min or value > self.max:
            return [f"priority {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SchemaManifestValidator:
    """Runs every rule of a schema manifest."""

    rules: list[SchemaManifestRule]

    def validate(self, item: SchemaManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SchemaManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SchemaManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_schema_manifest_validator() -> SchemaManifestValidator:
    return SchemaManifestValidator(
        rules=[SchemaManifestNameLengthRule(max_length=3600), SchemaManifestCodeLengthRule(max_length=86400), SchemaManifestArchivedGuardRule(limit=32), SchemaManifestPriorityRangeRule(min=120, max=86400)],
    )


class SchemaManifestStore(Protocol):
    """Keeps schema manifests by code."""

    def find(self, code: str) -> SchemaManifest | None: ...

    def save(self, item: SchemaManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SchemaManifest]: ...


@dataclass
class MemorySchemaManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SchemaManifest]
    order: list[str]

    def find(self, code: str) -> SchemaManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SchemaManifest) -> None:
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

    def list(self) -> list[SchemaManifest]:
        out: list[SchemaManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_schema_manifest_store() -> SchemaManifestStore:
    return MemorySchemaManifestStore(items={}, order=[])


@dataclass
class CachedSchemaManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySchemaManifestStore
    entries: dict[str, SchemaManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SchemaManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SchemaManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SchemaManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SchemaManifest]:
        return self.inner.list()


def new_cached_schema_manifest_store(
    inner: MemorySchemaManifestStore,
    ttl: int,
    clock: Clock,
) -> SchemaManifestStore:
    return CachedSchemaManifestStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class SchemaManifestQuery:
    """Selects schema manifests. Empty fields match all."""

    label: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: SchemaManifest) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SchemaManifest]) -> list[SchemaManifest]:
        matched: list[SchemaManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_schema_manifests(store: SchemaManifestStore, query: SchemaManifestQuery) -> list[SchemaManifest]:
    return query.apply(store.list())


class SchemaManifestFactor(Protocol):
    """One step of the schema manifest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SchemaManifest, value: float) -> float: ...


@dataclass
class MinimumSchemaManifestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SchemaManifest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingSchemaManifestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SchemaManifest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class SchemaManifestCapacityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus capacity times {self.weight}"

    def adjust(self, item: SchemaManifest, value: float) -> float:
        return value + float(item.capacity) * self.weight


@dataclass
class LabelSchemaManifestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: SchemaManifest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredSchemaManifestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SchemaManifest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class SchemaManifestEngine:
    """Runs the schema manifest steps in order and keeps a trace of each."""

    steps: list[SchemaManifestFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: SchemaManifest) -> float:
        current = item.adjusted_load()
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

    def evaluate_all(self, items: list[SchemaManifest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_schema_manifest_engine() -> SchemaManifestEngine:
    return SchemaManifestEngine(
        steps=[MinimumSchemaManifestAdjuster(minimum=26.4), RoundingSchemaManifestAdjuster(step=0.25), SchemaManifestCapacityOffsetAdjuster(weight=0.14), LabelSchemaManifestAdjuster(factors={"retail": 1.18, "online": 0.85}), TieredSchemaManifestAdjuster(bounds=[4469.0, 9570.0, 9828.0], rates=[1.12, 1.19, 1.09])],
        trace=[],
        floor=4.5,
        ceiling=29367.4,
    )


@dataclass
class SchemaManifestView:
    """How screens and exports show a schema manifest."""

    code: str
    label: str
    capacity: str
    name: str
    archived_text: str
    expires_at_text: str
    priority_text: str
    visible_text: str
    status_label: str


def to_schema_manifest_view(item: SchemaManifest) -> SchemaManifestView:
    return SchemaManifestView(
        code=item.code,
        label=item.label,
        capacity=str(item.capacity),
        name=item.name,
        archived_text=f"{item.archived}",
        expires_at_text=str(item.expires_at),
        priority_text=str(item.priority),
        visible_text=f"{item.visible}",
        status_label=f"{item.status}".upper(),
    )


def to_schema_manifest_views(items: list[SchemaManifest]) -> list[SchemaManifestView]:
    views: list[SchemaManifestView] = []
    for item in items:
        views.append(to_schema_manifest_view(item))
    return views


def sum_schema_manifest_view(view: SchemaManifestView) -> float:
    parsed_capacity = int(view.capacity)
    parsed_expires_at = int(view.expires_at_text)
    parsed_priority = int(view.priority_text)
    return float(parsed_capacity) + float(parsed_expires_at) + float(parsed_priority)


@dataclass
class SchemaManifestReport:
    """Totals of schema manifests by label."""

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


def build_schema_manifest_report(title: str, items: list[SchemaManifest], clock: Clock) -> SchemaManifestReport:
    groups: dict[str, list[SchemaManifest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SchemaManifest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_load()), 2)
        counts[key] = len(members)
    return SchemaManifestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class SchemaManifestWorkflow:
    """Moves schema manifests through their life cycle and keeps a journal of what it did."""

    store: SchemaManifestStore
    validator: SchemaManifestValidator
    clock: Clock
    journal: list[str]
    engine: SchemaManifestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schema manifest {code} not found")
        self.validator.require_valid(item)
        item.move_to(SchemaManifestStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schema manifest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SchemaManifestStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schema manifest {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_schema_manifest_workflow(store: SchemaManifestStore, clock: Clock) -> SchemaManifestWorkflow:
    return SchemaManifestWorkflow(
        store=store,
        validator=default_schema_manifest_validator(),
        clock=clock,
        journal=[],
        engine=default_schema_manifest_engine(),
    )


def schema_manifest_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def schema_manifest_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60
