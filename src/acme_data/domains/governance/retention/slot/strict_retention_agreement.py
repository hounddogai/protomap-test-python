"""Strict retention agreements: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class StrictRetentionAgreementStatus(StrEnum):
    """Where a strict retention agreement is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class StrictRetentionAgreement:
    """The record of a strict retention agreement and its current status."""

    code: str
    name: str
    ceiling: float
    created_at: int
    column: str
    job_id: str
    category: str
    description: str
    status: StrictRetentionAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictRetentionAgreementStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: StrictRetentionAgreementStatus) -> bool:
        match self.status:
            case StrictRetentionAgreementStatus.PLANNED:
                return next_ == StrictRetentionAgreementStatus.COMPLETED or next_ == StrictRetentionAgreementStatus.CANCELLED
            case StrictRetentionAgreementStatus.SCHEDULED:
                match next_:
                    case StrictRetentionAgreementStatus.IN_PROGRESS | StrictRetentionAgreementStatus.COMPLETED:
                        return True
                return False
            case StrictRetentionAgreementStatus.IN_PROGRESS:
                match next_:
                    case StrictRetentionAgreementStatus.COMPLETED | StrictRetentionAgreementStatus.CANCELLED:
                        return True
                return False
            case StrictRetentionAgreementStatus.COMPLETED:
                match next_:
                    case StrictRetentionAgreementStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: StrictRetentionAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict retention agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def weighted_total(self) -> float:
        return round(float(self.created_at) * self.ceiling, 2)

    def copy(self) -> StrictRetentionAgreement:
        return StrictRetentionAgreement(
            code=self.code,
            name=self.name,
            ceiling=self.ceiling,
            created_at=self.created_at,
            column=self.column,
            job_id=self.job_id,
            category=self.category,
            description=self.description,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_strict_retention_agreement(code: str, name: str) -> StrictRetentionAgreement:
    """Starts a strict retention agreement in status planned."""
    return StrictRetentionAgreement(
        code=code,
        name=name,
        ceiling=0.0,
        created_at=0,
        column="",
        job_id="",
        category="",
        description="",
        status=StrictRetentionAgreementStatus.PLANNED,
    )


class StrictRetentionAgreementRule(Protocol):
    """A rule a strict retention agreement must pass. Check returns its problems, or none."""

    def check(self, item: StrictRetentionAgreement) -> list[str]: ...


@dataclass
class StrictRetentionAgreementJobIdLengthRule:
    max_length: int

    def check(self, item: StrictRetentionAgreement) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictRetentionAgreementCeilingRangeRule:
    min: float
    max: float

    def check(self, item: StrictRetentionAgreement) -> list[str]:
        value = item.ceiling
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ceiling {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ceiling {value} is above {self.max}")
        return problems


@dataclass
class StrictRetentionAgreementNameLengthRule:
    max_length: int

    def check(self, item: StrictRetentionAgreement) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictRetentionAgreementRequiredJobIdRule:
    message: str

    def check(self, item: StrictRetentionAgreement) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictRetentionAgreementRequiredCodeRule:
    message: str

    def check(self, item: StrictRetentionAgreement) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictRetentionAgreementRequiredColumnRule:
    message: str

    def check(self, item: StrictRetentionAgreement) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictRetentionAgreementValidator:
    """Runs every rule of a strict retention agreement."""

    rules: list[StrictRetentionAgreementRule]

    def validate(self, item: StrictRetentionAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StrictRetentionAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictRetentionAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_retention_agreement_validator() -> StrictRetentionAgreementValidator:
    return StrictRetentionAgreementValidator(
        rules=[StrictRetentionAgreementJobIdLengthRule(max_length=80), StrictRetentionAgreementCeilingRangeRule(min=3.4, max=4653.2), StrictRetentionAgreementNameLengthRule(max_length=3600), StrictRetentionAgreementRequiredJobIdRule(message="strict retention agreement needs this field"), StrictRetentionAgreementRequiredCodeRule(message="strict retention agreement needs this field"), StrictRetentionAgreementRequiredColumnRule(message="strict retention agreement needs this field")],
    )


class StrictRetentionAgreementStore(Protocol):
    """Keeps strict retention agreements by code."""

    def find(self, code: str) -> StrictRetentionAgreement | None: ...

    def save(self, item: StrictRetentionAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictRetentionAgreement]: ...


@dataclass
class MemoryStrictRetentionAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictRetentionAgreement]
    order: list[str]

    def find(self, code: str) -> StrictRetentionAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictRetentionAgreement) -> None:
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

    def list(self) -> list[StrictRetentionAgreement]:
        out: list[StrictRetentionAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_retention_agreement_store() -> StrictRetentionAgreementStore:
    return MemoryStrictRetentionAgreementStore(items={}, order=[])


@dataclass
class CachedStrictRetentionAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictRetentionAgreementStore
    entries: dict[str, StrictRetentionAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictRetentionAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictRetentionAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictRetentionAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictRetentionAgreement]:
        return self.inner.list()


def new_cached_strict_retention_agreement_store(
    inner: MemoryStrictRetentionAgreementStore,
    ttl: int,
    clock: Clock,
) -> StrictRetentionAgreementStore:
    return CachedStrictRetentionAgreementStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictRetentionAgreementQuery:
    """Selects strict retention agreements. Empty fields match all."""

    category: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: StrictRetentionAgreement) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictRetentionAgreement]) -> list[StrictRetentionAgreement]:
        matched: list[StrictRetentionAgreement] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_retention_agreements(
    store: StrictRetentionAgreementStore,
    query: StrictRetentionAgreementQuery,
) -> list[StrictRetentionAgreement]:
    return query.apply(store.list())


