"""Adaptive training run entries: the record, its validation rules, stores, calculation, views, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.training_run.window.default_training_run_window import (
    DefaultTrainingRunWindow,
    default_training_run_window_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.text import normalize, truncate


class AdaptiveTrainingRunEntryStatus(StrEnum):
    """Where a adaptive training run entry is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class AdaptiveTrainingRunEntry:
    """One adaptive training run entry, with what the planners need to act on it."""

    code: str
    label: str
    ceiling: float
    archived: bool
    schema_version: int
    source: str
    phone: str
    owner_id: str
    channel: str
    status: AdaptiveTrainingRunEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveTrainingRunEntryStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveTrainingRunEntryStatus) -> bool:
        match self.status:
            case AdaptiveTrainingRunEntryStatus.DRAFT:
                return next_ == AdaptiveTrainingRunEntryStatus.ACTIVE or next_ == AdaptiveTrainingRunEntryStatus.SUSPENDED
            case AdaptiveTrainingRunEntryStatus.PENDING:
                match next_:
                    case AdaptiveTrainingRunEntryStatus.ACTIVE | AdaptiveTrainingRunEntryStatus.CLOSED:
                        return True
                return False
            case AdaptiveTrainingRunEntryStatus.ACTIVE:
                return next_ == AdaptiveTrainingRunEntryStatus.SUSPENDED or next_ == AdaptiveTrainingRunEntryStatus.CLOSED
            case AdaptiveTrainingRunEntryStatus.SUSPENDED:
                match next_:
                    case AdaptiveTrainingRunEntryStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveTrainingRunEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive training run entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def projected_volume(self) -> float:
        return round(self.ceiling + float(self.schema_version), 2)

    def copy(self) -> AdaptiveTrainingRunEntry:
        return AdaptiveTrainingRunEntry(
            code=self.code,
            label=self.label,
            ceiling=self.ceiling,
            archived=self.archived,
            schema_version=self.schema_version,
            source=self.source,
            phone=self.phone,
            owner_id=self.owner_id,
            channel=self.channel,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_adaptive_training_run_entry(code: str, label: str) -> AdaptiveTrainingRunEntry:
    """Starts a adaptive training run entry in status draft."""
    return AdaptiveTrainingRunEntry(
        code=code,
        label=label,
        ceiling=0.0,
        archived=False,
        schema_version=0,
        source="",
        phone="",
        owner_id="",
        channel="",
        status=AdaptiveTrainingRunEntryStatus.DRAFT,
    )


class AdaptiveTrainingRunEntryRule(Protocol):
    """A rule a adaptive training run entry must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveTrainingRunEntry) -> list[str]: ...


@dataclass
class AdaptiveTrainingRunEntryRequiredSourceRule:
    message: str

    def check(self, item: AdaptiveTrainingRunEntry) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveTrainingRunEntryCodePrefixRule:
    prefix: str

    def check(self, item: AdaptiveTrainingRunEntry) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AdaptiveTrainingRunEntrySchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveTrainingRunEntry) -> list[str]:
        value = item.schema_version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"schema version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"schema version {value} is above {self.max}")
        return problems


@dataclass
class AdaptiveTrainingRunEntryAllowedPhoneRule:
    allowed: list[str]

    def check(self, item: AdaptiveTrainingRunEntry) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.phone) in self.allowed:
            return [f"phone {item.phone} is blocked"]
        return []


@dataclass
class AdaptiveTrainingRunEntryValidator:
    """Runs every rule of a adaptive training run entry."""

    rules: list[AdaptiveTrainingRunEntryRule]

    def validate(self, item: AdaptiveTrainingRunEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveTrainingRunEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveTrainingRunEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_training_run_entry_validator() -> AdaptiveTrainingRunEntryValidator:
    return AdaptiveTrainingRunEntryValidator(
        rules=[AdaptiveTrainingRunEntryRequiredSourceRule(message="adaptive training run entry needs this field"), AdaptiveTrainingRunEntryCodePrefixRule(prefix="REF"), AdaptiveTrainingRunEntrySchemaVersionRangeRule(min=32, max=32), AdaptiveTrainingRunEntryAllowedPhoneRule(allowed=[])],
    )


class AdaptiveTrainingRunEntryStore(Protocol):
    """Keeps adaptive training run entries by code."""

    def find(self, code: str) -> AdaptiveTrainingRunEntry | None: ...

    def save(self, item: AdaptiveTrainingRunEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveTrainingRunEntry]: ...


@dataclass
class MemoryAdaptiveTrainingRunEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveTrainingRunEntry]
    order: list[str]

    def find(self, code: str) -> AdaptiveTrainingRunEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveTrainingRunEntry) -> None:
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

    def list(self) -> list[AdaptiveTrainingRunEntry]:
        out: list[AdaptiveTrainingRunEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_training_run_entry_store() -> AdaptiveTrainingRunEntryStore:
    return MemoryAdaptiveTrainingRunEntryStore(items={}, order=[])


@dataclass
class CachedAdaptiveTrainingRunEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveTrainingRunEntryStore
    entries: dict[str, AdaptiveTrainingRunEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveTrainingRunEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveTrainingRunEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveTrainingRunEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveTrainingRunEntry]:
        return self.inner.list()


def new_cached_adaptive_training_run_entry_store(
    inner: MemoryAdaptiveTrainingRunEntryStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveTrainingRunEntryStore:
    return CachedAdaptiveTrainingRunEntryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveTrainingRunEntryQuery:
    """Selects adaptive training run entries. Empty fields match all."""

    source: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveTrainingRunEntry) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveTrainingRunEntry]) -> list[AdaptiveTrainingRunEntry]:
        matched: list[AdaptiveTrainingRunEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_training_run_entries(
    store: AdaptiveTrainingRunEntryStore,
    query: AdaptiveTrainingRunEntryQuery,
) -> list[AdaptiveTrainingRunEntry]:
    return query.apply(store.list())


class AdaptiveTrainingRunEntryFactor(Protocol):
    """One step of the adaptive training run entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveTrainingRunEntry, value: float) -> float: ...


