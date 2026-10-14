"""Classification batches: the record, its validation rules, stores, calculation, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.domain.exception.primary_domain_group import PrimaryDomainGroup
from acme_data.domains.catalogops.domain.exception.weighted_domain_adjustment import (
    weighted_domain_adjustment_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ClassificationBatchStatus(StrEnum):
    """Where a classification batch is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ClassificationBatch:
    """The record of a classification batch and its current status."""

    code: str
    title: str
    margin: float
    notes: str
    category: str
    retries: int
    maximum: float
    threshold: float
    revision: int
    description: str
    status: ClassificationBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ClassificationBatchStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ClassificationBatchStatus) -> bool:
        match self.status:
            case ClassificationBatchStatus.REQUESTED:
                return next_ == ClassificationBatchStatus.GRANTED or next_ == ClassificationBatchStatus.REVOKED
            case ClassificationBatchStatus.GRANTED:
                return next_ == ClassificationBatchStatus.EXPIRED
            case ClassificationBatchStatus.REVOKED:
                match next_:
                    case ClassificationBatchStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ClassificationBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"classification batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{'classification batch'} {self.code}"

    def net_value(self) -> float:
        return round(self.margin - self.maximum, 2)

    def copy(self) -> ClassificationBatch:
        return ClassificationBatch(
            code=self.code,
            title=self.title,
            margin=self.margin,
            notes=self.notes,
            category=self.category,
            retries=self.retries,
            maximum=self.maximum,
            threshold=self.threshold,
            revision=self.revision,
            description=self.description,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_classification_batch(code: str, title: str) -> ClassificationBatch:
    """Starts a classification batch in status requested."""
    return ClassificationBatch(
        code=code,
        title=title,
        margin=0.0,
        notes="",
        category="",
        retries=0,
        maximum=0.0,
        threshold=0.0,
        revision=0,
        description="",
        status=ClassificationBatchStatus.REQUESTED,
    )


class ClassificationBatchRule(Protocol):
    """A rule a classification batch must pass. Check returns its problems, or none."""

    def check(self, item: ClassificationBatch) -> list[str]: ...


@dataclass
class ClassificationBatchRequiredNotesRule:
    message: str

    def check(self, item: ClassificationBatch) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class ClassificationBatchTitleLengthRule:
    max_length: int

    def check(self, item: ClassificationBatch) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ClassificationBatchAllowedTitleRule:
    allowed: list[str]

    def check(self, item: ClassificationBatch) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is inconsistent"]
        return []


@dataclass
class ClassificationBatchNotesLengthRule:
    max_length: int

    def check(self, item: ClassificationBatch) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ClassificationBatchRequiredCodeRule:
    message: str

    def check(self, item: ClassificationBatch) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ClassificationBatchRequiredCategoryRule:
    message: str

    def check(self, item: ClassificationBatch) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class ClassificationBatchValidator:
    """Runs every rule of a classification batch."""

    rules: list[ClassificationBatchRule]

    def validate(self, item: ClassificationBatch) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ClassificationBatch) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ClassificationBatch]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_classification_batch_validator() -> ClassificationBatchValidator:
    return ClassificationBatchValidator(
        rules=[ClassificationBatchRequiredNotesRule(message="classification batch needs this field"), ClassificationBatchTitleLengthRule(max_length=64), ClassificationBatchAllowedTitleRule(allowed=[]), ClassificationBatchNotesLengthRule(max_length=120), ClassificationBatchRequiredCodeRule(message="classification batch needs this field"), ClassificationBatchRequiredCategoryRule(message="classification batch needs a value")],
    )


class ClassificationBatchStore(Protocol):
    """Keeps classification batches by code."""

    def find(self, code: str) -> ClassificationBatch | None: ...

    def save(self, item: ClassificationBatch) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ClassificationBatch]: ...


@dataclass
class MemoryClassificationBatchStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ClassificationBatch]
    order: list[str]

    def find(self, code: str) -> ClassificationBatch | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ClassificationBatch) -> None:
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

    def list(self) -> list[ClassificationBatch]:
        out: list[ClassificationBatch] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_classification_batch_store() -> ClassificationBatchStore:
    return MemoryClassificationBatchStore(items={}, order=[])


@dataclass
class CachedClassificationBatchStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryClassificationBatchStore
    entries: dict[str, ClassificationBatch]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ClassificationBatch | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ClassificationBatch | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ClassificationBatch) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ClassificationBatch]:
        return self.inner.list()


def new_cached_classification_batch_store(
    inner: MemoryClassificationBatchStore,
    ttl: int,
    clock: Clock,
) -> ClassificationBatchStore:
    return CachedClassificationBatchStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ClassificationBatchQuery:
    """Selects classification batches. Empty fields match all."""

    category: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: ClassificationBatch) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ClassificationBatch]) -> list[ClassificationBatch]:
        matched: list[ClassificationBatch] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_classification_batches(
    store: ClassificationBatchStore,
    query: ClassificationBatchQuery,
) -> list[ClassificationBatch]:
    return query.apply(store.list())


class ClassificationBatchAdjuster(Protocol):
    """One step of the classification batch calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ClassificationBatch, value: float) -> float: ...


@dataclass
class FlaggedClassificationBatchAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ClassificationBatch, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentClassificationBatchAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ClassificationBatch, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CategoryClassificationBatchAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: ClassificationBatch, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapClassificationBatchAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ClassificationBatch, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredClassificationBatchAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ClassificationBatch, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ClassificationBatchRevisionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus revision times {self.weight}"

    def adjust(self, item: ClassificationBatch, value: float) -> float:
        return value + float(item.revision) * self.weight


@dataclass
class ClassificationBatchEngine:
    """Runs the classification batch steps in order and keeps a trace of each."""

    steps: list[ClassificationBatchAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ClassificationBatch) -> float:
        current = item.net_value()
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

    def evaluate_all(self, items: list[ClassificationBatch]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_classification_batch_engine(flags: Registry) -> ClassificationBatchEngine:
    return ClassificationBatchEngine(
        steps=[FlaggedClassificationBatchAdjuster(flags=flags, flag="classification-batch-primary", percent=-5.1), PercentClassificationBatchAdjuster(percent=-10.3), CategoryClassificationBatchAdjuster(factors={"west": 0.9, "north": 1.27}), CapClassificationBatchAdjuster(cap=32377.0), TieredClassificationBatchAdjuster(bounds=[258.0, 462.0, 1893.0, 4650.0], rates=[1.08, 0.84, 0.94, 0.99]), ClassificationBatchRevisionOffsetAdjuster(weight=1.07)],
        trace=[],
        floor=0.9,
        ceiling=46563.4,
    )


def probe_classification_batch() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("classification-batch")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def classification_batch_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 92560.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 92560.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_primary_domain_groups_for_batch(items: list[PrimaryDomainGroup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_exposure()
    return totals


def derive_classification_batches_from_group(items: list[PrimaryDomainGroup]) -> list[ClassificationBatch]:
    out: list[ClassificationBatch] = []
    for item in items:
        derived = new_classification_batch(item.code + "-copy", item.label())
        out.append(derived)
    return out


def derive_classification_batch(item: ClassificationBatch) -> str:
    return weighted_domain_adjustment_bucket(item.net_value())
