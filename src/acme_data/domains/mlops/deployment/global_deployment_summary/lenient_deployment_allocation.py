"""Lenient deployment allocations: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class LenientDeploymentAllocationStatus(StrEnum):
    """Where a lenient deployment allocation is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class LenientDeploymentAllocation:
    """A lenient deployment allocation. Its code is unique within a tenant."""

    code: str
    label: str
    owner_team: str
    starts_at: int
    row_count: int
    status: LenientDeploymentAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientDeploymentAllocationStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: LenientDeploymentAllocationStatus) -> bool:
        match self.status:
            case LenientDeploymentAllocationStatus.OPEN:
                return next_ == LenientDeploymentAllocationStatus.IN_REVIEW or next_ == LenientDeploymentAllocationStatus.REOPENED
            case LenientDeploymentAllocationStatus.IN_REVIEW:
                return next_ == LenientDeploymentAllocationStatus.ARCHIVED
            case LenientDeploymentAllocationStatus.RESOLVED:
                match next_:
                    case LenientDeploymentAllocationStatus.REOPENED | LenientDeploymentAllocationStatus.ARCHIVED:
                        return True
                return False
            case LenientDeploymentAllocationStatus.REOPENED:
                match next_:
                    case LenientDeploymentAllocationStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientDeploymentAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient deployment allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def projected_total(self) -> float:
        return round(float(self.starts_at) - float(self.row_count), 2)

    def copy(self) -> LenientDeploymentAllocation:
        return LenientDeploymentAllocation(
            code=self.code,
            label=self.label,
            owner_team=self.owner_team,
            starts_at=self.starts_at,
            row_count=self.row_count,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_lenient_deployment_allocation(code: str, label: str) -> LenientDeploymentAllocation:
    """Starts a lenient deployment allocation in status open."""
    return LenientDeploymentAllocation(
        code=code,
        label=label,
        owner_team="",
        starts_at=0,
        row_count=0,
        status=LenientDeploymentAllocationStatus.OPEN,
    )


class LenientDeploymentAllocationRule(Protocol):
    """A rule a lenient deployment allocation must pass. Check returns its problems, or none."""

    def check(self, item: LenientDeploymentAllocation) -> list[str]: ...


@dataclass
class LenientDeploymentAllocationCodeLengthRule:
    max_length: int

    def check(self, item: LenientDeploymentAllocation) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientDeploymentAllocationStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: LenientDeploymentAllocation) -> list[str]:
        value = item.starts_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"starts at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"starts at {value} is above {self.max}")
        return problems