@dataclass
class SourceAdaptiveTrainingRunEntryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: AdaptiveTrainingRunEntry, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class AdaptiveTrainingRunEntrySchemaVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus schema version times {self.weight}"

    def adjust(self, item: AdaptiveTrainingRunEntry, value: float) -> float:
        return value + float(item.schema_version) * self.weight


@dataclass
class CapAdaptiveTrainingRunEntryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AdaptiveTrainingRunEntry, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedAdaptiveTrainingRunEntryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AdaptiveTrainingRunEntry, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class AdaptiveTrainingRunEntryEngine:
    """Runs the adaptive training run entry steps in order and keeps a trace of each."""

    steps: list[AdaptiveTrainingRunEntryFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: AdaptiveTrainingRunEntry) -> float:
        current = item.projected_volume()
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

    def evaluate_all(self, items: list[AdaptiveTrainingRunEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_adaptive_training_run_entry_engine(flags: Registry) -> AdaptiveTrainingRunEntryEngine:
    return AdaptiveTrainingRunEntryEngine(
        steps=[SourceAdaptiveTrainingRunEntryAdjuster(factors={"online": 0.95, "north": 1.17, "central": 1.13}), AdaptiveTrainingRunEntrySchemaVersionOffsetAdjuster(weight=1.37), CapAdaptiveTrainingRunEntryAdjuster(cap=6699.0), FlaggedAdaptiveTrainingRunEntryAdjuster(flags=flags, flag="adaptive-training-run-entry-legacy", percent=-3.3)],
        trace=[],
        floor=3.4,
        ceiling=54751.7,
    )


@dataclass
class AdaptiveTrainingRunEntryView:
    """How screens and exports show a adaptive training run entry."""

    code: str
    label: str
    ceiling_text: str
    archived_text: str
    schema_version: str
    source: str
    phone: str
    owner_id: str
    channel: str
    status_label: str


def to_adaptive_training_run_entry_view(item: AdaptiveTrainingRunEntry) -> AdaptiveTrainingRunEntryView:
    return AdaptiveTrainingRunEntryView(
        code=item.code,
        label=truncate(item.label, 120),
        ceiling_text=format(item.ceiling, ".2f"),
        archived_text=f"{item.archived}",
        schema_version=str(item.schema_version),
        source=item.source,
        phone=truncate(item.phone, 64),
        owner_id=item.owner_id,
        channel=item.channel,
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_training_run_entry_views(
    items: list[AdaptiveTrainingRunEntry],
) -> list[AdaptiveTrainingRunEntryView]:
    views: list[AdaptiveTrainingRunEntryView] = []
    for item in items:
        views.append(to_adaptive_training_run_entry_view(item))
    return views


def sum_adaptive_training_run_entry_view(view: AdaptiveTrainingRunEntryView) -> float:
    parsed_ceiling = float(view.ceiling_text)
    parsed_schema_version = int(view.schema_version)
    return parsed_ceiling + float(parsed_schema_version)


def adaptive_training_run_entry_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 55860.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 55860.0:
            break
        spent += amount
        accepted += 1
    return accepted


def adaptive_training_run_entry_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def summarize_default_training_run_windows_for_entry(items: list[DefaultTrainingRunWindow]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_adaptive_training_run_entries_from_window(
    items: list[DefaultTrainingRunWindow],
) -> list[AdaptiveTrainingRunEntry]:
    out: list[AdaptiveTrainingRunEntry] = []
    for item in items:
        derived = new_adaptive_training_run_entry(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def match_adaptive_training_run_entry(item: AdaptiveTrainingRunEntry) -> str:
    return default_training_run_window_bucket(item.projected_volume())