class StrictRetentionAgreementFactor(Protocol):
    """One step of the strict retention agreement calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictRetentionAgreement, value: float) -> float: ...


@dataclass
class StrictRetentionAgreementCreatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus created at times {self.weight}"

    def adjust(self, item: StrictRetentionAgreement, value: float) -> float:
        return value + float(item.created_at) * self.weight


@dataclass
class TieredStrictRetentionAgreementAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StrictRetentionAgreement, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingStrictRetentionAgreementAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StrictRetentionAgreement, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumStrictRetentionAgreementAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StrictRetentionAgreement, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapStrictRetentionAgreementAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StrictRetentionAgreement, value: float) -> float:
        return min(value, self.cap)


@dataclass
class StrictRetentionAgreementEngine:
    """Runs the strict retention agreement steps in order and keeps a trace of each."""

    steps: list[StrictRetentionAgreementFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: StrictRetentionAgreement) -> float:
        current = item.weighted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StrictRetentionAgreement]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_strict_retention_agreement_engine() -> StrictRetentionAgreementEngine:
    return StrictRetentionAgreementEngine(
        steps=[StrictRetentionAgreementCreatedAtOffsetAdjuster(weight=0.99), TieredStrictRetentionAgreementAdjuster(bounds=[41.0, 3364.0, 3854.0, 4907.0], rates=[1.0, 0.91, 1.02, 1.1]), RoundingStrictRetentionAgreementAdjuster(step=1.0), MinimumStrictRetentionAgreementAdjuster(minimum=20.3), CapStrictRetentionAgreementAdjuster(cap=4042.0)],
        trace=[],
        floor=0.1,
        ceiling=8949.7,
    )


@dataclass
class StrictRetentionAgreementView:
    """How screens and exports show a strict retention agreement."""

    code_text: str
    name: str
    ceiling: str
    created_at: str
    column: str
    job_id: str
    category: str
    description: str
    status_label: str


def to_strict_retention_agreement_view(item: StrictRetentionAgreement) -> StrictRetentionAgreementView:
    return StrictRetentionAgreementView(
        code_text=item.code,
        name=truncate(item.name, 40),
        ceiling=format(item.ceiling, ".2f"),
        created_at=str(item.created_at),
        column=item.column,
        job_id=item.job_id,
        category=truncate(item.category, 64),
        description=item.description,
        status_label=f"{item.status}".upper(),
    )


def to_strict_retention_agreement_views(
    items: list[StrictRetentionAgreement],
) -> list[StrictRetentionAgreementView]:
    views: list[StrictRetentionAgreementView] = []
    for item in items:
        views.append(to_strict_retention_agreement_view(item))
    return views


def sum_strict_retention_agreement_view(view: StrictRetentionAgreementView) -> float:
    parsed_ceiling = float(view.ceiling)
    parsed_created_at = int(view.created_at)
    return parsed_ceiling + float(parsed_created_at)


@dataclass
class StrictRetentionAgreementCoordinator:
    """Moves strict retention agreements through their life cycle and keeps a journal of what it did."""

    store: StrictRetentionAgreementStore
    validator: StrictRetentionAgreementValidator
    clock: Clock
    journal: list[str]
    engine: StrictRetentionAgreementEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict retention agreement {code} not found")
        self.validator.require_valid(item)
        item.move_to(StrictRetentionAgreementStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict retention agreement {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StrictRetentionAgreementStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict retention agreement {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_strict_retention_agreement_coordinator(
    store: StrictRetentionAgreementStore,
    clock: Clock,
) -> StrictRetentionAgreementCoordinator:
    return StrictRetentionAgreementCoordinator(
        store=store,
        validator=default_strict_retention_agreement_validator(),
        clock=clock,
        journal=[],
        engine=default_strict_retention_agreement_engine(),
    )


def strict_retention_agreement_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.95
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_strict_retention_agreement_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
