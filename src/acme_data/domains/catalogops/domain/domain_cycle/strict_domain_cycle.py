"""Strict domain cycles: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize, truncate


class StrictDomainCycleStatus(StrEnum):
    """Where a strict domain cycle is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class StrictDomainCycle:
    """The record of a strict domain cycle and its current status."""

    code: str
    name: str
    ceiling: float
    approved: bool
    region: str
    checksum: str
    status: StrictDomainCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictDomainCycleStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: StrictDomainCycleStatus) -> bool:
        match self.status:
            case StrictDomainCycleStatus.OPEN:
                return next_ == StrictDomainCycleStatus.REOPENED
            case StrictDomainCycleStatus.IN_REVIEW:
                match next_:
                    case StrictDomainCycleStatus.REOPENED | StrictDomainCycleStatus.ARCHIVED:
                        return True
                return False
            case StrictDomainCycleStatus.RESOLVED:
                return next_ == StrictDomainCycleStatus.REOPENED
            case StrictDomainCycleStatus.REOPENED:
                return next_ == StrictDomainCycleStatus.ARCHIVED
        return False

    def move_to(self, next_: StrictDomainCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict domain cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'strict domain cycle'} {self.code}"

    def measured_value(self) -> float:
        return self.ceiling

    def copy(self) -> StrictDomainCycle:
        return StrictDomainCycle(
            code=self.code,
            name=self.name,
            ceiling=self.ceiling,
            approved=self.approved,
            region=self.region,
            checksum=self.checksum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_strict_domain_cycle(code: str, name: str) -> StrictDomainCycle:
    """Starts a strict domain cycle in status open."""
    return StrictDomainCycle(
        code=code,
        name=name,
        ceiling=0.0,
        approved=False,
        region="",
        checksum="",
        status=StrictDomainCycleStatus.OPEN,
    )


class StrictDomainCycleRule(Protocol):
    """A rule a strict domain cycle must pass. Check returns its problems, or none."""

    def check(self, item: StrictDomainCycle) -> list[str]: ...


@dataclass
class StrictDomainCycleCodePrefixRule:
    prefix: str

    def check(self, item: StrictDomainCycle) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class StrictDomainCycleRequiredChecksumRule:
    message: str

    def check(self, item: StrictDomainCycle) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictDomainCycleApprovedGuardRule:
    limit: float

    def check(self, item: StrictDomainCycle) -> list[str]:
        if item.approved and item.ceiling > self.limit:
            return [f"ceiling {item.ceiling} exceeds {self.limit} while approved"]
        return []


@dataclass
class StrictDomainCycleRequiredCodeRule:
    message: str

    def check(self, item: StrictDomainCycle) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictDomainCycleValidator:
    """Runs every rule of a strict domain cycle."""

    rules: list[StrictDomainCycleRule]

    def validate(self, item: StrictDomainCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StrictDomainCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictDomainCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_domain_cycle_validator() -> StrictDomainCycleValidator:
    return StrictDomainCycleValidator(
        rules=[StrictDomainCycleCodePrefixRule(prefix="REF"), StrictDomainCycleRequiredChecksumRule(message="strict domain cycle needs a value"), StrictDomainCycleApprovedGuardRule(limit=3.7), StrictDomainCycleRequiredCodeRule(message="strict domain cycle needs this field")],
    )


class StrictDomainCycleStore(Protocol):
    """Keeps strict domain cycles by code."""

    def find(self, code: str) -> StrictDomainCycle | None: ...

    def save(self, item: StrictDomainCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictDomainCycle]: ...


@dataclass
class MemoryStrictDomainCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictDomainCycle]
    order: list[str]

    def find(self, code: str) -> StrictDomainCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictDomainCycle) -> None:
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

    def list(self) -> list[StrictDomainCycle]:
        out: list[StrictDomainCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_domain_cycle_store() -> StrictDomainCycleStore:
    return MemoryStrictDomainCycleStore(items={}, order=[])


@dataclass
class CachedStrictDomainCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictDomainCycleStore
    entries: dict[str, StrictDomainCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictDomainCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictDomainCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictDomainCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictDomainCycle]:
        return self.inner.list()


def new_cached_strict_domain_cycle_store(
    inner: MemoryStrictDomainCycleStore,
    ttl: int,
    clock: Clock,
) -> StrictDomainCycleStore:
    return CachedStrictDomainCycleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class StrictDomainCycleQuery:
    """Selects strict domain cycles. Empty fields match all."""

    region: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: StrictDomainCycle) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictDomainCycle]) -> list[StrictDomainCycle]:
        matched: list[StrictDomainCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_domain_cycles(
    store: StrictDomainCycleStore,
    query: StrictDomainCycleQuery,
) -> list[StrictDomainCycle]:
    return query.apply(store.list())


@dataclass
class StrictDomainCycleView:
    """How screens and exports show a strict domain cycle."""

    code_text: str
    name_text: str
    ceiling: str
    approved: str
    region: str
    checksum: str
    status_label: str


def to_strict_domain_cycle_view(item: StrictDomainCycle) -> StrictDomainCycleView:
    return StrictDomainCycleView(
        code_text=item.code,
        name_text=item.name,
        ceiling=format(item.ceiling, ".2f"),
        approved=f"{item.approved}",
        region=item.region,
        checksum=truncate(item.checksum, 80),
        status_label=f"{item.status}".upper(),
    )


def to_strict_domain_cycle_views(items: list[StrictDomainCycle]) -> list[StrictDomainCycleView]:
    views: list[StrictDomainCycleView] = []
    for item in items:
        views.append(to_strict_domain_cycle_view(item))
    return views


def sum_strict_domain_cycle_view(view: StrictDomainCycleView) -> float:
    parsed_ceiling = float(view.ceiling)
    return parsed_ceiling


@dataclass
class StrictDomainCycleService:
    """Moves strict domain cycles through their life cycle and keeps a journal of what it did."""

    store: StrictDomainCycleStore
    validator: StrictDomainCycleValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict domain cycle {code} not found")
        self.validator.require_valid(item)
        item.move_to(StrictDomainCycleStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict domain cycle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StrictDomainCycleStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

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


def new_strict_domain_cycle_service(store: StrictDomainCycleStore, clock: Clock) -> StrictDomainCycleService:
    return StrictDomainCycleService(
        store=store,
        validator=default_strict_domain_cycle_validator(),
        clock=clock,
        journal=[],
    )


def classify_strict_domain_cycle(score: float) -> str:
    """Names the band a strict domain cycle score falls in."""
    if score < 13.2:
        return "watch"
    if score < 19.3:
        return "critical"
    if score < 81.7:
        return "medium"
    return "high"


def strict_domain_cycle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 32368.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 32368.0:
            break
        spent += amount
        accepted += 1
    return accepted
