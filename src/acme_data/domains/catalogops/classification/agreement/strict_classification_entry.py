"""Strict classification entries: the record, its validation rules, stores, calculation, views, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.classification.reservation.scheduled_classification_reservation import (
    ScheduledClassificationReservation,
    classify_scheduled_classification_reservation,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize, truncate


class StrictClassificationEntryStatus(StrEnum):
    """Where a strict classification entry is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class StrictClassificationEntry:
    """A strict classification entry. Its code is unique within a tenant."""

    code: str
    label: str
    schema_version: int
    archived: bool
    retries: int
    status: StrictClassificationEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictClassificationEntryStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: StrictClassificationEntryStatus) -> bool:
        match self.status:
            case StrictClassificationEntryStatus.PROPOSED:
                return next_ == StrictClassificationEntryStatus.APPROVED or next_ == StrictClassificationEntryStatus.REJECTED
            case StrictClassificationEntryStatus.APPROVED:
                match next_:
                    case StrictClassificationEntryStatus.REJECTED | StrictClassificationEntryStatus.WITHDRAWN:
                        return True
                return False
            case StrictClassificationEntryStatus.REJECTED:
                match next_:
                    case StrictClassificationEntryStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: StrictClassificationEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict classification entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def projected_value(self) -> float:
        return round(float(self.retries) * float(self.schema_version), 2)

    def copy(self) -> StrictClassificationEntry:
        return StrictClassificationEntry(
            code=self.code,
            label=self.label,
            schema_version=self.schema_version,
            archived=self.archived,
            retries=self.retries,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_strict_classification_entry(code: str, label: str) -> StrictClassificationEntry:
    """Starts a strict classification entry in status proposed."""
    return StrictClassificationEntry(
        code=code,
        label=label,
        schema_version=0,
        archived=False,
        retries=0,
        status=StrictClassificationEntryStatus.PROPOSED,
    )


class StrictClassificationEntryRule(Protocol):
    """A rule a strict classification entry must pass. Check returns its problems, or none."""

    def check(self, item: StrictClassificationEntry) -> list[str]: ...


@dataclass
class StrictClassificationEntryRetriesRangeRule:
    min: int
    max: int

    def check(self, item: StrictClassificationEntry) -> list[str]:
        value = item.retries
        if value < self.min or value > self.max:
            return [f"retries {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StrictClassificationEntryRequiredCodeRule:
    message: str

    def check(self, item: StrictClassificationEntry) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictClassificationEntryCodeLengthRule:
    max_length: int

    def check(self, item: StrictClassificationEntry) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictClassificationEntryAllowedCodeRule:
    allowed: list[str]

    def check(self, item: StrictClassificationEntry) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is above maximum"]
        return []


@dataclass
class StrictClassificationEntryArchivedGuardRule:
    limit: int

    def check(self, item: StrictClassificationEntry) -> list[str]:
        if item.archived and item.schema_version > self.limit:
            return [f"schema version {item.schema_version} exceeds {self.limit} while archived"]
        return []


@dataclass
class StrictClassificationEntryValidator:
    """Runs every rule of a strict classification entry."""

    rules: list[StrictClassificationEntryRule]

    def validate(self, item: StrictClassificationEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StrictClassificationEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictClassificationEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_classification_entry_validator() -> StrictClassificationEntryValidator:
    return StrictClassificationEntryValidator(
        rules=[StrictClassificationEntryRetriesRangeRule(min=16, max=64), StrictClassificationEntryRequiredCodeRule(message="strict classification entry needs an entry"), StrictClassificationEntryCodeLengthRule(max_length=64), StrictClassificationEntryAllowedCodeRule(allowed=["batched", "seasonal"]), StrictClassificationEntryArchivedGuardRule(limit=120)],
    )


class StrictClassificationEntryStore(Protocol):
    """Keeps strict classification entries by code."""

    def find(self, code: str) -> StrictClassificationEntry | None: ...

    def save(self, item: StrictClassificationEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictClassificationEntry]: ...


@dataclass
class MemoryStrictClassificationEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictClassificationEntry]
    order: list[str]

    def find(self, code: str) -> StrictClassificationEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictClassificationEntry) -> None:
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

    def list(self) -> list[StrictClassificationEntry]:
        out: list[StrictClassificationEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_classification_entry_store() -> StrictClassificationEntryStore:
    return MemoryStrictClassificationEntryStore(items={}, order=[])


@dataclass
class CachedStrictClassificationEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictClassificationEntryStore
    entries: dict[str, StrictClassificationEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictClassificationEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictClassificationEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictClassificationEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictClassificationEntry]:
        return self.inner.list()


def new_cached_strict_classification_entry_store(
    inner: MemoryStrictClassificationEntryStore,
    ttl: int,
    clock: Clock,
) -> StrictClassificationEntryStore:
    return CachedStrictClassificationEntryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictClassificationEntryQuery:
    """Selects strict classification entries. Empty fields match all."""

    label: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: StrictClassificationEntry) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictClassificationEntry]) -> list[StrictClassificationEntry]:
        matched: list[StrictClassificationEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_classification_entries(
    store: StrictClassificationEntryStore,
    query: StrictClassificationEntryQuery,
) -> list[StrictClassificationEntry]:
    return query.apply(store.list())


class StrictClassificationEntryStep(Protocol):
    """One step of the strict classification entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictClassificationEntry, value: float) -> float: ...


@dataclass
class CapStrictClassificationEntryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StrictClassificationEntry, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentStrictClassificationEntryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StrictClassificationEntry, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredStrictClassificationEntryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StrictClassificationEntry, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LabelStrictClassificationEntryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: StrictClassificationEntry, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class StrictClassificationEntryEngine:
    """Runs the strict classification entry steps in order and keeps a trace of each."""

    steps: list[StrictClassificationEntryStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: StrictClassificationEntry) -> float:
        current = item.projected_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StrictClassificationEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_strict_classification_entry_engine() -> StrictClassificationEntryEngine:
    return StrictClassificationEntryEngine(
        steps=[CapStrictClassificationEntryAdjuster(cap=4578.0), PercentStrictClassificationEntryAdjuster(percent=24.2), TieredStrictClassificationEntryAdjuster(bounds=[5805.0, 9990.0], rates=[0.98, 0.91]), LabelStrictClassificationEntryAdjuster(factors={"north": 0.79, "west": 0.94, "online": 0.99})],
        trace=[],
        floor=0.9,
        ceiling=12576.9,
    )


@dataclass
class StrictClassificationEntryView:
    """How screens and exports show a strict classification entry."""

    code: str
    label_text: str
    schema_version: str
    archived: str
    retries_text: str
    status_label: str


def to_strict_classification_entry_view(item: StrictClassificationEntry) -> StrictClassificationEntryView:
    return StrictClassificationEntryView(
        code=item.code,
        label_text=truncate(item.label, 80),
        schema_version=str(item.schema_version),
        archived=f"{item.archived}",
        retries_text=str(item.retries),
        status_label=f"{item.status}".upper(),
    )


def to_strict_classification_entry_views(
    items: list[StrictClassificationEntry],
) -> list[StrictClassificationEntryView]:
    views: list[StrictClassificationEntryView] = []
    for item in items:
        views.append(to_strict_classification_entry_view(item))
    return views


def sum_strict_classification_entry_view(view: StrictClassificationEntryView) -> float:
    parsed_schema_version = int(view.schema_version)
    parsed_retries = int(view.retries_text)
    return float(parsed_schema_version) + float(parsed_retries)


@dataclass
class StrictClassificationEntryService:
    """Moves strict classification entries through their life cycle and keeps a journal of what it did."""

    store: StrictClassificationEntryStore
    validator: StrictClassificationEntryValidator
    clock: Clock
    journal: list[str]
    engine: StrictClassificationEntryEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict classification entry {code} not found")
        self.validator.require_valid(item)
        item.move_to(StrictClassificationEntryStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict classification entry {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StrictClassificationEntryStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict classification entry {code} not found")
        result = self.engine.run(item)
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


def new_strict_classification_entry_service(
    store: StrictClassificationEntryStore,
    clock: Clock,
) -> StrictClassificationEntryService:
    return StrictClassificationEntryService(
        store=store,
        validator=default_strict_classification_entry_validator(),
        clock=clock,
        journal=[],
        engine=default_strict_classification_entry_engine(),
    )


def strict_classification_entry_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def strict_classification_entry_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 24622.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 24622.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_strict_classification_entry_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_scheduled_classification_reservations_for_entry(
    items: list[ScheduledClassificationReservation],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_strict_classification_entries_from_reservation(
    items: list[ScheduledClassificationReservation],
) -> list[StrictClassificationEntry]:
    out: list[StrictClassificationEntry] = []
    for item in items:
        derived = new_strict_classification_entry(item.code + "-next", item.label())
        out.append(derived)
    return out


def allocate_strict_classification_entry(item: StrictClassificationEntry) -> str:
    return classify_scheduled_classification_reservation(item.projected_value())
