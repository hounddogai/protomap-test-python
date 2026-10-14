"""Schedule allocations: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ScheduleAllocationStatus(StrEnum):
    """Where a schedule allocation is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ScheduleAllocation:
    """The record of a schedule allocation and its current status."""

    code: str
    title: str
    notes: str
    weight: float
    attempts: int
    status: ScheduleAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduleAllocationStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ScheduleAllocationStatus) -> bool:
        match self.status:
            case ScheduleAllocationStatus.OPEN:
                match next_:
                    case ScheduleAllocationStatus.IN_REVIEW | ScheduleAllocationStatus.ARCHIVED:
                        return True
                return False
            case ScheduleAllocationStatus.IN_REVIEW:
                return next_ == ScheduleAllocationStatus.ARCHIVED
            case ScheduleAllocationStatus.RESOLVED:
                match next_:
                    case ScheduleAllocationStatus.REOPENED | ScheduleAllocationStatus.ARCHIVED:
                        return True
                return False
            case ScheduleAllocationStatus.REOPENED:
                match next_:
                    case ScheduleAllocationStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduleAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"schedule allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def weighted_value(self) -> float:
        return round(float(self.attempts) - self.weight, 2)

    def copy(self) -> ScheduleAllocation:
        return ScheduleAllocation(
            code=self.code,
            title=self.title,
            notes=self.notes,
            weight=self.weight,
            attempts=self.attempts,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_schedule_allocation(code: str, title: str) -> ScheduleAllocation:
    """Starts a schedule allocation in status open."""
    return ScheduleAllocation(
        code=code,
        title=title,
        notes="",
        weight=0.0,
        attempts=0,
        status=ScheduleAllocationStatus.OPEN,
    )


class ScheduleAllocationRule(Protocol):
    """A rule a schedule allocation must pass. Check returns its problems, or none."""

    def check(self, item: ScheduleAllocation) -> list[str]: ...


@dataclass
class ScheduleAllocationRequiredNotesRule:
    message: str

    def check(self, item: ScheduleAllocation) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduleAllocationRequiredTitleRule:
    message: str

    def check(self, item: ScheduleAllocation) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduleAllocationTitleLengthRule:
    max_length: int

    def check(self, item: ScheduleAllocation) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduleAllocationCodeLengthRule:
    max_length: int

    def check(self, item: ScheduleAllocation) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduleAllocationWeightRangeRule:
    min: float
    max: float

    def check(self, item: ScheduleAllocation) -> list[str]:
        value = item.weight
        problems: list[str] = []
        if value < self.min:
            problems.append(f"weight {value} is below {self.min}")
        if value > self.max:
            problems.append(f"weight {value} is above {self.max}")
        return problems


@dataclass
class ScheduleAllocationValidator:
    """Runs every rule of a schedule allocation."""

    rules: list[ScheduleAllocationRule]

    def validate(self, item: ScheduleAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduleAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduleAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_schedule_allocation_validator() -> ScheduleAllocationValidator:
    return ScheduleAllocationValidator(
        rules=[ScheduleAllocationRequiredNotesRule(message="schedule allocation needs an entry"), ScheduleAllocationRequiredTitleRule(message="schedule allocation needs an entry"), ScheduleAllocationTitleLengthRule(max_length=80), ScheduleAllocationCodeLengthRule(max_length=64), ScheduleAllocationWeightRangeRule(min=7.0, max=2943.6)],
    )


class ScheduleAllocationStore(Protocol):
    """Keeps schedule allocations by code."""

    def find(self, code: str) -> ScheduleAllocation | None: ...

    def save(self, item: ScheduleAllocation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduleAllocation]: ...


@dataclass
class MemoryScheduleAllocationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduleAllocation]
    order: list[str]

    def find(self, code: str) -> ScheduleAllocation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduleAllocation) -> None:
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

    def list(self) -> list[ScheduleAllocation]:
        out: list[ScheduleAllocation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_schedule_allocation_store() -> ScheduleAllocationStore:
    return MemoryScheduleAllocationStore(items={}, order=[])


@dataclass
class CachedScheduleAllocationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduleAllocationStore
    entries: dict[str, ScheduleAllocation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduleAllocation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduleAllocation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduleAllocation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduleAllocation]:
        return self.inner.list()


def new_cached_schedule_allocation_store(
    inner: MemoryScheduleAllocationStore,
    ttl: int,
    clock: Clock,
) -> ScheduleAllocationStore:
    return CachedScheduleAllocationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduleAllocationQuery:
    """Selects schedule allocations. Empty fields match all."""

    title: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduleAllocation) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduleAllocation]) -> list[ScheduleAllocation]:
        matched: list[ScheduleAllocation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_schedule_allocations(
    store: ScheduleAllocationStore,
    query: ScheduleAllocationQuery,
) -> list[ScheduleAllocation]:
    return query.apply(store.list())


@dataclass
class ScheduleAllocationView:
    """How screens and exports show a schedule allocation."""

    code_text: str
    title_text: str
    notes: str
    weight: str
    attempts: str
    status_label: str


def to_schedule_allocation_view(item: ScheduleAllocation) -> ScheduleAllocationView:
    return ScheduleAllocationView(
        code_text=item.code,
        title_text=truncate(item.title, 40),
        notes=truncate(item.notes, 120),
        weight=format(item.weight, ".2f"),
        attempts=str(item.attempts),
        status_label=f"{item.status}".upper(),
    )


def to_schedule_allocation_views(items: list[ScheduleAllocation]) -> list[ScheduleAllocationView]:
    views: list[ScheduleAllocationView] = []
    for item in items:
        views.append(to_schedule_allocation_view(item))
    return views


def sum_schedule_allocation_view(view: ScheduleAllocationView) -> float:
    parsed_weight = float(view.weight)
    parsed_attempts = int(view.attempts)
    return parsed_weight + float(parsed_attempts)


@dataclass
class ScheduleAllocationReport:
    """Totals of schedule allocations by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_schedule_allocation_report(
    title: str,
    items: list[ScheduleAllocation],
    clock: Clock,
) -> ScheduleAllocationReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_value()
        counts[key] = counts.get(key, 0) + 1
    return ScheduleAllocationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ScheduleAllocationDesk:
    """Moves schedule allocations through their life cycle and keeps a journal of what it did."""

    store: ScheduleAllocationStore
    validator: ScheduleAllocationValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schedule allocation {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduleAllocationStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schedule allocation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduleAllocationStatus.ARCHIVED)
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


def new_schedule_allocation_desk(store: ScheduleAllocationStore, clock: Clock) -> ScheduleAllocationDesk:
    return ScheduleAllocationDesk(
        store=store,
        validator=default_schedule_allocation_validator(),
        clock=clock,
        journal=[],
    )


def schedule_allocation_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def classify_schedule_allocation(score: float) -> str:
    """Names the band a schedule allocation score falls in."""
    if score < 5.8:
        return "medium"
    if score < 53.0:
        return "ok"
    if score < 82.2:
        return "critical"
    return "elevated"


def schedule_allocation_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 49331.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 49331.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_schedule_allocation_code(code: str) -> str:
    """Puts a schedule allocation code in its canonical SA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SA-"):
        return clean
    return f"SA-{clean.replace(' ', '-')}"
