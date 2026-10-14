"""Default training run batches: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.text import normalize, truncate


class DefaultTrainingRunBatchStatus(StrEnum):
    """Where a default training run batch is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class DefaultTrainingRunBatch:
    """The record of a default training run batch and its current status."""

    code: str
    title: str
    schema_version: int
    phone: str
    unit: str
    reviewer: str
    status: DefaultTrainingRunBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultTrainingRunBatchStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: DefaultTrainingRunBatchStatus) -> bool:
        match self.status:
            case DefaultTrainingRunBatchStatus.REQUESTED:
                return next_ == DefaultTrainingRunBatchStatus.EXPIRED
            case DefaultTrainingRunBatchStatus.GRANTED:
                return next_ == DefaultTrainingRunBatchStatus.REVOKED or next_ == DefaultTrainingRunBatchStatus.EXPIRED
            case DefaultTrainingRunBatchStatus.REVOKED:
                match next_:
                    case DefaultTrainingRunBatchStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultTrainingRunBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default training run batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def measured_value(self) -> float:
        return float(self.schema_version)

    def copy(self) -> DefaultTrainingRunBatch:
        return DefaultTrainingRunBatch(
            code=self.code,
            title=self.title,
            schema_version=self.schema_version,
            phone=self.phone,
            unit=self.unit,
            reviewer=self.reviewer,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_default_training_run_batch(code: str, title: str) -> DefaultTrainingRunBatch:
    """Starts a default training run batch in status requested."""
    return DefaultTrainingRunBatch(
        code=code,
        title=title,
        schema_version=0,
        phone="",
        unit="",
        reviewer="",
        status=DefaultTrainingRunBatchStatus.REQUESTED,
    )


class DefaultTrainingRunBatchRule(Protocol):
    """A rule a default training run batch must pass. Check returns its problems, or none."""

    def check(self, item: DefaultTrainingRunBatch) -> list[str]: ...


@dataclass
class DefaultTrainingRunBatchTitleLengthRule:
    max_length: int

    def check(self, item: DefaultTrainingRunBatch) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultTrainingRunBatchRequiredCodeRule:
    message: str

    def check(self, item: DefaultTrainingRunBatch) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultTrainingRunBatchRequiredTitleRule:
    message: str

    def check(self, item: DefaultTrainingRunBatch) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultTrainingRunBatchCodePrefixRule:
    prefix: str

    def check(self, item: DefaultTrainingRunBatch) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DefaultTrainingRunBatchValidator:
    """Runs every rule of a default training run batch."""

    rules: list[DefaultTrainingRunBatchRule]

    def validate(self, item: DefaultTrainingRunBatch) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultTrainingRunBatch) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultTrainingRunBatch]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_training_run_batch_validator() -> DefaultTrainingRunBatchValidator:
    return DefaultTrainingRunBatchValidator(
        rules=[DefaultTrainingRunBatchTitleLengthRule(max_length=1000), DefaultTrainingRunBatchRequiredCodeRule(message="default training run batch needs an entry"), DefaultTrainingRunBatchRequiredTitleRule(message="default training run batch needs this field"), DefaultTrainingRunBatchCodePrefixRule(prefix="REF")],
    )


class DefaultTrainingRunBatchStore(Protocol):
    """Keeps default training run batches by code."""

    def find(self, code: str) -> DefaultTrainingRunBatch | None: ...

    def save(self, item: DefaultTrainingRunBatch) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultTrainingRunBatch]: ...


@dataclass
class MemoryDefaultTrainingRunBatchStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultTrainingRunBatch]
    order: list[str]

    def find(self, code: str) -> DefaultTrainingRunBatch | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultTrainingRunBatch) -> None:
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

    def list(self) -> list[DefaultTrainingRunBatch]:
        out: list[DefaultTrainingRunBatch] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_training_run_batch_store() -> DefaultTrainingRunBatchStore:
    return MemoryDefaultTrainingRunBatchStore(items={}, order=[])


@dataclass
class CachedDefaultTrainingRunBatchStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultTrainingRunBatchStore
    entries: dict[str, DefaultTrainingRunBatch]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultTrainingRunBatch | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultTrainingRunBatch | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultTrainingRunBatch) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultTrainingRunBatch]:
        return self.inner.list()


