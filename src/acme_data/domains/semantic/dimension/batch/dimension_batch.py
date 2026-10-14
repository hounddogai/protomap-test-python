"""Dimension batches: the record, its validation rules, stores, calculation, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DimensionBatchStatus(StrEnum):
    """Where a dimension batch is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class DimensionBatch:
    """The record of a dimension batch and its current status."""

    code: str
    label: str
    revision: int
    sequence: int
    floor_value: float
    batch_size: int
    description: str
    contact_email: str
    minimum: float
    weight: float
    attributes: dict[str, str]
    status: DimensionBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DimensionBatchStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: DimensionBatchStatus) -> bool:
        match self.status:
            case DimensionBatchStatus.NEW:
                return next_ == DimensionBatchStatus.DONE
            case DimensionBatchStatus.QUEUED:
                match next_:
                    case DimensionBatchStatus.DONE:
                        return True
                return False
            case DimensionBatchStatus.RUNNING:
                return next_ == DimensionBatchStatus.DONE or next_ == DimensionBatchStatus.FAILED
            case DimensionBatchStatus.DONE:
                match next_:
                    case DimensionBatchStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: DimensionBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"dimension batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def effective_volume(self) -> float:
        return round(self.minimum * float(self.sequence), 2)

    def copy(self) -> DimensionBatch:
        return DimensionBatch(
            code=self.code,
            label=self.label,
            revision=self.revision,
            sequence=self.sequence,
            floor_value=self.floor_value,
            batch_size=self.batch_size,
            description=self.description,
            contact_email=self.contact_email,
            minimum=self.minimum,
            weight=self.weight,
            attributes=self.attributes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_dimension_batch(code: str, label: str) -> DimensionBatch:
    """Starts a dimension batch in status new."""
    return DimensionBatch(
        code=code,
        label=label,
        revision=0,
        sequence=0,
        floor_value=0.0,
        batch_size=0,
        description="",
        contact_email="",
        minimum=0.0,
        weight=0.0,
        attributes={},
        status=DimensionBatchStatus.NEW,
    )


class DimensionBatchRule(Protocol):
    """A rule a dimension batch must pass. Check returns its problems, or none."""

    def check(self, item: DimensionBatch) -> list[str]: ...


@dataclass
class DimensionBatchContactEmailLengthRule:
    max_length: int

    def check(self, item: DimensionBatch) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DimensionBatchRequiredLabelRule:
    message: str

    def check(self, item: DimensionBatch) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class DimensionBatchDescriptionLengthRule:
    max_length: int

    def check(self, item: DimensionBatch) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DimensionBatchSequenceRangeRule:
    min: int
    max: int

    def check(self, item: DimensionBatch) -> list[str]:
        value = item.sequence
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sequence {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sequence {value} is above {self.max}")
        return problems


@dataclass
class DimensionBatchRequiredContactEmailRule:
    message: str

    def check(self, item: DimensionBatch) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class DimensionBatchLabelLengthRule:
    max_length: int

    def check(self, item: DimensionBatch) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DimensionBatchValidator:
    """Runs every rule of a dimension batch."""

    rules: list[DimensionBatchRule]

    def validate(self, item: DimensionBatch) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DimensionBatch) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DimensionBatch]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_dimension_batch_validator() -> DimensionBatchValidator:
    return DimensionBatchValidator(
        rules=[DimensionBatchContactEmailLengthRule(max_length=80), DimensionBatchRequiredLabelRule(message="dimension batch needs an entry"), DimensionBatchDescriptionLengthRule(max_length=32), DimensionBatchSequenceRangeRule(min=16, max=64), DimensionBatchRequiredContactEmailRule(message="dimension batch needs this field"), DimensionBatchLabelLengthRule(max_length=32)],
    )


class DimensionBatchStore(Protocol):
    """Keeps dimension batches by code."""

    def find(self, code: str) -> DimensionBatch | None: ...

    def save(self, item: DimensionBatch) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DimensionBatch]: ...


