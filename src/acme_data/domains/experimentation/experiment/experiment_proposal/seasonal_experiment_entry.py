"""Seasonal experiment entries: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SeasonalExperimentEntryStatus(StrEnum):
    """Where a seasonal experiment entry is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class SeasonalExperimentEntry:
    """A seasonal experiment entry. Its code is unique within a tenant."""

    code: str
    label: str
    region: str
    timezone: str
    locale: str
    model_id: str
    discount: float
    rate: float
    amount: float
    weight: float
    row_count: int
    status: SeasonalExperimentEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalExperimentEntryStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: SeasonalExperimentEntryStatus) -> bool:
        match self.status:
            case SeasonalExperimentEntryStatus.DRAFT:
                match next_:
                    case SeasonalExperimentEntryStatus.PENDING | SeasonalExperimentEntryStatus.SUSPENDED:
                        return True
                return False
            case SeasonalExperimentEntryStatus.PENDING:
                return next_ == SeasonalExperimentEntryStatus.CLOSED
            case SeasonalExperimentEntryStatus.ACTIVE:
                match next_:
                    case SeasonalExperimentEntryStatus.SUSPENDED | SeasonalExperimentEntryStatus.CLOSED:
                        return True
                return False
            case SeasonalExperimentEntryStatus.SUSPENDED:
                return next_ == SeasonalExperimentEntryStatus.CLOSED
        return False

    def move_to(self, next_: SeasonalExperimentEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal experiment entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def adjusted_exposure(self) -> float:
        return round(float(self.row_count) * self.weight, 2)

    def copy(self) -> SeasonalExperimentEntry:
        return SeasonalExperimentEntry(
            code=self.code,
            label=self.label,
            region=self.region,
            timezone=self.timezone,
            locale=self.locale,
            model_id=self.model_id,
            discount=self.discount,
            rate=self.rate,
            amount=self.amount,
            weight=self.weight,
            row_count=self.row_count,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_seasonal_experiment_entry(code: str, label: str) -> SeasonalExperimentEntry:
    """Starts a seasonal experiment entry in status draft."""
    return SeasonalExperimentEntry(
        code=code,
        label=label,
        region="",
        timezone="",
        locale="",
        model_id="",
        discount=0.0,
        rate=0.0,
        amount=0.0,
        weight=0.0,
        row_count=0,
        status=SeasonalExperimentEntryStatus.DRAFT,
    )


class SeasonalExperimentEntryRule(Protocol):
    """A rule a seasonal experiment entry must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalExperimentEntry) -> list[str]: ...


@dataclass
class SeasonalExperimentEntryRateRangeRule:
    min: float
    max: float

    def check(self, item: SeasonalExperimentEntry) -> list[str]:
        value = item.rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"rate {value} is above {self.max}")
        return problems


@dataclass
class SeasonalExperimentEntryLabelLengthRule:
    max_length: int

    def check(self, item: SeasonalExperimentEntry) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalExperimentEntryRequiredCodeRule:
    message: str

    def check(self, item: SeasonalExperimentEntry) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalExperimentEntryValidator:
    """Runs every rule of a seasonal experiment entry."""

    rules: list[SeasonalExperimentEntryRule]

    def validate(self, item: SeasonalExperimentEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SeasonalExperimentEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalExperimentEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_experiment_entry_validator() -> SeasonalExperimentEntryValidator:
    return SeasonalExperimentEntryValidator(
        rules=[SeasonalExperimentEntryRateRangeRule(min=8.4, max=3624.4), SeasonalExperimentEntryLabelLengthRule(max_length=3600), SeasonalExperimentEntryRequiredCodeRule(message="seasonal experiment entry needs a value")],
    )


class SeasonalExperimentEntryStore(Protocol):
    """Keeps seasonal experiment entries by code."""

    def find(self, code: str) -> SeasonalExperimentEntry | None: ...

    def save(self, item: SeasonalExperimentEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalExperimentEntry]: ...


@dataclass
class MemorySeasonalExperimentEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalExperimentEntry]
    order: list[str]

    def find(self, code: str) -> SeasonalExperimentEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalExperimentEntry) -> None:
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

    def list(self) -> list[SeasonalExperimentEntry]:
        out: list[SeasonalExperimentEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_experiment_entry_store() -> SeasonalExperimentEntryStore:
    return MemorySeasonalExperimentEntryStore(items={}, order=[])


@dataclass
class CachedSeasonalExperimentEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalExperimentEntryStore
    entries: dict[str, SeasonalExperimentEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalExperimentEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalExperimentEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalExperimentEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalExperimentEntry]:
        return self.inner.list()


def new_cached_seasonal_experiment_entry_store(
    inner: MemorySeasonalExperimentEntryStore,
    ttl: int,
    clock: Clock,
) -> SeasonalExperimentEntryStore:
    return CachedSeasonalExperimentEntryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalExperimentEntryQuery:
    """Selects seasonal experiment entries. Empty fields match all."""

    region: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalExperimentEntry) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalExperimentEntry]) -> list[SeasonalExperimentEntry]:
        matched: list[SeasonalExperimentEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_experiment_entries(
    store: SeasonalExperimentEntryStore,
    query: SeasonalExperimentEntryQuery,
) -> list[SeasonalExperimentEntry]:
    return query.apply(store.list())


class SeasonalExperimentEntryModifier(Protocol):
    """One step of the seasonal experiment entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalExperimentEntry, value: float) -> float: ...


@dataclass
class CapSeasonalExperimentEntryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SeasonalExperimentEntry, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingSeasonalExperimentEntryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SeasonalExperimentEntry, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentSeasonalExperimentEntryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SeasonalExperimentEntry, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredSeasonalExperimentEntryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SeasonalExperimentEntry, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class SeasonalExperimentEntryEngine:
    """Runs the seasonal experiment entry steps in order and keeps a trace of each."""

    steps: list[SeasonalExperimentEntryModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: SeasonalExperimentEntry) -> float:
        current = item.adjusted_exposure()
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

    def evaluate_all(self, items: list[SeasonalExperimentEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_seasonal_experiment_entry_engine() -> SeasonalExperimentEntryEngine:
    return SeasonalExperimentEntryEngine(
        steps=[CapSeasonalExperimentEntryAdjuster(cap=28104.0), RoundingSeasonalExperimentEntryAdjuster(step=0.5), PercentSeasonalExperimentEntryAdjuster(percent=16.0), TieredSeasonalExperimentEntryAdjuster(bounds=[6912.0, 7505.0, 7782.0], rates=[1.09, 1.17, 1.06])],
        trace=[],
        floor=2.9,
        ceiling=17565.4,
    )


@dataclass
class SeasonalExperimentEntryReport:
    """Totals of seasonal experiment entries by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_seasonal_experiment_entry_report(
    title: str,
    items: list[SeasonalExperimentEntry],
    clock: Clock,
) -> SeasonalExperimentEntryReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return SeasonalExperimentEntryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class SeasonalExperimentEntryCoordinator:
    """Moves seasonal experiment entries through their life cycle and keeps a journal of what it did."""

    store: SeasonalExperimentEntryStore
    validator: SeasonalExperimentEntryValidator
    clock: Clock
    journal: list[str]
    engine: SeasonalExperimentEntryEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal experiment entry {code} not found")
        self.validator.require_valid(item)
        item.move_to(SeasonalExperimentEntryStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal experiment entry {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SeasonalExperimentEntryStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal experiment entry {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_seasonal_experiment_entry_coordinator(
    store: SeasonalExperimentEntryStore,
    clock: Clock,
) -> SeasonalExperimentEntryCoordinator:
    return SeasonalExperimentEntryCoordinator(
        store=store,
        validator=default_seasonal_experiment_entry_validator(),
        clock=clock,
        journal=[],
        engine=default_seasonal_experiment_entry_engine(),
    )


def merge_seasonal_experiment_entry_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_seasonal_experiment_entry(score: float) -> str:
    """Names the band a seasonal experiment entry score falls in."""
    if score < 15.9:
        return "low"
    if score < 37.7:
        return "elevated"
    return "watch"