def new_cached_default_training_run_batch_store(
    inner: MemoryDefaultTrainingRunBatchStore,
    ttl: int,
    clock: Clock,
) -> DefaultTrainingRunBatchStore:
    return CachedDefaultTrainingRunBatchStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultTrainingRunBatchQuery:
    """Selects default training run batches. Empty fields match all."""

    unit: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultTrainingRunBatch) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultTrainingRunBatch]) -> list[DefaultTrainingRunBatch]:
        matched: list[DefaultTrainingRunBatch] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_training_run_batches(
    store: DefaultTrainingRunBatchStore,
    query: DefaultTrainingRunBatchQuery,
) -> list[DefaultTrainingRunBatch]:
    return query.apply(store.list())


class DefaultTrainingRunBatchFactor(Protocol):
    """One step of the default training run batch calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultTrainingRunBatch, value: float) -> float: ...


@dataclass
class MinimumDefaultTrainingRunBatchAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DefaultTrainingRunBatch, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapDefaultTrainingRunBatchAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultTrainingRunBatch, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentDefaultTrainingRunBatchAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultTrainingRunBatch, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DefaultTrainingRunBatchEngine:
    """Runs the default training run batch steps in order and keeps a trace of each."""

    steps: list[DefaultTrainingRunBatchFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: DefaultTrainingRunBatch) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DefaultTrainingRunBatch]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_default_training_run_batch_engine() -> DefaultTrainingRunBatchEngine:
    return DefaultTrainingRunBatchEngine(
        steps=[MinimumDefaultTrainingRunBatchAdjuster(minimum=35.7), CapDefaultTrainingRunBatchAdjuster(cap=791.0), PercentDefaultTrainingRunBatchAdjuster(percent=-15.5)],
        trace=[],
        floor=2.9,
        ceiling=15383.0,
    )


@dataclass
class DefaultTrainingRunBatchView:
    """How screens and exports show a default training run batch."""

    code: str
    title_text: str
    schema_version: str
    phone: str
    unit_text: str
    reviewer_text: str
    status_label: str


def to_default_training_run_batch_view(item: DefaultTrainingRunBatch) -> DefaultTrainingRunBatchView:
    return DefaultTrainingRunBatchView(
        code=item.code,
        title_text=item.title,
        schema_version=str(item.schema_version),
        phone=truncate(item.phone, 64),
        unit_text=truncate(item.unit, 40),
        reviewer_text=item.reviewer,
        status_label=f"{item.status}".upper(),
    )


def to_default_training_run_batch_views(items: list[DefaultTrainingRunBatch]) -> list[DefaultTrainingRunBatchView]:
    views: list[DefaultTrainingRunBatchView] = []
    for item in items:
        views.append(to_default_training_run_batch_view(item))
    return views


def sum_default_training_run_batch_view(view: DefaultTrainingRunBatchView) -> float:
    parsed_schema_version = int(view.schema_version)
    return float(parsed_schema_version)


@dataclass
class DefaultTrainingRunBatchManager:
    """Moves default training run batches through their life cycle and keeps a journal of what it did."""

    store: DefaultTrainingRunBatchStore
    validator: DefaultTrainingRunBatchValidator
    clock: Clock
    journal: list[str]
    engine: DefaultTrainingRunBatchEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default training run batch {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultTrainingRunBatchStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default training run batch {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultTrainingRunBatchStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default training run batch {code} not found")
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


def new_default_training_run_batch_manager(
    store: DefaultTrainingRunBatchStore,
    clock: Clock,
) -> DefaultTrainingRunBatchManager:
    return DefaultTrainingRunBatchManager(
        store=store,
        validator=default_default_training_run_batch_validator(),
        clock=clock,
        journal=[],
        engine=default_default_training_run_batch_engine(),
    )


def classify_default_training_run_batch(score: float) -> str:
    """Names the band a default training run batch score falls in."""
    if score < 25.1:
        return "critical"
    if score < 37.3:
        return "ok"
    return "elevated"


def default_training_run_batch_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def merge_default_training_run_batch_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def default_training_run_batch_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.15
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
