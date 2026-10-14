"""Storage tier cycles: the record, its validation rules, stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class StorageTierCycleStatus(StrEnum):
    """Where a storage tier cycle is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class StorageTierCycle:
    """A storage tier cycle. Its code is unique within a tenant."""

    code: str
    label: str
    grace_days: int
    row_count: int
    limit: int
    active: bool
    description: str
    accuracy: float
    status: StorageTierCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StorageTierCycleStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: StorageTierCycleStatus) -> bool:
        match self.status:
            case StorageTierCycleStatus.DRAFT:
                match next_:
                    case StorageTierCycleStatus.ACTIVE | StorageTierCycleStatus.SUSPENDED:
                        return True
                return False
            case StorageTierCycleStatus.PENDING:
                match next_:
                    case StorageTierCycleStatus.ACTIVE | StorageTierCycleStatus.CLOSED:
                        return True
                return False
            case StorageTierCycleStatus.ACTIVE:
                return next_ == StorageTierCycleStatus.SUSPENDED
            case StorageTierCycleStatus.SUSPENDED:
                match next_:
                    case StorageTierCycleStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: StorageTierCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"storage tier cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def effective_exposure(self) -> float:
        return round(float(self.row_count) + self.accuracy, 2)

    def copy(self) -> StorageTierCycle:
        return StorageTierCycle(
            code=self.code,
            label=self.label,
            grace_days=self.grace_days,
            row_count=self.row_count,
            limit=self.limit,
            active=self.active,
            description=self.description,
            accuracy=self.accuracy,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_storage_tier_cycle(code: str, label: str) -> StorageTierCycle:
    """Starts a storage tier cycle in status draft."""
    return StorageTierCycle(
        code=code,
        label=label,
        grace_days=0,
        row_count=0,
        limit=0,
        active=False,
        description="",
        accuracy=0.0,
        status=StorageTierCycleStatus.DRAFT,
    )


class StorageTierCycleRule(Protocol):
    """A rule a storage tier cycle must pass. Check returns its problems, or none."""

    def check(self, item: StorageTierCycle) -> list[str]: ...


@dataclass
class StorageTierCycleCodePrefixRule:
    prefix: str

    def check(self, item: StorageTierCycle) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class StorageTierCycleRequiredLabelRule:
    message: str

    def check(self, item: StorageTierCycle) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class StorageTierCycleAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: StorageTierCycle) -> list[str]:
        value = item.accuracy
        if value < self.min or value > self.max:
            return [f"accuracy {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StorageTierCycleDescriptionLengthRule:
    max_length: int

    def check(self, item: StorageTierCycle) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StorageTierCycleRequiredCodeRule:
    message: str

    def check(self, item: StorageTierCycle) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class StorageTierCycleValidator:
    """Runs every rule of a storage tier cycle."""

    rules: list[StorageTierCycleRule]

    def validate(self, item: StorageTierCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StorageTierCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StorageTierCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_storage_tier_cycle_validator() -> StorageTierCycleValidator:
    return StorageTierCycleValidator(
        rules=[StorageTierCycleCodePrefixRule(prefix="REF"), StorageTierCycleRequiredLabelRule(message="storage tier cycle needs a value"), StorageTierCycleAccuracyRangeRule(min=5.9, max=302.3), StorageTierCycleDescriptionLengthRule(max_length=255), StorageTierCycleRequiredCodeRule(message="storage tier cycle needs this field")],
    )


class StorageTierCycleStore(Protocol):
    """Keeps storage tier cycles by code."""

    def find(self, code: str) -> StorageTierCycle | None: ...

    def save(self, item: StorageTierCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StorageTierCycle]: ...


@dataclass
class MemoryStorageTierCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StorageTierCycle]
    order: list[str]

    def find(self, code: str) -> StorageTierCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StorageTierCycle) -> None:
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

    def list(self) -> list[StorageTierCycle]:
        out: list[StorageTierCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_storage_tier_cycle_store() -> StorageTierCycleStore:
    return MemoryStorageTierCycleStore(items={}, order=[])


@dataclass
class CachedStorageTierCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStorageTierCycleStore
    entries: dict[str, StorageTierCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StorageTierCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StorageTierCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StorageTierCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StorageTierCycle]:
        return self.inner.list()


def new_cached_storage_tier_cycle_store(
    inner: MemoryStorageTierCycleStore,
    ttl: int,
    clock: Clock,
) -> StorageTierCycleStore:
    return CachedStorageTierCycleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class StorageTierCycleQuery:
    """Selects storage tier cycles. Empty fields match all."""

    label: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: StorageTierCycle) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StorageTierCycle]) -> list[StorageTierCycle]:
        matched: list[StorageTierCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_storage_tier_cycles(store: StorageTierCycleStore, query: StorageTierCycleQuery) -> list[StorageTierCycle]:
    return query.apply(store.list())


class StorageTierCycleModifier(Protocol):
    """One step of the storage tier cycle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StorageTierCycle, value: float) -> float: ...


@dataclass
class RoundingStorageTierCycleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StorageTierCycle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentStorageTierCycleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StorageTierCycle, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumStorageTierCycleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StorageTierCycle, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedStorageTierCycleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StorageTierCycle, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredStorageTierCycleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StorageTierCycle, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class StorageTierCycleEngine:
    """Runs the storage tier cycle steps in order and keeps a trace of each."""

    steps: list[StorageTierCycleModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: StorageTierCycle) -> float:
        current = item.effective_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StorageTierCycle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_storage_tier_cycle_engine(flags: Registry) -> StorageTierCycleEngine:
    return StorageTierCycleEngine(
        steps=[RoundingStorageTierCycleAdjuster(step=0.25), PercentStorageTierCycleAdjuster(percent=-16.3), MinimumStorageTierCycleAdjuster(minimum=8.4), FlaggedStorageTierCycleAdjuster(flags=flags, flag="storage-tier-cycle-regional", percent=-8.6), TieredStorageTierCycleAdjuster(bounds=[5498.0, 6335.0, 9179.0], rates=[1.08, 1.13, 0.89])],
        trace=[],
        floor=3.7,
        ceiling=61017.2,
    )


@dataclass
class StorageTierCycleView:
    """How screens and exports show a storage tier cycle."""

    code_text: str
    label: str
    grace_days: str
    row_count: str
    limit: str
    active: str
    description_text: str
    accuracy: str
    status_label: str


def to_storage_tier_cycle_view(item: StorageTierCycle) -> StorageTierCycleView:
    return StorageTierCycleView(
        code_text=item.code,
        label=truncate(item.label, 80),
        grace_days=str(item.grace_days),
        row_count=str(item.row_count),
        limit=str(item.limit),
        active=f"{item.active}",
        description_text=item.description,
        accuracy=format(item.accuracy, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_storage_tier_cycle_views(items: list[StorageTierCycle]) -> list[StorageTierCycleView]:
    views: list[StorageTierCycleView] = []
    for item in items:
        views.append(to_storage_tier_cycle_view(item))
    return views


def sum_storage_tier_cycle_view(view: StorageTierCycleView) -> float:
    parsed_grace_days = int(view.grace_days)
    parsed_row_count = int(view.row_count)
    parsed_limit = int(view.limit)
    return float(parsed_grace_days) + float(parsed_row_count) + float(parsed_limit)


@dataclass
class StorageTierCycleReport:
    """Totals of storage tier cycles by label."""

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


def build_storage_tier_cycle_report(
    title: str,
    items: list[StorageTierCycle],
    clock: Clock,
) -> StorageTierCycleReport:
    groups: dict[str, list[StorageTierCycle]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[StorageTierCycle] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_exposure()), 2)
        counts[key] = len(members)
    return StorageTierCycleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_storage_tier_cycle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_storage_tier_cycle_code(code: str) -> str:
    """Puts a storage tier cycle code in its canonical STC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("STC-"):
        return clean
    return f"STC-{clean.replace(' ', '-')}"


def storage_tier_cycle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 25321.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 25321.0:
            break
        spent += amount
        accepted += 1
    return accepted


def storage_tier_cycle_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600
