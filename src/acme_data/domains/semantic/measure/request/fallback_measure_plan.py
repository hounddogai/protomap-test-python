"""Fallback measure plans: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class FallbackMeasurePlanStatus(StrEnum):
    """Where a fallback measure plan is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class FallbackMeasurePlan:
    """A fallback measure plan as the measure team keeps it."""

    code: str
    name: str
    contact_email: str
    dataset_id: str
    starts_at: int
    row_count: int
    status: FallbackMeasurePlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackMeasurePlanStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: FallbackMeasurePlanStatus) -> bool:
        match self.status:
            case FallbackMeasurePlanStatus.PLANNED:
                match next_:
                    case FallbackMeasurePlanStatus.SCHEDULED:
                        return True
                return False
            case FallbackMeasurePlanStatus.SCHEDULED:
                match next_:
                    case FallbackMeasurePlanStatus.IN_PROGRESS | FallbackMeasurePlanStatus.COMPLETED:
                        return True
                return False
            case FallbackMeasurePlanStatus.IN_PROGRESS:
                return next_ == FallbackMeasurePlanStatus.CANCELLED
            case FallbackMeasurePlanStatus.COMPLETED:
                match next_:
                    case FallbackMeasurePlanStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackMeasurePlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback measure plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def projected_load(self) -> float:
        return round(float(self.starts_at) * float(self.row_count), 2)

    def copy(self) -> FallbackMeasurePlan:
        return FallbackMeasurePlan(
            code=self.code,
            name=self.name,
            contact_email=self.contact_email,
            dataset_id=self.dataset_id,
            starts_at=self.starts_at,
            row_count=self.row_count,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_fallback_measure_plan(code: str, name: str) -> FallbackMeasurePlan:
    """Starts a fallback measure plan in status planned."""
    return FallbackMeasurePlan(
        code=code,
        name=name,
        contact_email="",
        dataset_id="",
        starts_at=0,
        row_count=0,
        status=FallbackMeasurePlanStatus.PLANNED,
    )


class FallbackMeasurePlanRule(Protocol):
    """A rule a fallback measure plan must pass. Check returns its problems, or none."""

    def check(self, item: FallbackMeasurePlan) -> list[str]: ...


@dataclass
class FallbackMeasurePlanNameLengthRule:
    max_length: int

    def check(self, item: FallbackMeasurePlan) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackMeasurePlanRequiredContactEmailRule:
    message: str

    def check(self, item: FallbackMeasurePlan) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackMeasurePlanCodePrefixRule:
    prefix: str

    def check(self, item: FallbackMeasurePlan) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FallbackMeasurePlanStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: FallbackMeasurePlan) -> list[str]:
        value = item.starts_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"starts at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"starts at {value} is above {self.max}")
        return problems


@dataclass
class FallbackMeasurePlanRequiredDatasetIdRule:
    message: str

    def check(self, item: FallbackMeasurePlan) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackMeasurePlanValidator:
    """Runs every rule of a fallback measure plan."""

    rules: list[FallbackMeasurePlanRule]

    def validate(self, item: FallbackMeasurePlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FallbackMeasurePlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackMeasurePlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_measure_plan_validator() -> FallbackMeasurePlanValidator:
    return FallbackMeasurePlanValidator(
        rules=[FallbackMeasurePlanNameLengthRule(max_length=16), FallbackMeasurePlanRequiredContactEmailRule(message="fallback measure plan needs a value"), FallbackMeasurePlanCodePrefixRule(prefix="OPS"), FallbackMeasurePlanStartsAtRangeRule(min=16, max=16), FallbackMeasurePlanRequiredDatasetIdRule(message="fallback measure plan needs an entry")],
    )


class FallbackMeasurePlanStore(Protocol):
    """Keeps fallback measure plans by code."""

    def find(self, code: str) -> FallbackMeasurePlan | None: ...

    def save(self, item: FallbackMeasurePlan) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackMeasurePlan]: ...


@dataclass
class MemoryFallbackMeasurePlanStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackMeasurePlan]
    order: list[str]

    def find(self, code: str) -> FallbackMeasurePlan | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackMeasurePlan) -> None:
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

    def list(self) -> list[FallbackMeasurePlan]:
        out: list[FallbackMeasurePlan] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_measure_plan_store() -> FallbackMeasurePlanStore:
    return MemoryFallbackMeasurePlanStore(items={}, order=[])


@dataclass
class CachedFallbackMeasurePlanStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackMeasurePlanStore
    entries: dict[str, FallbackMeasurePlan]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackMeasurePlan | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackMeasurePlan | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackMeasurePlan) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackMeasurePlan]:
        return self.inner.list()


def new_cached_fallback_measure_plan_store(
    inner: MemoryFallbackMeasurePlanStore,
    ttl: int,
    clock: Clock,
) -> FallbackMeasurePlanStore:
    return CachedFallbackMeasurePlanStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackMeasurePlanQuery:
    """Selects fallback measure plans. Empty fields match all."""

    name: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackMeasurePlan) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackMeasurePlan]) -> list[FallbackMeasurePlan]:
        matched: list[FallbackMeasurePlan] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_measure_plans(
    store: FallbackMeasurePlanStore,
    query: FallbackMeasurePlanQuery,
) -> list[FallbackMeasurePlan]:
    return query.apply(store.list())


@dataclass
class FallbackMeasurePlanView:
    """How screens and exports show a fallback measure plan."""

    code: str
    name: str
    contact_email_text: str
    dataset_id: str
    starts_at: str
    row_count: str
    status_label: str


def to_fallback_measure_plan_view(item: FallbackMeasurePlan) -> FallbackMeasurePlanView:
    return FallbackMeasurePlanView(
        code=item.code,
        name=item.name,
        contact_email_text=item.contact_email,
        dataset_id=item.dataset_id,
        starts_at=str(item.starts_at),
        row_count=str(item.row_count),
        status_label=f"{item.status}".upper(),
    )


def to_fallback_measure_plan_views(items: list[FallbackMeasurePlan]) -> list[FallbackMeasurePlanView]:
    views: list[FallbackMeasurePlanView] = []
    for item in items:
        views.append(to_fallback_measure_plan_view(item))
    return views


def sum_fallback_measure_plan_view(view: FallbackMeasurePlanView) -> float:
    parsed_starts_at = int(view.starts_at)
    parsed_row_count = int(view.row_count)
    return float(parsed_starts_at) + float(parsed_row_count)


@dataclass
class FallbackMeasurePlanService:
    """Moves fallback measure plans through their life cycle and keeps a journal of what it did."""

    store: FallbackMeasurePlanStore
    validator: FallbackMeasurePlanValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback measure plan {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackMeasurePlanStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback measure plan {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackMeasurePlanStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_fallback_measure_plan_service(store: FallbackMeasurePlanStore, clock: Clock) -> FallbackMeasurePlanService:
    return FallbackMeasurePlanService(
        store=store,
        validator=default_fallback_measure_plan_validator(),
        clock=clock,
        journal=[],
    )


def fallback_measure_plan_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.02
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def fallback_measure_plan_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 19153.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 19153.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_fallback_measure_plan_code(code: str) -> str:
    """Puts a fallback measure plan code in its canonical FMP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FMP-"):
        return clean
    return f"FMP-{clean.replace(' ', '-')}"


def merge_fallback_measure_plan_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
