"""Global analysis adjustments: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class GlobalAnalysisAdjustmentStatus(StrEnum):
    """Where a global analysis adjustment is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class GlobalAnalysisAdjustment:
    """One global analysis adjustment, with what the planners need to act on it."""

    code: str
    name: str
    version: int
    threshold: float
    weight: float
    country: str
    status: GlobalAnalysisAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalAnalysisAdjustmentStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: GlobalAnalysisAdjustmentStatus) -> bool:
        match self.status:
            case GlobalAnalysisAdjustmentStatus.PLANNED:
                return next_ == GlobalAnalysisAdjustmentStatus.IN_PROGRESS
            case GlobalAnalysisAdjustmentStatus.SCHEDULED:
                match next_:
                    case GlobalAnalysisAdjustmentStatus.COMPLETED | GlobalAnalysisAdjustmentStatus.CANCELLED:
                        return True
                return False
            case GlobalAnalysisAdjustmentStatus.IN_PROGRESS:
                return next_ == GlobalAnalysisAdjustmentStatus.COMPLETED or next_ == GlobalAnalysisAdjustmentStatus.CANCELLED
            case GlobalAnalysisAdjustmentStatus.COMPLETED:
                return next_ == GlobalAnalysisAdjustmentStatus.CANCELLED
        return False

    def move_to(self, next_: GlobalAnalysisAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global analysis adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def net_value(self) -> float:
        return round(float(self.version) - self.threshold, 2)

    def copy(self) -> GlobalAnalysisAdjustment:
        return GlobalAnalysisAdjustment(
            code=self.code,
            name=self.name,
            version=self.version,
            threshold=self.threshold,
            weight=self.weight,
            country=self.country,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_global_analysis_adjustment(code: str, name: str) -> GlobalAnalysisAdjustment:
    """Starts a global analysis adjustment in status planned."""
    return GlobalAnalysisAdjustment(
        code=code,
        name=name,
        version=0,
        threshold=0.0,
        weight=0.0,
        country="",
        status=GlobalAnalysisAdjustmentStatus.PLANNED,
    )


class GlobalAnalysisAdjustmentRule(Protocol):
    """A rule a global analysis adjustment must pass. Check returns its problems, or none."""

    def check(self, item: GlobalAnalysisAdjustment) -> list[str]: ...


@dataclass
class GlobalAnalysisAdjustmentRequiredCodeRule:
    message: str

    def check(self, item: GlobalAnalysisAdjustment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalAnalysisAdjustmentRequiredNameRule:
    message: str

    def check(self, item: GlobalAnalysisAdjustment) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalAnalysisAdjustmentCountryLengthRule:
    max_length: int

    def check(self, item: GlobalAnalysisAdjustment) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalAnalysisAdjustmentThresholdRangeRule:
    min: float
    max: float

    def check(self, item: GlobalAnalysisAdjustment) -> list[str]:
        value = item.threshold
        if value < self.min or value > self.max:
            return [f"threshold {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalAnalysisAdjustmentWeightRangeRule:
    min: float
    max: float

    def check(self, item: GlobalAnalysisAdjustment) -> list[str]:
        value = item.weight
        if value < self.min or value > self.max:
            return [f"weight {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalAnalysisAdjustmentValidator:
    """Runs every rule of a global analysis adjustment."""

    rules: list[GlobalAnalysisAdjustmentRule]

    def validate(self, item: GlobalAnalysisAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalAnalysisAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalAnalysisAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_analysis_adjustment_validator() -> GlobalAnalysisAdjustmentValidator:
    return GlobalAnalysisAdjustmentValidator(
        rules=[GlobalAnalysisAdjustmentRequiredCodeRule(message="global analysis adjustment needs an entry"), GlobalAnalysisAdjustmentRequiredNameRule(message="global analysis adjustment needs a value"), GlobalAnalysisAdjustmentCountryLengthRule(max_length=3600), GlobalAnalysisAdjustmentThresholdRangeRule(min=5.1, max=3570.8), GlobalAnalysisAdjustmentWeightRangeRule(min=5.1, max=2704.2)],
    )


class GlobalAnalysisAdjustmentStore(Protocol):
    """Keeps global analysis adjustments by code."""

    def find(self, code: str) -> GlobalAnalysisAdjustment | None: ...

    def save(self, item: GlobalAnalysisAdjustment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalAnalysisAdjustment]: ...


@dataclass
class MemoryGlobalAnalysisAdjustmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalAnalysisAdjustment]
    order: list[str]

    def find(self, code: str) -> GlobalAnalysisAdjustment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalAnalysisAdjustment) -> None:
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

    def list(self) -> list[GlobalAnalysisAdjustment]:
        out: list[GlobalAnalysisAdjustment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_analysis_adjustment_store() -> GlobalAnalysisAdjustmentStore:
    return MemoryGlobalAnalysisAdjustmentStore(items={}, order=[])


@dataclass
class CachedGlobalAnalysisAdjustmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalAnalysisAdjustmentStore
    entries: dict[str, GlobalAnalysisAdjustment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalAnalysisAdjustment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalAnalysisAdjustment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalAnalysisAdjustment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalAnalysisAdjustment]:
        return self.inner.list()


def new_cached_global_analysis_adjustment_store(
    inner: MemoryGlobalAnalysisAdjustmentStore,
    ttl: int,
    clock: Clock,
) -> GlobalAnalysisAdjustmentStore:
    return CachedGlobalAnalysisAdjustmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalAnalysisAdjustmentQuery:
    """Selects global analysis adjustments. Empty fields match all."""

    country: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalAnalysisAdjustment) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalAnalysisAdjustment]) -> list[GlobalAnalysisAdjustment]:
        matched: list[GlobalAnalysisAdjustment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_analysis_adjustments(
    store: GlobalAnalysisAdjustmentStore,
    query: GlobalAnalysisAdjustmentQuery,
) -> list[GlobalAnalysisAdjustment]:
    return query.apply(store.list())


@dataclass
class GlobalAnalysisAdjustmentReport:
    """Totals of global analysis adjustments by country."""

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


def build_global_analysis_adjustment_report(
    title: str,
    items: list[GlobalAnalysisAdjustment],
    clock: Clock,
) -> GlobalAnalysisAdjustmentReport:
    groups: dict[str, list[GlobalAnalysisAdjustment]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[GlobalAnalysisAdjustment] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_value()), 2)
        counts[key] = len(members)
    return GlobalAnalysisAdjustmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class GlobalAnalysisAdjustmentCoordinator:
    """Moves global analysis adjustments through their life cycle and keeps a journal of what it did."""

    store: GlobalAnalysisAdjustmentStore
    validator: GlobalAnalysisAdjustmentValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global analysis adjustment {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalAnalysisAdjustmentStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global analysis adjustment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalAnalysisAdjustmentStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def review_stale(self, cutoff: int) -> int:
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


def new_global_analysis_adjustment_coordinator(
    store: GlobalAnalysisAdjustmentStore,
    clock: Clock,
) -> GlobalAnalysisAdjustmentCoordinator:
    return GlobalAnalysisAdjustmentCoordinator(
        store=store,
        validator=default_global_analysis_adjustment_validator(),
        clock=clock,
        journal=[],
    )


def global_analysis_adjustment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 47347.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 47347.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_global_analysis_adjustment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def global_analysis_adjustment_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"
