"""Tiered replay entries: the record, its validation rules, stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class TieredReplayEntryStatus(StrEnum):
    """Where a tiered replay entry is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class TieredReplayEntry:
    """The record of a tiered replay entry and its current status."""

    code: str
    label: str
    attempts: int
    accuracy: float
    partition: str
    external_ref: str
    region: str
    bytes_scanned: int
    threshold: float
    notes: str
    status: TieredReplayEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredReplayEntryStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: TieredReplayEntryStatus) -> bool:
        match self.status:
            case TieredReplayEntryStatus.PLANNED:
                match next_:
                    case TieredReplayEntryStatus.CANCELLED:
                        return True
                return False
            case TieredReplayEntryStatus.SCHEDULED:
                match next_:
                    case TieredReplayEntryStatus.COMPLETED:
                        return True
                return False
            case TieredReplayEntryStatus.IN_PROGRESS:
                match next_:
                    case TieredReplayEntryStatus.CANCELLED:
                        return True
                return False
            case TieredReplayEntryStatus.COMPLETED:
                return next_ == TieredReplayEntryStatus.CANCELLED
        return False

    def move_to(self, next_: TieredReplayEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered replay entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def net_load(self) -> float:
        return round(float(self.attempts) + self.threshold, 2)

    def copy(self) -> TieredReplayEntry:
        return TieredReplayEntry(
            code=self.code,
            label=self.label,
            attempts=self.attempts,
            accuracy=self.accuracy,
            partition=self.partition,
            external_ref=self.external_ref,
            region=self.region,
            bytes_scanned=self.bytes_scanned,
            threshold=self.threshold,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_tiered_replay_entry(code: str, label: str) -> TieredReplayEntry:
    """Starts a tiered replay entry in status planned."""
    return TieredReplayEntry(
        code=code,
        label=label,
        attempts=0,
        accuracy=0.0,
        partition="",
        external_ref="",
        region="",
        bytes_scanned=0,
        threshold=0.0,
        notes="",
        status=TieredReplayEntryStatus.PLANNED,
    )


class TieredReplayEntryRule(Protocol):
    """A rule a tiered replay entry must pass. Check returns its problems, or none."""

    def check(self, item: TieredReplayEntry) -> list[str]: ...


@dataclass
class TieredReplayEntryExternalRefLengthRule:
    max_length: int

    def check(self, item: TieredReplayEntry) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredReplayEntryPartitionLengthRule:
    max_length: int

    def check(self, item: TieredReplayEntry) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredReplayEntryRequiredExternalRefRule:
    message: str

    def check(self, item: TieredReplayEntry) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredReplayEntryRequiredPartitionRule:
    message: str

    def check(self, item: TieredReplayEntry) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredReplayEntryValidator:
    """Runs every rule of a tiered replay entry."""

    rules: list[TieredReplayEntryRule]

    def validate(self, item: TieredReplayEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TieredReplayEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredReplayEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_replay_entry_validator() -> TieredReplayEntryValidator:
    return TieredReplayEntryValidator(
        rules=[TieredReplayEntryExternalRefLengthRule(max_length=86400), TieredReplayEntryPartitionLengthRule(max_length=32), TieredReplayEntryRequiredExternalRefRule(message="tiered replay entry needs this field"), TieredReplayEntryRequiredPartitionRule(message="tiered replay entry needs a value")],
    )


class TieredReplayEntryStore(Protocol):
    """Keeps tiered replay entries by code."""

    def find(self, code: str) -> TieredReplayEntry | None: ...

    def save(self, item: TieredReplayEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredReplayEntry]: ...


@dataclass
class MemoryTieredReplayEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredReplayEntry]
    order: list[str]

    def find(self, code: str) -> TieredReplayEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredReplayEntry) -> None:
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

    def list(self) -> list[TieredReplayEntry]:
        out: list[TieredReplayEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_replay_entry_store() -> TieredReplayEntryStore:
    return MemoryTieredReplayEntryStore(items={}, order=[])


@dataclass
class CachedTieredReplayEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredReplayEntryStore
    entries: dict[str, TieredReplayEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredReplayEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredReplayEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredReplayEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredReplayEntry]:
        return self.inner.list()


def new_cached_tiered_replay_entry_store(
    inner: MemoryTieredReplayEntryStore,
    ttl: int,
    clock: Clock,
) -> TieredReplayEntryStore:
    return CachedTieredReplayEntryStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class TieredReplayEntryQuery:
    """Selects tiered replay entries. Empty fields match all."""

    region: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: TieredReplayEntry) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredReplayEntry]) -> list[TieredReplayEntry]:
        matched: list[TieredReplayEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_replay_entries(
    store: TieredReplayEntryStore,
    query: TieredReplayEntryQuery,
) -> list[TieredReplayEntry]:
    return query.apply(store.list())


class TieredReplayEntryModifier(Protocol):
    """One step of the tiered replay entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredReplayEntry, value: float) -> float: ...


@dataclass
class RegionTieredReplayEntryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: TieredReplayEntry, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumTieredReplayEntryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TieredReplayEntry, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentTieredReplayEntryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TieredReplayEntry, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapTieredReplayEntryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TieredReplayEntry, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredReplayEntryEngine:
    """Runs the tiered replay entry steps in order and keeps a trace of each."""

    steps: list[TieredReplayEntryModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: TieredReplayEntry) -> float:
        current = item.net_load()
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

    def evaluate_all(self, items: list[TieredReplayEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_tiered_replay_entry_engine() -> TieredReplayEntryEngine:
    return TieredReplayEntryEngine(
        steps=[RegionTieredReplayEntryAdjuster(factors={"south": 1.16}), MinimumTieredReplayEntryAdjuster(minimum=8.0), PercentTieredReplayEntryAdjuster(percent=23.3), CapTieredReplayEntryAdjuster(cap=17088.0)],
        trace=[],
        floor=0.1,
        ceiling=82667.3,
    )


@dataclass
class TieredReplayEntryReport:
    """Totals of tiered replay entries by region."""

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


def build_tiered_replay_entry_report(
    title: str,
    items: list[TieredReplayEntry],
    clock: Clock,
) -> TieredReplayEntryReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_load()
        counts[key] = counts.get(key, 0) + 1
    return TieredReplayEntryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def tiered_replay_entry_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 79329.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 79329.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_tiered_replay_entry(score: float) -> str:
    """Names the band a tiered replay entry score falls in."""
    if score < 13.3:
        return "low"
    if score < 15.2:
        return "critical"
    return "minimal"


def tiered_replay_entry_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"
