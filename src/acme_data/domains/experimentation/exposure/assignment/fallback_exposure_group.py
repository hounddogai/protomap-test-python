"""Fallback exposure groups: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class FallbackExposureGroupStatus(StrEnum):
    """Where a fallback exposure group is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class FallbackExposureGroup:
    """One fallback exposure group, with what the planners need to act on it."""

    code: str
    label: str
    budget: float
    priority: int
    row_count: int
    quantity: int
    null_ratio: float
    archived: bool
    retries: int
    country: str
    column: str
    status: FallbackExposureGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackExposureGroupStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: FallbackExposureGroupStatus) -> bool:
        match self.status:
            case FallbackExposureGroupStatus.PROPOSED:
                return next_ == FallbackExposureGroupStatus.REJECTED
            case FallbackExposureGroupStatus.APPROVED:
                match next_:
                    case FallbackExposureGroupStatus.REJECTED | FallbackExposureGroupStatus.WITHDRAWN:
                        return True
                return False
            case FallbackExposureGroupStatus.REJECTED:
                return next_ == FallbackExposureGroupStatus.WITHDRAWN
        return False

    def move_to(self, next_: FallbackExposureGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback exposure group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'fallback exposure group'} {self.code}"

    def net_exposure(self) -> float:
        return round(float(self.retries) - self.budget, 2)

    def copy(self) -> FallbackExposureGroup:
        return FallbackExposureGroup(
            code=self.code,
            label=self.label,
            budget=self.budget,
            priority=self.priority,
            row_count=self.row_count,
            quantity=self.quantity,
            null_ratio=self.null_ratio,
            archived=self.archived,
            retries=self.retries,
            country=self.country,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_fallback_exposure_group(code: str, label: str) -> FallbackExposureGroup:
    """Starts a fallback exposure group in status proposed."""
    return FallbackExposureGroup(
        code=code,
        label=label,
        budget=0.0,
        priority=0,
        row_count=0,
        quantity=0,
        null_ratio=0.0,
        archived=False,
        retries=0,
        country="",
        column="",
        status=FallbackExposureGroupStatus.PROPOSED,
    )


class FallbackExposureGroupRule(Protocol):
    """A rule a fallback exposure group must pass. Check returns its problems, or none."""

    def check(self, item: FallbackExposureGroup) -> list[str]: ...


@dataclass
class FallbackExposureGroupArchivedGuardRule:
    limit: float

    def check(self, item: FallbackExposureGroup) -> list[str]:
        if item.archived and item.budget > self.limit:
            return [f"budget {item.budget} exceeds {self.limit} while archived"]
        return []


@dataclass
class FallbackExposureGroupRequiredLabelRule:
    message: str

    def check(self, item: FallbackExposureGroup) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackExposureGroupRequiredCodeRule:
    message: str

    def check(self, item: FallbackExposureGroup) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackExposureGroupRequiredColumnRule:
    message: str

    def check(self, item: FallbackExposureGroup) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackExposureGroupValidator:
    """Runs every rule of a fallback exposure group."""

    rules: list[FallbackExposureGroupRule]

    def validate(self, item: FallbackExposureGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackExposureGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackExposureGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_exposure_group_validator() -> FallbackExposureGroupValidator:
    return FallbackExposureGroupValidator(
        rules=[FallbackExposureGroupArchivedGuardRule(limit=6.0), FallbackExposureGroupRequiredLabelRule(message="fallback exposure group needs an entry"), FallbackExposureGroupRequiredCodeRule(message="fallback exposure group needs this field"), FallbackExposureGroupRequiredColumnRule(message="fallback exposure group needs this field")],
    )


class FallbackExposureGroupStore(Protocol):
    """Keeps fallback exposure groups by code."""

    def find(self, code: str) -> FallbackExposureGroup | None: ...

    def save(self, item: FallbackExposureGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackExposureGroup]: ...


@dataclass
class MemoryFallbackExposureGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackExposureGroup]
    order: list[str]

    def find(self, code: str) -> FallbackExposureGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackExposureGroup) -> None:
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

    def list(self) -> list[FallbackExposureGroup]:
        out: list[FallbackExposureGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_exposure_group_store() -> FallbackExposureGroupStore:
    return MemoryFallbackExposureGroupStore(items={}, order=[])


@dataclass
class CachedFallbackExposureGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackExposureGroupStore
    entries: dict[str, FallbackExposureGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackExposureGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackExposureGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackExposureGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackExposureGroup]:
        return self.inner.list()


def new_cached_fallback_exposure_group_store(
    inner: MemoryFallbackExposureGroupStore,
    ttl: int,
    clock: Clock,
) -> FallbackExposureGroupStore:
    return CachedFallbackExposureGroupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackExposureGroupQuery:
    """Selects fallback exposure groups. Empty fields match all."""

    country: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackExposureGroup) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackExposureGroup]) -> list[FallbackExposureGroup]:
        matched: list[FallbackExposureGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_exposure_groups(
    store: FallbackExposureGroupStore,
    query: FallbackExposureGroupQuery,
) -> list[FallbackExposureGroup]:
    return query.apply(store.list())


@dataclass
class FallbackExposureGroupReport:
    """Totals of fallback exposure groups by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_fallback_exposure_group_report(
    title: str,
    items: list[FallbackExposureGroup],
    clock: Clock,
) -> FallbackExposureGroupReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_exposure()
        counts[key] = counts.get(key, 0) + 1
    return FallbackExposureGroupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class FallbackExposureGroupCoordinator:
    """Moves fallback exposure groups through their life cycle and keeps a journal of what it did."""

    store: FallbackExposureGroupStore
    validator: FallbackExposureGroupValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback exposure group {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackExposureGroupStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback exposure group {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackExposureGroupStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def sweep(self, cutoff: int) -> int:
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


def new_fallback_exposure_group_coordinator(
    store: FallbackExposureGroupStore,
    clock: Clock,
) -> FallbackExposureGroupCoordinator:
    return FallbackExposureGroupCoordinator(
        store=store,
        validator=default_fallback_exposure_group_validator(),
        clock=clock,
        journal=[],
    )


def classify_fallback_exposure_group(score: float) -> str:
    """Names the band a fallback exposure group score falls in."""
    if score < 61.1:
        return "low"
    if score < 82.5:
        return "high"
    if score < 84.5:
        return "watch"
    return "elevated"


def fallback_exposure_group_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def fallback_exposure_group_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 62293.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 62293.0:
            break
        spent += amount
        accepted += 1
    return accepted
