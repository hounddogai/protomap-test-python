"""Classification windows: the record, its validation rules, stores, calculation, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.certification.bundle.certification_bundle import (
    CertificationBundle,
    classify_certification_bundle,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class ClassificationWindowStatus(StrEnum):
    """Where a classification window is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ClassificationWindow:
    """A classification window as the classification team keeps it."""

    code: str
    label: str
    dataset_id: str
    active: bool
    external_ref: str
    partition: str
    updated_at: int
    score: float
    status: ClassificationWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ClassificationWindowStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ClassificationWindowStatus) -> bool:
        match self.status:
            case ClassificationWindowStatus.CREATED:
                return next_ == ClassificationWindowStatus.VALIDATED or next_ == ClassificationWindowStatus.RETIRED
            case ClassificationWindowStatus.VALIDATED:
                match next_:
                    case ClassificationWindowStatus.PUBLISHED | ClassificationWindowStatus.RETIRED:
                        return True
                return False
            case ClassificationWindowStatus.PUBLISHED:
                return next_ == ClassificationWindowStatus.RETIRED
        return False

    def move_to(self, next_: ClassificationWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"classification window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def net_volume(self) -> float:
        return round(self.score + float(self.updated_at), 2)

    def copy(self) -> ClassificationWindow:
        return ClassificationWindow(
            code=self.code,
            label=self.label,
            dataset_id=self.dataset_id,
            active=self.active,
            external_ref=self.external_ref,
            partition=self.partition,
            updated_at=self.updated_at,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_classification_window(code: str, label: str) -> ClassificationWindow:
    """Starts a classification window in status created."""
    return ClassificationWindow(
        code=code,
        label=label,
        dataset_id="",
        active=False,
        external_ref="",
        partition="",
        updated_at=0,
        score=0.0,
        status=ClassificationWindowStatus.CREATED,
    )


class ClassificationWindowRule(Protocol):
    """A rule a classification window must pass. Check returns its problems, or none."""

    def check(self, item: ClassificationWindow) -> list[str]: ...


@dataclass
class ClassificationWindowRequiredCodeRule:
    message: str

    def check(self, item: ClassificationWindow) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ClassificationWindowActiveGuardRule:
    limit: int

    def check(self, item: ClassificationWindow) -> list[str]:
        if item.active and item.updated_at > self.limit:
            return [f"updated at {item.updated_at} exceeds {self.limit} while active"]
        return []


@dataclass
class ClassificationWindowExternalRefLengthRule:
    max_length: int

    def check(self, item: ClassificationWindow) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ClassificationWindowDatasetIdLengthRule:
    max_length: int

    def check(self, item: ClassificationWindow) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ClassificationWindowValidator:
    """Runs every rule of a classification window."""

    rules: list[ClassificationWindowRule]

    def validate(self, item: ClassificationWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ClassificationWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ClassificationWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_classification_window_validator() -> ClassificationWindowValidator:
    return ClassificationWindowValidator(
        rules=[ClassificationWindowRequiredCodeRule(message="classification window needs this field"), ClassificationWindowActiveGuardRule(limit=1000), ClassificationWindowExternalRefLengthRule(max_length=120), ClassificationWindowDatasetIdLengthRule(max_length=80)],
    )


class ClassificationWindowStore(Protocol):
    """Keeps classification windows by code."""

    def find(self, code: str) -> ClassificationWindow | None: ...

    def save(self, item: ClassificationWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ClassificationWindow]: ...


@dataclass
class MemoryClassificationWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ClassificationWindow]
    order: list[str]

    def find(self, code: str) -> ClassificationWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ClassificationWindow) -> None:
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

    def list(self) -> list[ClassificationWindow]:
        out: list[ClassificationWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_classification_window_store() -> ClassificationWindowStore:
    return MemoryClassificationWindowStore(items={}, order=[])


@dataclass
class CachedClassificationWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryClassificationWindowStore
    entries: dict[str, ClassificationWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ClassificationWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ClassificationWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ClassificationWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ClassificationWindow]:
        return self.inner.list()


def new_cached_classification_window_store(
    inner: MemoryClassificationWindowStore,
    ttl: int,
    clock: Clock,
) -> ClassificationWindowStore:
    return CachedClassificationWindowStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ClassificationWindowQuery:
    """Selects classification windows. Empty fields match all."""

    label: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: ClassificationWindow) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ClassificationWindow]) -> list[ClassificationWindow]:
        matched: list[ClassificationWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_classification_windows(
    store: ClassificationWindowStore,
    query: ClassificationWindowQuery,
) -> list[ClassificationWindow]:
    return query.apply(store.list())


class ClassificationWindowFactor(Protocol):
    """One step of the classification window calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ClassificationWindow, value: float) -> float: ...


@dataclass
class RoundingClassificationWindowAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ClassificationWindow, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentClassificationWindowAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ClassificationWindow, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredClassificationWindowAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ClassificationWindow, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LabelClassificationWindowAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: ClassificationWindow, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapClassificationWindowAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ClassificationWindow, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumClassificationWindowAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ClassificationWindow, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ClassificationWindowEngine:
    """Runs the classification window steps in order and keeps a trace of each."""

    steps: list[ClassificationWindowFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ClassificationWindow) -> float:
        current = item.net_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ClassificationWindow]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_classification_window_engine() -> ClassificationWindowEngine:
    return ClassificationWindowEngine(
        steps=[RoundingClassificationWindowAdjuster(step=1.0), PercentClassificationWindowAdjuster(percent=-8.4), TieredClassificationWindowAdjuster(bounds=[653.0, 3150.0], rates=[0.88, 1.06]), LabelClassificationWindowAdjuster(factors={"retail": 0.71, "north": 0.79}), CapClassificationWindowAdjuster(cap=8650.0), MinimumClassificationWindowAdjuster(minimum=31.3)],
        trace=[],
        floor=0.4,
        ceiling=94884.8,
    )


@dataclass
class ClassificationWindowCoordinator:
    """Moves classification windows through their life cycle and keeps a journal of what it did."""

    store: ClassificationWindowStore
    validator: ClassificationWindowValidator
    clock: Clock
    journal: list[str]
    engine: ClassificationWindowEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"classification window {code} not found")
        self.validator.require_valid(item)
        item.move_to(ClassificationWindowStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"classification window {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ClassificationWindowStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"classification window {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_classification_window_coordinator(
    store: ClassificationWindowStore,
    clock: Clock,
) -> ClassificationWindowCoordinator:
    return ClassificationWindowCoordinator(
        store=store,
        validator=default_classification_window_validator(),
        clock=clock,
        journal=[],
        engine=default_classification_window_engine(),
    )


def classification_window_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 46517.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 46517.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_classification_window(score: float) -> str:
    """Names the band a classification window score falls in."""
    if score < 25.2:
        return "low"
    if score < 39.5:
        return "ok"
    if score < 82.8:
        return "medium"
    if score < 99.3:
        return "minimal"
    return "elevated"


def classification_window_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.97
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_certification_bundles_for_window(items: list[CertificationBundle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_classification_windows_from_bundle(items: list[CertificationBundle]) -> list[ClassificationWindow]:
    out: list[ClassificationWindow] = []
    for item in items:
        derived = new_classification_window(item.code + "-plan", item.label())
        out.append(derived)
    return out


def normalize_classification_window(item: ClassificationWindow) -> str:
    return classify_certification_bundle(item.net_volume())
