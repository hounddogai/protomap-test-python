"""Consumer lag entries: the record, its validation rules, stores, calculation, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.schema.score.schema_proposal import SchemaProposal
from acme_data.domains.streaming.schema.score.schema_score import schema_score_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class ConsumerLagEntryStatus(StrEnum):
    """Where a consumer lag entry is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ConsumerLagEntry:
    """A consumer lag entry as the consumer lag team keeps it."""

    code: str
    label: str
    limit: int
    attempts: int
    minimum: float
    row_count: int
    status: ConsumerLagEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConsumerLagEntryStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ConsumerLagEntryStatus) -> bool:
        match self.status:
            case ConsumerLagEntryStatus.CREATED:
                return next_ == ConsumerLagEntryStatus.PUBLISHED
            case ConsumerLagEntryStatus.VALIDATED:
                return next_ == ConsumerLagEntryStatus.RETIRED
            case ConsumerLagEntryStatus.PUBLISHED:
                match next_:
                    case ConsumerLagEntryStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ConsumerLagEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"consumer lag entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'consumer lag entry'} {self.code}"

    def adjusted_total(self) -> float:
        return round(float(self.limit) * float(self.attempts), 2)

    def copy(self) -> ConsumerLagEntry:
        return ConsumerLagEntry(
            code=self.code,
            label=self.label,
            limit=self.limit,
            attempts=self.attempts,
            minimum=self.minimum,
            row_count=self.row_count,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_consumer_lag_entry(code: str, label: str) -> ConsumerLagEntry:
    """Starts a consumer lag entry in status created."""
    return ConsumerLagEntry(
        code=code,
        label=label,
        limit=0,
        attempts=0,
        minimum=0.0,
        row_count=0,
        status=ConsumerLagEntryStatus.CREATED,
    )


class ConsumerLagEntryRule(Protocol):
    """A rule a consumer lag entry must pass. Check returns its problems, or none."""

    def check(self, item: ConsumerLagEntry) -> list[str]: ...


@dataclass
class ConsumerLagEntryRowCountRangeRule:
    min: int
    max: int

    def check(self, item: ConsumerLagEntry) -> list[str]:
        value = item.row_count
        if value < self.min or value > self.max:
            return [f"row count {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ConsumerLagEntryMinimumRangeRule:
    min: float
    max: float

    def check(self, item: ConsumerLagEntry) -> list[str]:
        value = item.minimum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"minimum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"minimum {value} is above {self.max}")
        return problems


@dataclass
class ConsumerLagEntryLabelLengthRule:
    max_length: int

    def check(self, item: ConsumerLagEntry) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsumerLagEntryRequiredLabelRule:
    message: str

    def check(self, item: ConsumerLagEntry) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsumerLagEntryCodeLengthRule:
    max_length: int

    def check(self, item: ConsumerLagEntry) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsumerLagEntryRequiredCodeRule:
    message: str

    def check(self, item: ConsumerLagEntry) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsumerLagEntryValidator:
    """Runs every rule of a consumer lag entry."""

    rules: list[ConsumerLagEntryRule]

    def validate(self, item: ConsumerLagEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ConsumerLagEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConsumerLagEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_consumer_lag_entry_validator() -> ConsumerLagEntryValidator:
    return ConsumerLagEntryValidator(
        rules=[ConsumerLagEntryRowCountRangeRule(min=255, max=86400), ConsumerLagEntryMinimumRangeRule(min=6.7, max=2884.7), ConsumerLagEntryLabelLengthRule(max_length=80), ConsumerLagEntryRequiredLabelRule(message="consumer lag entry needs an entry"), ConsumerLagEntryCodeLengthRule(max_length=255), ConsumerLagEntryRequiredCodeRule(message="consumer lag entry needs an entry")],
    )


class ConsumerLagEntryStore(Protocol):
    """Keeps consumer lag entries by code."""

    def find(self, code: str) -> ConsumerLagEntry | None: ...

    def save(self, item: ConsumerLagEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ConsumerLagEntry]: ...


@dataclass
class MemoryConsumerLagEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ConsumerLagEntry]
    order: list[str]

    def find(self, code: str) -> ConsumerLagEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ConsumerLagEntry) -> None:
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

    def list(self) -> list[ConsumerLagEntry]:
        out: list[ConsumerLagEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_consumer_lag_entry_store() -> ConsumerLagEntryStore:
    return MemoryConsumerLagEntryStore(items={}, order=[])


@dataclass
class CachedConsumerLagEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryConsumerLagEntryStore
    entries: dict[str, ConsumerLagEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ConsumerLagEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ConsumerLagEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ConsumerLagEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ConsumerLagEntry]:
        return self.inner.list()


def new_cached_consumer_lag_entry_store(
    inner: MemoryConsumerLagEntryStore,
    ttl: int,
    clock: Clock,
) -> ConsumerLagEntryStore:
    return CachedConsumerLagEntryStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ConsumerLagEntryQuery:
    """Selects consumer lag entries. Empty fields match all."""

    label: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: ConsumerLagEntry) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ConsumerLagEntry]) -> list[ConsumerLagEntry]:
        matched: list[ConsumerLagEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_consumer_lag_entries(store: ConsumerLagEntryStore, query: ConsumerLagEntryQuery) -> list[ConsumerLagEntry]:
    return query.apply(store.list())


class ConsumerLagEntryModifier(Protocol):
    """One step of the consumer lag entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ConsumerLagEntry, value: float) -> float: ...


@dataclass
class MinimumConsumerLagEntryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ConsumerLagEntry, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentConsumerLagEntryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ConsumerLagEntry, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingConsumerLagEntryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ConsumerLagEntry, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ConsumerLagEntryEngine:
    """Runs the consumer lag entry steps in order and keeps a trace of each."""

    steps: list[ConsumerLagEntryModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ConsumerLagEntry) -> float:
        current = item.adjusted_total()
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

    def evaluate_all(self, items: list[ConsumerLagEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_consumer_lag_entry_engine() -> ConsumerLagEntryEngine:
    return ConsumerLagEntryEngine(
        steps=[MinimumConsumerLagEntryAdjuster(minimum=34.6), PercentConsumerLagEntryAdjuster(percent=-22.5), RoundingConsumerLagEntryAdjuster(step=0.05)],
        trace=[],
        floor=4.6,
        ceiling=78899.8,
    )


def consumer_lag_entry_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.98
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_consumer_lag_entry(score: float) -> str:
    """Names the band a consumer lag entry score falls in."""
    if score < 2.7:
        return "minimal"
    if score < 77.5:
        return "watch"
    return "elevated"


def summarize_schema_proposals_for_entry(items: list[SchemaProposal]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_volume()
    return totals


def derive_consumer_lag_entries_from_proposal(items: list[SchemaProposal]) -> list[ConsumerLagEntry]:
    out: list[ConsumerLagEntry] = []
    for item in items:
        derived = new_consumer_lag_entry(item.code + "-draft", item.label())
        out.append(derived)
    return out


def balance_consumer_lag_entry(item: ConsumerLagEntry) -> float:
    return schema_score_weight(3, True)
