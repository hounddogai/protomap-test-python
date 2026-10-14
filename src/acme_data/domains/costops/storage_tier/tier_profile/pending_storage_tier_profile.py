"""Pending storage tier profiles: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class PendingStorageTierProfileStatus(StrEnum):
    """Where a pending storage tier profile is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class PendingStorageTierProfile:
    """A pending storage tier profile as the storage tier team keeps it."""

    code: str
    label: str
    column: str
    quantity: int
    row_count: int
    duration_minutes: int
    status: PendingStorageTierProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingStorageTierProfileStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: PendingStorageTierProfileStatus) -> bool:
        match self.status:
            case PendingStorageTierProfileStatus.PLANNED:
                return next_ == PendingStorageTierProfileStatus.SCHEDULED or next_ == PendingStorageTierProfileStatus.COMPLETED
            case PendingStorageTierProfileStatus.SCHEDULED:
                match next_:
                    case PendingStorageTierProfileStatus.IN_PROGRESS | PendingStorageTierProfileStatus.CANCELLED:
                        return True
                return False
            case PendingStorageTierProfileStatus.IN_PROGRESS:
                match next_:
                    case PendingStorageTierProfileStatus.COMPLETED:
                        return True
                return False
            case PendingStorageTierProfileStatus.COMPLETED:
                return next_ == PendingStorageTierProfileStatus.CANCELLED
        return False

    def move_to(self, next_: PendingStorageTierProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending storage tier profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'pending storage tier profile'} {self.code}"

    def net_value(self) -> float:
        return round(float(self.row_count) - float(self.quantity), 2)

    def copy(self) -> PendingStorageTierProfile:
        return PendingStorageTierProfile(
            code=self.code,
            label=self.label,
            column=self.column,
            quantity=self.quantity,
            row_count=self.row_count,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_pending_storage_tier_profile(code: str, label: str) -> PendingStorageTierProfile:
    """Starts a pending storage tier profile in status planned."""
    return PendingStorageTierProfile(
        code=code,
        label=label,
        column="",
        quantity=0,
        row_count=0,
        duration_minutes=0,
        status=PendingStorageTierProfileStatus.PLANNED,
    )


class PendingStorageTierProfileRule(Protocol):
    """A rule a pending storage tier profile must pass. Check returns its problems, or none."""

    def check(self, item: PendingStorageTierProfile) -> list[str]: ...


@dataclass
class PendingStorageTierProfileRowCountRangeRule:
    min: int
    max: int

    def check(self, item: PendingStorageTierProfile) -> list[str]:
        value = item.row_count
        problems: list[str] = []
        if value < self.min:
            problems.append(f"row count {value} is below {self.min}")
        if value > self.max:
            problems.append(f"row count {value} is above {self.max}")
        return problems


@dataclass
class PendingStorageTierProfileAllowedColumnRule:
    allowed: list[str]

    def check(self, item: PendingStorageTierProfile) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.column) in self.allowed:
            return [f"column {item.column} is duplicated"]
        return []


@dataclass
class PendingStorageTierProfileCodeLengthRule:
    max_length: int

    def check(self, item: PendingStorageTierProfile) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingStorageTierProfileValidator:
    """Runs every rule of a pending storage tier profile."""

    rules: list[PendingStorageTierProfileRule]

    def validate(self, item: PendingStorageTierProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingStorageTierProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingStorageTierProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_storage_tier_profile_validator() -> PendingStorageTierProfileValidator:
    return PendingStorageTierProfileValidator(
        rules=[PendingStorageTierProfileRowCountRangeRule(min=32, max=80), PendingStorageTierProfileAllowedColumnRule(allowed=["batched", "fallback"]), PendingStorageTierProfileCodeLengthRule(max_length=3600)],
    )


class PendingStorageTierProfileStore(Protocol):
    """Keeps pending storage tier profiles by code."""

    def find(self, code: str) -> PendingStorageTierProfile | None: ...

    def save(self, item: PendingStorageTierProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingStorageTierProfile]: ...


@dataclass
class MemoryPendingStorageTierProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingStorageTierProfile]
    order: list[str]

    def find(self, code: str) -> PendingStorageTierProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingStorageTierProfile) -> None:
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

    def list(self) -> list[PendingStorageTierProfile]:
        out: list[PendingStorageTierProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_storage_tier_profile_store() -> PendingStorageTierProfileStore:
    return MemoryPendingStorageTierProfileStore(items={}, order=[])


@dataclass
class CachedPendingStorageTierProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingStorageTierProfileStore
    entries: dict[str, PendingStorageTierProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingStorageTierProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingStorageTierProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingStorageTierProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingStorageTierProfile]:
        return self.inner.list()


def new_cached_pending_storage_tier_profile_store(
    inner: MemoryPendingStorageTierProfileStore,
    ttl: int,
    clock: Clock,
) -> PendingStorageTierProfileStore:
    return CachedPendingStorageTierProfileStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingStorageTierProfileQuery:
    """Selects pending storage tier profiles. Empty fields match all."""

    label: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingStorageTierProfile) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingStorageTierProfile]) -> list[PendingStorageTierProfile]:
        matched: list[PendingStorageTierProfile] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_storage_tier_profiles(
    store: PendingStorageTierProfileStore,
    query: PendingStorageTierProfileQuery,
) -> list[PendingStorageTierProfile]:
    return query.apply(store.list())


