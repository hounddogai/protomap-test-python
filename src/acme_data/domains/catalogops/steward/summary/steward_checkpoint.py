"""Steward checkpoints: the record, its validation rules, stores, calculation, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.domain.summary.domain_estimate import classify_domain_estimate
from acme_data.domains.catalogops.domain.summary.domain_summary import DomainSummary
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class StewardCheckpointStatus(StrEnum):
    """Where a steward checkpoint is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class StewardCheckpoint:
    """A steward checkpoint as the steward team keeps it."""

    code: str
    name: str
    created_at: int
    locale: str
    timezone: str
    status: StewardCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StewardCheckpointStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: StewardCheckpointStatus) -> bool:
        match self.status:
            case StewardCheckpointStatus.PLANNED:
                match next_:
                    case StewardCheckpointStatus.IN_PROGRESS:
                        return True
                return False
            case StewardCheckpointStatus.SCHEDULED:
                match next_:
                    case StewardCheckpointStatus.IN_PROGRESS | StewardCheckpointStatus.CANCELLED:
                        return True
                return False
            case StewardCheckpointStatus.IN_PROGRESS:
                return next_ == StewardCheckpointStatus.COMPLETED or next_ == StewardCheckpointStatus.CANCELLED
            case StewardCheckpointStatus.COMPLETED:
                return next_ == StewardCheckpointStatus.CANCELLED
        return False

    def move_to(self, next_: StewardCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"steward checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def measured_value(self) -> float:
        return float(self.created_at)

    def copy(self) -> StewardCheckpoint:
        return StewardCheckpoint(
            code=self.code,
            name=self.name,
            created_at=self.created_at,
            locale=self.locale,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_steward_checkpoint(code: str, name: str) -> StewardCheckpoint:
    """Starts a steward checkpoint in status planned."""
    return StewardCheckpoint(
        code=code,
        name=name,
        created_at=0,
        locale="",
        timezone="",
        status=StewardCheckpointStatus.PLANNED,
    )


class StewardCheckpointRule(Protocol):
    """A rule a steward checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: StewardCheckpoint) -> list[str]: ...


@dataclass
class StewardCheckpointAllowedLocaleRule:
    allowed: list[str]

    def check(self, item: StewardCheckpoint) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.locale) in self.allowed:
            return [f"locale {item.locale} is blocked"]
        return []


@dataclass
class StewardCheckpointRequiredCodeRule:
    message: str

    def check(self, item: StewardCheckpoint) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class StewardCheckpointNameLengthRule:
    max_length: int

    def check(self, item: StewardCheckpoint) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StewardCheckpointCodePrefixRule:
    prefix: str

    def check(self, item: StewardCheckpoint) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class StewardCheckpointRequiredTimezoneRule:
    message: str

    def check(self, item: StewardCheckpoint) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class StewardCheckpointValidator:
    """Runs every rule of a steward checkpoint."""

    rules: list[StewardCheckpointRule]

    def validate(self, item: StewardCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StewardCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StewardCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_steward_checkpoint_validator() -> StewardCheckpointValidator:
    return StewardCheckpointValidator(
        rules=[StewardCheckpointAllowedLocaleRule(allowed=["adaptive", "batched", "tiered"]), StewardCheckpointRequiredCodeRule(message="steward checkpoint needs this field"), StewardCheckpointNameLengthRule(max_length=16), StewardCheckpointCodePrefixRule(prefix="X"), StewardCheckpointRequiredTimezoneRule(message="steward checkpoint needs a value")],
    )


class StewardCheckpointStore(Protocol):
    """Keeps steward checkpoints by code."""

    def find(self, code: str) -> StewardCheckpoint | None: ...

    def save(self, item: StewardCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StewardCheckpoint]: ...


@dataclass
class MemoryStewardCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StewardCheckpoint]
    order: list[str]

    def find(self, code: str) -> StewardCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StewardCheckpoint) -> None:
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

    def list(self) -> list[StewardCheckpoint]:
        out: list[StewardCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_steward_checkpoint_store() -> StewardCheckpointStore:
    return MemoryStewardCheckpointStore(items={}, order=[])


@dataclass
class CachedStewardCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStewardCheckpointStore
    entries: dict[str, StewardCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StewardCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StewardCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StewardCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StewardCheckpoint]:
        return self.inner.list()


def new_cached_steward_checkpoint_store(
    inner: MemoryStewardCheckpointStore,
    ttl: int,
    clock: Clock,
) -> StewardCheckpointStore:
    return CachedStewardCheckpointStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class StewardCheckpointQuery:
    """Selects steward checkpoints. Empty fields match all."""

    locale: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: StewardCheckpoint) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StewardCheckpoint]) -> list[StewardCheckpoint]:
        matched: list[StewardCheckpoint] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_steward_checkpoints(
    store: StewardCheckpointStore,
    query: StewardCheckpointQuery,
) -> list[StewardCheckpoint]:
    return query.apply(store.list())


class StewardCheckpointFactor(Protocol):
    """One step of the steward checkpoint calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StewardCheckpoint, value: float) -> float: ...


@dataclass
class PercentStewardCheckpointAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StewardCheckpoint, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class StewardCheckpointCreatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus created at times {self.weight}"

    def adjust(self, item: StewardCheckpoint, value: float) -> float:
        return value + float(item.created_at) * self.weight


@dataclass
class MinimumStewardCheckpointAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StewardCheckpoint, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class StewardCheckpointEngine:
    """Runs the steward checkpoint steps in order and keeps a trace of each."""

    steps: list[StewardCheckpointFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: StewardCheckpoint) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[StewardCheckpoint]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_steward_checkpoint_engine() -> StewardCheckpointEngine:
    return StewardCheckpointEngine(
        steps=[PercentStewardCheckpointAdjuster(percent=-7.7), StewardCheckpointCreatedAtOffsetAdjuster(weight=1.85), MinimumStewardCheckpointAdjuster(minimum=37.0)],
        trace=[],
        floor=0.5,
        ceiling=49545.4,
    )


def merge_steward_checkpoint_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_steward_checkpoint_code(code: str) -> str:
    """Puts a steward checkpoint code in its canonical SC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SC-"):
        return clean
    return f"SC-{clean.replace(' ', '-')}"


def steward_checkpoint_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def summarize_domain_summaries_for_checkpoint(items: list[DomainSummary]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_steward_checkpoints_from_summary(items: list[DomainSummary]) -> list[StewardCheckpoint]:
    out: list[StewardCheckpoint] = []
    for item in items:
        derived = new_steward_checkpoint(item.code + "-plan", item.label())
        out.append(derived)
    return out


def match_steward_checkpoint(item: StewardCheckpoint) -> str:
    return classify_domain_estimate(item.measured_value())
