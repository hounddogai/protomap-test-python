"""Rollback assignments: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RollbackAssignmentStatus(StrEnum):
    """Where a rollback assignment is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class RollbackAssignment:
    """A rollback assignment. Its code is unique within a tenant."""

    code: str
    title: str
    rate: float
    bytes_scanned: int
    locale: str
    status: RollbackAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollbackAssignmentStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: RollbackAssignmentStatus) -> bool:
        match self.status:
            case RollbackAssignmentStatus.DRAFT:
                return next_ == RollbackAssignmentStatus.CLOSED
            case RollbackAssignmentStatus.PENDING:
                match next_:
                    case RollbackAssignmentStatus.SUSPENDED | RollbackAssignmentStatus.CLOSED:
                        return True
                return False
            case RollbackAssignmentStatus.ACTIVE:
                return next_ == RollbackAssignmentStatus.SUSPENDED or next_ == RollbackAssignmentStatus.CLOSED
            case RollbackAssignmentStatus.SUSPENDED:
                match next_:
                    case RollbackAssignmentStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: RollbackAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rollback assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'rollback assignment'} {self.code}"

    def weighted_value(self) -> float:
        return round(float(self.bytes_scanned) * self.rate, 2)

    def copy(self) -> RollbackAssignment:
        return RollbackAssignment(
            code=self.code,
            title=self.title,
            rate=self.rate,
            bytes_scanned=self.bytes_scanned,
            locale=self.locale,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_rollback_assignment(code: str, title: str) -> RollbackAssignment:
    """Starts a rollback assignment in status draft."""
    return RollbackAssignment(
        code=code,
        title=title,
        rate=0.0,
        bytes_scanned=0,
        locale="",
        status=RollbackAssignmentStatus.DRAFT,
    )


class RollbackAssignmentRule(Protocol):
    """A rule a rollback assignment must pass. Check returns its problems, or none."""

    def check(self, item: RollbackAssignment) -> list[str]: ...


@dataclass
class RollbackAssignmentRequiredCodeRule:
    message: str

    def check(self, item: RollbackAssignment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RollbackAssignmentRequiredLocaleRule:
    message: str

    def check(self, item: RollbackAssignment) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class RollbackAssignmentCodeLengthRule:
    max_length: int

    def check(self, item: RollbackAssignment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollbackAssignmentLocaleLengthRule:
    max_length: int

    def check(self, item: RollbackAssignment) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollbackAssignmentValidator:
    """Runs every rule of a rollback assignment."""

    rules: list[RollbackAssignmentRule]

    def validate(self, item: RollbackAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollbackAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollbackAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rollback_assignment_validator() -> RollbackAssignmentValidator:
    return RollbackAssignmentValidator(
        rules=[RollbackAssignmentRequiredCodeRule(message="rollback assignment needs an entry"), RollbackAssignmentRequiredLocaleRule(message="rollback assignment needs a value"), RollbackAssignmentCodeLengthRule(max_length=3600), RollbackAssignmentLocaleLengthRule(max_length=3600)],
    )


class RollbackAssignmentStore(Protocol):
    """Keeps rollback assignments by code."""

    def find(self, code: str) -> RollbackAssignment | None: ...

    def save(self, item: RollbackAssignment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollbackAssignment]: ...


@dataclass
class MemoryRollbackAssignmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollbackAssignment]
    order: list[str]

    def find(self, code: str) -> RollbackAssignment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollbackAssignment) -> None:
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

    def list(self) -> list[RollbackAssignment]:
        out: list[RollbackAssignment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rollback_assignment_store() -> RollbackAssignmentStore:
    return MemoryRollbackAssignmentStore(items={}, order=[])


@dataclass
class CachedRollbackAssignmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollbackAssignmentStore
    entries: dict[str, RollbackAssignment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollbackAssignment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollbackAssignment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollbackAssignment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollbackAssignment]:
        return self.inner.list()


def new_cached_rollback_assignment_store(
    inner: MemoryRollbackAssignmentStore,
    ttl: int,
    clock: Clock,
) -> RollbackAssignmentStore:
    return CachedRollbackAssignmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollbackAssignmentQuery:
    """Selects rollback assignments. Empty fields match all."""

    locale: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollbackAssignment) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollbackAssignment]) -> list[RollbackAssignment]:
        matched: list[RollbackAssignment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rollback_assignments(
    store: RollbackAssignmentStore,
    query: RollbackAssignmentQuery,
) -> list[RollbackAssignment]:
    return query.apply(store.list())


@dataclass
class RollbackAssignmentView:
    """How screens and exports show a rollback assignment."""

    code: str
    title_text: str
    rate: str
    bytes_scanned: str
    locale: str
    status_label: str


def to_rollback_assignment_view(item: RollbackAssignment) -> RollbackAssignmentView:
    return RollbackAssignmentView(
        code=item.code,
        title_text=item.title,
        rate=format(item.rate, ".2f"),
        bytes_scanned=str(item.bytes_scanned),
        locale=item.locale,
        status_label=f"{item.status}".upper(),
    )


def to_rollback_assignment_views(items: list[RollbackAssignment]) -> list[RollbackAssignmentView]:
    views: list[RollbackAssignmentView] = []
    for item in items:
        views.append(to_rollback_assignment_view(item))
    return views


def sum_rollback_assignment_view(view: RollbackAssignmentView) -> float:
    parsed_rate = float(view.rate)
    parsed_bytes_scanned = int(view.bytes_scanned)
    return parsed_rate + float(parsed_bytes_scanned)


@dataclass
class RollbackAssignmentReport:
    """Totals of rollback assignments by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_rollback_assignment_report(
    title: str,
    items: list[RollbackAssignment],
    clock: Clock,
) -> RollbackAssignmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_value()
        counts[key] = counts.get(key, 0) + 1
    return RollbackAssignmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RollbackAssignmentManager:
    """Moves rollback assignments through their life cycle and keeps a journal of what it did."""

    store: RollbackAssignmentStore
    validator: RollbackAssignmentValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rollback assignment {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollbackAssignmentStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rollback assignment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollbackAssignmentStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def review_stale(self, cutoff: int) -> int:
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


def new_rollback_assignment_manager(store: RollbackAssignmentStore, clock: Clock) -> RollbackAssignmentManager:
    return RollbackAssignmentManager(
        store=store,
        validator=default_rollback_assignment_validator(),
        clock=clock,
        journal=[],
    )


def merge_rollback_assignment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def rollback_assignment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.16
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def rollback_assignment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400