class PendingStorageTierProfileAdjuster(Protocol):
    """One step of the pending storage tier profile calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingStorageTierProfile, value: float) -> float: ...


@dataclass
class MinimumPendingStorageTierProfileAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PendingStorageTierProfile, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PendingStorageTierProfileDurationMinutesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus duration minutes times {self.weight}"

    def adjust(self, item: PendingStorageTierProfile, value: float) -> float:
        return value + float(item.duration_minutes) * self.weight


@dataclass
class RoundingPendingStorageTierProfileAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PendingStorageTierProfile, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredPendingStorageTierProfileAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PendingStorageTierProfile, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedPendingStorageTierProfileAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PendingStorageTierProfile, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PendingStorageTierProfileEngine:
    """Runs the pending storage tier profile steps in order and keeps a trace of each."""

    steps: list[PendingStorageTierProfileAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: PendingStorageTierProfile) -> float:
        current = item.net_value()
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

    def evaluate_all(self, items: list[PendingStorageTierProfile]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_pending_storage_tier_profile_engine(flags: Registry) -> PendingStorageTierProfileEngine:
    return PendingStorageTierProfileEngine(
        steps=[MinimumPendingStorageTierProfileAdjuster(minimum=19.5), PendingStorageTierProfileDurationMinutesOffsetAdjuster(weight=0.89), RoundingPendingStorageTierProfileAdjuster(step=5.0), TieredPendingStorageTierProfileAdjuster(bounds=[2502.0, 4428.0, 5845.0, 8343.0], rates=[1.05, 0.93, 0.86, 1.2]), FlaggedPendingStorageTierProfileAdjuster(flags=flags, flag="pending-storage-tier-profile-pending", percent=0.9)],
        trace=[],
        floor=2.2,
        ceiling=2776.1,
    )


@dataclass
class PendingStorageTierProfileView:
    """How screens and exports show a pending storage tier profile."""

    code: str
    label: str
    column_text: str
    quantity: str
    row_count: str
    duration_minutes: str
    status_label: str


def to_pending_storage_tier_profile_view(item: PendingStorageTierProfile) -> PendingStorageTierProfileView:
    return PendingStorageTierProfileView(
        code=truncate(item.code, 40),
        label=item.label,
        column_text=item.column,
        quantity=str(item.quantity),
        row_count=str(item.row_count),
        duration_minutes=str(item.duration_minutes),
        status_label=f"{item.status}".upper(),
    )


def to_pending_storage_tier_profile_views(
    items: list[PendingStorageTierProfile],
) -> list[PendingStorageTierProfileView]:
    views: list[PendingStorageTierProfileView] = []
    for item in items:
        views.append(to_pending_storage_tier_profile_view(item))
    return views


def sum_pending_storage_tier_profile_view(view: PendingStorageTierProfileView) -> float:
    parsed_quantity = int(view.quantity)
    parsed_row_count = int(view.row_count)
    parsed_duration_minutes = int(view.duration_minutes)
    return float(parsed_quantity) + float(parsed_row_count) + float(parsed_duration_minutes)


@dataclass
class PendingStorageTierProfileService:
    """Moves pending storage tier profiles through their life cycle and keeps a journal of what it did."""

    store: PendingStorageTierProfileStore
    validator: PendingStorageTierProfileValidator
    clock: Clock
    journal: list[str]
    engine: PendingStorageTierProfileEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending storage tier profile {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingStorageTierProfileStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending storage tier profile {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingStorageTierProfileStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending storage tier profile {code} not found")
        result = self.engine.price(item)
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


def new_pending_storage_tier_profile_service(
    store: PendingStorageTierProfileStore,
    clock: Clock,
    flags: Registry,
) -> PendingStorageTierProfileService:
    return PendingStorageTierProfileService(
        store=store,
        validator=default_pending_storage_tier_profile_validator(),
        clock=clock,
        journal=[],
        engine=default_pending_storage_tier_profile_engine(flags),
    )


def merge_pending_storage_tier_profile_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_pending_storage_tier_profile_code(code: str) -> str:
    """Puts a pending storage tier profile code in its canonical PSTP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PSTP-"):
        return clean
    return f"PSTP-{clean.replace(' ', '-')}"
