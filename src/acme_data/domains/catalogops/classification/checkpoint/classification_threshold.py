"""Classification thresholds: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ClassificationThresholdStatus(StrEnum):
    """Where a classification threshold is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ClassificationThreshold:
    """A classification threshold. Its code is unique within a tenant."""

    code: str
    title: str
    notes: str
    description: str
    accuracy: float
    duration_minutes: int
    country: str
    row_count: int
    ends_at: int
    budget: float
    status: ClassificationThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ClassificationThresholdStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ClassificationThresholdStatus) -> bool:
        match self.status:
            case ClassificationThresholdStatus.REQUESTED:
                return next_ == ClassificationThresholdStatus.GRANTED
            case ClassificationThresholdStatus.GRANTED:
                return next_ == ClassificationThresholdStatus.REVOKED or next_ == ClassificationThresholdStatus.EXPIRED
            case ClassificationThresholdStatus.REVOKED:
                match next_:
                    case ClassificationThresholdStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ClassificationThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"classification threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def net_total(self) -> float:
        return round(self.accuracy * self.budget, 2)

    def copy(self) -> ClassificationThreshold:
        return ClassificationThreshold(
            code=self.code,
            title=self.title,
            notes=self.notes,
            description=self.description,
            accuracy=self.accuracy,
            duration_minutes=self.duration_minutes,
            country=self.country,
            row_count=self.row_count,
            ends_at=self.ends_at,
            budget=self.budget,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_classification_threshold(code: str, title: str) -> ClassificationThreshold:
    """Starts a classification threshold in status requested."""
    return ClassificationThreshold(
        code=code,
        title=title,
        notes="",
        description="",
        accuracy=0.0,
        duration_minutes=0,
        country="",
        row_count=0,
        ends_at=0,
        budget=0.0,
        status=ClassificationThresholdStatus.REQUESTED,
    )


class ClassificationThresholdRule(Protocol):
    """A rule a classification threshold must pass. Check returns its problems, or none."""

    def check(self, item: ClassificationThreshold) -> list[str]: ...


@dataclass
class ClassificationThresholdAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: ClassificationThreshold) -> list[str]:
        value = item.accuracy
        problems: list[str] = []
        if value < self.min:
            problems.append(f"accuracy {value} is below {self.min}")
        if value > self.max:
            problems.append(f"accuracy {value} is above {self.max}")
        return problems


@dataclass
class ClassificationThresholdRequiredCodeRule:
    message: str

    def check(self, item: ClassificationThreshold) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ClassificationThresholdRequiredNotesRule:
    message: str

    def check(self, item: ClassificationThreshold) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class ClassificationThresholdEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: ClassificationThreshold) -> list[str]:
        value = item.ends_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ends at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ends at {value} is above {self.max}")
        return problems


