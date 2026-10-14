"""Classification allocations: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class ClassificationAllocationStatus(StrEnum):
    """Where a classification allocation is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ClassificationAllocation:
    """The record of a classification allocation and its current status."""

    code: str
    label: str
    attributes: dict[str, str]
    sequence: int
    version: int
    status: ClassificationAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ClassificationAllocationStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ClassificationAllocationStatus) -> bool:
        match self.status:
            case ClassificationAllocationStatus.PROPOSED:
                return next_ == ClassificationAllocationStatus.APPROVED or next_ == ClassificationAllocationStatus.WITHDRAWN
            case ClassificationAllocationStatus.APPROVED:
                return next_ == ClassificationAllocationStatus.REJECTED or next_ == ClassificationAllocationStatus.WITHDRAWN
            case ClassificationAllocationStatus.REJECTED:
                match next_:
                    case ClassificationAllocationStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: ClassificationAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"classification allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{'classification allocation'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def effective_exposure(self) -> float:
        return round(float(self.version) + float(self.sequence), 2)

    def copy(self) -> ClassificationAllocation:
        return ClassificationAllocation(
            code=self.code,
            label=self.label,
            attributes=self.attributes,
            sequence=self.sequence,
            version=self.version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_classification_allocation(code: str, label: str) -> ClassificationAllocation:
    """Starts a classification allocation in status proposed."""
    return ClassificationAllocation(
        code=code,
        label=label,
        attributes={},
        sequence=0,
        version=0,
        status=ClassificationAllocationStatus.PROPOSED,
    )


class ClassificationAllocationRule(Protocol):
    """A rule a classification allocation must pass. Check returns its problems, or none."""

    def check(self, item: ClassificationAllocation) -> list[str]: ...


@dataclass
class ClassificationAllocationVersionRangeRule:
    min: int
    max: int

    def check(self, item: ClassificationAllocation) -> list[str]:
        value = item.version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"version {value} is above {self.max}")
        return problems


