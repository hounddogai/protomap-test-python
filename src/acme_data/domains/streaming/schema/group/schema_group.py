"""Schema groups: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class SchemaGroupStatus(StrEnum):
    """Where a schema group is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class SchemaGroup:
    """One schema group, with what the planners need to act on it."""

    code: str
    label: str
    summary: str
    partition: str
    floor_value: float
    contact_email: str
    margin: float
    model_id: str
    currency: str
    budget: float
    attempts: int
    status: SchemaGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SchemaGroupStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: SchemaGroupStatus) -> bool:
        match self.status:
            case SchemaGroupStatus.REQUESTED:
                return next_ == SchemaGroupStatus.REVOKED or next_ == SchemaGroupStatus.EXPIRED
            case SchemaGroupStatus.GRANTED:
                match next_:
                    case SchemaGroupStatus.REVOKED | SchemaGroupStatus.EXPIRED:
                        return True
                return False
            case SchemaGroupStatus.REVOKED:
                return next_ == SchemaGroupStatus.EXPIRED
        return False

    def move_to(self, next_: SchemaGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"schema group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'schema group'} {self.code}"

    def weighted_total(self) -> float:
        return round(self.floor_value * self.budget, 2)

    def copy(self) -> SchemaGroup:
        return SchemaGroup(
            code=self.code,
            label=self.label,
            summary=self.summary,
            partition=self.partition,
            floor_value=self.floor_value,
            contact_email=self.contact_email,
            margin=self.margin,
            model_id=self.model_id,
            currency=self.currency,
            budget=self.budget,
            attempts=self.attempts,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_schema_group(code: str, label: str) -> SchemaGroup:
    """Starts a schema group in status requested."""
    return SchemaGroup(
        code=code,
        label=label,
        summary="",
        partition="",
        floor_value=0.0,
        contact_email="",
        margin=0.0,
        model_id="",
        currency="",
        budget=0.0,
        attempts=0,
        status=SchemaGroupStatus.REQUESTED,
    )


class SchemaGroupRule(Protocol):
    """A rule a schema group must pass. Check returns its problems, or none."""

    def check(self, item: SchemaGroup) -> list[str]: ...


@dataclass
class SchemaGroupAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: SchemaGroup) -> list[str]:
        value = item.attempts
        if value < self.min or value > self.max:
            return [f"attempts {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SchemaGroupCodeLengthRule:
    max_length: int

    def check(self, item: SchemaGroup) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SchemaGroupPartitionLengthRule:
    max_length: int

    def check(self, item: SchemaGroup) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SchemaGroupSummaryLengthRule:
    max_length: int

    def check(self, item: SchemaGroup) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SchemaGroupBudgetRangeRule:
    min: float
    max: float

    def check(self, item: SchemaGroup) -> list[str]:
        value = item.budget
        problems: list[str] = []
        if value < self.min:
            problems.append(f"budget {value} is below {self.min}")
        if value > self.max:
            problems.append(f"budget {value} is above {self.max}")
        return problems


@dataclass
class SchemaGroupValidator:
    """Runs every rule of a schema group."""

    rules: list[SchemaGroupRule]

    def validate(self, item: SchemaGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SchemaGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SchemaGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_schema_group_validator() -> SchemaGroupValidator:
    return SchemaGroupValidator(
        rules=[SchemaGroupAttemptsRangeRule(min=255, max=3600), SchemaGroupCodeLengthRule(max_length=120), SchemaGroupPartitionLengthRule(max_length=64), SchemaGroupSummaryLengthRule(max_length=32), SchemaGroupBudgetRangeRule(min=8.5, max=4793.2)],
    )


class SchemaGroupStore(Protocol):
    """Keeps schema groups by code."""

    def find(self, code: str) -> SchemaGroup | None: ...

    def save(self, item: SchemaGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SchemaGroup]: ...


@dataclass
class MemorySchemaGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SchemaGroup]
    order: list[str]

    def find(self, code: str) -> SchemaGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SchemaGroup) -> None:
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

    def list(self) -> list[SchemaGroup]:
        out: list[SchemaGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_schema_group_store() -> SchemaGroupStore:
    return MemorySchemaGroupStore(items={}, order=[])


@dataclass
class CachedSchemaGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySchemaGroupStore
    entries: dict[str, SchemaGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SchemaGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SchemaGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SchemaGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SchemaGroup]:
        return self.inner.list()


def new_cached_schema_group_store(inner: MemorySchemaGroupStore, ttl: int, clock: Clock) -> SchemaGroupStore:
    return CachedSchemaGroupStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class SchemaGroupQuery:
    """Selects schema groups. Empty fields match all."""

    label: str
    min_floor_value: float
    statuses: list[str]
    limit: int

    def matches(self, item: SchemaGroup) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.floor_value < self.min_floor_value:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SchemaGroup]) -> list[SchemaGroup]:
        matched: list[SchemaGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_schema_groups(store: SchemaGroupStore, query: SchemaGroupQuery) -> list[SchemaGroup]:
    return query.apply(store.list())


class SchemaGroupAdjuster(Protocol):
    """One step of the schema group calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SchemaGroup, value: float) -> float: ...


@dataclass
class TieredSchemaGroupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SchemaGroup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentSchemaGroupAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SchemaGroup, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SchemaGroupFloorValueOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus floor value times {self.weight}"

    def adjust(self, item: SchemaGroup, value: float) -> float:
        return value + item.floor_value * self.weight


@dataclass
class CapSchemaGroupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SchemaGroup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedSchemaGroupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SchemaGroup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumSchemaGroupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SchemaGroup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class SchemaGroupEngine:
    """Runs the schema group steps in order and keeps a trace of each."""

    steps: list[SchemaGroupAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: SchemaGroup) -> float:
        current = item.weighted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SchemaGroup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_schema_group_engine(flags: Registry) -> SchemaGroupEngine:
    return SchemaGroupEngine(
        steps=[TieredSchemaGroupAdjuster(bounds=[2551.0, 6366.0, 9679.0], rates=[0.95, 1.18, 1.07]), PercentSchemaGroupAdjuster(percent=-15.1), SchemaGroupFloorValueOffsetAdjuster(weight=1.87), CapSchemaGroupAdjuster(cap=31585.0), FlaggedSchemaGroupAdjuster(flags=flags, flag="schema-group-seasonal", percent=-7.8), MinimumSchemaGroupAdjuster(minimum=47.4)],
        trace=[],
        floor=4.1,
        ceiling=45632.6,
    )


def schema_group_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def schema_group_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 63694.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 63694.0:
            break
        spent += amount
        accepted += 1
    return accepted
