"""Weighted schema assignments: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class WeightedSchemaAssignmentStatus(StrEnum):
    """Where a weighted schema assignment is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class WeightedSchemaAssignment:
    """A weighted schema assignment. Its code is unique within a tenant."""

    code: str
    name: str
    sequence: int
    source: str
    dataset_id: str
    category: str
    column: str
    attempts: int
    title: str
    status: WeightedSchemaAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedSchemaAssignmentStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: WeightedSchemaAssignmentStatus) -> bool:
        match self.status:
            case WeightedSchemaAssignmentStatus.DRAFT:
                return next_ == WeightedSchemaAssignmentStatus.CLOSED
            case WeightedSchemaAssignmentStatus.PENDING:
                match next_:
                    case WeightedSchemaAssignmentStatus.SUSPENDED:
                        return True
                return False
            case WeightedSchemaAssignmentStatus.ACTIVE:
                match next_:
                    case WeightedSchemaAssignmentStatus.SUSPENDED:
                        return True
                return False
            case WeightedSchemaAssignmentStatus.SUSPENDED:
                return next_ == WeightedSchemaAssignmentStatus.CLOSED
        return False

    def move_to(self, next_: WeightedSchemaAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted schema assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def net_total(self) -> float:
        return round(float(self.attempts) + float(self.sequence), 2)

    def copy(self) -> WeightedSchemaAssignment:
        return WeightedSchemaAssignment(
            code=self.code,
            name=self.name,
            sequence=self.sequence,
            source=self.source,
            dataset_id=self.dataset_id,
            category=self.category,
            column=self.column,
            attempts=self.attempts,
            title=self.title,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_weighted_schema_assignment(code: str, name: str) -> WeightedSchemaAssignment:
    """Starts a weighted schema assignment in status draft."""
    return WeightedSchemaAssignment(
        code=code,
        name=name,
        sequence=0,
        source="",
        dataset_id="",
        category="",
        column="",
        attempts=0,
        title="",
        status=WeightedSchemaAssignmentStatus.DRAFT,
    )


class WeightedSchemaAssignmentRule(Protocol):
    """A rule a weighted schema assignment must pass. Check returns its problems, or none."""

    def check(self, item: WeightedSchemaAssignment) -> list[str]: ...


@dataclass
class WeightedSchemaAssignmentAllowedCategoryRule:
    allowed: list[str]

    def check(self, item: WeightedSchemaAssignment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.category) in self.allowed:
            return [f"category {item.category} is stale"]
        return []


@dataclass
class WeightedSchemaAssignmentSequenceRangeRule:
    min: int
    max: int

    def check(self, item: WeightedSchemaAssignment) -> list[str]:
        value = item.sequence
        if value < self.min or value > self.max:
            return [f"sequence {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedSchemaAssignmentCodeLengthRule:
    max_length: int

    def check(self, item: WeightedSchemaAssignment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedSchemaAssignmentRequiredSourceRule:
    message: str

    def check(self, item: WeightedSchemaAssignment) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedSchemaAssignmentSourceLengthRule:
    max_length: int

    def check(self, item: WeightedSchemaAssignment) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedSchemaAssignmentValidator:
    """Runs every rule of a weighted schema assignment."""

    rules: list[WeightedSchemaAssignmentRule]

    def validate(self, item: WeightedSchemaAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedSchemaAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedSchemaAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_schema_assignment_validator() -> WeightedSchemaAssignmentValidator:
    return WeightedSchemaAssignmentValidator(
        rules=[WeightedSchemaAssignmentAllowedCategoryRule(allowed=[]), WeightedSchemaAssignmentSequenceRangeRule(min=16, max=80), WeightedSchemaAssignmentCodeLengthRule(max_length=32), WeightedSchemaAssignmentRequiredSourceRule(message="weighted schema assignment needs a value"), WeightedSchemaAssignmentSourceLengthRule(max_length=255)],
    )


class WeightedSchemaAssignmentStore(Protocol):
    """Keeps weighted schema assignments by code."""

    def find(self, code: str) -> WeightedSchemaAssignment | None: ...

    def save(self, item: WeightedSchemaAssignment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedSchemaAssignment]: ...


@dataclass
class MemoryWeightedSchemaAssignmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedSchemaAssignment]
    order: list[str]

    def find(self, code: str) -> WeightedSchemaAssignment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedSchemaAssignment) -> None:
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

    def list(self) -> list[WeightedSchemaAssignment]:
        out: list[WeightedSchemaAssignment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_schema_assignment_store() -> WeightedSchemaAssignmentStore:
    return MemoryWeightedSchemaAssignmentStore(items={}, order=[])


@dataclass
class CachedWeightedSchemaAssignmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedSchemaAssignmentStore
    entries: dict[str, WeightedSchemaAssignment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedSchemaAssignment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedSchemaAssignment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedSchemaAssignment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedSchemaAssignment]:
        return self.inner.list()


def new_cached_weighted_schema_assignment_store(
    inner: MemoryWeightedSchemaAssignmentStore,
    ttl: int,
    clock: Clock,
) -> WeightedSchemaAssignmentStore:
    return CachedWeightedSchemaAssignmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedSchemaAssignmentQuery:
    """Selects weighted schema assignments. Empty fields match all."""

    source: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedSchemaAssignment) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedSchemaAssignment]) -> list[WeightedSchemaAssignment]:
        matched: list[WeightedSchemaAssignment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_schema_assignments(
    store: WeightedSchemaAssignmentStore,
    query: WeightedSchemaAssignmentQuery,
) -> list[WeightedSchemaAssignment]:
    return query.apply(store.list())


class WeightedSchemaAssignmentFactor(Protocol):
    """One step of the weighted schema assignment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedSchemaAssignment, value: float) -> float: ...


@dataclass
class MinimumWeightedSchemaAssignmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WeightedSchemaAssignment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedWeightedSchemaAssignmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WeightedSchemaAssignment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SourceWeightedSchemaAssignmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: WeightedSchemaAssignment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredWeightedSchemaAssignmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WeightedSchemaAssignment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class WeightedSchemaAssignmentEngine:
    """Runs the weighted schema assignment steps in order and keeps a trace of each."""

    steps: list[WeightedSchemaAssignmentFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: WeightedSchemaAssignment) -> float:
        current = item.net_total()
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

    def evaluate_all(self, items: list[WeightedSchemaAssignment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_weighted_schema_assignment_engine(flags: Registry) -> WeightedSchemaAssignmentEngine:
    return WeightedSchemaAssignmentEngine(
        steps=[MinimumWeightedSchemaAssignmentAdjuster(minimum=8.3), FlaggedWeightedSchemaAssignmentAdjuster(flags=flags, flag="weighted-schema-assignment-strict", percent=-0.3), SourceWeightedSchemaAssignmentAdjuster(factors={"south": 0.96, "retail": 1.12}), TieredWeightedSchemaAssignmentAdjuster(bounds=[4460.0, 4497.0, 7114.0], rates=[0.81, 0.84, 1.09])],
        trace=[],
        floor=4.7,
        ceiling=50009.4,
    )


@dataclass
class WeightedSchemaAssignmentView:
    """How screens and exports show a weighted schema assignment."""

    code_text: str
    name: str
    sequence: str
    source: str
    dataset_id: str
    category: str
    column_text: str
    attempts: str
    title_text: str
    status_label: str


def to_weighted_schema_assignment_view(item: WeightedSchemaAssignment) -> WeightedSchemaAssignmentView:
    return WeightedSchemaAssignmentView(
        code_text=truncate(item.code, 64),
        name=item.name,
        sequence=str(item.sequence),
        source=item.source,
        dataset_id=truncate(item.dataset_id, 120),
        category=item.category,
        column_text=item.column,
        attempts=str(item.attempts),
        title_text=item.title,
        status_label=f"{item.status}".upper(),
    )


def to_weighted_schema_assignment_views(
    items: list[WeightedSchemaAssignment],
) -> list[WeightedSchemaAssignmentView]:
    views: list[WeightedSchemaAssignmentView] = []
    for item in items:
        views.append(to_weighted_schema_assignment_view(item))
    return views


def sum_weighted_schema_assignment_view(view: WeightedSchemaAssignmentView) -> float:
    parsed_sequence = int(view.sequence)
    parsed_attempts = int(view.attempts)
    return float(parsed_sequence) + float(parsed_attempts)


def normalize_weighted_schema_assignment_code(code: str) -> str:
    """Puts a weighted schema assignment code in its canonical WSA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WSA-"):
        return clean
    return f"WSA-{clean.replace(' ', '-')}"


def weighted_schema_assignment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.28
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def weighted_schema_assignment_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
