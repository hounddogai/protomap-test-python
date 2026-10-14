"""Primary variant entries: the record, its validation rules, stores, calculation, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.metric.ledger.metric_review import MetricReview, classify_metric_review
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class PrimaryVariantEntryStatus(StrEnum):
    """Where a primary variant entry is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class PrimaryVariantEntry:
    """The record of a primary variant entry and its current status."""

    code: str
    title: str
    watermark: int
    amount: float
    drift: float
    maximum: float
    country: str
    status: PrimaryVariantEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryVariantEntryStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: PrimaryVariantEntryStatus) -> bool:
        match self.status:
            case PrimaryVariantEntryStatus.PROPOSED:
                match next_:
                    case PrimaryVariantEntryStatus.WITHDRAWN:
                        return True
                return False
            case PrimaryVariantEntryStatus.APPROVED:
                match next_:
                    case PrimaryVariantEntryStatus.WITHDRAWN:
                        return True
                return False
            case PrimaryVariantEntryStatus.REJECTED:
                return next_ == PrimaryVariantEntryStatus.WITHDRAWN
        return False

    def move_to(self, next_: PrimaryVariantEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary variant entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def effective_value(self) -> float:
        return round(self.maximum - self.drift, 2)

    def copy(self) -> PrimaryVariantEntry:
        return PrimaryVariantEntry(
            code=self.code,
            title=self.title,
            watermark=self.watermark,
            amount=self.amount,
            drift=self.drift,
            maximum=self.maximum,
            country=self.country,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_primary_variant_entry(code: str, title: str) -> PrimaryVariantEntry:
    """Starts a primary variant entry in status proposed."""
    return PrimaryVariantEntry(
        code=code,
        title=title,
        watermark=0,
        amount=0.0,
        drift=0.0,
        maximum=0.0,
        country="",
        status=PrimaryVariantEntryStatus.PROPOSED,
    )


class PrimaryVariantEntryRule(Protocol):
    """A rule a primary variant entry must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryVariantEntry) -> list[str]: ...


@dataclass
class PrimaryVariantEntryCountryLengthRule:
    max_length: int

    def check(self, item: PrimaryVariantEntry) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryVariantEntryMaximumRangeRule:
    min: float
    max: float

    def check(self, item: PrimaryVariantEntry) -> list[str]:
        value = item.maximum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"maximum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"maximum {value} is above {self.max}")
        return problems


@dataclass
class PrimaryVariantEntryDriftRangeRule:
    min: float
    max: float

    def check(self, item: PrimaryVariantEntry) -> list[str]:
        value = item.drift
        problems: list[str] = []
        if value < self.min:
            problems.append(f"drift {value} is below {self.min}")
        if value > self.max:
            problems.append(f"drift {value} is above {self.max}")
        return problems


@dataclass
class PrimaryVariantEntryValidator:
    """Runs every rule of a primary variant entry."""

    rules: list[PrimaryVariantEntryRule]

    def validate(self, item: PrimaryVariantEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryVariantEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryVariantEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_variant_entry_validator() -> PrimaryVariantEntryValidator:
    return PrimaryVariantEntryValidator(
        rules=[PrimaryVariantEntryCountryLengthRule(max_length=16), PrimaryVariantEntryMaximumRangeRule(min=7.5, max=2895.7), PrimaryVariantEntryDriftRangeRule(min=4.8, max=129.0)],
    )


class PrimaryVariantEntryStore(Protocol):
    """Keeps primary variant entries by code."""

    def find(self, code: str) -> PrimaryVariantEntry | None: ...

    def save(self, item: PrimaryVariantEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryVariantEntry]: ...


@dataclass
class MemoryPrimaryVariantEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryVariantEntry]
    order: list[str]

    def find(self, code: str) -> PrimaryVariantEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryVariantEntry) -> None:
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

    def list(self) -> list[PrimaryVariantEntry]:
        out: list[PrimaryVariantEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_variant_entry_store() -> PrimaryVariantEntryStore:
    return MemoryPrimaryVariantEntryStore(items={}, order=[])


@dataclass
class CachedPrimaryVariantEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryVariantEntryStore
    entries: dict[str, PrimaryVariantEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryVariantEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryVariantEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryVariantEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryVariantEntry]:
        return self.inner.list()


def new_cached_primary_variant_entry_store(
    inner: MemoryPrimaryVariantEntryStore,
    ttl: int,
    clock: Clock,
) -> PrimaryVariantEntryStore:
    return CachedPrimaryVariantEntryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryVariantEntryQuery:
    """Selects primary variant entries. Empty fields match all."""

    country: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryVariantEntry) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryVariantEntry]) -> list[PrimaryVariantEntry]:
        matched: list[PrimaryVariantEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_variant_entries(
    store: PrimaryVariantEntryStore,
    query: PrimaryVariantEntryQuery,
) -> list[PrimaryVariantEntry]:
    return query.apply(store.list())


class PrimaryVariantEntryStep(Protocol):
    """One step of the primary variant entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryVariantEntry, value: float) -> float: ...


@dataclass
class PrimaryVariantEntryDriftOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus drift times {self.weight}"

    def adjust(self, item: PrimaryVariantEntry, value: float) -> float:
        return value + item.drift * self.weight


@dataclass
class CapPrimaryVariantEntryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PrimaryVariantEntry, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentPrimaryVariantEntryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PrimaryVariantEntry, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CountryPrimaryVariantEntryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: PrimaryVariantEntry, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PrimaryVariantEntryEngine:
    """Runs the primary variant entry steps in order and keeps a trace of each."""

    steps: list[PrimaryVariantEntryStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: PrimaryVariantEntry) -> float:
        current = item.effective_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PrimaryVariantEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_primary_variant_entry_engine() -> PrimaryVariantEntryEngine:
    return PrimaryVariantEntryEngine(
        steps=[PrimaryVariantEntryDriftOffsetAdjuster(weight=1.52), CapPrimaryVariantEntryAdjuster(cap=22989.0), PercentPrimaryVariantEntryAdjuster(percent=-22.0), CountryPrimaryVariantEntryAdjuster(factors={"south": 1.22, "north": 1.25})],
        trace=[],
        floor=1.7,
        ceiling=69289.0,
    )


@dataclass
class PrimaryVariantEntryDesk:
    """Moves primary variant entries through their life cycle and keeps a journal of what it did."""

    store: PrimaryVariantEntryStore
    validator: PrimaryVariantEntryValidator
    clock: Clock
    journal: list[str]
    engine: PrimaryVariantEntryEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary variant entry {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryVariantEntryStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary variant entry {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryVariantEntryStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary variant entry {code} not found")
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


def new_primary_variant_entry_desk(store: PrimaryVariantEntryStore, clock: Clock) -> PrimaryVariantEntryDesk:
    return PrimaryVariantEntryDesk(
        store=store,
        validator=default_primary_variant_entry_validator(),
        clock=clock,
        journal=[],
        engine=default_primary_variant_entry_engine(),
    )


def classify_primary_variant_entry(score: float) -> str:
    """Names the band a primary variant entry score falls in."""
    if score < 1.2:
        return "high"
    if score < 60.4:
        return "ok"
    if score < 65.2:
        return "critical"
    return "medium"


def primary_variant_entry_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def summarize_metric_reviews_for_entry(items: list[MetricReview]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_exposure()
    return totals


def derive_primary_variant_entries_from_review(items: list[MetricReview]) -> list[PrimaryVariantEntry]:
    out: list[PrimaryVariantEntry] = []
    for item in items:
        derived = new_primary_variant_entry(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def assign_primary_variant_entry(item: PrimaryVariantEntry) -> str:
    return classify_metric_review(item.effective_value())
