"""Notebook thresholds: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class NotebookThresholdStatus(StrEnum):
    """Where a notebook threshold is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class NotebookThreshold:
    """One notebook threshold, with what the planners need to act on it."""

    code: str
    name: str
    sample_rate: float
    unit: str
    row_count: int
    status: NotebookThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case NotebookThresholdStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: NotebookThresholdStatus) -> bool:
        match self.status:
            case NotebookThresholdStatus.OPEN:
                return next_ == NotebookThresholdStatus.REOPENED or next_ == NotebookThresholdStatus.ARCHIVED
            case NotebookThresholdStatus.IN_REVIEW:
                match next_:
                    case NotebookThresholdStatus.RESOLVED | NotebookThresholdStatus.ARCHIVED:
                        return True
                return False
            case NotebookThresholdStatus.RESOLVED:
                match next_:
                    case NotebookThresholdStatus.ARCHIVED:
                        return True
                return False
            case NotebookThresholdStatus.REOPENED:
                return next_ == NotebookThresholdStatus.ARCHIVED
        return False

    def move_to(self, next_: NotebookThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"notebook threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'notebook threshold'} {self.code}"

    def adjusted_volume(self) -> float:
        return round(self.sample_rate + float(self.row_count), 2)

    def copy(self) -> NotebookThreshold:
        return NotebookThreshold(
            code=self.code,
            name=self.name,
            sample_rate=self.sample_rate,
            unit=self.unit,
            row_count=self.row_count,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_notebook_threshold(code: str, name: str) -> NotebookThreshold:
    """Starts a notebook threshold in status open."""
    return NotebookThreshold(
        code=code,
        name=name,
        sample_rate=0.0,
        unit="",
        row_count=0,
        status=NotebookThresholdStatus.OPEN,
    )


class NotebookThresholdRule(Protocol):
    """A rule a notebook threshold must pass. Check returns its problems, or none."""

    def check(self, item: NotebookThreshold) -> list[str]: ...


@dataclass
class NotebookThresholdCodeLengthRule:
    max_length: int

    def check(self, item: NotebookThreshold) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class NotebookThresholdCodePrefixRule:
    prefix: str

    def check(self, item: NotebookThreshold) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class NotebookThresholdNameLengthRule:
    max_length: int

    def check(self, item: NotebookThreshold) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class NotebookThresholdRequiredUnitRule:
    message: str

    def check(self, item: NotebookThreshold) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class NotebookThresholdRowCountRangeRule:
    min: int
    max: int

    def check(self, item: NotebookThreshold) -> list[str]:
        value = item.row_count
        problems: list[str] = []
        if value < self.min:
            problems.append(f"row count {value} is below {self.min}")
        if value > self.max:
            problems.append(f"row count {value} is above {self.max}")
        return problems


@dataclass
class NotebookThresholdValidator:
    """Runs every rule of a notebook threshold."""

    rules: list[NotebookThresholdRule]

    def validate(self, item: NotebookThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: NotebookThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[NotebookThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_notebook_threshold_validator() -> NotebookThresholdValidator:
    return NotebookThresholdValidator(
        rules=[NotebookThresholdCodeLengthRule(max_length=3600), NotebookThresholdCodePrefixRule(prefix="Q"), NotebookThresholdNameLengthRule(max_length=64), NotebookThresholdRequiredUnitRule(message="notebook threshold needs an entry"), NotebookThresholdRowCountRangeRule(min=64, max=1000)],
    )


class NotebookThresholdStore(Protocol):
    """Keeps notebook thresholds by code."""

    def find(self, code: str) -> NotebookThreshold | None: ...

    def save(self, item: NotebookThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[NotebookThreshold]: ...


@dataclass
class MemoryNotebookThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, NotebookThreshold]
    order: list[str]

    def find(self, code: str) -> NotebookThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: NotebookThreshold) -> None:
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

    def list(self) -> list[NotebookThreshold]:
        out: list[NotebookThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_notebook_threshold_store() -> NotebookThresholdStore:
    return MemoryNotebookThresholdStore(items={}, order=[])


@dataclass
class CachedNotebookThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryNotebookThresholdStore
    entries: dict[str, NotebookThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> NotebookThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> NotebookThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: NotebookThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[NotebookThreshold]:
        return self.inner.list()


def new_cached_notebook_threshold_store(
    inner: MemoryNotebookThresholdStore,
    ttl: int,
    clock: Clock,
) -> NotebookThresholdStore:
    return CachedNotebookThresholdStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class NotebookThresholdQuery:
    """Selects notebook thresholds. Empty fields match all."""

    unit: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: NotebookThreshold) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[NotebookThreshold]) -> list[NotebookThreshold]:
        matched: list[NotebookThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_notebook_thresholds(
    store: NotebookThresholdStore,
    query: NotebookThresholdQuery,
) -> list[NotebookThreshold]:
    return query.apply(store.list())


class NotebookThresholdModifier(Protocol):
    """One step of the notebook threshold calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: NotebookThreshold, value: float) -> float: ...


@dataclass
class NotebookThresholdRowCountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus row count times {self.weight}"

    def adjust(self, item: NotebookThreshold, value: float) -> float:
        return value + float(item.row_count) * self.weight


@dataclass
class CapNotebookThresholdAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: NotebookThreshold, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentNotebookThresholdAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: NotebookThreshold, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class UnitNotebookThresholdAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: NotebookThreshold, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumNotebookThresholdAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: NotebookThreshold, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredNotebookThresholdAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: NotebookThreshold, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class NotebookThresholdEngine:
    """Runs the notebook threshold steps in order and keeps a trace of each."""

    steps: list[NotebookThresholdModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: NotebookThreshold) -> float:
        current = item.adjusted_volume()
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

    def evaluate_all(self, items: list[NotebookThreshold]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_notebook_threshold_engine() -> NotebookThresholdEngine:
    return NotebookThresholdEngine(
        steps=[NotebookThresholdRowCountOffsetAdjuster(weight=1.05), CapNotebookThresholdAdjuster(cap=33979.0), PercentNotebookThresholdAdjuster(percent=-13.9), UnitNotebookThresholdAdjuster(factors={"retail": 0.85}), MinimumNotebookThresholdAdjuster(minimum=9.6), TieredNotebookThresholdAdjuster(bounds=[532.0, 5324.0, 9755.0], rates=[0.9, 1.08, 0.82])],
        trace=[],
        floor=2.8,
        ceiling=46599.8,
    )


@dataclass
class NotebookThresholdView:
    """How screens and exports show a notebook threshold."""

    code: str
    name_text: str
    sample_rate: str
    unit_text: str
    row_count: str
    status_label: str


def to_notebook_threshold_view(item: NotebookThreshold) -> NotebookThresholdView:
    return NotebookThresholdView(
        code=item.code,
        name_text=truncate(item.name, 80),
        sample_rate=format(item.sample_rate, ".2f"),
        unit_text=item.unit,
        row_count=str(item.row_count),
        status_label=f"{item.status}".upper(),
    )


def to_notebook_threshold_views(items: list[NotebookThreshold]) -> list[NotebookThresholdView]:
    views: list[NotebookThresholdView] = []
    for item in items:
        views.append(to_notebook_threshold_view(item))
    return views


def sum_notebook_threshold_view(view: NotebookThresholdView) -> float:
    parsed_sample_rate = float(view.sample_rate)
    parsed_row_count = int(view.row_count)
    return parsed_sample_rate + float(parsed_row_count)


@dataclass
class NotebookThresholdService:
    """Moves notebook thresholds through their life cycle and keeps a journal of what it did."""

    store: NotebookThresholdStore
    validator: NotebookThresholdValidator
    clock: Clock
    journal: list[str]
    engine: NotebookThresholdEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"notebook threshold {code} not found")
        self.validator.require_valid(item)
        item.move_to(NotebookThresholdStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"notebook threshold {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(NotebookThresholdStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"notebook threshold {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_notebook_threshold_service(store: NotebookThresholdStore, clock: Clock) -> NotebookThresholdService:
    return NotebookThresholdService(
        store=store,
        validator=default_notebook_threshold_validator(),
        clock=clock,
        journal=[],
        engine=default_notebook_threshold_engine(),
    )


def notebook_threshold_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def notebook_threshold_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 98182.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 98182.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_notebook_threshold_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_notebook_threshold(score: float) -> str:
    """Names the band a notebook threshold score falls in."""
    if score < 14.8:
        return "high"
    if score < 27.5:
        return "elevated"
    if score < 66.0:
        return "low"
    if score < 87.7:
        return "ok"
    return "medium"
