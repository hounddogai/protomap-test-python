"""Adaptive profile allocations: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize, truncate


class AdaptiveProfileAllocationStatus(StrEnum):
    """Where a adaptive profile allocation is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class AdaptiveProfileAllocation:
    """A adaptive profile allocation as the profile team keeps it."""

    code: str
    name: str
    discount: float
    drift: float
    null_ratio: float
    duration_minutes: int
    contact_email: str
    expires_at: int
    starts_at: int
    status: AdaptiveProfileAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveProfileAllocationStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveProfileAllocationStatus) -> bool:
        match self.status:
            case AdaptiveProfileAllocationStatus.PLANNED:
                return next_ == AdaptiveProfileAllocationStatus.COMPLETED or next_ == AdaptiveProfileAllocationStatus.CANCELLED
            case AdaptiveProfileAllocationStatus.SCHEDULED:
                return next_ == AdaptiveProfileAllocationStatus.COMPLETED
            case AdaptiveProfileAllocationStatus.IN_PROGRESS:
                match next_:
                    case AdaptiveProfileAllocationStatus.COMPLETED | AdaptiveProfileAllocationStatus.CANCELLED:
                        return True
                return False
            case AdaptiveProfileAllocationStatus.COMPLETED:
                match next_:
                    case AdaptiveProfileAllocationStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveProfileAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive profile allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def projected_volume(self) -> float:
        return round(float(self.expires_at) + self.drift, 2)

    def copy(self) -> AdaptiveProfileAllocation:
        return AdaptiveProfileAllocation(
            code=self.code,
            name=self.name,
            discount=self.discount,
            drift=self.drift,
            null_ratio=self.null_ratio,
            duration_minutes=self.duration_minutes,
            contact_email=self.contact_email,
            expires_at=self.expires_at,
            starts_at=self.starts_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_adaptive_profile_allocation(code: str, name: str) -> AdaptiveProfileAllocation:
    """Starts a adaptive profile allocation in status planned."""
    return AdaptiveProfileAllocation(
        code=code,
        name=name,
        discount=0.0,
        drift=0.0,
        null_ratio=0.0,
        duration_minutes=0,
        contact_email="",
        expires_at=0,
        starts_at=0,
        status=AdaptiveProfileAllocationStatus.PLANNED,
    )


class AdaptiveProfileAllocationRule(Protocol):
    """A rule a adaptive profile allocation must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveProfileAllocation) -> list[str]: ...


@dataclass
class AdaptiveProfileAllocationRequiredContactEmailRule:
    message: str

    def check(self, item: AdaptiveProfileAllocation) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveProfileAllocationNameLengthRule:
    max_length: int

    def check(self, item: AdaptiveProfileAllocation) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveProfileAllocationAllowedCodeRule:
    allowed: list[str]

    def check(self, item: AdaptiveProfileAllocation) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is inconsistent"]
        return []


@dataclass
class AdaptiveProfileAllocationRequiredNameRule:
    message: str

    def check(self, item: AdaptiveProfileAllocation) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveProfileAllocationCodePrefixRule:
    prefix: str

    def check(self, item: AdaptiveProfileAllocation) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AdaptiveProfileAllocationRequiredCodeRule:
    message: str

    def check(self, item: AdaptiveProfileAllocation) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveProfileAllocationValidator:
    """Runs every rule of a adaptive profile allocation."""

    rules: list[AdaptiveProfileAllocationRule]

    def validate(self, item: AdaptiveProfileAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AdaptiveProfileAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveProfileAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_profile_allocation_validator() -> AdaptiveProfileAllocationValidator:
    return AdaptiveProfileAllocationValidator(
        rules=[AdaptiveProfileAllocationRequiredContactEmailRule(message="adaptive profile allocation needs a value"), AdaptiveProfileAllocationNameLengthRule(max_length=3600), AdaptiveProfileAllocationAllowedCodeRule(allowed=[]), AdaptiveProfileAllocationRequiredNameRule(message="adaptive profile allocation needs this field"), AdaptiveProfileAllocationCodePrefixRule(prefix="X"), AdaptiveProfileAllocationRequiredCodeRule(message="adaptive profile allocation needs a value")],
    )


class AdaptiveProfileAllocationStore(Protocol):
    """Keeps adaptive profile allocations by code."""

    def find(self, code: str) -> AdaptiveProfileAllocation | None: ...

    def save(self, item: AdaptiveProfileAllocation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveProfileAllocation]: ...


@dataclass
class MemoryAdaptiveProfileAllocationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveProfileAllocation]
    order: list[str]

    def find(self, code: str) -> AdaptiveProfileAllocation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveProfileAllocation) -> None:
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

    def list(self) -> list[AdaptiveProfileAllocation]:
        out: list[AdaptiveProfileAllocation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_profile_allocation_store() -> AdaptiveProfileAllocationStore:
    return MemoryAdaptiveProfileAllocationStore(items={}, order=[])


@dataclass
class CachedAdaptiveProfileAllocationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveProfileAllocationStore
    entries: dict[str, AdaptiveProfileAllocation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveProfileAllocation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveProfileAllocation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveProfileAllocation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveProfileAllocation]:
        return self.inner.list()


def new_cached_adaptive_profile_allocation_store(
    inner: MemoryAdaptiveProfileAllocationStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveProfileAllocationStore:
    return CachedAdaptiveProfileAllocationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveProfileAllocationQuery:
    """Selects adaptive profile allocations. Empty fields match all."""

    name: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveProfileAllocation) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveProfileAllocation]) -> list[AdaptiveProfileAllocation]:
        matched: list[AdaptiveProfileAllocation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_profile_allocations(
    store: AdaptiveProfileAllocationStore,
    query: AdaptiveProfileAllocationQuery,
) -> list[AdaptiveProfileAllocation]:
    return query.apply(store.list())


@dataclass
class AdaptiveProfileAllocationView:
    """How screens and exports show a adaptive profile allocation."""

    code_text: str
    name: str
    discount: str
    drift: str
    null_ratio: str
    duration_minutes_text: str
    contact_email: str
    expires_at_text: str
    starts_at_text: str
    status_label: str


def to_adaptive_profile_allocation_view(item: AdaptiveProfileAllocation) -> AdaptiveProfileAllocationView:
    return AdaptiveProfileAllocationView(
        code_text=item.code,
        name=item.name,
        discount=format(item.discount, ".2f"),
        drift=format(item.drift, ".2f"),
        null_ratio=format(item.null_ratio, ".2f"),
        duration_minutes_text=str(item.duration_minutes),
        contact_email=truncate(item.contact_email, 64),
        expires_at_text=str(item.expires_at),
        starts_at_text=str(item.starts_at),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_profile_allocation_views(
    items: list[AdaptiveProfileAllocation],
) -> list[AdaptiveProfileAllocationView]:
    views: list[AdaptiveProfileAllocationView] = []
    for item in items:
        views.append(to_adaptive_profile_allocation_view(item))
    return views


def sum_adaptive_profile_allocation_view(view: AdaptiveProfileAllocationView) -> float:
    parsed_discount = float(view.discount)
    parsed_drift = float(view.drift)
    parsed_null_ratio = float(view.null_ratio)
    return parsed_discount + parsed_drift + parsed_null_ratio


@dataclass
class AdaptiveProfileAllocationWorkflow:
    """Moves adaptive profile allocations through their life cycle and keeps a journal of what it did."""

    store: AdaptiveProfileAllocationStore
    validator: AdaptiveProfileAllocationValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive profile allocation {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveProfileAllocationStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive profile allocation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveProfileAllocationStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_adaptive_profile_allocation_workflow(
    store: AdaptiveProfileAllocationStore,
    clock: Clock,
) -> AdaptiveProfileAllocationWorkflow:
    return AdaptiveProfileAllocationWorkflow(
        store=store,
        validator=default_adaptive_profile_allocation_validator(),
        clock=clock,
        journal=[],
    )


def normalize_adaptive_profile_allocation_code(code: str) -> str:
    """Puts a adaptive profile allocation code in its canonical APA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("APA-"):
        return clean
    return f"APA-{clean.replace(' ', '-')}"


def adaptive_profile_allocation_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 21410.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 21410.0:
            break
        spent += amount
        accepted += 1
    return accepted


def adaptive_profile_allocation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600