@dataclass
class ClassificationAllocationRequiredLabelRule:
    message: str

    def check(self, item: ClassificationAllocation) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ClassificationAllocationRequiredCodeRule:
    message: str

    def check(self, item: ClassificationAllocation) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ClassificationAllocationLabelLengthRule:
    max_length: int

    def check(self, item: ClassificationAllocation) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ClassificationAllocationValidator:
    """Runs every rule of a classification allocation."""

    rules: list[ClassificationAllocationRule]

    def validate(self, item: ClassificationAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ClassificationAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ClassificationAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_classification_allocation_validator() -> ClassificationAllocationValidator:
    return ClassificationAllocationValidator(
        rules=[ClassificationAllocationVersionRangeRule(min=64, max=120), ClassificationAllocationRequiredLabelRule(message="classification allocation needs an entry"), ClassificationAllocationRequiredCodeRule(message="classification allocation needs this field"), ClassificationAllocationLabelLengthRule(max_length=3600)],
    )


class ClassificationAllocationStore(Protocol):
    """Keeps classification allocations by code."""

    def find(self, code: str) -> ClassificationAllocation | None: ...

    def save(self, item: ClassificationAllocation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ClassificationAllocation]: ...


@dataclass
class MemoryClassificationAllocationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ClassificationAllocation]
    order: list[str]

    def find(self, code: str) -> ClassificationAllocation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ClassificationAllocation) -> None:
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

    def list(self) -> list[ClassificationAllocation]:
        out: list[ClassificationAllocation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_classification_allocation_store() -> ClassificationAllocationStore:
    return MemoryClassificationAllocationStore(items={}, order=[])


@dataclass
class CachedClassificationAllocationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryClassificationAllocationStore
    entries: dict[str, ClassificationAllocation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ClassificationAllocation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ClassificationAllocation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ClassificationAllocation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ClassificationAllocation]:
        return self.inner.list()


def new_cached_classification_allocation_store(
    inner: MemoryClassificationAllocationStore,
    ttl: int,
    clock: Clock,
) -> ClassificationAllocationStore:
    return CachedClassificationAllocationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ClassificationAllocationQuery:
    """Selects classification allocations. Empty fields match all."""

    label: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: ClassificationAllocation) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ClassificationAllocation]) -> list[ClassificationAllocation]:
        matched: list[ClassificationAllocation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_classification_allocations(
    store: ClassificationAllocationStore,
    query: ClassificationAllocationQuery,
) -> list[ClassificationAllocation]:
    return query.apply(store.list())


class ClassificationAllocationStep(Protocol):
    """One step of the classification allocation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ClassificationAllocation, value: float) -> float: ...


@dataclass
class FlaggedClassificationAllocationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ClassificationAllocation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingClassificationAllocationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ClassificationAllocation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapClassificationAllocationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ClassificationAllocation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentClassificationAllocationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ClassificationAllocation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ClassificationAllocationVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus version times {self.weight}"

    def adjust(self, item: ClassificationAllocation, value: float) -> float:
        return value + float(item.version) * self.weight


@dataclass
class ClassificationAllocationEngine:
    """Runs the classification allocation steps in order and keeps a trace of each."""

    steps: list[ClassificationAllocationStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ClassificationAllocation) -> float:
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

    def evaluate_all(self, items: list[ClassificationAllocation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_classification_allocation_engine(flags: Registry) -> ClassificationAllocationEngine:
    return ClassificationAllocationEngine(
        steps=[FlaggedClassificationAllocationAdjuster(flags=flags, flag="classification-allocation-primary", percent=5.1), RoundingClassificationAllocationAdjuster(step=1.0), CapClassificationAllocationAdjuster(cap=18117.0), PercentClassificationAllocationAdjuster(percent=-15.4), ClassificationAllocationVersionOffsetAdjuster(weight=0.45)],
        trace=[],
        floor=3.4,
        ceiling=64677.2,
    )


@dataclass
class ClassificationAllocationView:
    """How screens and exports show a classification allocation."""

    code: str
    label: str
    sequence: str
    version: str
    status_label: str


def to_classification_allocation_view(item: ClassificationAllocation) -> ClassificationAllocationView:
    return ClassificationAllocationView(
        code=item.code,
        label=item.label,
        sequence=str(item.sequence),
        version=str(item.version),
        status_label=f"{item.status}".upper(),
    )


def to_classification_allocation_views(items: list[ClassificationAllocation]) -> list[ClassificationAllocationView]:
    views: list[ClassificationAllocationView] = []
    for item in items:
        views.append(to_classification_allocation_view(item))
    return views


def sum_classification_allocation_view(view: ClassificationAllocationView) -> float:
    parsed_sequence = int(view.sequence)
    parsed_version = int(view.version)
    return float(parsed_sequence) + float(parsed_version)


@dataclass
class ClassificationAllocationWorkflow:
    """Moves classification allocations through their life cycle and keeps a journal of what it did."""

    store: ClassificationAllocationStore
    validator: ClassificationAllocationValidator
    clock: Clock
    journal: list[str]
    engine: ClassificationAllocationEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"classification allocation {code} not found")
        self.validator.require_valid(item)
        item.move_to(ClassificationAllocationStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"classification allocation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ClassificationAllocationStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"classification allocation {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_classification_allocation_workflow(
    store: ClassificationAllocationStore,
    clock: Clock,
    flags: Registry,
) -> ClassificationAllocationWorkflow:
    return ClassificationAllocationWorkflow(
        store=store,
        validator=default_classification_allocation_validator(),
        clock=clock,
        journal=[],
        engine=default_classification_allocation_engine(flags),
    )


def classification_allocation_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def classify_classification_allocation(score: float) -> str:
    """Names the band a classification allocation score falls in."""
    if score < 6.4:
        return "low"
    if score < 14.7:
        return "critical"
    if score < 58.4:
        return "medium"
    if score < 65.9:
        return "ok"
    return "high"


def merge_classification_allocation_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_classification_allocation_code(code: str) -> str:
    """Puts a classification allocation code in its canonical CA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CA-"):
        return clean
    return f"CA-{clean.replace(' ', '-')}"
