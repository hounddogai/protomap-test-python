"""Tiered warehouse credit entries: the record, its validation rules, stores, calculation, views, reports, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class TieredWarehouseCreditEntryStatus(StrEnum):
    """Where a tiered warehouse credit entry is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class TieredWarehouseCreditEntry:
    """A tiered warehouse credit entry as the warehouse credit team keeps it."""

    code: str
    title: str
    batch_size: int
    pinned: bool
    revision: int
    version: int
    label: str
    grace_days: int
    summary: str
    status: TieredWarehouseCreditEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredWarehouseCreditEntryStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: TieredWarehouseCreditEntryStatus) -> bool:
        match self.status:
            case TieredWarehouseCreditEntryStatus.PLANNED:
                match next_:
                    case TieredWarehouseCreditEntryStatus.IN_PROGRESS | TieredWarehouseCreditEntryStatus.COMPLETED:
                        return True
                return False
            case TieredWarehouseCreditEntryStatus.SCHEDULED:
                return next_ == TieredWarehouseCreditEntryStatus.COMPLETED or next_ == TieredWarehouseCreditEntryStatus.CANCELLED
            case TieredWarehouseCreditEntryStatus.IN_PROGRESS:
                match next_:
                    case TieredWarehouseCreditEntryStatus.COMPLETED | TieredWarehouseCreditEntryStatus.CANCELLED:
                        return True
                return False
            case TieredWarehouseCreditEntryStatus.COMPLETED:
                return next_ == TieredWarehouseCreditEntryStatus.CANCELLED
        return False

    def move_to(self, next_: TieredWarehouseCreditEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered warehouse credit entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code}: {self.title}"

    def net_volume(self) -> float:
        return round(float(self.revision) * float(self.version), 2)

    def copy(self) -> TieredWarehouseCreditEntry:
        return TieredWarehouseCreditEntry(
            code=self.code,
            title=self.title,
            batch_size=self.batch_size,
            pinned=self.pinned,
            revision=self.revision,
            version=self.version,
            label=self.label,
            grace_days=self.grace_days,
            summary=self.summary,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_tiered_warehouse_credit_entry(code: str, title: str) -> TieredWarehouseCreditEntry:
    """Starts a tiered warehouse credit entry in status planned."""
    return TieredWarehouseCreditEntry(
        code=code,
        title=title,
        batch_size=0,
        pinned=False,
        revision=0,
        version=0,
        label="",
        grace_days=0,
        summary="",
        status=TieredWarehouseCreditEntryStatus.PLANNED,
    )


class TieredWarehouseCreditEntryRule(Protocol):
    """A rule a tiered warehouse credit entry must pass. Check returns its problems, or none."""

    def check(self, item: TieredWarehouseCreditEntry) -> list[str]: ...


@dataclass
class TieredWarehouseCreditEntryCodePrefixRule:
    prefix: str

    def check(self, item: TieredWarehouseCreditEntry) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class TieredWarehouseCreditEntryRequiredSummaryRule:
    message: str

    def check(self, item: TieredWarehouseCreditEntry) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredWarehouseCreditEntryPinnedGuardRule:
    limit: int

    def check(self, item: TieredWarehouseCreditEntry) -> list[str]:
        if item.pinned and item.batch_size > self.limit:
            return [f"batch size {item.batch_size} exceeds {self.limit} while pinned"]
        return []


@dataclass
class TieredWarehouseCreditEntryBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: TieredWarehouseCreditEntry) -> list[str]:
        value = item.batch_size
        if value < self.min or value > self.max:
            return [f"batch size {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredWarehouseCreditEntryValidator:
    """Runs every rule of a tiered warehouse credit entry."""

    rules: list[TieredWarehouseCreditEntryRule]

    def validate(self, item: TieredWarehouseCreditEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredWarehouseCreditEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredWarehouseCreditEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_warehouse_credit_entry_validator() -> TieredWarehouseCreditEntryValidator:
    return TieredWarehouseCreditEntryValidator(
        rules=[TieredWarehouseCreditEntryCodePrefixRule(prefix="X"), TieredWarehouseCreditEntryRequiredSummaryRule(message="tiered warehouse credit entry needs an entry"), TieredWarehouseCreditEntryPinnedGuardRule(limit=1000), TieredWarehouseCreditEntryBatchSizeRangeRule(min=1000, max=3600)],
    )


class TieredWarehouseCreditEntryStore(Protocol):
    """Keeps tiered warehouse credit entries by code."""

    def find(self, code: str) -> TieredWarehouseCreditEntry | None: ...

    def save(self, item: TieredWarehouseCreditEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredWarehouseCreditEntry]: ...


@dataclass
class MemoryTieredWarehouseCreditEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredWarehouseCreditEntry]
    order: list[str]

    def find(self, code: str) -> TieredWarehouseCreditEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredWarehouseCreditEntry) -> None:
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

    def list(self) -> list[TieredWarehouseCreditEntry]:
        out: list[TieredWarehouseCreditEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_warehouse_credit_entry_store() -> TieredWarehouseCreditEntryStore:
    return MemoryTieredWarehouseCreditEntryStore(items={}, order=[])


@dataclass
class CachedTieredWarehouseCreditEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredWarehouseCreditEntryStore
    entries: dict[str, TieredWarehouseCreditEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredWarehouseCreditEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredWarehouseCreditEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredWarehouseCreditEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredWarehouseCreditEntry]:
        return self.inner.list()


def new_cached_tiered_warehouse_credit_entry_store(
    inner: MemoryTieredWarehouseCreditEntryStore,
    ttl: int,
    clock: Clock,
) -> TieredWarehouseCreditEntryStore:
    return CachedTieredWarehouseCreditEntryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredWarehouseCreditEntryQuery:
    """Selects tiered warehouse credit entries. Empty fields match all."""

    title: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: TieredWarehouseCreditEntry) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredWarehouseCreditEntry]) -> list[TieredWarehouseCreditEntry]:
        matched: list[TieredWarehouseCreditEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_warehouse_credit_entries(
    store: TieredWarehouseCreditEntryStore,
    query: TieredWarehouseCreditEntryQuery,
) -> list[TieredWarehouseCreditEntry]:
    return query.apply(store.list())


class TieredWarehouseCreditEntryModifier(Protocol):
    """One step of the tiered warehouse credit entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredWarehouseCreditEntry, value: float) -> float: ...


@dataclass
class CapTieredWarehouseCreditEntryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TieredWarehouseCreditEntry, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumTieredWarehouseCreditEntryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TieredWarehouseCreditEntry, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredTieredWarehouseCreditEntryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TieredWarehouseCreditEntry, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class TieredWarehouseCreditEntryEngine:
    """Runs the tiered warehouse credit entry steps in order and keeps a trace of each."""

    steps: list[TieredWarehouseCreditEntryModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: TieredWarehouseCreditEntry) -> float:
        current = item.net_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TieredWarehouseCreditEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_tiered_warehouse_credit_entry_engine() -> TieredWarehouseCreditEntryEngine:
    return TieredWarehouseCreditEntryEngine(
        steps=[CapTieredWarehouseCreditEntryAdjuster(cap=27868.0), MinimumTieredWarehouseCreditEntryAdjuster(minimum=29.9), TieredTieredWarehouseCreditEntryAdjuster(bounds=[3746.0, 9022.0], rates=[1.15, 0.97])],
        trace=[],
        floor=0.5,
        ceiling=66727.4,
    )


@dataclass
class TieredWarehouseCreditEntryView:
    """How screens and exports show a tiered warehouse credit entry."""

    code: str
    title: str
    batch_size: str
    pinned_text: str
    revision: str
    version_text: str
    label: str
    grace_days_text: str
    summary: str
    status_label: str


def to_tiered_warehouse_credit_entry_view(item: TieredWarehouseCreditEntry) -> TieredWarehouseCreditEntryView:
    return TieredWarehouseCreditEntryView(
        code=item.code,
        title=item.title,
        batch_size=str(item.batch_size),
        pinned_text=f"{item.pinned}",
        revision=str(item.revision),
        version_text=str(item.version),
        label=item.label,
        grace_days_text=str(item.grace_days),
        summary=item.summary,
        status_label=f"{item.status}".upper(),
    )


def to_tiered_warehouse_credit_entry_views(
    items: list[TieredWarehouseCreditEntry],
) -> list[TieredWarehouseCreditEntryView]:
    views: list[TieredWarehouseCreditEntryView] = []
    for item in items:
        views.append(to_tiered_warehouse_credit_entry_view(item))
    return views


def sum_tiered_warehouse_credit_entry_view(view: TieredWarehouseCreditEntryView) -> float:
    parsed_batch_size = int(view.batch_size)
    parsed_revision = int(view.revision)
    parsed_version = int(view.version_text)
    return float(parsed_batch_size) + float(parsed_revision) + float(parsed_version)


@dataclass
class TieredWarehouseCreditEntryReport:
    """Totals of tiered warehouse credit entries by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_tiered_warehouse_credit_entry_report(
    title: str,
    items: list[TieredWarehouseCreditEntry],
    clock: Clock,
) -> TieredWarehouseCreditEntryReport:
    groups: dict[str, list[TieredWarehouseCreditEntry]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[TieredWarehouseCreditEntry] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_volume()), 2)
        counts[key] = len(members)
    return TieredWarehouseCreditEntryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_tiered_warehouse_credit_entry_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def tiered_warehouse_credit_entry_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def probe_tiered_warehouse_credit_entry() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("tiered-warehouse-credit-entry")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