@dataclass
class MemoryDimensionBatchStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DimensionBatch]
    order: list[str]

    def find(self, code: str) -> DimensionBatch | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DimensionBatch) -> None:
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

    def list(self) -> list[DimensionBatch]:
        out: list[DimensionBatch] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_dimension_batch_store() -> DimensionBatchStore:
    return MemoryDimensionBatchStore(items={}, order=[])


@dataclass
class CachedDimensionBatchStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDimensionBatchStore
    entries: dict[str, DimensionBatch]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DimensionBatch | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DimensionBatch | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DimensionBatch) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DimensionBatch]:
        return self.inner.list()


def new_cached_dimension_batch_store(
    inner: MemoryDimensionBatchStore,
    ttl: int,
    clock: Clock,
) -> DimensionBatchStore:
    return CachedDimensionBatchStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DimensionBatchQuery:
    """Selects dimension batches. Empty fields match all."""

    label: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: DimensionBatch) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DimensionBatch]) -> list[DimensionBatch]:
        matched: list[DimensionBatch] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_dimension_batches(store: DimensionBatchStore, query: DimensionBatchQuery) -> list[DimensionBatch]:
    return query.apply(store.list())


class DimensionBatchModifier(Protocol):
    """One step of the dimension batch calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DimensionBatch, value: float) -> float: ...


@dataclass
class PercentDimensionBatchAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DimensionBatch, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapDimensionBatchAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DimensionBatch, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingDimensionBatchAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DimensionBatch, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumDimensionBatchAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DimensionBatch, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class DimensionBatchMinimumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus minimum times {self.weight}"

    def adjust(self, item: DimensionBatch, value: float) -> float:
        return value + item.minimum * self.weight


@dataclass
class DimensionBatchEngine:
    """Runs the dimension batch steps in order and keeps a trace of each."""

    steps: list[DimensionBatchModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: DimensionBatch) -> float:
        current = item.effective_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DimensionBatch]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_dimension_batch_engine() -> DimensionBatchEngine:
    return DimensionBatchEngine(
        steps=[PercentDimensionBatchAdjuster(percent=9.0), CapDimensionBatchAdjuster(cap=23174.0), RoundingDimensionBatchAdjuster(step=0.5), MinimumDimensionBatchAdjuster(minimum=47.2), DimensionBatchMinimumOffsetAdjuster(weight=0.34)],
        trace=[],
        floor=2.2,
        ceiling=20254.3,
    )


@dataclass
class DimensionBatchReport:
    """Totals of dimension batches by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_dimension_batch_report(title: str, items: list[DimensionBatch], clock: Clock) -> DimensionBatchReport:
    groups: dict[str, list[DimensionBatch]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DimensionBatch] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_volume()), 2)
        counts[key] = len(members)
    return DimensionBatchReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class DimensionBatchDesk:
    """Moves dimension batches through their life cycle and keeps a journal of what it did."""

    store: DimensionBatchStore
    validator: DimensionBatchValidator
    clock: Clock
    journal: list[str]
    engine: DimensionBatchEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dimension batch {code} not found")
        self.validator.require_valid(item)
        item.move_to(DimensionBatchStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dimension batch {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DimensionBatchStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dimension batch {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_dimension_batch_desk(store: DimensionBatchStore, clock: Clock) -> DimensionBatchDesk:
    return DimensionBatchDesk(
        store=store,
        validator=default_dimension_batch_validator(),
        clock=clock,
        journal=[],
        engine=default_dimension_batch_engine(),
    )


def dimension_batch_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.1
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def dimension_batch_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 24108.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 24108.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_dimension_batch(score: float) -> str:
    """Names the band a dimension batch score falls in."""
    if score < 1.7:
        return "medium"
    if score < 5.9:
        return "ok"
    if score < 27.9:
        return "low"
    if score < 80.4:
        return "minimal"
    return "high"


def dimension_batch_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"
