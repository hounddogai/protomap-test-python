"""Dead letter entries: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class DeadLetterEntryStatus(StrEnum):
    """Where a dead letter entry is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class DeadLetterEntry:
    """A dead letter entry. Its code is unique within a tenant."""

    code: str
    label: str
    job_id: str
    reviewer: str
    watermark: int
    duration_minutes: int
    accuracy: float
    name: str
    region: str
    amount: float
    status: DeadLetterEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DeadLetterEntryStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: DeadLetterEntryStatus) -> bool:
        match self.status:
            case DeadLetterEntryStatus.PROPOSED:
                match next_:
                    case DeadLetterEntryStatus.WITHDRAWN:
                        return True
                return False
            case DeadLetterEntryStatus.APPROVED:
                return next_ == DeadLetterEntryStatus.REJECTED
            case DeadLetterEntryStatus.REJECTED:
                return next_ == DeadLetterEntryStatus.WITHDRAWN
        return False

    def move_to(self, next_: DeadLetterEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"dead letter entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'dead letter entry'} {self.code}"

    def weighted_volume(self) -> float:
        return round(self.amount + float(self.duration_minutes), 2)

    def copy(self) -> DeadLetterEntry:
        return DeadLetterEntry(
            code=self.code,
            label=self.label,
            job_id=self.job_id,
            reviewer=self.reviewer,
            watermark=self.watermark,
            duration_minutes=self.duration_minutes,
            accuracy=self.accuracy,
            name=self.name,
            region=self.region,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_dead_letter_entry(code: str, label: str) -> DeadLetterEntry:
    """Starts a dead letter entry in status proposed."""
    return DeadLetterEntry(
        code=code,
        label=label,
        job_id="",
        reviewer="",
        watermark=0,
        duration_minutes=0,
        accuracy=0.0,
        name="",
        region="",
        amount=0.0,
        status=DeadLetterEntryStatus.PROPOSED,
    )


class DeadLetterEntryRule(Protocol):
    """A rule a dead letter entry must pass. Check returns its problems, or none."""

    def check(self, item: DeadLetterEntry) -> list[str]: ...


@dataclass
class DeadLetterEntryLabelLengthRule:
    max_length: int

    def check(self, item: DeadLetterEntry) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeadLetterEntryAmountRangeRule:
    min: float
    max: float

    def check(self, item: DeadLetterEntry) -> list[str]:
        value = item.amount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"amount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"amount {value} is above {self.max}")
        return problems


@dataclass
class DeadLetterEntryReviewerLengthRule:
    max_length: int

    def check(self, item: DeadLetterEntry) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeadLetterEntryRequiredReviewerRule:
    message: str

    def check(self, item: DeadLetterEntry) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class DeadLetterEntryValidator:
    """Runs every rule of a dead letter entry."""

    rules: list[DeadLetterEntryRule]

    def validate(self, item: DeadLetterEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DeadLetterEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DeadLetterEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_dead_letter_entry_validator() -> DeadLetterEntryValidator:
    return DeadLetterEntryValidator(
        rules=[DeadLetterEntryLabelLengthRule(max_length=3600), DeadLetterEntryAmountRangeRule(min=0.3, max=4429.0), DeadLetterEntryReviewerLengthRule(max_length=16), DeadLetterEntryRequiredReviewerRule(message="dead letter entry needs an entry")],
    )


class DeadLetterEntryStore(Protocol):
    """Keeps dead letter entries by code."""

    def find(self, code: str) -> DeadLetterEntry | None: ...

    def save(self, item: DeadLetterEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DeadLetterEntry]: ...


@dataclass
class MemoryDeadLetterEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DeadLetterEntry]
    order: list[str]

    def find(self, code: str) -> DeadLetterEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DeadLetterEntry) -> None:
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

    def list(self) -> list[DeadLetterEntry]:
        out: list[DeadLetterEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_dead_letter_entry_store() -> DeadLetterEntryStore:
    return MemoryDeadLetterEntryStore(items={}, order=[])


@dataclass
class CachedDeadLetterEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDeadLetterEntryStore
    entries: dict[str, DeadLetterEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DeadLetterEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DeadLetterEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DeadLetterEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DeadLetterEntry]:
        return self.inner.list()


def new_cached_dead_letter_entry_store(
    inner: MemoryDeadLetterEntryStore,
    ttl: int,
    clock: Clock,
) -> DeadLetterEntryStore:
    return CachedDeadLetterEntryStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DeadLetterEntryQuery:
    """Selects dead letter entries. Empty fields match all."""

    region: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: DeadLetterEntry) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DeadLetterEntry]) -> list[DeadLetterEntry]:
        matched: list[DeadLetterEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_dead_letter_entries(store: DeadLetterEntryStore, query: DeadLetterEntryQuery) -> list[DeadLetterEntry]:
    return query.apply(store.list())


class DeadLetterEntryStep(Protocol):
    """One step of the dead letter entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DeadLetterEntry, value: float) -> float: ...


@dataclass
class TieredDeadLetterEntryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DeadLetterEntry, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingDeadLetterEntryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DeadLetterEntry, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class DeadLetterEntryDurationMinutesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus duration minutes times {self.weight}"

    def adjust(self, item: DeadLetterEntry, value: float) -> float:
        return value + float(item.duration_minutes) * self.weight


@dataclass
class DeadLetterEntryEngine:
    """Runs the dead letter entry steps in order and keeps a trace of each."""

    steps: list[DeadLetterEntryStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: DeadLetterEntry) -> float:
        current = item.weighted_volume()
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

    def evaluate_all(self, items: list[DeadLetterEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_dead_letter_entry_engine() -> DeadLetterEntryEngine:
    return DeadLetterEntryEngine(
        steps=[TieredDeadLetterEntryAdjuster(bounds=[2132.0, 4907.0, 6820.0], rates=[1.19, 0.86, 1.08]), RoundingDeadLetterEntryAdjuster(step=1.0), DeadLetterEntryDurationMinutesOffsetAdjuster(weight=1.73)],
        trace=[],
        floor=0.2,
        ceiling=49036.0,
    )


@dataclass
class DeadLetterEntryView:
    """How screens and exports show a dead letter entry."""

    code: str
    label: str
    job_id: str
    reviewer: str
    watermark: str
    duration_minutes_text: str
    accuracy: str
    name: str
    region: str
    amount: str
    status_label: str


def to_dead_letter_entry_view(item: DeadLetterEntry) -> DeadLetterEntryView:
    return DeadLetterEntryView(
        code=item.code,
        label=item.label,
        job_id=truncate(item.job_id, 80),
        reviewer=item.reviewer,
        watermark=str(item.watermark),
        duration_minutes_text=str(item.duration_minutes),
        accuracy=format(item.accuracy, ".2f"),
        name=item.name,
        region=item.region,
        amount=format(item.amount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_dead_letter_entry_views(items: list[DeadLetterEntry]) -> list[DeadLetterEntryView]:
    views: list[DeadLetterEntryView] = []
    for item in items:
        views.append(to_dead_letter_entry_view(item))
    return views


def sum_dead_letter_entry_view(view: DeadLetterEntryView) -> float:
    parsed_watermark = int(view.watermark)
    parsed_duration_minutes = int(view.duration_minutes_text)
    parsed_accuracy = float(view.accuracy)
    return float(parsed_watermark) + float(parsed_duration_minutes) + parsed_accuracy


def dead_letter_entry_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def normalize_dead_letter_entry_code(code: str) -> str:
    """Puts a dead letter entry code in its canonical DLE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DLE-"):
        return clean
    return f"DLE-{clean.replace(' ', '-')}"


def dead_letter_entry_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.99
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
