"""Classification baselines: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class ClassificationBaselineStatus(StrEnum):
    """Where a classification baseline is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ClassificationBaseline:
    """A classification baseline. Its code is unique within a tenant."""

    code: str
    name: str
    duration_minutes: int
    minimum: float
    accuracy: float
    label: str
    status: ClassificationBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ClassificationBaselineStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ClassificationBaselineStatus) -> bool:
        match self.status:
            case ClassificationBaselineStatus.IDLE:
                match next_:
                    case ClassificationBaselineStatus.WARMING:
                        return True
                return False
            case ClassificationBaselineStatus.WARMING:
                return next_ == ClassificationBaselineStatus.READY
            case ClassificationBaselineStatus.READY:
                match next_:
                    case ClassificationBaselineStatus.DRAINING | ClassificationBaselineStatus.STOPPED:
                        return True
                return False
            case ClassificationBaselineStatus.DRAINING:
                match next_:
                    case ClassificationBaselineStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: ClassificationBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"classification baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.name}"

    def projected_value(self) -> float:
        return round(self.minimum - self.accuracy, 2)

    def copy(self) -> ClassificationBaseline:
        return ClassificationBaseline(
            code=self.code,
            name=self.name,
            duration_minutes=self.duration_minutes,
            minimum=self.minimum,
            accuracy=self.accuracy,
            label=self.label,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_classification_baseline(code: str, name: str) -> ClassificationBaseline:
    """Starts a classification baseline in status idle."""
    return ClassificationBaseline(
        code=code,
        name=name,
        duration_minutes=0,
        minimum=0.0,
        accuracy=0.0,
        label="",
        status=ClassificationBaselineStatus.IDLE,
    )


class ClassificationBaselineRule(Protocol):
    """A rule a classification baseline must pass. Check returns its problems, or none."""

    def check(self, item: ClassificationBaseline) -> list[str]: ...


@dataclass
class ClassificationBaselineAllowedNameRule:
    allowed: list[str]

    def check(self, item: ClassificationBaseline) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is duplicated"]
        return []


@dataclass
class ClassificationBaselineNameLengthRule:
    max_length: int

    def check(self, item: ClassificationBaseline) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ClassificationBaselineLabelLengthRule:
    max_length: int

    def check(self, item: ClassificationBaseline) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ClassificationBaselineValidator:
    """Runs every rule of a classification baseline."""

    rules: list[ClassificationBaselineRule]

    def validate(self, item: ClassificationBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ClassificationBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ClassificationBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_classification_baseline_validator() -> ClassificationBaselineValidator:
    return ClassificationBaselineValidator(
        rules=[ClassificationBaselineAllowedNameRule(allowed=[]), ClassificationBaselineNameLengthRule(max_length=32), ClassificationBaselineLabelLengthRule(max_length=1000)],
    )


class ClassificationBaselineStore(Protocol):
    """Keeps classification baselines by code."""

    def find(self, code: str) -> ClassificationBaseline | None: ...

    def save(self, item: ClassificationBaseline) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ClassificationBaseline]: ...


@dataclass
class MemoryClassificationBaselineStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ClassificationBaseline]
    order: list[str]

    def find(self, code: str) -> ClassificationBaseline | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ClassificationBaseline) -> None:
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

    def list(self) -> list[ClassificationBaseline]:
        out: list[ClassificationBaseline] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_classification_baseline_store() -> ClassificationBaselineStore:
    return MemoryClassificationBaselineStore(items={}, order=[])


@dataclass
class CachedClassificationBaselineStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryClassificationBaselineStore
    entries: dict[str, ClassificationBaseline]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ClassificationBaseline | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ClassificationBaseline | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ClassificationBaseline) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ClassificationBaseline]:
        return self.inner.list()


def new_cached_classification_baseline_store(
    inner: MemoryClassificationBaselineStore,
    ttl: int,
    clock: Clock,
) -> ClassificationBaselineStore:
    return CachedClassificationBaselineStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ClassificationBaselineQuery:
    """Selects classification baselines. Empty fields match all."""

    name: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: ClassificationBaseline) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ClassificationBaseline]) -> list[ClassificationBaseline]:
        matched: list[ClassificationBaseline] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_classification_baselines(
    store: ClassificationBaselineStore,
    query: ClassificationBaselineQuery,
) -> list[ClassificationBaseline]:
    return query.apply(store.list())


@dataclass
class ClassificationBaselineView:
    """How screens and exports show a classification baseline."""

    code: str
    name: str
    duration_minutes: str
    minimum: str
    accuracy: str
    label: str
    status_label: str


def to_classification_baseline_view(item: ClassificationBaseline) -> ClassificationBaselineView:
    return ClassificationBaselineView(
        code=item.code,
        name=truncate(item.name, 40),
        duration_minutes=str(item.duration_minutes),
        minimum=format(item.minimum, ".2f"),
        accuracy=format(item.accuracy, ".2f"),
        label=item.label,
        status_label=f"{item.status}".upper(),
    )


def to_classification_baseline_views(items: list[ClassificationBaseline]) -> list[ClassificationBaselineView]:
    views: list[ClassificationBaselineView] = []
    for item in items:
        views.append(to_classification_baseline_view(item))
    return views


def sum_classification_baseline_view(view: ClassificationBaselineView) -> float:
    parsed_duration_minutes = int(view.duration_minutes)
    parsed_minimum = float(view.minimum)
    parsed_accuracy = float(view.accuracy)
    return float(parsed_duration_minutes) + parsed_minimum + parsed_accuracy


@dataclass
class ClassificationBaselineCoordinator:
    """Moves classification baselines through their life cycle and keeps a journal of what it did."""

    store: ClassificationBaselineStore
    validator: ClassificationBaselineValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"classification baseline {code} not found")
        self.validator.require_valid(item)
        item.move_to(ClassificationBaselineStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"classification baseline {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ClassificationBaselineStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def audit(self, cutoff: int) -> int:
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


def new_classification_baseline_coordinator(
    store: ClassificationBaselineStore,
    clock: Clock,
) -> ClassificationBaselineCoordinator:
    return ClassificationBaselineCoordinator(
        store=store,
        validator=default_classification_baseline_validator(),
        clock=clock,
        journal=[],
    )


def probe_classification_baseline() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("classification-baseline")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_classification_baseline_code(code: str) -> str:
    """Puts a classification baseline code in its canonical CB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CB-"):
        return clean
    return f"CB-{clean.replace(' ', '-')}"


def classification_baseline_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.96
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