@dataclass
class LenientDeploymentAllocationOwnerTeamLengthRule:
    max_length: int

    def check(self, item: LenientDeploymentAllocation) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientDeploymentAllocationRequiredOwnerTeamRule:
    message: str

    def check(self, item: LenientDeploymentAllocation) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientDeploymentAllocationLabelLengthRule:
    max_length: int

    def check(self, item: LenientDeploymentAllocation) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientDeploymentAllocationRequiredLabelRule:
    message: str

    def check(self, item: LenientDeploymentAllocation) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientDeploymentAllocationValidator:
    """Runs every rule of a lenient deployment allocation."""

    rules: list[LenientDeploymentAllocationRule]

    def validate(self, item: LenientDeploymentAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LenientDeploymentAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientDeploymentAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_deployment_allocation_validator() -> LenientDeploymentAllocationValidator:
    return LenientDeploymentAllocationValidator(
        rules=[LenientDeploymentAllocationCodeLengthRule(max_length=3600), LenientDeploymentAllocationStartsAtRangeRule(min=32, max=120), LenientDeploymentAllocationOwnerTeamLengthRule(max_length=16), LenientDeploymentAllocationRequiredOwnerTeamRule(message="lenient deployment allocation needs this field"), LenientDeploymentAllocationLabelLengthRule(max_length=32), LenientDeploymentAllocationRequiredLabelRule(message="lenient deployment allocation needs a value")],
    )


class LenientDeploymentAllocationStore(Protocol):
    """Keeps lenient deployment allocations by code."""

    def find(self, code: str) -> LenientDeploymentAllocation | None: ...

    def save(self, item: LenientDeploymentAllocation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientDeploymentAllocation]: ...


@dataclass
class MemoryLenientDeploymentAllocationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientDeploymentAllocation]
    order: list[str]

    def find(self, code: str) -> LenientDeploymentAllocation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientDeploymentAllocation) -> None:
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

    def list(self) -> list[LenientDeploymentAllocation]:
        out: list[LenientDeploymentAllocation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_deployment_allocation_store() -> LenientDeploymentAllocationStore:
    return MemoryLenientDeploymentAllocationStore(items={}, order=[])


@dataclass
class CachedLenientDeploymentAllocationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientDeploymentAllocationStore
    entries: dict[str, LenientDeploymentAllocation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientDeploymentAllocation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientDeploymentAllocation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientDeploymentAllocation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientDeploymentAllocation]:
        return self.inner.list()


def new_cached_lenient_deployment_allocation_store(
    inner: MemoryLenientDeploymentAllocationStore,
    ttl: int,
    clock: Clock,
) -> LenientDeploymentAllocationStore:
    return CachedLenientDeploymentAllocationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientDeploymentAllocationQuery:
    """Selects lenient deployment allocations. Empty fields match all."""

    owner_team: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: LenientDeploymentAllocation) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientDeploymentAllocation]) -> list[LenientDeploymentAllocation]:
        matched: list[LenientDeploymentAllocation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_deployment_allocations(
    store: LenientDeploymentAllocationStore,
    query: LenientDeploymentAllocationQuery,
) -> list[LenientDeploymentAllocation]:
    return query.apply(store.list())


@dataclass
class LenientDeploymentAllocationView:
    """How screens and exports show a lenient deployment allocation."""

    code: str
    label: str
    owner_team: str
    starts_at: str
    row_count: str
    status_label: str


def to_lenient_deployment_allocation_view(item: LenientDeploymentAllocation) -> LenientDeploymentAllocationView:
    return LenientDeploymentAllocationView(
        code=item.code,
        label=item.label,
        owner_team=item.owner_team,
        starts_at=str(item.starts_at),
        row_count=str(item.row_count),
        status_label=f"{item.status}".upper(),
    )


def to_lenient_deployment_allocation_views(
    items: list[LenientDeploymentAllocation],
) -> list[LenientDeploymentAllocationView]:
    views: list[LenientDeploymentAllocationView] = []
    for item in items:
        views.append(to_lenient_deployment_allocation_view(item))
    return views


def sum_lenient_deployment_allocation_view(view: LenientDeploymentAllocationView) -> float:
    parsed_starts_at = int(view.starts_at)
    parsed_row_count = int(view.row_count)
    return float(parsed_starts_at) + float(parsed_row_count)


@dataclass
class LenientDeploymentAllocationDesk:
    """Moves lenient deployment allocations through their life cycle and keeps a journal of what it did."""

    store: LenientDeploymentAllocationStore
    validator: LenientDeploymentAllocationValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient deployment allocation {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientDeploymentAllocationStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient deployment allocation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientDeploymentAllocationStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def review_stale(self, cutoff: int) -> int:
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


def new_lenient_deployment_allocation_desk(
    store: LenientDeploymentAllocationStore,
    clock: Clock,
) -> LenientDeploymentAllocationDesk:
    return LenientDeploymentAllocationDesk(
        store=store,
        validator=default_lenient_deployment_allocation_validator(),
        clock=clock,
        journal=[],
    )


def normalize_lenient_deployment_allocation_code(code: str) -> str:
    """Puts a lenient deployment allocation code in its canonical LDA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LDA-"):
        return clean
    return f"LDA-{clean.replace(' ', '-')}"


def lenient_deployment_allocation_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def classify_lenient_deployment_allocation(score: float) -> str:
    """Names the band a lenient deployment allocation score falls in."""
    if score < 13.3:
        return "critical"
    if score < 23.7:
        return "watch"
    return "low"
