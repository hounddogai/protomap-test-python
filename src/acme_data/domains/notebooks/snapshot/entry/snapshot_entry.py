"""Snapshot entries: the record, its validation rules, stores, calculation, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.schedule.mapping.legacy_schedule_mapping import legacy_schedule_mapping_bucket
from acme_data.domains.notebooks.schedule.mapping.manual_schedule_request import ManualScheduleRequest
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class SnapshotEntryStatus(StrEnum):
    """Where a snapshot entry is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class SnapshotEntry:
    """A snapshot entry. Its code is unique within a tenant."""

    code: str
    label: str
    description: str
    null_ratio: float
    title: str
    approved: bool
    name: str
    maximum: float
    status: SnapshotEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SnapshotEntryStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: SnapshotEntryStatus) -> bool:
        match self.status:
            case SnapshotEntryStatus.CREATED:
                return next_ == SnapshotEntryStatus.VALIDATED or next_ == SnapshotEntryStatus.PUBLISHED
            case SnapshotEntryStatus.VALIDATED:
                return next_ == SnapshotEntryStatus.RETIRED
            case SnapshotEntryStatus.PUBLISHED:
                return next_ == SnapshotEntryStatus.RETIRED
        return False

    def move_to(self, next_: SnapshotEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"snapshot entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'snapshot entry'} {self.code}"

    def projected_load(self) -> float:
        return round(self.null_ratio * self.maximum, 2)

    def copy(self) -> SnapshotEntry:
        return SnapshotEntry(
            code=self.code,
            label=self.label,
            description=self.description,
            null_ratio=self.null_ratio,
            title=self.title,
            approved=self.approved,
            name=self.name,
            maximum=self.maximum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_snapshot_entry(code: str, label: str) -> SnapshotEntry:
    """Starts a snapshot entry in status created."""
    return SnapshotEntry(
        code=code,
        label=label,
        description="",
        null_ratio=0.0,
        title="",
        approved=False,
        name="",
        maximum=0.0,
        status=SnapshotEntryStatus.CREATED,
    )


class SnapshotEntryRule(Protocol):
    """A rule a snapshot entry must pass. Check returns its problems, or none."""

    def check(self, item: SnapshotEntry) -> list[str]: ...


@dataclass
class SnapshotEntryApprovedGuardRule:
    limit: float

    def check(self, item: SnapshotEntry) -> list[str]:
        if item.approved and item.null_ratio > self.limit:
            return [f"null ratio {item.null_ratio} exceeds {self.limit} while approved"]
        return []


@dataclass
class SnapshotEntryAllowedTitleRule:
    allowed: list[str]

    def check(self, item: SnapshotEntry) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is stale"]
        return []


@dataclass
class SnapshotEntryRequiredTitleRule:
    message: str

    def check(self, item: SnapshotEntry) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class SnapshotEntryLabelLengthRule:
    max_length: int

    def check(self, item: SnapshotEntry) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SnapshotEntryCodePrefixRule:
    prefix: str

    def check(self, item: SnapshotEntry) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SnapshotEntryValidator:
    """Runs every rule of a snapshot entry."""

    rules: list[SnapshotEntryRule]

    def validate(self, item: SnapshotEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SnapshotEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SnapshotEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_snapshot_entry_validator() -> SnapshotEntryValidator:
    return SnapshotEntryValidator(
        rules=[SnapshotEntryApprovedGuardRule(limit=6.5), SnapshotEntryAllowedTitleRule(allowed=["seasonal"]), SnapshotEntryRequiredTitleRule(message="snapshot entry needs this field"), SnapshotEntryLabelLengthRule(max_length=3600), SnapshotEntryCodePrefixRule(prefix="ACM")],
    )


class SnapshotEntryStore(Protocol):
    """Keeps snapshot entries by code."""

    def find(self, code: str) -> SnapshotEntry | None: ...

    def save(self, item: SnapshotEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SnapshotEntry]: ...


@dataclass
class MemorySnapshotEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SnapshotEntry]
    order: list[str]

    def find(self, code: str) -> SnapshotEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SnapshotEntry) -> None:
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

    def list(self) -> list[SnapshotEntry]:
        out: list[SnapshotEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_snapshot_entry_store() -> SnapshotEntryStore:
    return MemorySnapshotEntryStore(items={}, order=[])


@dataclass
class CachedSnapshotEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySnapshotEntryStore
    entries: dict[str, SnapshotEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SnapshotEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SnapshotEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SnapshotEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SnapshotEntry]:
        return self.inner.list()


def new_cached_snapshot_entry_store(inner: MemorySnapshotEntryStore, ttl: int, clock: Clock) -> SnapshotEntryStore:
    return CachedSnapshotEntryStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class SnapshotEntryQuery:
    """Selects snapshot entries. Empty fields match all."""

    label: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: SnapshotEntry) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SnapshotEntry]) -> list[SnapshotEntry]:
        matched: list[SnapshotEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_snapshot_entries(store: SnapshotEntryStore, query: SnapshotEntryQuery) -> list[SnapshotEntry]:
    return query.apply(store.list())


class SnapshotEntryFactor(Protocol):
    """One step of the snapshot entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SnapshotEntry, value: float) -> float: ...


@dataclass
class MinimumSnapshotEntryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SnapshotEntry, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class SnapshotEntryNullRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus null ratio times {self.weight}"

    def adjust(self, item: SnapshotEntry, value: float) -> float:
        return value + item.null_ratio * self.weight


@dataclass
class PercentSnapshotEntryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SnapshotEntry, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapSnapshotEntryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SnapshotEntry, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LabelSnapshotEntryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: SnapshotEntry, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class SnapshotEntryEngine:
    """Runs the snapshot entry steps in order and keeps a trace of each."""

    steps: list[SnapshotEntryFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: SnapshotEntry) -> float:
        current = item.projected_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SnapshotEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_snapshot_entry_engine() -> SnapshotEntryEngine:
    return SnapshotEntryEngine(
        steps=[MinimumSnapshotEntryAdjuster(minimum=45.2), SnapshotEntryNullRatioOffsetAdjuster(weight=0.77), PercentSnapshotEntryAdjuster(percent=0.7), CapSnapshotEntryAdjuster(cap=38522.0), LabelSnapshotEntryAdjuster(factors={"central": 0.79})],
        trace=[],
        floor=2.6,
        ceiling=82826.3,
    )


def merge_snapshot_entry_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def snapshot_entry_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def normalize_snapshot_entry_code(code: str) -> str:
    """Puts a snapshot entry code in its canonical SE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SE-"):
        return clean
    return f"SE-{clean.replace(' ', '-')}"


def summarize_manual_schedule_requests_for_entry(items: list[ManualScheduleRequest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_snapshot_entries_from_request(items: list[ManualScheduleRequest]) -> list[SnapshotEntry]:
    out: list[SnapshotEntry] = []
    for item in items:
        derived = new_snapshot_entry(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def compute_snapshot_entry(item: SnapshotEntry) -> str:
    return legacy_schedule_mapping_bucket(item.projected_load())