@dataclass
class ClassificationThresholdValidator:
    """Runs every rule of a classification threshold."""

    rules: list[ClassificationThresholdRule]

    def validate(self, item: ClassificationThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ClassificationThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ClassificationThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_classification_threshold_validator() -> ClassificationThresholdValidator:
    return ClassificationThresholdValidator(
        rules=[ClassificationThresholdAccuracyRangeRule(min=8.0, max=2592.8), ClassificationThresholdRequiredCodeRule(message="classification threshold needs this field"), ClassificationThresholdRequiredNotesRule(message="classification threshold needs this field"), ClassificationThresholdEndsAtRangeRule(min=16, max=255)],
    )


class ClassificationThresholdStore(Protocol):
    """Keeps classification thresholds by code."""

    def find(self, code: str) -> ClassificationThreshold | None: ...

    def save(self, item: ClassificationThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ClassificationThreshold]: ...


@dataclass
class MemoryClassificationThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ClassificationThreshold]
    order: list[str]

    def find(self, code: str) -> ClassificationThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ClassificationThreshold) -> None:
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

    def list(self) -> list[ClassificationThreshold]:
        out: list[ClassificationThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_classification_threshold_store() -> ClassificationThresholdStore:
    return MemoryClassificationThresholdStore(items={}, order=[])


@dataclass
class CachedClassificationThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryClassificationThresholdStore
    entries: dict[str, ClassificationThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ClassificationThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ClassificationThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ClassificationThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ClassificationThreshold]:
        return self.inner.list()


def new_cached_classification_threshold_store(
    inner: MemoryClassificationThresholdStore,
    ttl: int,
    clock: Clock,
) -> ClassificationThresholdStore:
    return CachedClassificationThresholdStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ClassificationThresholdQuery:
    """Selects classification thresholds. Empty fields match all."""

    country: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: ClassificationThreshold) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ClassificationThreshold]) -> list[ClassificationThreshold]:
        matched: list[ClassificationThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_classification_thresholds(
    store: ClassificationThresholdStore,
    query: ClassificationThresholdQuery,
) -> list[ClassificationThreshold]:
    return query.apply(store.list())


class ClassificationThresholdFactor(Protocol):
    """One step of the classification threshold calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ClassificationThreshold, value: float) -> float: ...


@dataclass
class TieredClassificationThresholdAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ClassificationThreshold, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingClassificationThresholdAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ClassificationThreshold, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CountryClassificationThresholdAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: ClassificationThreshold, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumClassificationThresholdAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ClassificationThreshold, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapClassificationThresholdAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ClassificationThreshold, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentClassificationThresholdAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ClassificationThreshold, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ClassificationThresholdEngine:
    """Runs the classification threshold steps in order and keeps a trace of each."""

    steps: list[ClassificationThresholdFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ClassificationThreshold) -> float:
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

    def evaluate_all(self, items: list[ClassificationThreshold]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_classification_threshold_engine() -> ClassificationThresholdEngine:
    return ClassificationThresholdEngine(
        steps=[TieredClassificationThresholdAdjuster(bounds=[1347.0, 4501.0, 6916.0], rates=[1.05, 1.12, 1.07]), RoundingClassificationThresholdAdjuster(step=5.0), CountryClassificationThresholdAdjuster(factors={"retail": 1.0}), MinimumClassificationThresholdAdjuster(minimum=32.1), CapClassificationThresholdAdjuster(cap=9248.0), PercentClassificationThresholdAdjuster(percent=-19.9)],
        trace=[],
        floor=4.8,
        ceiling=22678.6,
    )


@dataclass
class ClassificationThresholdView:
    """How screens and exports show a classification threshold."""

    code: str
    title: str
    notes: str
    description: str
    accuracy_text: str
    duration_minutes: str
    country: str
    row_count: str
    ends_at: str
    budget_text: str
    status_label: str


def to_classification_threshold_view(item: ClassificationThreshold) -> ClassificationThresholdView:
    return ClassificationThresholdView(
        code=item.code,
        title=truncate(item.title, 64),
        notes=item.notes,
        description=item.description,
        accuracy_text=format(item.accuracy, ".2f"),
        duration_minutes=str(item.duration_minutes),
        country=item.country,
        row_count=str(item.row_count),
        ends_at=str(item.ends_at),
        budget_text=format(item.budget, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_classification_threshold_views(items: list[ClassificationThreshold]) -> list[ClassificationThresholdView]:
    views: list[ClassificationThresholdView] = []
    for item in items:
        views.append(to_classification_threshold_view(item))
    return views


def sum_classification_threshold_view(view: ClassificationThresholdView) -> float:
    parsed_accuracy = float(view.accuracy_text)
    parsed_duration_minutes = int(view.duration_minutes)
    parsed_row_count = int(view.row_count)
    return parsed_accuracy + float(parsed_duration_minutes) + float(parsed_row_count)


@dataclass
class ClassificationThresholdReport:
    """Totals of classification thresholds by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_classification_threshold_report(
    title: str,
    items: list[ClassificationThreshold],
    clock: Clock,
) -> ClassificationThresholdReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_total()
        counts[key] = counts.get(key, 0) + 1
    return ClassificationThresholdReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ClassificationThresholdManager:
    """Moves classification thresholds through their life cycle and keeps a journal of what it did."""

    store: ClassificationThresholdStore
    validator: ClassificationThresholdValidator
    clock: Clock
    journal: list[str]
    engine: ClassificationThresholdEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"classification threshold {code} not found")
        self.validator.require_valid(item)
        item.move_to(ClassificationThresholdStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"classification threshold {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ClassificationThresholdStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"classification threshold {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_classification_threshold_manager(
    store: ClassificationThresholdStore,
    clock: Clock,
) -> ClassificationThresholdManager:
    return ClassificationThresholdManager(
        store=store,
        validator=default_classification_threshold_validator(),
        clock=clock,
        journal=[],
        engine=default_classification_threshold_engine(),
    )


def classification_threshold_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def classify_classification_threshold(score: float) -> str:
    """Names the band a classification threshold score falls in."""
    if score < 58.9:
        return "low"
    if score < 91.3:
        return "critical"
    if score < 92.9:
        return "minimal"
    if score < 94.9:
        return "medium"
    return "elevated"


def classification_threshold_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 31623.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 31623.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_classification_threshold_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
