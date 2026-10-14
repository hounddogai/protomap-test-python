"""Regional feature view entries: the record, its validation rules, stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RegionalFeatureViewEntryStatus(StrEnum):
    """Where a regional feature view entry is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class RegionalFeatureViewEntry:
    """The record of a regional feature view entry and its current status."""

    code: str
    label: str
    external_ref: str
    accuracy: float
    category: str
    job_id: str
    capacity: int
    phone: str
    status: RegionalFeatureViewEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalFeatureViewEntryStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: RegionalFeatureViewEntryStatus) -> bool:
        match self.status:
            case RegionalFeatureViewEntryStatus.OPEN:
                match next_:
                    case RegionalFeatureViewEntryStatus.REOPENED:
                        return True
                return False
            case RegionalFeatureViewEntryStatus.IN_REVIEW:
                match next_:
                    case RegionalFeatureViewEntryStatus.RESOLVED | RegionalFeatureViewEntryStatus.REOPENED:
                        return True
                return False
            case RegionalFeatureViewEntryStatus.RESOLVED:
                match next_:
                    case RegionalFeatureViewEntryStatus.ARCHIVED:
                        return True
                return False
            case RegionalFeatureViewEntryStatus.REOPENED:
                match next_:
                    case RegionalFeatureViewEntryStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalFeatureViewEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional feature view entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'regional feature view entry'} {self.code}"

    def weighted_load(self) -> float:
        return round(float(self.capacity) - self.accuracy, 2)

    def copy(self) -> RegionalFeatureViewEntry:
        return RegionalFeatureViewEntry(
            code=self.code,
            label=self.label,
            external_ref=self.external_ref,
            accuracy=self.accuracy,
            category=self.category,
            job_id=self.job_id,
            capacity=self.capacity,
            phone=self.phone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_regional_feature_view_entry(code: str, label: str) -> RegionalFeatureViewEntry:
    """Starts a regional feature view entry in status open."""
    return RegionalFeatureViewEntry(
        code=code,
        label=label,
        external_ref="",
        accuracy=0.0,
        category="",
        job_id="",
        capacity=0,
        phone="",
        status=RegionalFeatureViewEntryStatus.OPEN,
    )


class RegionalFeatureViewEntryRule(Protocol):
    """A rule a regional feature view entry must pass. Check returns its problems, or none."""

    def check(self, item: RegionalFeatureViewEntry) -> list[str]: ...


@dataclass
class RegionalFeatureViewEntryRequiredLabelRule:
    message: str

    def check(self, item: RegionalFeatureViewEntry) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalFeatureViewEntryCodeLengthRule:
    max_length: int

    def check(self, item: RegionalFeatureViewEntry) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalFeatureViewEntryCapacityRangeRule:
    min: int
    max: int

    def check(self, item: RegionalFeatureViewEntry) -> list[str]:
        value = item.capacity
        if value < self.min or value > self.max:
            return [f"capacity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalFeatureViewEntryCategoryLengthRule:
    max_length: int

    def check(self, item: RegionalFeatureViewEntry) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalFeatureViewEntryValidator:
    """Runs every rule of a regional feature view entry."""

    rules: list[RegionalFeatureViewEntryRule]

    def validate(self, item: RegionalFeatureViewEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalFeatureViewEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalFeatureViewEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_feature_view_entry_validator() -> RegionalFeatureViewEntryValidator:
    return RegionalFeatureViewEntryValidator(
        rules=[RegionalFeatureViewEntryRequiredLabelRule(message="regional feature view entry needs a value"), RegionalFeatureViewEntryCodeLengthRule(max_length=32), RegionalFeatureViewEntryCapacityRangeRule(min=64, max=80), RegionalFeatureViewEntryCategoryLengthRule(max_length=32)],
    )


class RegionalFeatureViewEntryStore(Protocol):
    """Keeps regional feature view entries by code."""

    def find(self, code: str) -> RegionalFeatureViewEntry | None: ...

    def save(self, item: RegionalFeatureViewEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalFeatureViewEntry]: ...


@dataclass
class MemoryRegionalFeatureViewEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalFeatureViewEntry]
    order: list[str]

    def find(self, code: str) -> RegionalFeatureViewEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalFeatureViewEntry) -> None:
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

    def list(self) -> list[RegionalFeatureViewEntry]:
        out: list[RegionalFeatureViewEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_feature_view_entry_store() -> RegionalFeatureViewEntryStore:
    return MemoryRegionalFeatureViewEntryStore(items={}, order=[])


@dataclass
class CachedRegionalFeatureViewEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalFeatureViewEntryStore
    entries: dict[str, RegionalFeatureViewEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalFeatureViewEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalFeatureViewEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalFeatureViewEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalFeatureViewEntry]:
        return self.inner.list()


def new_cached_regional_feature_view_entry_store(
    inner: MemoryRegionalFeatureViewEntryStore,
    ttl: int,
    clock: Clock,
) -> RegionalFeatureViewEntryStore:
    return CachedRegionalFeatureViewEntryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalFeatureViewEntryQuery:
    """Selects regional feature view entries. Empty fields match all."""

    category: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalFeatureViewEntry) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalFeatureViewEntry]) -> list[RegionalFeatureViewEntry]:
        matched: list[RegionalFeatureViewEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_feature_view_entries(
    store: RegionalFeatureViewEntryStore,
    query: RegionalFeatureViewEntryQuery,
) -> list[RegionalFeatureViewEntry]:
    return query.apply(store.list())


class RegionalFeatureViewEntryModifier(Protocol):
    """One step of the regional feature view entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalFeatureViewEntry, value: float) -> float: ...


@dataclass
class RoundingRegionalFeatureViewEntryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalFeatureViewEntry, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredRegionalFeatureViewEntryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RegionalFeatureViewEntry, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumRegionalFeatureViewEntryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RegionalFeatureViewEntry, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RegionalFeatureViewEntryEngine:
    """Runs the regional feature view entry steps in order and keeps a trace of each."""

    steps: list[RegionalFeatureViewEntryModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RegionalFeatureViewEntry) -> float:
        current = item.weighted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RegionalFeatureViewEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_regional_feature_view_entry_engine() -> RegionalFeatureViewEntryEngine:
    return RegionalFeatureViewEntryEngine(
        steps=[RoundingRegionalFeatureViewEntryAdjuster(step=0.5), TieredRegionalFeatureViewEntryAdjuster(bounds=[3727.0, 5865.0, 8686.0], rates=[0.93, 0.81, 0.84]), MinimumRegionalFeatureViewEntryAdjuster(minimum=37.1)],
        trace=[],
        floor=4.3,
        ceiling=82680.0,
    )


@dataclass
class RegionalFeatureViewEntryReport:
    """Totals of regional feature view entries by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_regional_feature_view_entry_report(
    title: str,
    items: list[RegionalFeatureViewEntry],
    clock: Clock,
) -> RegionalFeatureViewEntryReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_load()
        counts[key] = counts.get(key, 0) + 1
    return RegionalFeatureViewEntryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_regional_feature_view_entry(score: float) -> str:
    """Names the band a regional feature view entry score falls in."""
    if score < 18.0:
        return "ok"
    if score < 35.9:
        return "critical"
    if score < 73.8:
        return "low"
    return "high"


def regional_feature_view_entry_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def regional_feature_view_entry_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.78
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def regional_feature_view_entry_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 39871.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 39871.0:
            break
        spent += amount
        accepted += 1
    return accepted
